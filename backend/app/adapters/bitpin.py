"""Bitpin. Toman markets (…_IRT) are quoted in Toman. One order-book call per market.

Bitpin has no all-markets order book and allows roughly 60 requests a minute, while one
book per symbol every 10 s would need ~80. So each tick fetches only the symbols whose
quote is oldest, within `max_requests_per_minute` (config.yaml). With 13 symbols and
8 requests a tick, every symbol is refreshed at least every second tick (~20 s), so a
quote is at most ~10-13 s old when a tick reads it: still inside the 15 s stale rule.
Quotes that do go stale are dropped by the normal freshness check.
"""
from __future__ import annotations

import asyncio
import logging

from .base import TMN, BaseAdapter, Quote, now_utc, quote_from_book

log = logging.getLogger(__name__)
BASE = "https://api.bitpin.org"


class BitpinAdapter(BaseAdapter):
    max_concurrency = 3   # request starts are also spaced by request_interval_seconds (config.yaml)

    async def load_tradable(self) -> set[str] | None:
        data = await self.get_json(f"{BASE}/api/v1/mkt/markets/")
        return {
            m["symbol"] for m in data
            if m.get("quote") == "IRT" and m.get("tradable", True) and not m.get("suspended", False)
        }

    async def fetch(self, symbols: list[str]) -> list[Quote]:
        await self.maybe_refresh_status()
        native = {c: s for c in symbols if (s := self.resolve(c, lambda x: f"{x}_IRT"))}
        coins = self.due_first(list(native), self.request_budget())
        sem = asyncio.Semaphore(self.max_concurrency)

        async def one(coin: str) -> Quote | None:
            async with sem:
                book = await self.get_json(f"{BASE}/api/v1/mth/orderbook/{native[coin]}/")
            self.mark_fetched(coin)
            return quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=TMN,
                bids=book.get("bids") or [], asks=book.get("asks") or [],
                levels=self.settings.strategy.depth_levels, ts=now_utc(),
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
