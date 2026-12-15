"""Bitpin. Toman markets (…_IRT) are quoted in Toman. One order-book call per market, and one
recent-trades call per market (the last 100 trades).

Bitpin has no all-markets order book and allows roughly 60 requests a minute, while one book
per symbol every 10 s would need ~70. So every request (books and trades) shares
`max_requests_per_minute` (config.yaml): each tick the quoted / held markets get their book
first, `reserve` requests are left for their recent trades, and the rest of the books go to
the symbols fetched longest ago. Quotes that go stale are dropped by the freshness check.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from .base import BaseAdapter, Quote, Trade, make_trades, now_utc, quote_from_book

log = logging.getLogger(__name__)
BASE = "https://api.bitpin.org"


class BitpinAdapter(BaseAdapter):
    max_concurrency = 3   # request starts are also spaced by request_interval_seconds (config.yaml)

    async def load_tradable(self) -> set[str] | None:
        data = await self.get_json(f"{BASE}/api/v1/mkt/markets/")
        return {
            m["symbol"] for m in data
            if m.get("quote") == self.suffix and m.get("tradable", True) and not m.get("suspended", False)
        }

    async def fetch(self, symbols: list[str], priority: tuple[str, ...] = (), reserve: int = 0) -> list[Quote]:
        await self.maybe_refresh_status()
        native = {c: s for c in symbols if (s := self.resolve(c, lambda x: f"{x}_{self.suffix}"))}
        budget = self.request_budget()
        if budget is not None:
            budget = max(0, budget - reserve)
        coins = self.due_first(list(native), budget, priority)
        sem = asyncio.Semaphore(self.max_concurrency)

        async def one(coin: str) -> Quote | None:
            async with sem:
                book = await self.get_json(f"{BASE}/api/v1/mth/orderbook/{native[coin]}/")
            self.mark_fetched(coin)
            return quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=self.quote_ccy,
                bids=book.get("bids") or [], asks=book.get("asks") or [],
                levels=self.settings.mm.depth_levels, ts=now_utc(),
            )

        # Keep what finished in time instead of losing the whole batch to the collector's timeout.
        tasks = {asyncio.create_task(one(c)): c for c in coins}
        try:
            done, pending = await asyncio.wait(tasks, timeout=self.settings.fetch_interval_seconds * 0.75) if tasks else (set(), set())
        finally:   # also on shutdown/cancel: never leave orphaned requests behind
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

    async def fetch_trades(self, coin: str) -> list[Trade]:
        sym = self.native.get(coin) or f"{coin}_{self.suffix}"
        data = await self.get_json(f"{BASE}/api/v1/mth/matches/{sym}/", trades=True)
        rows = []
        for t in data or []:
            try:
                ts = datetime.fromtimestamp(float(t.get("time")), tz=timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError):
                ts = None
            rows.append((t.get("price"), t.get("base_amount"), ts, str(t.get("id"))))
        return make_trades(self.name, coin, rows)
