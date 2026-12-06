"""Wallex. Toman markets (…TMN) are quoted in Toman."""
from __future__ import annotations

from .base import TMN, BaseAdapter, Quote, now_utc, quote_from_book

BASE = "https://api.wallex.ir"


class WallexAdapter(BaseAdapter):
    async def fetch(self, symbols: list[str]) -> list[Quote]:
        # One call returns the order books of every market.
        data = await self.get_json(f"{BASE}/v2/depth/all")
        ts = now_utc()
        books = data.get("result") or {}
        quotes = []
        for coin in symbols:
            sym = self.resolve(coin, lambda c: f"{c}TMN", set(books))
            if not sym:
                continue
            book = books[sym] or {}
            q = quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=TMN,
                bids=[(x.get("price"), x.get("quantity")) for x in book.get("bid") or []],
                asks=[(x.get("price"), x.get("quantity")) for x in book.get("ask") or []],
                levels=self.settings.strategy.depth_levels, ts=ts,
            )
            if q:
                quotes.append(q)
        return quotes
