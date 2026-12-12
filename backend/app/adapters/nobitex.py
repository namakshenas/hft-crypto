"""Nobitex. Toman markets are quoted in RIAL: every price is divided by 10.

Rate limits (apidocs.nobitex.ir): order book 300 requests/minute, recent trades 60/minute,
price history (/market/udf/history, 1-minute candles) 60/minute.
One call returns every order book; recent trades are one call per market (the last 20 trades).
"""
from __future__ import annotations

from decimal import Decimal

from .base import TMN, BaseAdapter, Quote, Trade, make_trades, ms_to_dt, now_utc, quote_from_book, udf_closes

BASE = "https://apiv2.nobitex.ir"
RIAL_PER_TOMAN = Decimal("10")


class NobitexAdapter(BaseAdapter):
    has_history = True

    async def load_tradable(self) -> set[str] | None:
        # /market/stats lists every market with an isClosed flag ("btc-rls").
        data = await self.get_json(f"{BASE}/market/stats")
        out = set()
        for key, st in (data.get("stats") or {}).items():
            src, _, dst = key.partition("-")
            if dst == "rls" and not st.get("isClosed", False):
                out.add(f"{src.upper()}IRT")
        return out or None

    async def fetch(self, symbols: list[str], priority: tuple[str, ...] = (), reserve: int = 0) -> list[Quote]:
        await self.maybe_refresh_status()
        # One call returns the order books of every market.
        data = await self.get_json(f"{BASE}/v3/orderbook/all")
        ts = now_utc()
        books = {k: v for k, v in data.items() if isinstance(v, dict)}
        pool = set(books) if self.tradable is None else set(books) & self.tradable
        quotes = []
        for coin in symbols:
            sym = self.resolve(coin, lambda c: f"{c}IRT", pool)
            if not sym:
                continue
            book = books[sym]
            q = quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=TMN,
                bids=book.get("bids") or [], asks=book.get("asks") or [],
                levels=self.settings.mm.depth_levels, ts=ts,
                exchange_ts=ms_to_dt(book.get("lastUpdate")),
                price_divisor=RIAL_PER_TOMAN,
            )
            if q:
                quotes.append(q)
        return quotes

    async def fetch_trades(self, coin: str) -> list[Trade]:
        sym = self.native.get(coin) or f"{coin}IRT"
        data = await self.get_json(f"{BASE}/v2/trades/{sym}", trades=True)
        rows = [(t.get("price"), t.get("volume"), ms_to_dt(t.get("time")),
                 f"{t.get('time')}|{t.get('price')}|{t.get('volume')}|{t.get('type')}")
                for t in (data.get("trades") or [])]
        return make_trades(self.name, coin, rows, price_divisor=RIAL_PER_TOMAN)

    async def fetch_closes(self, coin: str, minutes: int, end: int | None = None) -> list[tuple[int, Decimal]]:
        sym = self.native.get(coin) or f"{coin}IRT"
        data = await self.get_json(f"{BASE}/market/udf/history", history=True, symbol=sym, resolution="1",
                                   **self._history_range(minutes, end))
        return udf_closes(data)      # in Rial: only the % changes are used
