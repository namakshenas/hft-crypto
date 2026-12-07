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
    symbol: str          # canonical coin from .env (e.g. GRAM), or the stablecoin (USDT)
    quote_ccy: str       # TMN for locals, USDT for internationals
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


class BaseAdapter:
    """One adapter per exchange. `fetch` returns normalized quotes for the coins it can find."""

    kind: str = "local"          # local | international
    quote_ccy: str = TMN

    def __init__(self, name: str, settings: Settings, client: httpx.AsyncClient):
        self.name = name
        self.settings = settings
        self.client = client
        self._status_loaded_at = 0.0
        # Exchange-native symbols that are listed / tradable. None = unknown (try everything).
        self.tradable: set[str] | None = None
        self.request_interval = settings.exchange(name).request_interval_seconds
        self._pace_lock = asyncio.Lock()
        self._next_request_at = 0.0
        self.max_rpm = settings.exchange(name).max_requests_per_minute
        self._recent_requests: deque[float] = deque()   # monotonic start times, last 60 s
        self._last_fetched: dict[str, float] = {}         # coin -> monotonic time of its last good fetch
        # Is the stablecoin market (USDT/TMN) open in this exchange's own list? None = unknown.
        self.stable_listed: bool | None = None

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
        """First candidate name for `coin` whose native symbol is available.

        The stablecoin (USDT/TMN) is fetched even when the market list calls it closed: it halts
        nightly by regulation but is only a conversion rate (see usdt.py). Whether the list shows
        it open is kept in `stable_listed` for the "halted" tag."""
        if coin == self.settings.quote_stablecoin:
            cands = [native(c) for c in self.settings.symbol_candidates(self.name, coin)]
            self.stable_listed = None if self.tradable is None else any(s in self.tradable for s in cands)
            pool = available
        else:
            pool = available if available is not None else self.tradable
        for cand in self.settings.symbol_candidates(self.name, coin):
            sym = native(cand)
            if pool is None or sym in pool:
                return sym
        return None

    async def _pace(self) -> None:
        """Space request starts by `request_interval_seconds`, and wait out any Retry-After back-off."""
        if self.request_interval <= 0 and self._next_request_at <= time.monotonic():
            return
        async with self._pace_lock:
            wait = self._next_request_at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_request_at = time.monotonic() + self.request_interval

    def request_budget(self) -> int | None:
        """Requests this tick may make under `max_requests_per_minute` (None = unlimited).

        Capped per tick (an even share of the minute) and by what is left in the window. The
        window is a minute minus half a tick, so the requests of the tick one minute ago have
        already left it (with a full 60 s window they sit on the edge and starve this tick).
        """
        if self.max_rpm <= 0:
            return None
        interval = self.settings.fetch_interval_seconds
        window = 60 - interval / 2
        now = time.monotonic()
        while self._recent_requests and now - self._recent_requests[0] >= window:
            self._recent_requests.popleft()
        per_tick = max(1, int(self.max_rpm * interval / 60))
        return max(0, min(per_tick, self.max_rpm - len(self._recent_requests)))

    def due_first(self, coins: list[str], budget: int | None) -> list[str]:
        """With a budget, the `budget` coins fetched longest ago (never-fetched first)."""
        if budget is None:
            return coins
        return sorted(coins, key=lambda c: self._last_fetched.get(c, 0.0))[:budget]

    def mark_fetched(self, coin: str) -> None:
        self._last_fetched[coin] = time.monotonic()

    async def get_json(self, url: str, **params: Any) -> Any:
        for attempt in range(2):
            await self._pace()
            self._recent_requests.append(time.monotonic())
            resp = await self.client.get(url, params=params or None)
            if resp.status_code == 429 and attempt == 0:
                # Honour Retry-After (capped), push back every queued request too, then retry once.
                try:
                    delay = min(float(resp.headers.get("retry-after", 1)), 3.0)
                except ValueError:
                    delay = 1.0
                self._next_request_at = max(self._next_request_at, time.monotonic() + delay)
                continue
            resp.raise_for_status()
            return resp.json()

    async def fetch(self, symbols: list[str]) -> list[Quote]:
        raise NotImplementedError

    async def close(self) -> None:
        pass
