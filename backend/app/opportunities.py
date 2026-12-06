"""Spread and fee math between local exchanges, rolling z-scores, direction hints.

For each coin and each ordered pair of local exchanges (A = buy, B = sell):
    gross_spread_pct = (bid_B - ask_A) / ask_A * 100
    net_spread_pct   = gross_spread_pct - open fees (both legs) - close fees (both legs)
Each trade has 4 fills (open + close on both legs), each charged on that leg's notional.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import permutations

from .config import Settings
from .pricing import HUNDRED, MarketView

ZERO = Decimal("0")


def gross_spread_pct(ask_a: Decimal, bid_b: Decimal) -> Decimal:
    return (bid_b - ask_a) / ask_a * HUNDRED


def round_trip_fee_pct(fee_a: Decimal, fee_b: Decimal) -> Decimal:
    """Open + close on both legs, as % of one leg's notional (fees are fractions)."""
    return (fee_a + fee_b) * 2 * HUNDRED


def net_spread_pct(ask_a: Decimal, bid_b: Decimal, fee_a: Decimal, fee_b: Decimal) -> Decimal:
    return gross_spread_pct(ask_a, bid_b) - round_trip_fee_pct(fee_a, fee_b)


@dataclass
class SpreadStats:
    mean: Decimal | None
    std: Decimal | None
    samples: int

    def zscore(self, value: Decimal) -> Decimal | None:
        if self.mean is None or not self.std:
            return None
        return (value - self.mean) / self.std


class ZScoreTracker:
    """Rolling window of gross spreads per (coin, buy_ex, sell_ex)."""

    def __init__(self, window_minutes: int, min_samples: int):
        self.window = timedelta(minutes=window_minutes)
        self.min_samples = min_samples
        self._data: dict[tuple[str, str, str], deque[tuple[datetime, Decimal]]] = {}

    def stats(self, key: tuple[str, str, str], now: datetime) -> SpreadStats:
        dq = self._data.get(key)
        if not dq:
            return SpreadStats(None, None, 0)
        cutoff = now - self.window
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        n = len(dq)
        if n < self.min_samples:
            return SpreadStats(None, None, n)
        values = [v for _, v in dq]
        mean = sum(values, ZERO) / n
        var = sum(((v - mean) ** 2 for v in values), ZERO) / n
        return SpreadStats(mean, var.sqrt(), n)

    def add(self, key: tuple[str, str, str], ts: datetime, value: Decimal) -> None:
        self._data.setdefault(key, deque()).append((ts, value))


@dataclass
class Opportunity:
    symbol: str
    buy_exchange: str
    sell_exchange: str
    buy_ask: Decimal
    sell_bid: Decimal
    gross_pct: Decimal
    fee_pct: Decimal
    net_pct: Decimal
    flagged: bool
    zscore: Decimal | None = None
    mean_pct: Decimal | None = None
    samples: int = 0
    hint: dict | None = None
    confirm_ticks: int = 0
    # Net % if the spread only converges to its rolling mean (where take-profit exits).
    expected_net_pct: Decimal | None = None
    # Why the paper engine is not opening it this tick (None = opened, or not evaluated).
    blocked: str | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.symbol, self.buy_exchange, self.sell_exchange)


def direction_hint(view: MarketView, coin: str, buy_ex: str, sell_ex: str) -> dict | None:
    """Which leg is out of line with the international fair value (expected to move back)."""
    prem = view.premium.get(coin, {})
    if buy_ex not in prem or sell_ex not in prem:
        return None
    cheap = -prem[buy_ex]   # > 0: buy side is below fair value
    rich = prem[sell_ex]    # > 0: sell side is above fair value
    if rich >= cheap:
        return {"exchange": sell_ex, "side": "rich", "deviation_pct": prem[sell_ex]}
    return {"exchange": buy_ex, "side": "cheap", "deviation_pct": prem[buy_ex]}


def compute_opportunities(view: MarketView, settings: Settings, tracker: ZScoreTracker | None = None) -> list[Opportunity]:
    """Every ordered pair of fresh local quotes, for every coin. Updates the z-score windows."""
    out: list[Opportunity] = []
    for coin, books in view.local.items():
        for a, b in permutations(sorted(books), 2):
            qa, qb = books[a], books[b]
            gross = gross_spread_pct(qa.ask, qb.bid)
            fee = round_trip_fee_pct(settings.fee(a), settings.fee(b))
            net = gross - fee
            opp = Opportunity(
                symbol=coin, buy_exchange=a, sell_exchange=b,
                buy_ask=qa.ask, sell_bid=qb.bid,
                gross_pct=gross, fee_pct=fee, net_pct=net,
                flagged=net > settings.min_net_spread_pct,
                hint=direction_hint(view, coin, a, b),
            )
            if tracker is not None:
                st = tracker.stats(opp.key, view.now)   # history before this tick
                opp.zscore, opp.mean_pct, opp.samples = st.zscore(gross), st.mean, st.samples
                if st.mean is not None:
                    exit_at = max(st.mean, settings.strategy.exit_spread_pct)
                    opp.expected_net_pct = gross - exit_at - fee
                tracker.add(opp.key, view.now, gross)
            out.append(opp)
    out.sort(key=lambda o: o.net_pct, reverse=True)
    return out


def fee_report(settings: Settings, locals_: list[str]) -> list[dict]:
    """Round-trip fee per ordered pair; used for the startup check and /api/meta."""
    rows = []
    for a, b in permutations(locals_, 2):
        fee = round_trip_fee_pct(settings.fee(a), settings.fee(b))
        rows.append({
            "buy_exchange": a, "sell_exchange": b, "round_trip_fee_pct": fee,
            "gross_needed_pct": fee + settings.strategy.entry_min_net_spread_pct,
        })
    return rows
