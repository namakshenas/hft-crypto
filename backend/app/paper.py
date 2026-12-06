"""Paper-trading engine: hedged convergence between two LOCAL exchanges.

Long the cheaper exchange (A, buy at its ask), short the dearer one (B, sell at its bid),
both leveraged. Close both legs on take profit, stop loss, timeout or liquidation.
Paper money only: nothing here talks to an exchange.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from .config import Settings
from .opportunities import Opportunity, gross_spread_pct
from .pricing import HUNDRED, MarketView, fill_for_notional, fill_for_qty

log = logging.getLogger(__name__)
ZERO = Decimal("0")
ONE = Decimal("1")

CLOSE_REASONS = ("take_profit", "stop_loss", "timeout", "liquidated")


# --------------------------------------------------------------------------- pure math

@dataclass(frozen=True)
class LegSizes:
    long_margin: Decimal
    short_margin: Decimal
    long_notional: Decimal
    short_notional: Decimal


def leg_sizes(margin_per_trade: Decimal, leverage: Decimal, long_share: Decimal) -> LegSizes:
    """margin x leverage = total notional, split between the two legs."""
    long_margin = margin_per_trade * long_share
    short_margin = margin_per_trade - long_margin
    return LegSizes(long_margin, short_margin, long_margin * leverage, short_margin * leverage)


def liquidation_prices(entry_long: Decimal, entry_short: Decimal, leverage: Decimal, mmr: Decimal) -> tuple[Decimal, Decimal]:
    """Estimated isolated-margin liquidation prices for each leg."""
    inv = ONE / leverage
    return entry_long * (ONE - inv + mmr), entry_short * (ONE + inv - mmr)


@dataclass(frozen=True)
class Mark:
    long_pnl: Decimal          # price PnL of the long leg (before fees)
    short_pnl: Decimal
    close_fee_long: Decimal    # estimated fee to close each leg now
    close_fee_short: Decimal

    @property
    def unrealized_long(self) -> Decimal:
        return self.long_pnl - self.close_fee_long

    @property
    def unrealized_short(self) -> Decimal:
        return self.short_pnl - self.close_fee_short

    @property
    def unrealized(self) -> Decimal:
        """Mark-to-market after estimated close fees (open fees are already paid)."""
        return self.unrealized_long + self.unrealized_short


def mark_position(long_qty: Decimal, short_qty: Decimal, entry_long: Decimal, entry_short: Decimal,
                  bid_long: Decimal, ask_short: Decimal, fee_long: Decimal, fee_short: Decimal) -> Mark:
    """Long closes at the long exchange's BID, short closes at the short exchange's ASK."""
    return Mark(
        long_pnl=long_qty * (bid_long - entry_long),
        short_pnl=short_qty * (entry_short - ask_short),
        close_fee_long=long_qty * bid_long * fee_long,
        close_fee_short=short_qty * ask_short * fee_short,
    )


# --------------------------------------------------------------------------- position

@dataclass
class Position:
    symbol: str
    long_exchange: str
    short_exchange: str
    leverage: Decimal
    margin_tmn: Decimal
    long_margin: Decimal
    short_margin: Decimal
    long_notional: Decimal
    short_notional: Decimal
    long_qty: Decimal
    short_qty: Decimal
    entry_long_price: Decimal
    entry_short_price: Decimal
    entry_spread_pct: Decimal
    entry_net_pct: Decimal
    entry_zscore: Decimal | None
    open_fee_long: Decimal
    open_fee_short: Decimal
    long_liq_price: Decimal
    short_liq_price: Decimal
    opened_at: datetime
    id: int | None = None
    status: str = "open"
    # live marks
    mark_long_bid: Decimal | None = None
    mark_short_ask: Decimal | None = None
    marked_at: datetime | None = None
    current_spread_pct: Decimal | None = None
    stale: bool = False
    # exit
    exit_long_price: Decimal | None = None
    exit_short_price: Decimal | None = None
    exit_spread_pct: Decimal | None = None
    close_fee_long: Decimal | None = None
    close_fee_short: Decimal | None = None
    pnl_long: Decimal | None = None      # net of that leg's open + close fee
    pnl_short: Decimal | None = None
    pnl_tmn: Decimal | None = None
    fees_tmn: Decimal | None = None
    close_reason: str | None = None
    closed_at: datetime | None = None
    _mark: Mark | None = field(default=None, repr=False)

    @property
    def pair(self) -> tuple[str, frozenset[str]]:
        return (self.symbol, frozenset((self.long_exchange, self.short_exchange)))

    @property
    def open_fees(self) -> Decimal:
        return self.open_fee_long + self.open_fee_short

    def to_row(self) -> dict:
        d = asdict(self)
        d.pop("_mark", None)
        return d


@dataclass(frozen=True)
class Event:
    kind: str           # opened | closed
    position: dict


class Store(Protocol):
    async def insert_position(self, pos: Position) -> int: ...
    async def close_position(self, pos: Position) -> None: ...
    async def insert_snapshot(self, ts: datetime, equity: Decimal, realized: Decimal, unrealized: Decimal,
                              fees: Decimal, used_margin: Decimal) -> None: ...
    async def load_open_positions(self) -> list[Position]: ...
    async def load_closed_summary(self) -> dict: ...
    async def load_recent_closed(self, limit: int) -> list[dict]: ...
    async def reset(self) -> None: ...


class MemoryStore:
    """Store used in tests and when no database is configured."""

    def __init__(self):
        self.positions: dict[int, Position] = {}
        self.snapshots: list[tuple] = []
        self._next = 1

    async def insert_position(self, pos: Position) -> int:
        pid = self._next
        self._next += 1
        self.positions[pid] = pos
        return pid

    async def close_position(self, pos: Position) -> None:
        self.positions[pos.id] = pos

    async def insert_snapshot(self, *args) -> None:
        self.snapshots.append(args)

    async def load_open_positions(self) -> list[Position]:
        return [p for p in self.positions.values() if p.status == "open"]

    async def load_closed_summary(self) -> dict:
        return summarize_closed([p.to_row() for p in self.positions.values() if p.status == "closed"])

    async def reset(self) -> None:
        self.positions.clear()
        self.snapshots.clear()
        self._next = 1

    async def load_recent_closed(self, limit: int) -> list[dict]:
        rows = [p.to_row() for p in self.positions.values() if p.status == "closed"]
        rows.sort(key=lambda r: r["closed_at"], reverse=True)
        return rows[:limit]


def summarize_closed(rows: list[dict]) -> dict:
    ex_realized: dict[str, Decimal] = {}
    for r in rows:
        ex_realized[r["long_exchange"]] = ex_realized.get(r["long_exchange"], ZERO) + r["pnl_long"]
        ex_realized[r["short_exchange"]] = ex_realized.get(r["short_exchange"], ZERO) + r["pnl_short"]
    return {
        "realized": sum((r["pnl_tmn"] for r in rows), ZERO),
        "fees": sum((r["fees_tmn"] for r in rows), ZERO),
        "count": len(rows),
        "wins": sum(1 for r in rows if r["pnl_tmn"] > 0),
        "first_opened_at": min((r["opened_at"] for r in rows), default=None),
        "ex_realized": ex_realized,
    }


# --------------------------------------------------------------------------- engine

class PaperEngine:
    def __init__(self, settings: Settings, store: Store, locals_: list[str]):
        self.s = settings
        self.store = store
        self.locals = locals_
        self.open: dict[int, Position] = {}
        self.recent_closed: deque[dict] = deque(maxlen=200)
        self.realized_closed = ZERO
        self.fees_closed = ZERO
        self.ex_realized: dict[str, Decimal] = {}
        self.closed_count = 0
        self.win_count = 0
        self.first_opened_at: datetime | None = None
        self.confirm: dict[tuple[str, str, str], int] = {}
        self.cooldown_until: dict[tuple[str, frozenset[str]], datetime] = {}

    # ---- lifecycle
    async def restore(self) -> None:
        for p in await self.store.load_open_positions():
            self.open[p.id] = p
        summary = await self.store.load_closed_summary()
        self.realized_closed = summary["realized"]
        self.fees_closed = summary["fees"]
        self.closed_count = summary["count"]
        self.win_count = summary["wins"]
        self.ex_realized = dict(summary["ex_realized"])
        firsts = [summary["first_opened_at"]] + [p.opened_at for p in self.open.values()]
        firsts = [f for f in firsts if f]
        self.first_opened_at = min(firsts) if firsts else None
        cooldown = timedelta(minutes=self.s.strategy.cooldown_minutes)
        for row in reversed(await self.store.load_recent_closed(200)):
            self.recent_closed.appendleft(row)
            key = (row["symbol"], frozenset((row["long_exchange"], row["short_exchange"])))
            until = row["closed_at"] + cooldown
            if key not in self.cooldown_until or until > self.cooldown_until[key]:
                self.cooldown_until[key] = until
        log.info("Paper engine restored: %d open, %d closed", len(self.open), self.closed_count)

    async def reset(self) -> None:
        """Full simulation reset: delete every position and equity snapshot, back to starting capital."""
        await self.store.reset()
        self.open.clear()
        self.recent_closed.clear()
        self.realized_closed = self.fees_closed = ZERO
        self.ex_realized.clear()
        self.closed_count = self.win_count = 0
        self.first_opened_at = None
        self.confirm.clear()
        self.cooldown_until.clear()
        log.warning("Paper simulation reset: all positions and equity snapshots deleted")

    # ---- tick
    async def on_tick(self, view: MarketView, opps: list[Opportunity]) -> list[Event]:
        events: list[Event] = []
        by_key = {o.key: o for o in opps}
        for pos in list(self.open.values()):
            ev = await self._manage(pos, view, by_key)
            if ev:
                events.append(ev)
        # Confirmation needs consecutive ticks: a pair missing this tick (stale quote) starts over.
        self.confirm = {k: v for k, v in self.confirm.items() if k in by_key}
        for opp in opps:
            ev = await self._consider(opp, view)
            if ev:
                events.append(ev)
        await self._snapshot(view.now)
        return events

    async def _manage(self, pos: Position, view: MarketView, by_key: dict) -> Event | None:
        books = view.local.get(pos.symbol, {})
        qa, qb = books.get(pos.long_exchange), books.get(pos.short_exchange)
        if qa is None or qb is None:
            # Keep the last marks; no decisions on stale prices.
            pos.stale = True
            return None
        pos.stale = False
        self._mark(pos, qa, qb, view.now)
        opp = by_key.get((pos.symbol, pos.long_exchange, pos.short_exchange))
        pos.current_spread_pct = opp.gross_pct if opp else gross_spread_pct(qa.ask, qb.bid)

        st = self.s.strategy
        reason = None
        if qa.bid <= pos.long_liq_price or qb.ask >= pos.short_liq_price:
            reason = "liquidated"
        elif pos._mark.unrealized <= -(pos.margin_tmn * st.stop_loss_pct_of_margin / HUNDRED):
            reason = "stop_loss"
        elif pos._mark.unrealized - pos.open_fees > 0 and (   # profitable after ALL fees
            pos.current_spread_pct <= st.exit_spread_pct
            or (opp is not None and opp.mean_pct is not None and pos.current_spread_pct <= opp.mean_pct)
        ):
            reason = "take_profit"
        elif view.now - pos.opened_at >= timedelta(minutes=st.max_hold_minutes):
            reason = "timeout"
        if reason:
            return await self._close(pos, reason, view.now)
        return None

    def _mark(self, pos: Position, qa, qb, now: datetime) -> None:
        """Mark at the prices we'd get closing the whole size now: the long sells into the long
        exchange's bids, the short buys back from the short exchange's asks (walking the book)."""
        pos.mark_long_bid = fill_for_qty(qa.bid_levels, pos.long_qty, qa.bid)
        pos.mark_short_ask = fill_for_qty(qb.ask_levels, pos.short_qty, qb.ask)
        pos.marked_at = now
        pos._mark = mark_position(pos.long_qty, pos.short_qty, pos.entry_long_price, pos.entry_short_price,
                                  pos.mark_long_bid, pos.mark_short_ask,
                                  self.s.fee(pos.long_exchange), self.s.fee(pos.short_exchange))

    async def _close(self, pos: Position, reason: str, now: datetime) -> Event:
        m = pos._mark
        pnl_long = m.long_pnl - m.close_fee_long
        pnl_short = m.short_pnl - m.close_fee_short
        fee_long, fee_short = m.close_fee_long, m.close_fee_short
        if reason == "liquidated":
            # A liquidated leg loses its whole margin (no separate close fee).
            if pos.mark_long_bid <= pos.long_liq_price:
                pnl_long, fee_long = -pos.long_margin, ZERO
            if pos.mark_short_ask >= pos.short_liq_price:
                pnl_short, fee_short = -pos.short_margin, ZERO
        pos.exit_long_price, pos.exit_short_price = pos.mark_long_bid, pos.mark_short_ask
        pos.exit_spread_pct = pos.current_spread_pct
        pos.close_fee_long, pos.close_fee_short = fee_long, fee_short
        pos.pnl_long = pnl_long - pos.open_fee_long
        pos.pnl_short = pnl_short - pos.open_fee_short
        pos.pnl_tmn = pos.pnl_long + pos.pnl_short
        pos.fees_tmn = pos.open_fees + fee_long + fee_short
        pos.status, pos.close_reason, pos.closed_at = "closed", reason, now
        try:
            await self.store.close_position(pos)
        except Exception:
            log.exception("Failed to persist close of position %s", pos.id)
        self.open.pop(pos.id, None)
        self.realized_closed += pos.pnl_tmn
        self.fees_closed += pos.fees_tmn
        self.ex_realized[pos.long_exchange] = self.ex_realized.get(pos.long_exchange, ZERO) + pos.pnl_long
        self.ex_realized[pos.short_exchange] = self.ex_realized.get(pos.short_exchange, ZERO) + pos.pnl_short
        self.closed_count += 1
        self.win_count += 1 if pos.pnl_tmn > 0 else 0
        self.cooldown_until[pos.pair] = now + timedelta(minutes=self.s.strategy.cooldown_minutes)
        row = pos.to_row()
        self.recent_closed.appendleft(row)
        log.info("Closed #%s %s %s/%s (%s) pnl=%s", pos.id, pos.symbol, pos.long_exchange, pos.short_exchange, reason, pos.pnl_tmn)
        return Event("closed", row)

    def signal_gap(self, opp: Opportunity) -> str | None:
        """Which entry condition (1-2 of the strategy) fails this tick (None = signal on)."""
        st = self.s.strategy
        if opp.net_pct < st.entry_min_net_spread_pct:
            return "net below entry"
        if opp.zscore is None:
            return f"z-score warming up ({opp.samples}/{st.zscore_min_samples})"
        if opp.zscore < st.entry_min_zscore:
            return "z-score below entry"
        if st.entry_net_to_mean and (opp.expected_net_pct is None or opp.expected_net_pct < st.entry_min_net_spread_pct):
            return "net to mean below entry"
        return None

    def plan_entry(self, opp: Opportunity, view: MarketView, sizes: LegSizes) -> tuple[str | None, dict | None]:
        """Check a confirmed signal against the book and the portfolio.

        Returns (reason it can't open, None) or (None, fills) where fills holds the average
        prices and quantities from walking each order book for the trade size.
        """
        st = self.s.strategy
        legs = {opp.buy_exchange, opp.sell_exchange}
        for p in self.open.values():   # one position per coin per exchange: never stack a leg
            if p.symbol == opp.symbol and legs & {p.long_exchange, p.short_exchange}:
                ex = sorted(legs & {p.long_exchange, p.short_exchange})[0]
                return f"{opp.symbol} already open on {ex}", None
        if len(self.open) >= st.max_open_positions:
            return "max open positions", None
        until = self.cooldown_until.get((opp.symbol, frozenset(legs)))
        if until and view.now < until:
            return "cooldown", None
        if st.enforce_margin_support:
            if not self.s.exchange(opp.buy_exchange).supports("long", opp.symbol):
                return f"{opp.buy_exchange} has no leveraged long for {opp.symbol}", None
            if not self.s.exchange(opp.sell_exchange).supports("short", opp.symbol):
                return f"{opp.sell_exchange} has no short for {opp.symbol}", None
        books = view.local.get(opp.symbol, {})
        qa, qb = books.get(opp.buy_exchange), books.get(opp.sell_exchange)
        if qa is None or qb is None:
            return "stale quote", None
        for q in (qa, qb):
            width = (q.ask - q.bid) / q.bid * HUNDRED
            if width > st.max_book_spread_pct:
                return f"{q.exchange} book too wide ({width:.2f}%)", None

        long_fill = self._fill(qa.ask_levels, qa.ask, qa.ask_depth if qa.ask_depth is not None else qa.ask_qty, sizes.long_notional)
        if long_fill is None:
            return f"{opp.buy_exchange} ask depth too thin", None
        short_fill = self._fill(qb.bid_levels, qb.bid, qb.bid_depth if qb.bid_depth is not None else qb.bid_qty, sizes.short_notional)
        if short_fill is None:
            return f"{opp.sell_exchange} bid depth too thin", None
        (long_px, long_qty), (short_px, short_qty) = long_fill, short_fill
        gross = gross_spread_pct(long_px, short_px)
        net = gross - opp.fee_pct
        if net < st.entry_min_net_spread_pct:
            return "net at fill prices below entry", None
        if st.entry_net_to_mean and opp.mean_pct is not None:
            if gross - max(opp.mean_pct, st.exit_spread_pct) - opp.fee_pct < st.entry_min_net_spread_pct:
                return "net to mean at fill prices below entry", None

        balances = self.exchange_balances()
        if balances.get(opp.buy_exchange, {}).get("free_margin", ZERO) < sizes.long_margin:
            return f"not enough free margin on {opp.buy_exchange}", None
        if balances.get(opp.sell_exchange, {}).get("free_margin", ZERO) < sizes.short_margin:
            return f"not enough free margin on {opp.sell_exchange}", None
        return None, {"long_price": long_px, "long_qty": long_qty, "short_price": short_px,
                      "short_qty": short_qty, "gross_pct": gross, "net_pct": net}

    @staticmethod
    def _fill(levels, best: Decimal, depth: Decimal | None, notional: Decimal) -> tuple[Decimal, Decimal] | None:
        """Average price and quantity for `notional`, walking the levels. Quotes without levels
        (e.g. loaded from the database) fall back to the best price if the summed depth covers it."""
        if levels:
            return fill_for_notional(levels, notional)
        if depth is None or depth * best < notional:
            return None
        return best, notional / best

    def block_reason(self, opp: Opportunity, view: MarketView, sizes: LegSizes) -> str | None:
        """Why a confirmed signal can't be opened right now (None = it can)."""
        return self.plan_entry(opp, view, sizes)[0]

    async def _consider(self, opp: Opportunity, view: MarketView) -> Event | None:
        st = self.s.strategy
        gap = self.signal_gap(opp)
        if gap is None:
            self.confirm[opp.key] = self.confirm.get(opp.key, 0) + 1
        else:
            self.confirm.pop(opp.key, None)
        opp.confirm_ticks = self.confirm.get(opp.key, 0)
        if gap is not None:
            opp.blocked = gap
            return None
        if opp.confirm_ticks < st.entry_confirm_ticks:
            opp.blocked = f"confirming {opp.confirm_ticks}/{st.entry_confirm_ticks}"
            return None
        p = self.s.paper
        sizes = leg_sizes(p.margin_per_trade_tmn, p.leverage, p.long_leg_share)
        opp.blocked, fills = self.plan_entry(opp, view, sizes)
        if opp.blocked:
            return None
        return await self._open(opp, view, sizes, fills)

    async def _open(self, opp: Opportunity, view: MarketView, sizes: LegSizes, fills: dict) -> Event | None:
        p = self.s.paper
        entry_long, entry_short = fills["long_price"], fills["short_price"]   # average fill prices
        long_liq, short_liq = liquidation_prices(entry_long, entry_short, p.leverage, p.maintenance_margin_rate)
        pos = Position(
            symbol=opp.symbol, long_exchange=opp.buy_exchange, short_exchange=opp.sell_exchange,
            leverage=p.leverage, margin_tmn=sizes.long_margin + sizes.short_margin,
            long_margin=sizes.long_margin, short_margin=sizes.short_margin,
            long_notional=sizes.long_notional, short_notional=sizes.short_notional,
            long_qty=fills["long_qty"], short_qty=fills["short_qty"],
            entry_long_price=entry_long, entry_short_price=entry_short,
            entry_spread_pct=fills["gross_pct"], entry_net_pct=fills["net_pct"], entry_zscore=opp.zscore,
            open_fee_long=sizes.long_notional * self.s.fee(opp.buy_exchange),
            open_fee_short=sizes.short_notional * self.s.fee(opp.sell_exchange),
            long_liq_price=long_liq, short_liq_price=short_liq,
            opened_at=view.now,
        )
        try:
            pos.id = await self.store.insert_position(pos)
        except Exception:
            log.exception("Failed to persist new position; not opening it")
            return None
        # Mark immediately at the prices we'd close at.
        books = view.local[opp.symbol]
        qa, qb = books[opp.buy_exchange], books[opp.sell_exchange]
        self._mark(pos, qa, qb, view.now)
        pos.current_spread_pct = opp.gross_pct
        self.open[pos.id] = pos
        self.confirm.pop(opp.key, None)
        if self.first_opened_at is None:
            self.first_opened_at = view.now
        log.info("Opened #%s %s long %s @ %s / short %s @ %s (net at fills %.3f%%, z %.2f)", pos.id, pos.symbol,
                 pos.long_exchange, round(entry_long), pos.short_exchange, round(entry_short), fills["net_pct"], opp.zscore)
        return Event("opened", pos.to_row())

    # ---- accounting
    def _unrealized_by_ex(self) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for p in self.open.values():
            if p._mark:
                out[p.long_exchange] = out.get(p.long_exchange, ZERO) + p._mark.unrealized_long
                out[p.short_exchange] = out.get(p.short_exchange, ZERO) + p._mark.unrealized_short
        return out

    def exchange_balances(self) -> dict[str, dict[str, Decimal]]:
        unreal = self._unrealized_by_ex()
        out = {}
        for ex in self.locals:
            open_fees = sum((p.open_fee_long for p in self.open.values() if p.long_exchange == ex), ZERO) + \
                sum((p.open_fee_short for p in self.open.values() if p.short_exchange == ex), ZERO)
            used = sum((p.long_margin for p in self.open.values() if p.long_exchange == ex), ZERO) + \
                sum((p.short_margin for p in self.open.values() if p.short_exchange == ex), ZERO)
            allocation = self.s.capital_for(ex)
            balance = allocation + self.ex_realized.get(ex, ZERO) - open_fees
            equity = balance + unreal.get(ex, ZERO)
            out[ex] = {
                "allocation": allocation, "balance": balance, "unrealized": unreal.get(ex, ZERO),
                "equity": equity, "used_margin": used, "free_margin": equity - used,
            }
        return out

    def totals(self, now: datetime) -> dict:
        open_fees = sum((p.open_fees for p in self.open.values()), ZERO)
        realized = self.realized_closed - open_fees   # open fees are already paid
        unrealized = sum((p._mark.unrealized for p in self.open.values() if p._mark), ZERO)
        used = sum((p.margin_tmn for p in self.open.values()), ZERO)
        equity = self.s.paper.starting_capital_tmn + realized + unrealized
        days = None
        if self.first_opened_at:
            days = max(Decimal((now - self.first_opened_at).total_seconds()) / Decimal(86400), ONE)
        trades = self.closed_count + len(self.open)
        return {
            "starting_capital": self.s.paper.starting_capital_tmn,
            "equity": equity,
            "realized_pnl": realized,
            "unrealized_pnl": unrealized,
            "fees_paid": self.fees_closed + open_fees,
            "used_margin": used,
            "free_margin": equity - used,
            "open_positions": len(self.open),
            "closed_positions": self.closed_count,
            "win_rate_pct": (Decimal(self.win_count) / self.closed_count * HUNDRED) if self.closed_count else None,
            "trades_per_day": (Decimal(trades) / days) if days else None,
        }

    async def _snapshot(self, now: datetime) -> None:
        t = self.totals(now)
        try:
            await self.store.insert_snapshot(now, t["equity"], t["realized_pnl"], t["unrealized_pnl"],
                                             t["fees_paid"], t["used_margin"])
        except Exception as exc:
            log.warning("Equity snapshot not saved: %s", exc)

    def open_positions_view(self) -> list[dict]:
        out = []
        for p in sorted(self.open.values(), key=lambda x: x.opened_at, reverse=True):
            row = p.to_row()
            m = p._mark
            row["unrealized_long"] = m.unrealized_long if m else None
            row["unrealized_short"] = m.unrealized_short if m else None
            row["unrealized"] = m.unrealized if m else None
            row["unrealized_pct_margin"] = (m.unrealized / p.margin_tmn * HUNDRED) if m else None
            row["unrealized_long_pct_margin"] = (m.unrealized_long / p.long_margin * HUNDRED) if m and p.long_margin else None
            row["unrealized_short_pct_margin"] = (m.unrealized_short / p.short_margin * HUNDRED) if m and p.short_margin else None
            # Distance to liquidation: how far price must move against each leg, in %.
            if p.mark_long_bid and p.mark_short_ask:
                row["long_liq_distance_pct"] = (p.mark_long_bid - p.long_liq_price) / p.mark_long_bid * HUNDRED
                row["short_liq_distance_pct"] = (p.short_liq_price - p.mark_short_ask) / p.mark_short_ask * HUNDRED
                row["liq_distance_pct"] = min(row["long_liq_distance_pct"], row["short_liq_distance_pct"])
            out.append(row)
        return out
