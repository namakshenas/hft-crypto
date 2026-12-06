"""Follower signals: one LOCAL exchange that lags behind the international (leader) price.

Per coin and local exchange, every tick:
    fair          = median over internationals of the synthetic mid at THAT exchange's USDT/TMN rate
    premium_pct   = (local mid - fair) / fair * 100
    baseline_pct  = rolling mean of premium_pct (the exchange's usual premium for the coin)
    deviation_pct = premium_pct - baseline_pct          (< 0: lagging below, > 0: lagging above)
    lead_move_pct = change of the international median price over `lead_lookback_seconds`

A local exchange that sits below its usual premium right after the leader moved UP is expected to
catch up: go LONG there (buy at its ask, sell later at its bid). Mirror image: SHORT.

Expected result if it catches up to its baseline, at that exchange's own bid/ask:
    target_mid          = fair * (1 + baseline_pct / 100)
    long:  exit price   = target_mid * (bid / mid)      expected_gross = (exit - entry) / entry * 100
    short: exit price   = target_mid * (ask / mid)      expected_gross = (entry - exit) / entry * 100
    expected_net        = expected_gross - fees on 2 fills (open + close, one exchange)
Entry (ask for a long, bid for a short) and the bid/ask used for the exit are average fills for the
trade size (margin x leverage), walking the book, so a tiny best level can't make a signal look
better than the trade would really be.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from .adapters.base import Quote
from .config import Settings
from .pricing import HUNDRED, MarketView, fill_for_notional, fill_for_qty

ZERO = Decimal("0")
ONE = Decimal("1")


def round_trip_fee_pct(fee: Decimal) -> Decimal:
    """Open + close on one exchange, as % of the notional (fees are fractions)."""
    return fee * 2 * HUNDRED


# --------------------------------------------------------------------------- rolling history

@dataclass
class Stats:
    mean: Decimal | None
    std: Decimal | None
    samples: int


class RollingStats:
    """Rolling window of values per key (here: premium % per (coin, local exchange))."""

    def __init__(self, window_minutes: int, min_samples: int):
        self.window = timedelta(minutes=window_minutes)
        self.min_samples = min_samples
        self._data: dict[tuple[str, str], deque[tuple[datetime, Decimal]]] = {}

    def stats(self, key: tuple[str, str], now: datetime) -> Stats:
        dq = self._data.get(key)
        if not dq:
            return Stats(None, None, 0)
        cutoff = now - self.window
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        n = len(dq)
        if n < self.min_samples:
            return Stats(None, None, n)
        values = [v for _, v in dq]
        mean = sum(values, ZERO) / n
        var = sum(((v - mean) ** 2 for v in values), ZERO) / n
        return Stats(mean, var.sqrt(), n)

    def add(self, key: tuple[str, str], ts: datetime, value: Decimal) -> None:
        self._data.setdefault(key, deque()).append((ts, value))


class LeadTracker:
    """International (leader) price per coin over the last minutes, to measure its recent move."""

    TOLERANCE = timedelta(seconds=2)      # ticks drift by a few ms; don't miss the sample 30 s ago

    def __init__(self, lookback_seconds: int, max_gap_seconds: float = 15):
        self.lookback = timedelta(seconds=lookback_seconds)
        self.max_gap = timedelta(seconds=max_gap_seconds)
        self._data: dict[str, deque[tuple[datetime, Decimal]]] = {}

    def move_pct(self, coin: str, now: datetime, price: Decimal) -> Decimal | None:
        """% change from the price ~lookback ago to `price`. None without a sample at that age."""
        dq = self._data.get(coin)
        if not dq:
            return None
        while len(dq) > 1 and dq[1][0] <= now - self.lookback + self.TOLERANCE:
            dq.popleft()          # keep only the newest sample that is at least `lookback` old
        ts, old = dq[0]
        age = now - ts
        if age < self.lookback - self.TOLERANCE or age > self.lookback + self.max_gap:
            return None           # too young, or a gap in the data
        return (price - old) / old * HUNDRED

    def add(self, coin: str, ts: datetime, price: Decimal) -> None:
        self._data.setdefault(coin, deque()).append((ts, price))


def entry_fill(q: Quote, side: str, notional: Decimal) -> tuple[Decimal, Decimal] | None:
    """(average price, quantity) to open `notional` on `side`, walking the book: buy the asks for a
    long, sell the bids for a short. None if the book can't fill it. Quotes without levels (e.g.
    loaded from the database) use the best price if the summed depth covers the size."""
    if side == "long":
        levels, best, depth = q.ask_levels, q.ask, q.ask_depth if q.ask_depth is not None else q.ask_qty
    else:
        levels, best, depth = q.bid_levels, q.bid, q.bid_depth if q.bid_depth is not None else q.bid_qty
    if levels:
        return fill_for_notional(levels, notional)
    if depth is None or depth * best < notional:
        return None
    return best, notional / best


def leader_price(view: MarketView, coin: str) -> Decimal | None:
    """Median mid of the fresh international quotes, in USDT (independent of any local USDT rate)."""
    quotes = view.intl.get(coin, {})
    return median(q.mid for q in quotes.values()) if quotes else None


# --------------------------------------------------------------------------- signal

@dataclass
class Opportunity:
    symbol: str
    exchange: str
    side: str | None                    # long | short (what catching up to the baseline implies)
    bid: Decimal
    ask: Decimal
    fair: Decimal | None                # leader price in TMN at this exchange's USDT rate
    premium_pct: Decimal | None
    baseline_pct: Decimal | None
    deviation_pct: Decimal | None
    lead_move_pct: Decimal | None
    fee_pct: Decimal
    expected_gross_pct: Decimal | None
    expected_net_pct: Decimal | None
    flagged: bool = False
    samples: int = 0
    confirm_ticks: int = 0
    # Average fill to open the trade size (None: the book can't fill it); the expected numbers use it.
    entry_price: Decimal | None = None
    entry_qty: Decimal | None = None
    # Why the paper engine is not opening it this tick (None = opened, or not evaluated).
    blocked: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.symbol, self.exchange)

    @property
    def price(self) -> Decimal:
        """Best entry price: buy at the ask (long), sell at the bid (short)."""
        return self.ask if self.side == "long" else self.bid

    @property
    def lead_ok(self) -> bool:
        """The leader moved far enough, in the direction this exchange has to catch up."""
        return self.side is not None and self.lead_move_pct is not None and (
            self.lead_move_pct > 0 if self.side == "long" else self.lead_move_pct < 0)


def target_exit_price(side: str, q: Quote, fair: Decimal, baseline_pct: Decimal, qty: Decimal | None = None) -> Decimal:
    """Price we'd close at once the exchange is back at its usual premium. The exit keeps today's
    distance from the mid to the side we close on (walking the book for `qty` when given)."""
    target_mid = fair * (ONE + baseline_pct / HUNDRED)
    if side == "long":
        exit_now = fill_for_qty(q.bid_levels, qty, q.bid) if qty else q.bid
    else:
        exit_now = fill_for_qty(q.ask_levels, qty, q.ask) if qty else q.ask
    return target_mid * exit_now / q.mid


def expected_gross_pct(side: str, entry: Decimal, exit_: Decimal) -> Decimal:
    return (exit_ - entry) / entry * HUNDRED if side == "long" else (entry - exit_) / entry * HUNDRED


def compute_opportunities(view: MarketView, settings: Settings, baseline: RollingStats | None = None,
                          lead: LeadTracker | None = None) -> list[Opportunity]:
    """One row per fresh (coin, local exchange). Updates the baseline and leader histories."""
    st = settings.strategy
    notional = settings.paper.margin_per_trade_tmn * settings.paper.leverage
    out: list[Opportunity] = []
    for coin in settings.coins:
        price = leader_price(view, coin)
        move = None
        if lead is not None and price is not None:
            move = lead.move_pct(coin, view.now, price)      # history before this tick
            lead.add(coin, view.now, price)
        for ex, q in sorted(view.local.get(coin, {}).items()):
            ref = view.reference.get(coin, {}).get(ex)
            fair = ref[2] if ref else None
            prem = view.premium.get(coin, {}).get(ex)
            fee = round_trip_fee_pct(settings.fee(ex))
            o = Opportunity(symbol=coin, exchange=ex, side=None, bid=q.bid, ask=q.ask, fair=fair,
                            premium_pct=prem, baseline_pct=None, deviation_pct=None, lead_move_pct=move,
                            fee_pct=fee, expected_gross_pct=None, expected_net_pct=None)
            if baseline is not None and prem is not None:
                stats = baseline.stats(o.key, view.now)          # history before this tick
                o.samples = stats.samples
                if stats.mean is not None:
                    o.baseline_pct = stats.mean
                    o.deviation_pct = prem - stats.mean
                    o.side = "long" if o.deviation_pct < 0 else "short"
                    fill = entry_fill(q, o.side, notional)
                    if fill:
                        o.entry_price, o.entry_qty = fill
                        exit_ = target_exit_price(o.side, q, fair, stats.mean, o.entry_qty)
                        o.expected_gross_pct = expected_gross_pct(o.side, o.entry_price, exit_)
                    else:   # book too thin for the size: best prices, for display only
                        exit_ = target_exit_price(o.side, q, fair, stats.mean)
                        o.expected_gross_pct = expected_gross_pct(o.side, o.price, exit_)
                    o.expected_net_pct = o.expected_gross_pct - fee
                baseline.add(o.key, view.now, prem)
            o.flagged = (o.expected_net_pct is not None and o.expected_net_pct > settings.min_net_spread_pct
                         and o.entry_price is not None and o.lead_ok and abs(o.lead_move_pct) >= st.lead_min_move_pct)
            out.append(o)
    # best expected net first; rows whose book can't fill the trade size go after the fillable ones
    out.sort(key=lambda o: (o.expected_net_pct is None, o.entry_price is None, -(o.expected_net_pct or ZERO)))
    return out


def fee_report(settings: Settings, locals_: list[str]) -> list[dict]:
    """Round-trip fee per local exchange (2 fills); used for the startup check and /api/meta."""
    rows = []
    for ex in locals_:
        fee = round_trip_fee_pct(settings.fee(ex))
        rows.append({
            "exchange": ex, "round_trip_fee_pct": fee,
            "gross_needed_pct": fee + settings.strategy.entry_min_net_pct,
        })
    return rows
