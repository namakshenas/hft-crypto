"""Normalized quote object and the adapter base class."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

import httpx

from ..config import Settings

log = logging.getLogger(__name__)

TMN = "TMN"


@dataclass(frozen=True)
class Quote:
    exchange: str
    symbol: str          # canonical coin from .env (e.g. GRAM)
    quote_ccy: str       # TMN, or USDT in the USDT simulation
    bid: Decimal         # best bid (we sell here)
    ask: Decimal         # best ask (we buy here)
    bid_qty: Decimal | None   # quantity at the best bid
    ask_qty: Decimal | None   # quantity at the best ask
    ts: datetime              # when we received it (UTC)
    exchange_ts: datetime | None = None
    bid_depth: Decimal | None = None  # base quantity summed over the top N bid levels
    ask_depth: Decimal | None = None  # base quantity summed over the top N ask levels
    # Top N levels [(price, qty), ...], best first, for fill prices that walk the book.
    bid_levels: tuple[tuple[Decimal, Decimal], ...] = ()
    ask_levels: tuple[tuple[Decimal, Decimal], ...] = ()

    @property
    def mid(self) -> Decimal:
        return (self.bid + self.ask) / 2


@dataclass(frozen=True)
class Trade:
    """One trade from an exchange's public recent-trades list, in the market's quote currency."""
    exchange: str
    symbol: str
    price: Decimal
    qty: Decimal              # base quantity
    ts: datetime | None       # exchange time (its clock may differ from ours by seconds)
    key: str                  # stable identity, to tell new trades from ones already seen


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def ms_to_dt(ms: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(ms) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def quote_from_book(
    *,
    exchange: str,
    symbol: str,
    quote_ccy: str,
    bids: Iterable[tuple[Any, Any]],
    asks: Iterable[tuple[Any, Any]],
    levels: int,
    ts: datetime,
    exchange_ts: datetime | None = None,
    price_divisor: Decimal = Decimal("1"),
) -> Quote | None:
    """Build a Quote from order-book levels [(price, qty), ...], best level first.

    `price_divisor` converts units (Nobitex quotes Toman markets in Rial: divide by 10).
    Returns None for an empty, zero or crossed book (treated as a closed market).
    """
    def clean(levels_in: Iterable[tuple[Any, Any]]) -> list[tuple[Decimal, Decimal]]:
        out = []
        for price, qty in levels_in:
            p, q = to_dec(price), to_dec(qty)
            if p is None or q is None or p <= 0 or q <= 0:
                continue
            out.append((p / price_divisor, q))
        return out

    b = clean(bids)
    a = clean(asks)
    if not b or not a:
        return None
    # Some exchanges don't guarantee ordering; enforce best-first.
    b.sort(key=lambda x: x[0], reverse=True)
    a.sort(key=lambda x: x[0])
    if b[0][0] >= a[0][0]:
        return None
    n = max(1, levels)
    return Quote(
        exchange=exchange,
        symbol=symbol,
        quote_ccy=quote_ccy,
        bid=b[0][0],
        ask=a[0][0],
        bid_qty=b[0][1],
        ask_qty=a[0][1],
        ts=ts,
        exchange_ts=exchange_ts,
        bid_depth=sum((q for _, q in b[:n]), Decimal("0")),
        ask_depth=sum((q for _, q in a[:n]), Decimal("0")),
        bid_levels=tuple(b[:n]),
        ask_levels=tuple(a[:n]),
    )


class RateLimited(RuntimeError):
    """The exchange asked us to back off; no request is sent until the back-off has passed."""


def udf_closes(data: Any) -> list[tuple[int, Decimal]]:
    """(candle start in seconds, close) pairs from a TradingView-UDF history answer
    ({"s": "ok", "t": [...], "c": [...]}); "no_data" is an empty list, anything else an error."""
    status = (data or {}).get("s")
    if status == "no_data":
        return []
    if status != "ok":
        raise RuntimeError(f"price history: {str((data or {}).get('errmsg') or status)[:120]}")
    return clean_closes(zip(data.get("t") or [], data.get("c") or []))


def clean_closes(rows: Iterable[tuple[Any, Any]]) -> list[tuple[int, Decimal]]:
    out = []
    for t, c in rows:
        price = to_dec(c)
        try:
            ts = int(float(t))
        except (TypeError, ValueError):
            continue
        if price is None or price <= 0:
            continue
        out.append((ts // 1000 if ts > 10**11 else ts, price))     # milliseconds -> seconds
    out.sort(key=lambda x: x[0])
    return out


@dataclass(frozen=True)
class OrderRule:
    """What the exchange itself accepts as an order in one market (from its public market rules)."""
    qty_step: Decimal | None      # quantities are multiples of this much coin (0.01 GRAM)
    min_order: Decimal | None     # smallest order, buy or sell, in the market's quote currency


def step_from_decimals(decimals: Any) -> Decimal | None:
    """A quantity step given as a number of decimals (Wallex: 2 -> 0.01)."""
    d = to_dec(decimals)
    if d is None or d < 0 or d != d.to_integral_value() or d > 18:
        return None
    return Decimal(1).scaleb(-int(d))


def positive(value: Any) -> Decimal | None:
    d = to_dec(value)
    return d if d is not None and d > 0 else None


# The exchanges' order rules change rarely: read them again this often.
RULES_REFRESH_SECONDS = 3600.0


class BaseAdapter:
    """One adapter per local exchange: order books (`fetch`), recent trades (`fetch_trades`) and,
    where the exchange has it, the market's 1-minute price history (`fetch_closes`) and its
    order rules (`load_rules`: quantity step and smallest order)."""

    quote_ccy: str = TMN
    toman_suffix: str = "IRT"     # how the exchange writes Toman in a symbol (Wallex: TMN)
    max_concurrency: int = 6      # book requests in flight at once
    has_history: bool = False     # the adapter implements fetch_closes
    has_rules: bool = False       # the adapter implements load_rules

    def __init__(self, name: str, settings: Settings, client: httpx.AsyncClient):
        self.name = name
        self.settings = settings
        self.client = client
        # The simulation's quote currency: every market of this process is <coin>/<quote_ccy>.
        self.quote_ccy = settings.quote_ccy
        self.suffix = self.toman_suffix if self.quote_ccy == TMN else self.quote_ccy
        self._status_loaded_at = 0.0
        # Exchange-native symbols that are listed / tradable. None = unknown (try everything).
        self.tradable: set[str] | None = None
        cfg = settings.exchange(name)
        self.request_interval = cfg.request_interval_seconds
        self._pace_lock = asyncio.Lock()
        self._next_request_at = 0.0
        self.max_rpm = cfg.max_requests_per_minute
        self.trade_rpm = cfg.trade_requests_per_minute
        self._recent_requests: deque[float] = deque()   # monotonic start times (every request)
        self._recent_trade_requests: deque[float] = deque()
        self.history_rpm = cfg.history_requests_per_minute if self.has_history else 0
        self._recent_history_requests: deque[float] = deque()
        self._last_fetched: dict[str, float] = {}         # coin -> monotonic time of its last good book
        self.native: dict[str, str] = {}                  # coin -> native symbol last resolved
        self.rules: dict[str, OrderRule] = {}             # native symbol -> the exchange's order rule
        self._rules_loaded_at = 0.0
        self.rules_error: str | None = None
        self.bytes_in = 0                                 # downloaded from this exchange since the start
        self._recent_bytes: deque[tuple[float, int]] = deque()   # (monotonic time, bytes) of the last minute

    def _count_bytes(self, resp: httpx.Response) -> None:
        """What an answer cost in traffic: its body as it came over the wire (compressed, where
        the exchange compresses) and its headers."""
        n = resp.num_bytes_downloaded + sum(len(k) + len(v) + 4 for k, v in resp.headers.raw)
        self.bytes_in += n
        self._recent_bytes.append((time.monotonic(), n))

    def bytes_last_minute(self) -> int:
        now = time.monotonic()
        while self._recent_bytes and now - self._recent_bytes[0][0] >= 60:
            self._recent_bytes.popleft()
        return sum(n for _, n in self._recent_bytes)

    async def maybe_refresh_rules(self) -> None:
        """Read the exchange's order rules at the start and every RULES_REFRESH_SECONDS after.
        Best effort: on a failure the rules already known are kept and it is tried again in a
        minute (with none known yet, the engine places no bid on this exchange). Called by the
        collector between ticks, never inside a book fetch: a slow answer must not cost a tick."""
        if not self.has_rules:
            return
        if self._rules_loaded_at and time.monotonic() - self._rules_loaded_at < RULES_REFRESH_SECONDS:
            return
        try:
            rules = await self.load_rules()
            if not rules:
                raise ValueError("no order rules in the answer")
            self.rules, self.rules_error = rules, None
            self._rules_loaded_at = time.monotonic()
        except Exception as exc:
            self.rules_failed(f"{type(exc).__name__}: {exc}")

    def rules_failed(self, msg: str) -> None:
        self.rules_error = msg[:200]
        log.warning("%s: order rules not loaded: %s", self.name, self.rules_error)
        self._rules_loaded_at = time.monotonic() - RULES_REFRESH_SECONDS + 60

    async def load_rules(self) -> dict[str, OrderRule]:
        """Native symbol -> OrderRule, for the markets of this simulation's quote currency."""
        return {}

    def rule(self, coin: str) -> OrderRule | None:
        """The order rule of `coin`'s market: by the symbol its book was found under, else by the
        first of its names the rules list (before the first book, at startup)."""
        sym = self.native.get(coin)
        if sym is not None:
            return self.rules.get(sym)
        for cand in self.settings.symbol_candidates(self.name, coin):
            r = self.rules.get(self.symbol_of(cand))
            if r is not None:
                return r
        return None

    def symbol_of(self, name: str) -> str:
        """How this exchange writes the market of coin `name` in the simulation's currency."""
        return f"{name}{self.suffix}"

    async def maybe_refresh_status(self) -> None:
        """Refresh the list of open markets every `market_status_refresh_seconds`."""
        if time.monotonic() - self._status_loaded_at < self.settings.market_status_refresh_seconds and self._status_loaded_at:
            return
        try:
            self.tradable = await self.load_tradable()
            self._status_loaded_at = time.monotonic()
        except Exception as exc:  # status is best effort
            log.warning("%s: market status refresh failed: %s", self.name, exc)
            self._status_loaded_at = time.monotonic() - self.settings.market_status_refresh_seconds + 60

    async def load_tradable(self) -> set[str] | None:
        return None

    def resolve(self, coin: str, native: callable, available: set[str] | dict | None = None) -> str | None:
        """First candidate name for `coin` whose native symbol is listed (and open)."""
        pool = available if available is not None else self.tradable
        for cand in self.settings.symbol_candidates(self.name, coin):
            sym = native(cand)
            if pool is None or sym in pool:
                self.native[coin] = sym
                return sym
        return None

    async def _pace(self) -> None:
        """Space request starts by `request_interval_seconds`, and honour a back-off."""
        wait = self._next_request_at - time.monotonic()
        if wait > 3:
            raise RateLimited(f"{self.name}: backing off for {wait:.0f} s more (rate limit)")
        if self.request_interval <= 0 and wait <= 0:
            return
        async with self._pace_lock:
            wait = self._next_request_at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_request_at = max(self._next_request_at, time.monotonic() + self.request_interval)

    def _window(self) -> float:
        # A minute minus half a tick, so the requests of the tick one minute ago have already
        # left it (with a full 60 s window they sit on the edge and starve this tick).
        return 60 - self.settings.fetch_interval_seconds / 2

    @staticmethod
    def _prune(dq: deque[float], window: float) -> None:
        now = time.monotonic()
        while dq and now - dq[0] >= window:
            dq.popleft()

    def _per_tick(self, rpm: int) -> int:
        return max(1, int(rpm * self.settings.fetch_interval_seconds / 60))

    def request_budget(self) -> int | None:
        """Requests (of any kind) this tick may make under `max_requests_per_minute` (None = no cap).

        Capped per tick (an even share of the minute) and by what is left in the window."""
        if self.max_rpm <= 0:
            return None
        self._prune(self._recent_requests, self._window())
        return max(0, min(self._per_tick(self.max_rpm), self.max_rpm - len(self._recent_requests)))

    def trade_budget(self) -> int:
        """Recent-trades calls this tick may make (`trade_requests_per_minute`, and the overall cap)."""
        if self.trade_rpm <= 0:
            return 0
        self._prune(self._recent_trade_requests, self._window())
        n = max(0, min(self._per_tick(self.trade_rpm), self.trade_rpm - len(self._recent_trade_requests)))
        overall = self.request_budget()
        return n if overall is None else min(n, overall)

    def history_budget(self) -> int:
        """Price-history calls this tick may make (`history_requests_per_minute`, and the overall cap)."""
        if self.history_rpm <= 0:
            return 0
        self._prune(self._recent_history_requests, self._window())
        n = max(0, min(self._per_tick(self.history_rpm), self.history_rpm - len(self._recent_history_requests)))
        overall = self.request_budget()
        return n if overall is None else min(n, overall)

    def due_first(self, coins: list[str], budget: int | None, priority: tuple[str, ...] | list[str] = ()) -> list[str]:
        """With a budget: the `priority` coins first, then the ones fetched longest ago."""
        if budget is None:
            return coins
        first = [c for c in priority if c in coins]
        rest = sorted((c for c in coins if c not in first), key=lambda c: self._last_fetched.get(c, 0.0))
        return (first + rest)[:budget]

    def mark_fetched(self, coin: str) -> None:
        self._last_fetched[coin] = time.monotonic()

    def _back_off(self, resp: httpx.Response) -> float:
        """Seconds to wait from a 429: Retry-After, or Nobitex's JSON `backOff`."""
        delay = None
        try:
            delay = float(resp.headers.get("retry-after"))
        except (TypeError, ValueError):
            pass
        if delay is None:
            try:
                delay = float((resp.json() or {}).get("backOff"))
            except Exception:
                delay = None
        return max(1.0, min(delay if delay is not None else 1.0, 120.0))

    async def get_json(self, url: str, *, trades: bool = False, history: bool = False, **params: Any) -> Any:
        for attempt in range(2):
            await self._pace()
            self._recent_requests.append(time.monotonic())
            if trades:
                self._recent_trade_requests.append(time.monotonic())
            if history:
                self._recent_history_requests.append(time.monotonic())
            resp = await self.client.get(url, params=params or None)
            self._count_bytes(resp)
            if resp.status_code == 429:
                # Push back every queued request; retry once only if the wait is short.
                delay = self._back_off(resp)
                self._next_request_at = max(self._next_request_at, time.monotonic() + delay)
                if attempt == 0 and delay <= 3:
                    continue
                raise RateLimited(f"{self.name}: HTTP 429, backing off {delay:.0f} s")
            resp.raise_for_status()
            return resp.json()

    async def fetch(self, symbols: list[str], priority: tuple[str, ...] = (), reserve: int = 0) -> list[Quote]:
        """Order books, one request per market: only the markets we trade are downloaded. (The
        exchanges' "all order books" answers hold every market they list: Wallex's is 1 MB
        each time, and at one every 10 s that was most of the server's traffic.)

        `priority`: coins that must be fresh this tick (quoted / held); `reserve`: requests to
        leave for the trades and price-history calls. Both matter only under an overall cap
        (`max_requests_per_minute`): then the priority markets go first, the rest by the book
        fetched longest ago. A market whose request fails or is late is left out of this tick;
        the others are kept."""
        started = time.monotonic()
        await self.maybe_refresh_status()
        native = {c: s for c in symbols if (s := self.resolve(c, self.symbol_of))}
        budget = self.request_budget()
        if budget is not None:
            budget = max(0, budget - reserve)
        coins = self.due_first(list(native), budget, priority)
        sem = asyncio.Semaphore(self.max_concurrency)

        async def one(coin: str) -> Quote | None:
            async with sem:
                q = await self.fetch_book(coin, native[coin])
            self.mark_fetched(coin)
            return q

        # Keep what finished in time instead of losing every book to the collector's timeout
        # (half a tick; this one ends a little before it).
        left = max(0.5, self.settings.fetch_interval_seconds * 0.45 - (time.monotonic() - started))
        tasks = {asyncio.create_task(one(c)): c for c in coins}
        try:
            done, pending = await asyncio.wait(tasks, timeout=left) if tasks else (set(), set())
        finally:   # also on shutdown / cancel: never leave orphaned requests behind
            for t in tasks:
                if not t.done():
                    t.cancel()
        quotes, errors = [], [f"{tasks[t]}: timed out" for t in pending]
        for t in done:
            if t.exception() is not None:
                errors.append(f"{tasks[t]}: {t.exception()}")
            elif t.result():
                quotes.append(t.result())
        if errors and not quotes:
            raise RuntimeError("; ".join(errors[:3]))
        for e in errors:
            log.warning("%s: %s", self.name, e)
        return quotes

    async def fetch_book(self, coin: str, sym: str) -> Quote | None:
        """The order book of one market (one request); `sym` is the exchange's own symbol."""
        raise NotImplementedError

    async def fetch_trades(self, coin: str) -> list[Trade]:
        """The exchange's latest trades of `coin` (one request), newest or oldest first."""
        raise NotImplementedError

    async def fetch_closes(self, coin: str, minutes: int, end: int | None = None) -> list[tuple[int, Decimal]]:
        """1-minute candles of `coin` covering the last `minutes` (one request): (candle start in
        seconds, close), oldest first. Only the changes between closes are used, so the unit of the
        price (Rial or Toman) does not matter. `end` (seconds): the `minutes` before that moment
        instead of before now (the replay's download of past candles)."""
        raise NotImplementedError

    @staticmethod
    def _history_range(minutes: int, end: int | None = None) -> dict[str, int]:
        now = int(time.time()) if end is None else int(end)
        return {"from": now - (minutes + 3) * 60, "to": now}

    async def close(self) -> None:
        pass


def make_trades(exchange: str, symbol: str, rows: Iterable[tuple[Any, Any, datetime | None, str]],
                price_divisor: Decimal = Decimal("1")) -> list[Trade]:
    """Trades from (price, qty, exchange time, raw key) rows. Bad rows are skipped. Identical raw
    keys (same time, price and size) get a running number, so both count and stay stable."""
    out: list[Trade] = []
    seen: dict[str, int] = {}
    for price, qty, ts, raw in rows:
        p, q = to_dec(price), to_dec(qty)
        if p is None or q is None or p <= 0 or q <= 0:
            continue
        n = seen.get(raw, 0)
        seen[raw] = n + 1
        out.append(Trade(exchange=exchange, symbol=symbol, price=p / price_divisor, qty=q, ts=ts,
                         key=f"{raw}#{n}" if n else raw))
    return out


def iso_to_dt(value: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
