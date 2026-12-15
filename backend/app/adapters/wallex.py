"""Wallex. Toman markets (…TMN) are quoted in Toman. One call returns every order book;
recent trades are one call per market (the last 50 trades); /v1/udf/history gives a market's
1-minute candles (the chart's own data; no limit is documented for it: keep the budget small)."""
from __future__ import annotations

from decimal import Decimal

from .base import (BaseAdapter, OrderRule, Quote, Trade, iso_to_dt, make_trades, now_utc, positive, quote_from_book,
                   step_from_decimals, udf_closes)

BASE = "https://api.wallex.ir"


class WallexAdapter(BaseAdapter):
    has_history = True
    has_rules = True
    toman_suffix = "TMN"

    async def load_rules(self) -> dict[str, OrderRule]:
        # /v1/markets: per market "stepSize" = the decimals of a quantity (2 -> 0.01) and
        # "minNotional" = the smallest order in the quote currency (50000 Toman, 1 USDT).
        data = await self.get_json(f"{BASE}/v1/markets")
        return {sym: OrderRule(step_from_decimals(m.get("stepSize")), positive(m.get("minNotional")))
                for sym, m in (((data.get("result") or {}).get("symbols")) or {}).items()
                if isinstance(m, dict) and m.get("quoteAsset") == self.suffix}

    async def fetch(self, symbols: list[str], priority: tuple[str, ...] = (), reserve: int = 0) -> list[Quote]:
        data = await self.get_json(f"{BASE}/v2/depth/all")
        ts = now_utc()
        books = data.get("result") or {}
        quotes = []
        for coin in symbols:
            sym = self.resolve(coin, lambda c: f"{c}{self.suffix}", set(books))
            if not sym:
                continue
            book = books[sym] or {}
            q = quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=self.quote_ccy,
                bids=[(x.get("price"), x.get("quantity")) for x in book.get("bid") or []],
                asks=[(x.get("price"), x.get("quantity")) for x in book.get("ask") or []],
                levels=self.settings.mm.depth_levels, ts=ts,
            )
            if q:
                quotes.append(q)
        return quotes

    async def fetch_trades(self, coin: str) -> list[Trade]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/v1/trades", trades=True, symbol=sym)
        rows = [(t.get("price"), t.get("quantity"), iso_to_dt(t.get("timestamp")),
                 f"{t.get('timestamp')}|{t.get('price')}|{t.get('quantity')}|{t.get('isBuyOrder')}")
                for t in ((data.get("result") or {}).get("latestTrades") or [])]
        return make_trades(self.name, coin, rows)

    async def fetch_closes(self, coin: str, minutes: int, end: int | None = None) -> list[tuple[int, Decimal]]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/v1/udf/history", history=True, symbol=sym, resolution="1",
                                   **self._history_range(minutes, end))
        return udf_closes(data)
