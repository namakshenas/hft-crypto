"""Nobitex. Toman markets are quoted in RIAL: every price is divided by 10. USDT markets
(…USDT, the USDT simulation) are quoted in USDT: nothing is divided.

Rate limits (apidocs.nobitex.ir): order book 300 requests/minute, recent trades 60/minute,
price history (/market/udf/history, 1-minute candles) 60/minute.
One call returns every order book; recent trades are one call per market (the last 20 trades).
"""
from __future__ import annotations

from decimal import Decimal

from .base import (TMN, BaseAdapter, OrderRule, Quote, Trade, make_trades, ms_to_dt, now_utc, positive,
                   quote_from_book, udf_closes)

BASE = "https://apiv2.nobitex.ir"
RIAL_PER_TOMAN = Decimal("10")


class NobitexAdapter(BaseAdapter):
    has_history = True
    has_rules = True

    @property
    def divisor(self) -> Decimal:
        return RIAL_PER_TOMAN if self.quote_ccy == TMN else Decimal("1")

    async def load_tradable(self) -> set[str] | None:
        # /market/stats lists every market with an isClosed flag ("btc-rls").
        data = await self.get_json(f"{BASE}/market/stats")
        out = set()
        for key, st in (data.get("stats") or {}).items():
            src, _, dst = key.partition("-")
            if dst == ("rls" if self.quote_ccy == TMN else self.quote_ccy.lower()) and not st.get("isClosed", False):
                out.add(f"{src.upper()}{self.suffix}")
        return out or None

    async def load_rules(self) -> dict[str, OrderRule]:
        # /v2/options: "amountPrecisions" is the quantity step of every market ({"GRAMUSDT": "0.001"}),
        # "minOrders" the smallest order per quote currency ({"rls": "500000", "usdt": "0.5"}; Rial
        # for the Toman markets, so it is divided like the prices).
        data = (await self.get_json(f"{BASE}/v2/options")).get("nobitex") or {}
        low = positive((data.get("minOrders") or {}).get("rls" if self.quote_ccy == TMN else self.quote_ccy.lower()))
        min_order = low / self.divisor if low is not None else None
        return {sym: OrderRule(positive(step), min_order)
                for sym, step in (data.get("amountPrecisions") or {}).items() if sym.endswith(self.suffix)}

    async def fetch(self, symbols: list[str], priority: tuple[str, ...] = (), reserve: int = 0) -> list[Quote]:
        await self.maybe_refresh_status()
        # One call returns the order books of every market.
        data = await self.get_json(f"{BASE}/v3/orderbook/all")
        ts = now_utc()
        books = {k: v for k, v in data.items() if isinstance(v, dict)}
        pool = set(books) if self.tradable is None else set(books) & self.tradable
        quotes = []
        for coin in symbols:
            sym = self.resolve(coin, lambda c: f"{c}{self.suffix}", pool)
            if not sym:
                continue
            book = books[sym]
            q = quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=self.quote_ccy,
                bids=book.get("bids") or [], asks=book.get("asks") or [],
                levels=self.settings.mm.depth_levels, ts=ts,
                exchange_ts=ms_to_dt(book.get("lastUpdate")),
                price_divisor=self.divisor,
            )
            if q:
                quotes.append(q)
        return quotes

    async def fetch_trades(self, coin: str) -> list[Trade]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/v2/trades/{sym}", trades=True)
        rows = [(t.get("price"), t.get("volume"), ms_to_dt(t.get("time")),
                 f"{t.get('time')}|{t.get('price')}|{t.get('volume')}|{t.get('type')}")
                for t in (data.get("trades") or [])]
        return make_trades(self.name, coin, rows, price_divisor=self.divisor)

    async def fetch_closes(self, coin: str, minutes: int, end: int | None = None) -> list[tuple[int, Decimal]]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/market/udf/history", history=True, symbol=sym, resolution="1",
                                   **self._history_range(minutes, end))
        return udf_closes(data)      # in Rial: only the % changes are used
