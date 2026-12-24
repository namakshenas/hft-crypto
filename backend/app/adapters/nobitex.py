"""Nobitex. USDT markets (…USDT) are quoted in USDT.

Rate limits (apidocs.nobitex.ir): order book 300 requests/minute, recent trades 60/minute,
price history (/market/udf/history, 1-minute candles) 60/minute.
One order-book call per market (the all-markets answer is every market Nobitex lists: 185 KB
each time against half a KB for one market); recent trades are one call per market (the last
20 trades).
"""
from __future__ import annotations

from decimal import Decimal

from .base import (BaseAdapter, OrderRule, Quote, Trade, make_trades, ms_to_dt, now_utc, positive,
                   quote_from_book, udf_closes)

BASE = "https://apiv2.nobitex.ir"


class NobitexAdapter(BaseAdapter):
    has_history = True
    has_rules = True

    async def load_tradable(self) -> set[str] | None:
        # /market/stats lists every market with an isClosed flag ("btc-usdt").
        data = await self.get_json(f"{BASE}/market/stats")
        out = set()
        for key, st in (data.get("stats") or {}).items():
            src, _, dst = key.partition("-")
            if dst == self.quote_ccy.lower() and not st.get("isClosed", False):
                out.add(f"{src.upper()}{self.suffix}")
        return out or None

    async def load_rules(self) -> dict[str, OrderRule]:
        # /v2/options: "amountPrecisions" is the quantity step of every market ({"GRAMUSDT": "0.001"}),
        # "minOrders" the smallest order per quote currency ({"usdt": "0.5"}).
        data = (await self.get_json(f"{BASE}/v2/options")).get("nobitex") or {}
        min_order = positive((data.get("minOrders") or {}).get(self.quote_ccy.lower()))
        return {sym: OrderRule(positive(step), min_order)
                for sym, step in (data.get("amountPrecisions") or {}).items() if sym.endswith(self.suffix)}

    async def fetch_book(self, coin: str, sym: str) -> Quote | None:
        book = await self.get_json(f"{BASE}/v3/orderbook/{sym}")
        return quote_from_book(
            exchange=self.name, symbol=coin, quote_ccy=self.quote_ccy,
            bids=book.get("bids") or [], asks=book.get("asks") or [],
            levels=self.settings.mm.depth_levels, ts=now_utc(),
            exchange_ts=ms_to_dt(book.get("lastUpdate")),
        )

    async def fetch_trades(self, coin: str) -> list[Trade]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/v2/trades/{sym}", trades=True)
        rows = [(t.get("price"), t.get("volume"), ms_to_dt(t.get("time")),
                 f"{t.get('time')}|{t.get('price')}|{t.get('volume')}|{t.get('type')}")
                for t in (data.get("trades") or [])]
        return make_trades(self.name, coin, rows)

    async def fetch_closes(self, coin: str, minutes: int, end: int | None = None) -> list[tuple[int, Decimal]]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/market/udf/history", history=True, symbol=sym, resolution="1",
                                   **self._history_range(minutes, end))
        return udf_closes(data)
