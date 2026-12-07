"""Order-book helpers for ONE market (one coin on one exchange). Nothing here looks at another
exchange: freshness, price step, imbalance, and the average price of walking the book."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from .adapters.base import Quote

HUNDRED = Decimal("100")
ZERO = Decimal("0")


def is_fresh(q: Quote | None, now: datetime, threshold_seconds: float) -> bool:
    return q is not None and (now - q.ts).total_seconds() <= threshold_seconds


def spread_pct(q: Quote) -> Decimal:
    """The book's own gap between best ask and best bid, % of mid."""
    return (q.ask - q.bid) / q.mid * HUNDRED


def price_step(q: Quote) -> Decimal:
    """Smallest price increment seen in this book (an estimate of the exchange's tick size):
    10^(lowest decimal exponent among its prices). 14,229,000,000 and 14,218,184,742 -> 1."""
    prices = [p for p, _ in q.bid_levels + q.ask_levels] or [q.bid, q.ask]
    exp = min(p.normalize().as_tuple().exponent for p in prices)
    return Decimal(1).scaleb(exp)


def imbalance(q: Quote, levels: int) -> Decimal | None:
    """(bid qty - ask qty) / (bid qty + ask qty) over the top `levels` levels per side, -1..+1.
    Positive: buyers heavier (price more likely to rise next), negative: sellers heavier."""
    bids = q.bid_levels[:levels] or ((q.bid, q.bid_qty),)
    asks = q.ask_levels[:levels] or ((q.ask, q.ask_qty),)
    b = sum((s for _, s in bids if s), ZERO)
    a = sum((s for _, s in asks if s), ZERO)
    return (b - a) / (b + a) if b + a > 0 else None


def fill_for_qty(levels, qty: Decimal, fallback: Decimal) -> Decimal:
    """Average price to trade `qty` base through `levels` (best first). Without levels, `fallback`
    (the best price); a remainder beyond the known levels is priced at the last (worst) level."""
    if not levels or qty <= 0:
        return fallback
    remaining, cost, last = qty, ZERO, fallback
    for price, size in levels:
        take = min(size, remaining)
        cost += take * price
        remaining -= take
        last = price
        if remaining <= 0:
            return cost / qty
    return (cost + remaining * last) / qty
