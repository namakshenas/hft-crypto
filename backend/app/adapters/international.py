"""International exchanges via ccxt (any ccxt exchange id). Price reference only: never traded."""
from __future__ import annotations

import time

import ccxt.async_support as ccxt

from .base import BaseAdapter, Quote, ms_to_dt, now_utc, to_dec


class CcxtAdapter(BaseAdapter):
    kind = "international"

    def __init__(self, name, settings, client):
        super().__init__(name, settings, client)
        self.quote_ccy = settings.quote_stablecoin
        self.exchange = getattr(ccxt, name)({
            "enableRateLimit": True,
            "timeout": int(settings.http_timeout_seconds * 1000),
            "options": {"defaultType": "spot"},
        })
        self._markets_at = 0.0

    async def _markets(self) -> dict:
        if not self.exchange.markets or time.monotonic() - self._markets_at > self.settings.market_status_refresh_seconds:
            await self.exchange.load_markets(reload=bool(self.exchange.markets))
            self._markets_at = time.monotonic()
        return self.exchange.markets

    async def fetch(self, symbols: list[str]) -> list[Quote]:
        markets = await self._markets()
        active = {s for s, m in markets.items() if m.get("spot") and m.get("active") is not False}
        wanted: dict[str, str] = {}
        for coin in symbols:
            sym = self.resolve(coin, lambda c: f"{c}/{self.quote_ccy}", active)
            if sym:
                wanted[sym] = coin
        if not wanted:
            return []
        # One call for all tickers.
        tickers = await self.exchange.fetch_tickers(list(wanted))
        ts = now_utc()
        quotes = []
        for sym, coin in wanted.items():
            t = tickers.get(sym)
            if not t:
                continue
            bid, ask = to_dec(t.get("bid")), to_dec(t.get("ask"))
            if not bid or not ask or bid <= 0 or ask <= 0 or bid >= ask:
                continue
            quotes.append(Quote(
                exchange=self.name, symbol=coin, quote_ccy=self.quote_ccy,
                bid=bid, ask=ask,
                bid_qty=to_dec(t.get("bidVolume")), ask_qty=to_dec(t.get("askVolume")),
                ts=ts, exchange_ts=ms_to_dt(t.get("timestamp")),
            ))
        return quotes

    async def close(self) -> None:
        await self.exchange.close()
