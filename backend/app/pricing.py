"""Unit conversion, freshness, synthetic international prices, fair value and premiums.

Rules:
- Locals are quoted in Toman (Nobitex Rial -> Toman happens in its adapter).
- Internationals are in USDT and are converted with EACH local exchange's USDT/TMN rate:
      synthetic_bid = intl_bid_usdt * local_usdt_bid_tmn
      synthetic_ask = intl_ask_usdt * local_usdt_ask_tmn
- Each local exchange is compared with internationals converted at ITS OWN USDT/TMN rate:
      local_fair[coin][ex] = median over internationals of the synthetic mid using ex's USDT
      premium[coin][ex]    = (local mid - local_fair) / local_fair * 100
  so a local exchange's own USDT premium doesn't show up as a coin premium.
- Synthetic prices are a reference (fair value), never trade targets.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from statistics import median

from .adapters.base import Quote

HUNDRED = Decimal("100")


def is_fresh(q: Quote | None, now: datetime, threshold_seconds: float) -> bool:
    return q is not None and (now - q.ts).total_seconds() <= threshold_seconds


def synthetic_price(intl: Quote, usdt: Quote) -> tuple[Decimal, Decimal]:
    """International USDT quote -> Toman using one local exchange's USDT/TMN quote."""
    return intl.bid * usdt.bid, intl.ask * usdt.ask


def pct_diff(value: Decimal, ref: Decimal) -> Decimal:
    return (value - ref) / ref * HUNDRED


@dataclass
class MarketView:
    """Fresh quotes for one tick, plus derived reference prices."""

    now: datetime
    local: dict[str, dict[str, Quote]] = field(default_factory=dict)     # coin -> local ex -> quote
    usdt: dict[str, Quote] = field(default_factory=dict)                 # local ex -> USDT/TMN quote
    intl: dict[str, dict[str, Quote]] = field(default_factory=dict)      # coin -> intl ex -> quote
    synthetic: dict[str, dict[str, dict[str, tuple[Decimal, Decimal]]]] = field(default_factory=dict)  # coin -> intl -> local -> (bid, ask)
    fair: dict[str, Decimal] = field(default_factory=dict)               # coin -> median of all synthetic mids (TMN)
    reference: dict[str, dict[str, tuple[Decimal, Decimal, Decimal]]] = field(default_factory=dict)  # coin -> local -> (bid, ask, fair) at that local's USDT
    premium: dict[str, dict[str, Decimal]] = field(default_factory=dict)  # coin -> local ex -> % vs its own reference


def build_view(
    quotes: dict[tuple[str, str], Quote],
    *,
    locals_: list[str],
    intls: list[str],
    coins: list[str],
    stable: str,
    now: datetime,
    stale_seconds: float,
    usdt_rates: dict[str, Quote] | None = None,
) -> MarketView:
    """Drop stale quotes, then compute synthetic prices, per-local reference prices and premiums.

    `usdt_rates` (local ex -> USDT/TMN quote) replaces the stored USDT quotes: rates held while the
    pair is halted are used even though they are older than the stale threshold (see usdt.py).
    """
    view = MarketView(now=now)
    if usdt_rates is not None:
        view.usdt = {ex: q for ex, q in usdt_rates.items() if ex in locals_}
    for (ex, sym), q in quotes.items():
        if not is_fresh(q, now, stale_seconds):
            continue
        if ex in locals_:
            if sym == stable:
                if usdt_rates is None:
                    view.usdt[ex] = q
            elif sym in coins:
                view.local.setdefault(sym, {})[ex] = q
        elif ex in intls and sym in coins:
            view.intl.setdefault(sym, {})[ex] = q

    for coin in coins:
        intl_quotes = view.intl.get(coin, {})
        if not intl_quotes:
            continue
        all_mids: list[Decimal] = []
        for lex, uq in view.usdt.items():
            bids, asks, mids = [], [], []
            for iex, iq in intl_quotes.items():
                bid, ask = synthetic_price(iq, uq)
                view.synthetic.setdefault(coin, {}).setdefault(iex, {})[lex] = (bid, ask)
                bids.append(bid)
                asks.append(ask)
                mids.append((bid + ask) / 2)
            all_mids.extend(mids)
            fair = median(mids)
            view.reference.setdefault(coin, {})[lex] = (median(bids), median(asks), fair)
            lq = view.local.get(coin, {}).get(lex)
            if lq is not None:
                view.premium.setdefault(coin, {})[lex] = pct_diff(lq.mid, fair)
        if all_mids:
            view.fair[coin] = median(all_mids)
    return view


# --------------------------------------------------------------------------- order-book fills

Levels = "tuple[tuple[Decimal, Decimal], ...]"


def fill_for_notional(levels, notional: Decimal) -> tuple[Decimal, Decimal] | None:
    """Spend `notional` (quote currency) walking `levels` best-first.

    Returns (average price, base quantity), or None if the levels can't absorb the whole size.
    """
    remaining = notional
    qty = Decimal("0")
    for price, size in levels:
        take = min(size, remaining / price)
        qty += take
        remaining -= take * price
        if remaining <= notional * Decimal("1e-12"):
            return notional / qty, qty
    return None


def fill_for_qty(levels, qty: Decimal, fallback: Decimal) -> Decimal:
    """Average price to trade `qty` base through `levels`. Without levels, `fallback` (the best
    price); a remainder beyond the known levels is priced at the last (worst) level."""
    if not levels:
        return fallback
    remaining, cost, last = qty, Decimal("0"), fallback
    for price, size in levels:
        take = min(size, remaining)
        cost += take * price
        remaining -= take
        last = price
        if remaining <= 0:
            return cost / qty
    return (cost + remaining * last) / qty
