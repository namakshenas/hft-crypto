"""10-second loop: fetch every local exchange's order books and the recent trades of the markets
being quoted, store them, run the paper market maker, push SSE."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx

from .adapters import build_adapters
from .adapters.base import BaseAdapter, Quote, Trade, now_utc
from .book import imbalance, is_fresh, spread_pct
from .config import Settings
from .db import Database
from .mm import MarketMaker, MemoryStore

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
        self.books: dict[tuple[str, str], Quote] = {}     # fresh quotes of the last tick
        self.health: dict[str, dict] = {}
        self.adapters: list[BaseAdapter] = []
        self.engine: MarketMaker | None = None
        self.snapshot: dict | None = None
        self.snapshot_json: str | None = None
        self.ticks = 0
        self.last_tick_at: datetime | None = None
        self.last_tick_ms: float | None = None
        self._client: httpx.AsyncClient | None = None
        self._task: asyncio.Task | None = None
        self._rules_task: asyncio.Task | None = None
        self._engine_lock = asyncio.Lock()   # a reset never runs in the middle of a tick

    @property
    def local_names(self) -> list[str]:
        return [a.name for a in self.adapters]

    async def start(self, run_loop: bool = True) -> None:
        self._client = httpx.AsyncClient(
            timeout=self.s.http_timeout_seconds,
            # Nobitex asks bots to identify as TraderBot/<name>; read-only public market data only.
            headers={"User-Agent": "TraderBot/paper-market-maker-1.0 (read-only public market data)"},
            follow_redirects=True,
        )
        self.adapters = build_adapters(self.s, self._client)
        for a in self.adapters:
            self.health[a.name] = {
                "exchange": a.name, "status": "pending", "last_success": None,
                "last_attempt": None, "last_error": None, "last_error_at": None, "error_count": 0,
                "consecutive_errors": 0, "quote_count": 0, "latency_ms": None,
                "trade_calls": 0, "trade_errors": 0, "last_trade_error": None, "trade_requests_last_minute": 0,
                "history_calls": 0, "history_errors": 0, "last_history_error": None,
                "history_requests_last_minute": 0, "rules_error": None,
                "download_bytes": 0, "download_bytes_last_minute": 0,
            }
        store = self.db if self.db is not None else MemoryStore()
        self.engine = MarketMaker(self.s, store, self.local_names)
        self.engine.history_exchanges = {a.name for a in self.adapters if a.history_rpm > 0}
        self.engine.rule_exchanges = {a.name for a in self.adapters if a.has_rules}
        if run_loop:                    # (no requests at all without the loop: tests)
            await self._refresh_rules() # before the fills are replayed: a leftover is told by them
        await self.engine.restore()
        if run_loop:
            self._task = asyncio.create_task(self._run(), name="collector")

    async def reset_paper(self) -> None:
        """Reset the paper simulation and push the empty portfolio to every browser at once."""
        async with self._engine_lock:
            await self.engine.reset()
            self.snapshot = self.build_snapshot()
            self.snapshot_json = dumps(self.snapshot)
            self.hub.publish("snapshot", self.snapshot_json)

    async def stop(self) -> None:
        for task in (self._task, self._rules_task):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        for a in self.adapters:
            try:
                await a.close()
            except Exception:
                pass
        if self._client:
            await self._client.aclose()

    def until_next_tick(self, now: float | None = None) -> float:
        """Seconds until this simulation's next tick. Ticks sit on the clock: every
        `fetch_interval_seconds`, `tick_offset_seconds` after the round time (:00, :10, ... or
        :05, :15, ...). So two simulations' requests to the same exchanges always fall between
        each other, however long each process took to start and however long it has run."""
        interval = self.s.fetch_interval_seconds
        now = time.time() if now is None else now
        return interval - ((now - self.s.tick_offset_seconds) % interval)

    async def _run(self) -> None:
        await asyncio.sleep(self.until_next_tick())
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Tick failed")
            await asyncio.sleep(max(0.5, self.until_next_tick()))

    async def _refresh_rules(self) -> None:
        """Each exchange's own order rules (quantity step, smallest order): read at the start and
        about once an hour, between ticks. A failure keeps the rules already known."""
        async def one(a: BaseAdapter) -> None:
            try:
                await asyncio.wait_for(a.maybe_refresh_rules(), timeout=self.s.http_timeout_seconds)
            except Exception as exc:        # a timeout included
                a.rules_failed(f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)

        await asyncio.gather(*(one(a) for a in self.adapters if a.has_rules))
        self._push_rules()

    def _push_rules(self) -> None:
        self.engine.rules = {(a.name, c): r for a in self.adapters if a.has_rules
                             for c in self.s.coins if (r := a.rule(c)) is not None}
        for a in self.adapters:
            # also the traffic this exchange costs (Health): the server's traffic is limited
            self.health[a.name].update(rules_error=a.rules_error if a.has_rules else None,
                                       download_bytes=a.bytes_in,
                                       download_bytes_last_minute=a.bytes_last_minute())

    async def _fetch_books(self, adapter: BaseAdapter) -> list[Quote]:
        h = self.health[adapter.name]
        priority = self.engine.priority_symbols(adapter.name)
        # leave room for their trades calls and the tick's price-history call (only an adapter
        # with an overall request cap, `max_requests_per_minute`, uses this)
        reserve = min(adapter.trade_budget(), len(priority) + 1) + adapter.history_budget()
        t0 = time.monotonic()
        h["last_attempt"] = now_utc()
        try:
            quotes = await asyncio.wait_for(adapter.fetch(list(self.s.coins), priority, reserve),
                                            timeout=self.s.fetch_interval_seconds * 0.5)
        except Exception as exc:  # one exchange failing never stops the others
            msg = f"{type(exc).__name__}: {exc}"[:300] or type(exc).__name__
            h.update(status="error", last_error=msg, last_error_at=now_utc(),
                     error_count=h["error_count"] + 1, consecutive_errors=h["consecutive_errors"] + 1,
                     latency_ms=round((time.monotonic() - t0) * 1000))
            log.warning("%s books failed: %s", adapter.name, msg)
            return []
        h.update(status="ok", last_success=now_utc(), consecutive_errors=0, quote_count=len(quotes),
                 latency_ms=round((time.monotonic() - t0) * 1000))
        return quotes

    async def _fetch_trades(self, adapter: BaseAdapter, coins: list[str],
                            out: dict[tuple[str, str], list[Trade]], errors: dict[tuple[str, str], str]) -> None:
        h = self.health[adapter.name]
        timeout = min(self.s.http_timeout_seconds, self.s.fetch_interval_seconds * 0.35)

        async def one(coin: str) -> None:
            try:
                out[(adapter.name, coin)] = await asyncio.wait_for(adapter.fetch_trades(coin), timeout=timeout)
                h["trade_calls"] += 1
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}"[:200] or type(exc).__name__
                errors[(adapter.name, coin)] = msg
                h.update(trade_errors=h["trade_errors"] + 1, last_trade_error=f"{coin}: {msg}")
                log.warning("%s %s trades failed: %s", adapter.name, coin, msg)

        await asyncio.gather(*(one(c) for c in coins))
        h["trade_requests_last_minute"] = len(adapter._recent_trade_requests)

    async def _fetch_history(self, adapter: BaseAdapter, coins: list[str], now: datetime) -> None:
        """1-minute price history of the markets due for it (the lively-market check)."""
        h = self.health[adapter.name]
        timeout = min(self.s.http_timeout_seconds, self.s.fetch_interval_seconds * 0.35)
        minutes = self.s.mm.price_move_window_minutes

        async def one(coin: str) -> None:
            key = (adapter.name, coin)
            try:
                closes = await asyncio.wait_for(adapter.fetch_closes(coin, minutes), timeout=timeout)
                self.engine.note_closes(key, closes, now)
                h["history_calls"] += 1
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}"[:200] or type(exc).__name__
                self.engine.note_history_error(key, msg)
                h.update(history_errors=h["history_errors"] + 1, last_history_error=f"{coin}: {msg}")
                log.warning("%s %s price history failed: %s", adapter.name, coin, msg)

        await asyncio.gather(*(one(c) for c in coins))
        h["history_requests_last_minute"] = len(adapter._recent_history_requests)

    async def tick(self) -> None:
        t0 = time.monotonic()
        results = await asyncio.gather(*(self._fetch_books(a) for a in self.adapters))
        fresh: list[Quote] = [q for batch in results for q in batch]
        for q in fresh:
            self.quotes[(q.exchange, q.symbol)] = q
        now = now_utc()
        books = self._fresh_books(now)

        # recent trades of the markets that need them, within each exchange's budget
        wants = self.engine.trade_requests(books, now)
        trades: dict[tuple[str, str], list[Trade]] = {}
        errors: dict[tuple[str, str], str] = {}
        # ... and the 1-minute price history of the markets due for it (a small budget of its own)
        due = self.engine.history_requests(books, now)
        await asyncio.gather(
            *(self._fetch_trades(a, wants.get(a.name, [])[: a.trade_budget()], trades, errors) for a in self.adapters),
            *(self._fetch_history(a, due.get(a.name, [])[: a.history_budget()], now) for a in self.adapters))

        if self.db is not None:
            try:
                levels = self.s.mm.imbalance_levels
                await self.db.insert_quotes([(q, imbalance(q, levels)) for q in fresh])
            except Exception as exc:
                log.warning("Quotes not saved: %s", exc)

        self._push_rules()      # the books have told which symbol each coin trades under
        async with self._engine_lock:
            now = now_utc()
            books = self._fresh_books(now)
            events = await self.engine.on_tick(books, trades, now, errors)
            new_trades = list(self.engine.new_trades)
            self.books = books
            self.ticks += 1
            self.last_tick_at = now
            self.last_tick_ms = round((time.monotonic() - t0) * 1000)
            self.snapshot = self.build_snapshot()
            self.snapshot_json = dumps(self.snapshot)
            self.hub.publish("snapshot", self.snapshot_json)
        for ev in events:
            self.hub.publish("fill", dumps(ev))
        if self.db is not None and new_trades:
            try:
                await self.db.insert_market_trades(new_trades, now)
            except Exception as exc:
                log.warning("Market trades not saved: %s", exc)
        # the exchanges' order rules, when due (about hourly): beside the ticks, never inside one
        if self._rules_task is None or self._rules_task.done():
            self._rules_task = asyncio.create_task(self._refresh_rules(), name="order-rules")

    def _fresh_books(self, now: datetime) -> dict[tuple[str, str], Quote]:
        stale = self.s.stale_threshold_seconds
        names, coins = set(self.local_names), set(self.s.coins)
        return {k: q for k, q in self.quotes.items()
                if k[0] in names and k[1] in coins and is_fresh(q, now, stale)}

    # ---- snapshot for REST + SSE
    def prices_view(self) -> dict:
        now = now_utc()
        stale_s = self.s.stale_threshold_seconds
        levels = self.s.mm.imbalance_levels
        rows = []
        for coin in self.s.coins:
            cells = {}
            for ex in self.local_names:
                q = self.quotes.get((ex, coin))
                cells[ex] = None if q is None else {
                    "bid": q.bid, "ask": q.ask, "bid_qty": q.bid_qty, "ask_qty": q.ask_qty, "ts": q.ts,
                    "stale": not is_fresh(q, now, stale_s), "spread_pct": spread_pct(q),
                    "imbalance": imbalance(q, levels),
                }
            rows.append({"coin": coin, "exchanges": cells})
        return {"rows": rows}

    def markets_view(self) -> list[dict]:
        return self.engine.markets_view(self.books)

    def portfolio_view(self) -> dict:
        now = now_utc()
        return {
            "totals": self.engine.totals(now),
            "exchanges": self.engine.exchange_balances(),
            "inventory": self.engine.inventory_view(now),
            "fills": list(self.engine.recent_fills)[:100],
        }

    def health_view(self) -> dict:
        return {
            "exchanges": list(self.health.values()),
            "last_tick_at": self.last_tick_at,
            "last_tick_ms": self.last_tick_ms,
            "ticks": self.ticks,
            "sse_clients": self.hub.clients,
        }

    def build_snapshot(self) -> dict:
        return {
            "ts": now_utc(),
            "prices": self.prices_view(),
            "markets": self.markets_view(),
            "portfolio": self.portfolio_view(),
            "health": self.health_view(),
        }
