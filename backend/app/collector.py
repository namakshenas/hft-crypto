"""10-second loop: fetch every exchange, store quotes, compute follower signals, run the paper engine, push SSE."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx

from .adapters import build_adapters
from .adapters.base import BaseAdapter, Quote, now_utc
from .config import Settings
from .db import Database
from .opportunities import LeadTracker, Opportunity, RollingStats, compute_opportunities
from .paper import MemoryStore, PaperEngine
from .pricing import MarketView, build_view, is_fresh
from .usdt import UsdtRates

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- JSON

def _dec(d: Decimal) -> str:
    if not d.is_finite():
        return str(d)
    if d.as_tuple().exponent < -10:
        d = round(d, 10)
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def to_jsonable(obj: Any) -> Any:
    """Decimals become strings (the frontend formats them), datetimes ISO-8601 UTC."""
    if isinstance(obj, Decimal):
        return _dec(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in obj]
    return obj


def dumps(obj: Any) -> str:
    return json.dumps(to_jsonable(obj), separators=(",", ":"))


# --------------------------------------------------------------------------- SSE hub

class Hub:
    """Fan-out of server-sent events to every connected browser."""

    def __init__(self):
        self._subs: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=10)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    def publish(self, event: str, data: str) -> None:
        for q in list(self._subs):
            if q.full():   # slow client: drop its oldest message
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait((event, data))

    @property
    def clients(self) -> int:
        return len(self._subs)


# --------------------------------------------------------------------------- collector

class Collector:
    def __init__(self, settings: Settings, db: Database | None, hub: Hub):
        self.s = settings
        self.db = db
        self.hub = hub
        self.quotes: dict[tuple[str, str], Quote] = {}
        self.health: dict[str, dict] = {}
        st = settings.strategy
        self.baseline = RollingStats(st.baseline_window_minutes, st.baseline_min_samples)
        self.lead = LeadTracker(st.lead_lookback_seconds, max_gap_seconds=settings.stale_threshold_seconds)
        self.usdt = UsdtRates(settings.usdt_freeze_minutes, settings.usdt_max_hold_hours, settings.stale_threshold_seconds)
        self.locals: list[BaseAdapter] = []
        self.intls: list[BaseAdapter] = []
        self.engine: PaperEngine | None = None
        self.snapshot: dict | None = None
        self.snapshot_json: str | None = None
        self.view: MarketView | None = None
        self.opps: list[Opportunity] = []
        self.ticks = 0
        self.last_tick_at: datetime | None = None
        self.last_tick_ms: float | None = None
        self._client: httpx.AsyncClient | None = None
        self._task: asyncio.Task | None = None
        self._engine_lock = asyncio.Lock()   # a reset never runs in the middle of a tick

    @property
    def local_names(self) -> list[str]:
        return [a.name for a in self.locals]

    @property
    def intl_names(self) -> list[str]:
        return [a.name for a in self.intls]

    async def start(self, run_loop: bool = True) -> None:
        self._client = httpx.AsyncClient(
            timeout=self.s.http_timeout_seconds,
            headers={"User-Agent": "Mozilla/5.0 (arbitrage-monitor; read-only public market data)"},
            follow_redirects=True,
        )
        self.locals, self.intls = build_adapters(self.s, self._client)
        for a in self.locals + self.intls:
            self.health[a.name] = {
                "exchange": a.name, "kind": a.kind, "status": "pending", "last_success": None,
                "last_attempt": None, "last_error": None, "last_error_at": None, "error_count": 0,
                "consecutive_errors": 0, "quote_count": 0, "latency_ms": None,
            }
        store = self.db if self.db is not None else MemoryStore()
        self.engine = PaperEngine(self.s, store, self.local_names)
        await self.engine.restore()
        await self.warm_up_baselines()
        if run_loop:
            self._task = asyncio.create_task(self._run(), name="collector")

    async def reset_paper(self) -> None:
        """Reset the paper simulation and push the empty portfolio to every browser at once."""
        async with self._engine_lock:
            await self.engine.reset()
            self.snapshot = self.build_snapshot()
            self.snapshot_json = dumps(self.snapshot)
            self.hub.publish("snapshot", self.snapshot_json)

    async def warm_up_baselines(self) -> None:
        """Rebuild each exchange's usual premium (and the leader history) from stored quotes, so a
        restart doesn't need `baseline_min_samples` new ticks before the strategy can enter again."""
        if self.db is None:
            return
        interval = timedelta(seconds=self.s.fetch_interval_seconds)
        try:
            rows = await self.db.load_quotes_since(
                now_utc() - timedelta(minutes=self.s.strategy.baseline_window_minutes),
                self.local_names + self.intl_names)
        except Exception as exc:
            log.warning("Baseline warm-up skipped: %s", exc)
            return
        stable = self.s.quote_stablecoin
        try:   # the newest USDT rate per exchange, even from before the window (the pair halts nightly)
            for q in await self.db.load_last_quotes(stable, self.local_names, now_utc() - self.usdt.max_hold):
                if not any(r.exchange == q.exchange and r.symbol == stable for r in rows):
                    self.usdt.observe(q.exchange, q)
        except Exception as exc:
            log.warning("Held USDT rates not loaded: %s", exc)
        if not rows:
            return
        book: dict[tuple[str, str], Quote] = {}
        i, ticks, t = 0, 0, rows[0].ts
        while i < len(rows):
            while i < len(rows) and rows[i].ts <= t:
                book[(rows[i].exchange, rows[i].symbol)] = rows[i]
                if rows[i].symbol == stable and rows[i].exchange in self.local_names:
                    self.usdt.observe(rows[i].exchange, rows[i])
                i += 1
            view = build_view(book, locals_=self.local_names, intls=self.intl_names, coins=self.s.coins,
                              stable=stable, now=t, stale_seconds=self.s.stale_threshold_seconds,
                              usdt_rates=self.usdt.rates(self.local_names, t))
            compute_opportunities(view, self.s, self.baseline, self.lead)
            ticks += 1
            t += interval
        log.info("Premium baselines warmed up from %d stored ticks", ticks)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        for a in self.locals + self.intls:
            try:
                await a.close()
            except Exception:
                pass
        if self._client:
            await self._client.aclose()

    async def _run(self) -> None:
        interval = self.s.fetch_interval_seconds
        while True:
            started = time.monotonic()
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Tick failed")
            await asyncio.sleep(max(0.5, interval - (time.monotonic() - started)))

    async def _fetch_one(self, adapter: BaseAdapter) -> list[Quote]:
        h = self.health[adapter.name]
        symbols = list(self.s.coins)
        if adapter.kind == "local":
            symbols.append(self.s.quote_stablecoin)
        t0 = time.monotonic()
        h["last_attempt"] = now_utc()
        try:
            quotes = await asyncio.wait_for(adapter.fetch(symbols), timeout=self.s.fetch_interval_seconds * 0.9)
        except Exception as exc:  # one exchange failing never stops the others
            msg = f"{type(exc).__name__}: {exc}"[:300] or type(exc).__name__
            h.update(status="error", last_error=msg, last_error_at=now_utc(),
                     error_count=h["error_count"] + 1, consecutive_errors=h["consecutive_errors"] + 1,
                     latency_ms=round((time.monotonic() - t0) * 1000))
            log.warning("%s fetch failed: %s", adapter.name, msg)
            return []
        h.update(status="ok", last_success=now_utc(), consecutive_errors=0, quote_count=len(quotes),
                 latency_ms=round((time.monotonic() - t0) * 1000))
        return quotes

    async def tick(self) -> None:
        t0 = time.monotonic()
        adapters = self.locals + self.intls
        results = await asyncio.gather(*(self._fetch_one(a) for a in adapters))
        fresh: list[Quote] = [q for batch in results for q in batch]
        for q in fresh:
            self.quotes[(q.exchange, q.symbol)] = q
        now = now_utc()
        stable = self.s.quote_stablecoin
        got = {q.exchange: q for q in fresh if q.symbol == stable}
        for a in self.locals:
            self.usdt.observe(a.name, got.get(a.name), a.stable_listed)

        if self.db is not None:
            try:
                await self.db.insert_quotes(fresh)
            except Exception as exc:
                log.warning("Quotes not saved: %s", exc)

        view = build_view(
            self.quotes, locals_=self.local_names, intls=self.intl_names, coins=self.s.coins,
            stable=stable, now=now, stale_seconds=self.s.stale_threshold_seconds,
            usdt_rates=self.usdt.rates(self.local_names, now),
        )
        opps = compute_opportunities(view, self.s, self.baseline, self.lead)
        if self.db is not None:
            try:
                await self.db.insert_signals(now, opps)
            except Exception as exc:
                log.warning("Signals not saved: %s", exc)

        async with self._engine_lock:
            events = await self.engine.on_tick(view, opps)
            self.view, self.opps = view, opps
            self.ticks += 1
            self.last_tick_at = now
            self.last_tick_ms = round((time.monotonic() - t0) * 1000)
            self.snapshot = self.build_snapshot()
            self.snapshot_json = dumps(self.snapshot)
            self.hub.publish("snapshot", self.snapshot_json)
        for ev in events:
            self.hub.publish("trade", dumps({"kind": ev.kind, "position": ev.position}))

    # ---- snapshot for REST + SSE
    def prices_view(self) -> dict:
        now = now_utc()
        view = self.view or MarketView(now=now)
        stale_s = self.s.stale_threshold_seconds

        def q_dict(q: Quote | None) -> dict | None:
            if q is None:
                return None
            return {"bid": q.bid, "ask": q.ask, "bid_qty": q.bid_qty, "ask_qty": q.ask_qty,
                    "ts": q.ts, "stale": not is_fresh(q, now, stale_s)}

        usdt = {}
        for ex in self.local_names:
            d = q_dict(self.usdt.rate(ex, now) or self.quotes.get((ex, self.s.quote_stablecoin)))
            if d is not None:
                d.update(self.usdt.status(ex, now))
            usdt[ex] = d
        rows = []
        for coin in self.s.coins:
            locals_ = {}
            for ex in self.local_names:
                d = q_dict(self.quotes.get((ex, coin)))
                if d is not None:
                    d["premium_pct"] = view.premium.get(coin, {}).get(ex)
                locals_[ex] = d
            intl = {ex: q_dict(self.quotes.get((ex, coin))) for ex in self.intl_names}
            rows.append({
                "coin": coin, "locals": locals_, "intl": intl,
                "synthetic": {
                    iex: {lex: {"bid": b, "ask": a} for lex, (b, a) in by_local.items()}
                    for iex, by_local in view.synthetic.get(coin, {}).items()
                },
                "reference": {
                    lex: {"bid": b, "ask": a, "fair": f}
                    for lex, (b, a, f) in view.reference.get(coin, {}).items()
                },
                "fair": view.fair.get(coin),
            })
        return {"usdt": usdt, "rows": rows}

    def opportunities_view(self) -> list[dict]:
        out = []
        for o in self.opps:
            out.append({
                "symbol": o.symbol, "exchange": o.exchange, "side": o.side, "bid": o.bid, "ask": o.ask,
                "fair": o.fair, "premium_pct": o.premium_pct, "baseline_pct": o.baseline_pct,
                "deviation_pct": o.deviation_pct, "lead_move_pct": o.lead_move_pct, "fee_pct": o.fee_pct,
                "expected_gross_pct": o.expected_gross_pct, "expected_net_pct": o.expected_net_pct,
                "flagged": o.flagged, "samples": o.samples, "confirm_ticks": o.confirm_ticks,
                "blocked": o.blocked, "entry_price": o.entry_price, "entry_qty": o.entry_qty,
            })
        return out

    def portfolio_view(self) -> dict:
        now = now_utc()
        return {
            "totals": self.engine.totals(now),
            "exchanges": self.engine.exchange_balances(),
            "open": self.engine.open_positions_view(),
            "closed": list(self.engine.recent_closed)[:100],
        }

    def health_view(self) -> dict:
        return {
            "exchanges": list(self.health.values()),
            "usdt": {ex: self.usdt.status(ex, now_utc()) for ex in self.local_names},
            "last_tick_at": self.last_tick_at,
            "last_tick_ms": self.last_tick_ms,
            "ticks": self.ticks,
            "sse_clients": self.hub.clients,
        }

    def build_snapshot(self) -> dict:
        return {
            "ts": now_utc(),
            "prices": self.prices_view(),
            "opportunities": self.opportunities_view(),
            "portfolio": self.portfolio_view(),
            "health": self.health_view(),
        }
