"""Nobitex. Toman markets are quoted in RIAL: every price is divided by 10."""
from __future__ import annotations

from decimal import Decimal

from .base import TMN, BaseAdapter, Quote, ms_to_dt, now_utc, quote_from_book

BASE = "https://apiv2.nobitex.ir"
RIAL_PER_TOMAN = Decimal("10")


class NobitexAdapter(BaseAdapter):
    async def load_tradable(self) -> set[str] | None:
        # /market/stats lists every market with an isClosed flag ("btc-rls").
        data = await self.get_json(f"{BASE}/market/stats")
        out = set()
        for key, st in (data.get("stats") or {}).items():
            src, _, dst = key.partition("-")
            if dst == "rls" and not st.get("isClosed", False):
                out.add(f"{src.upper()}IRT")
        return out or None

    async def fetch(self, symbols: list[str]) -> list[Quote]:
        await self.maybe_refresh_status()
        # One call returns the order books of every market.
        data = await self.get_json(f"{BASE}/v3/orderbook/all")
        ts = now_utc()
        books = {k: v for k, v in data.items() if isinstance(v, dict)}
        pool = set(books) if self.tradable is None else set(books) & self.tradable
        quotes = []
        for coin in symbols:
            # the stablecoin ignores the open-market list (it halts nightly, see usdt.py)
            sym = self.resolve(coin, lambda c: f"{c}IRT", set(books) if coin == self.settings.quote_stablecoin else pool)
            if not sym:
                continue
            book = books[sym]
            q = quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=TMN,
                bids=book.get("bids") or [], asks=book.get("asks") or [],
                levels=self.settings.strategy.depth_levels, ts=ts,
                exchange_ts=ms_to_dt(book.get("lastUpdate")),
                price_divisor=RIAL_PER_TOMAN,
            )
            if q:
                quotes.append(q)
        return quotes
