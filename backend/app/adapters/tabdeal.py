"""Tabdeal (Binance-style API). Toman markets (…IRT) are quoted in Toman. One depth call per market;
recent trades are one call per market (the last 100 trades). /plots/history/ gives a market's
1-minute candles: it is what Tabdeal's own chart reads and is not in its API docs (no limit is
stated: keep the budget small); its symbols are written BTC_IRT."""
from __future__ import annotations

import asyncio
import logging
from decimal import Decimal

from .base import (BaseAdapter, OrderRule, Quote, Trade, clean_closes, make_trades, ms_to_dt, now_utc, positive,
                   quote_from_book)

log = logging.getLogger(__name__)
BASE = "https://api1.tabdeal.org/r"
# Binance-style depth endpoint: only these `limit` values are valid.
DEPTH_LIMITS = (5, 10, 20, 50, 100)


class TabdealAdapter(BaseAdapter):
    has_history = True
    has_rules = True
    max_concurrency = 6

    async def load_tradable(self) -> set[str] | None:
        # /api/v1/exchangeInfo also carries every market's order rules (Binance-style filters:
        # LOT_SIZE.stepSize = the quantity step, MIN_NOTIONAL.minNotional = the smallest order
        # in the quote currency), so they are read from the same answer: no extra request.
        data = await self.get_json(f"{BASE}/api/v1/exchangeInfo")
        mine = [m for m in data if isinstance(m, dict) and m.get("quoteAsset") == self.suffix]
        rules = {}
        for m in mine:
            f = {x.get("filterType"): x for x in m.get("filters") or [] if isinstance(x, dict)}
            rules[m["symbol"]] = OrderRule(positive((f.get("LOT_SIZE") or {}).get("stepSize")),
                                           positive((f.get("MIN_NOTIONAL") or {}).get("minNotional")))
        if rules:
            self.rules, self.rules_error = rules, None
        return {m["symbol"] for m in mine if m.get("status") == "TRADING"}

    async def maybe_refresh_rules(self) -> None:
        # The rules come with the list of open markets, which `fetch` reads again every few
        # minutes: only the first load (at startup, before any book) is made from here.
        if not self.rules:
            await self.maybe_refresh_status()
            if not self.rules:
                self.rules_error = "no order rules yet (the market list did not load)"

    async def fetch(self, symbols: list[str], priority: tuple[str, ...] = (), reserve: int = 0) -> list[Quote]:
        await self.maybe_refresh_status()
        sem = asyncio.Semaphore(self.max_concurrency)
        want = self.settings.mm.depth_levels
        limit = next((x for x in DEPTH_LIMITS if x >= want), DEPTH_LIMITS[-1])

        # Under an overall cap (max_requests_per_minute; the USDT simulation sets one, so both
        # simulations together stay modest): the quoted / held markets first, then the books
        # fetched longest ago, and `reserve` requests left for the trades calls. No cap = all.
        budget = self.request_budget()
        if budget is not None:
            budget = max(0, budget - reserve)
        symbols = self.due_first(list(symbols), budget, priority)

        async def one(coin: str) -> Quote | None:
            sym = self.resolve(coin, lambda c: f"{c}{self.suffix}")
            if not sym:
                return None
            async with sem:
                book = await self.get_json(f"{BASE}/api/v1/depth", symbol=sym, limit=limit)
            self.mark_fetched(coin)
            return quote_from_book(
                exchange=self.name, symbol=coin, quote_ccy=self.quote_ccy,
                bids=book.get("bids") or [], asks=book.get("asks") or [],
                levels=self.settings.mm.depth_levels, ts=now_utc(),
            )

        results = await asyncio.gather(*(one(c) for c in symbols), return_exceptions=True)
        quotes, errors = [], []
        for coin, r in zip(symbols, results):
            if isinstance(r, Exception):
                errors.append(f"{coin}: {r}")
            elif r:
                quotes.append(r)
        if errors and not quotes:
            raise RuntimeError("; ".join(errors[:3]))
        for e in errors:
            log.warning("%s: %s", self.name, e)
        return quotes

    async def fetch_trades(self, coin: str) -> list[Trade]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/api/v1/trades", trades=True, symbol=sym, limit=100)
        rows = [(t.get("price"), t.get("qty"), ms_to_dt(t.get("time")), str(t.get("id"))) for t in data or []]
        return make_trades(self.name, coin, rows)

    async def fetch_closes(self, coin: str, minutes: int, end: int | None = None) -> list[tuple[int, Decimal]]:
        sym = self.native.get(coin) or f"{coin}{self.suffix}"
        data = await self.get_json(f"{BASE}/plots/history/", history=True, symbol=f"{sym[:-len(self.suffix)]}_{self.suffix}",
                                   resolution="1", **self._history_range(minutes, end))
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise RuntimeError("price history: unexpected answer")
        return clean_closes((k.get("time"), k.get("close")) for k in data["data"] if isinstance(k, dict))
