"""Wallex. Toman markets (…TMN) are quoted in Toman. One call returns every order book;
recent trades are one call per market (the last 50 trades)."""
from __future__ import annotations

from .base import TMN, BaseAdapter, Quote, Trade, iso_to_dt, make_trades, now_utc, quote_from_book

BASE = "https://api.wallex.ir"


class WallexAdapter(BaseAdapter):
    async def fetch(self, symbols: list[str], priority: tuple[str, ...] = (), reserve: int = 0) -> list[Quote]:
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
                levels=self.settings.mm.depth_levels, ts=ts,
            )
            if q:
                quotes.append(q)
        return quotes

    async def fetch_trades(self, coin: str) -> list[Trade]:
        sym = self.native.get(coin) or f"{coin}TMN"
        data = await self.get_json(f"{BASE}/v1/trades", trades=True, symbol=sym)
        rows = [(t.get("price"), t.get("quantity"), iso_to_dt(t.get("timestamp")),
                 f"{t.get('timestamp')}|{t.get('price')}|{t.get('quantity')}|{t.get('isBuyOrder')}")
                for t in ((data.get("result") or {}).get("latestTrades") or [])]
        return make_trades(self.name, coin, rows)
