"""Paper-trading engine: follower trades on ONE local exchange per position.

When the international (leader) price moves and a local exchange has not followed yet, go long
(leader up, local lagging below its usual premium) or short (leader down, local lagging above)
on that one exchange, leveraged. Close when it has caught up (take profit), on stop loss,
after the max holding time, or on liquidation. Paper money only: nothing here talks to an exchange.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from .config import Settings
from .opportunities import Opportunity, entry_fill, expected_gross_pct, leader_price, target_exit_price
from .pricing import HUNDRED, MarketView, fill_for_qty

log = logging.getLogger(__name__)
ZERO = Decimal("0")
ONE = Decimal("1")

SIDES = ("long", "short")
CLOSE_REASONS = ("take_profit", "stop_loss", "leader_reversal", "timeout", "liquidated")


# --------------------------------------------------------------------------- pure math

def liquidation_price(side: str, entry: Decimal, leverage: Decimal, mmr: Decimal) -> Decimal:
    """Estimated isolated-margin liquidation price."""
    inv = ONE / leverage
    return entry * (ONE - inv + mmr) if side == "long" else entry * (ONE + inv - mmr)


@dataclass(frozen=True)
class Mark:
    price_pnl: Decimal      # PnL from the price move (before fees)
    close_fee: Decimal      # estimated fee to close now

    @property
    def unrealized(self) -> Decimal:
        """Mark-to-market after the estimated close fee (the open fee is already paid)."""
        return self.price_pnl - self.close_fee


def mark_position(side: str, qty: Decimal, entry: Decimal, close_price: Decimal, fee: Decimal) -> Mark:
    """A long closes at the exchange's BID, a short at its ASK (close_price is that fill)."""
    move = close_price - entry if side == "long" else entry - close_price
    return Mark(price_pnl=qty * move, close_fee=qty * close_price * fee)


# --------------------------------------------------------------------------- position

@dataclass
class Position:
    symbol: str
    exchange: str
    side: str                       # long | short
    leverage: Decimal
    margin_tmn: Decimal
    notional_tmn: Decimal
    qty: Decimal
    entry_price: Decimal            # average fill walking the book
    entry_fair: Decimal | None
    entry_deviation_pct: Decimal | None
    entry_lead_move_pct: Decimal | None
    entry_expected_net_pct: Decimal
    open_fee: Decimal
    liq_price: Decimal
    opened_at: datetime
    id: int | None = None
    entry_leader_price: Decimal | None = None   # median international mid (USDT) at entry
    status: str = "open"
    # live marks
    mark_price: Decimal | None = None
    marked_at: datetime | None = None
    current_deviation_pct: Decimal | None = None
    stale: bool = False
    # exit
    exit_price: Decimal | None = None
    exit_deviation_pct: Decimal | None = None
    close_fee: Decimal | None = None
    fees_tmn: Decimal | None = None
    pnl_tmn: Decimal | None = None      # after the open and the close fee
    close_reason: str | None = None
    closed_at: datetime | None = None
    _mark: Mark | None = field(default=None, repr=False)

    @property
    def key(self) -> tuple[str, str]:
        return (self.symbol, self.exchange)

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
        ex_realized[r["exchange"]] = ex_realized.get(r["exchange"], ZERO) + r["pnl_tmn"]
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
        self.confirm: dict[tuple[str, str, str], int] = {}          # (coin, exchange, side) -> ticks
        self.cooldown_until: dict[tuple[str, str], datetime] = {}   # (coin, exchange)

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
            key = (row["symbol"], row["exchange"])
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
        # Confirmation needs consecutive ticks on the same side: anything else starts over.
        live = {(o.symbol, o.exchange, o.side) for o in opps}
        self.confirm = {k: v for k, v in self.confirm.items() if k in live}
        for opp in opps:          # best expected net first, so the best exchange gets the coin
            ev = await self._consider(opp, view)
            if ev:
                events.append(ev)
        await self._snapshot(view.now)
        return events

    async def _manage(self, pos: Position, view: MarketView, by_key: dict) -> Event | None:
        q = view.local.get(pos.symbol, {}).get(pos.exchange)
        if q is None:
            # Keep the last mark; no decisions on stale prices.
            pos.stale = True
            return None
        pos.stale = False
        self._mark(pos, q, view.now)
        opp = by_key.get(pos.key)
        pos.current_deviation_pct = opp.deviation_pct if opp else None

        st = self.s.strategy
        reason = None
        if (pos.side == "long" and q.bid <= pos.liq_price) or (pos.side == "short" and q.ask >= pos.liq_price):
            reason = "liquidated"
        elif pos._mark.unrealized <= -(pos.margin_tmn * st.stop_loss_pct_of_margin / HUNDRED):
            reason = "stop_loss"
        elif pos._mark.unrealized - pos.open_fee > 0 and self._caught_up(pos):   # profitable after ALL fees
            reason = "take_profit"
        elif self._leader_reversed(pos, view):
            reason = "leader_reversal"
        elif view.now - pos.opened_at >= timedelta(minutes=self.max_hold_minutes(pos.exchange)):
            reason = "timeout"
        if reason:
            return await self._close(pos, reason, view.now)
        return None

    def max_hold_minutes(self, exchange: str) -> float:
        """Per-exchange `max_hold_minutes` (fast followers get less time), else the strategy default."""
        own = self.s.exchange(exchange).max_hold_minutes
        return own if own is not None else self.s.strategy.max_hold_minutes

    def _leader_reversed(self, pos: Position, view: MarketView) -> bool:
        """The leader gave back `leader_reversal_exit_pct` % of the move that triggered the entry
        (measured from its price at entry), so the move this position bets on is fading."""
        frac = self.s.strategy.leader_reversal_exit_pct / HUNDRED
        if frac <= 0 or not pos.entry_leader_price or not pos.entry_lead_move_pct:
            return False                       # disabled, or a position opened before this existed
        now = leader_price(view, pos.symbol)
        if now is None:
            return False                       # no fresh international price: no decision
        since = (now - pos.entry_leader_price) / pos.entry_leader_price * HUNDRED
        give_back = frac * abs(pos.entry_lead_move_pct)
        return since <= -give_back if pos.side == "long" else since >= give_back

    @staticmethod
    def _caught_up(pos: Position) -> bool:
        """The exchange is back at (or past) its usual premium on the side we bet on."""
        d = pos.current_deviation_pct
        if d is None:
            return False
        return d >= 0 if pos.side == "long" else d <= 0

    def _mark(self, pos: Position, q, now: datetime) -> None:
        """Mark at the price we'd get closing the whole size now: a long sells into the bids,
        a short buys back from the asks (walking the book)."""
        if pos.side == "long":
            pos.mark_price = fill_for_qty(q.bid_levels, pos.qty, q.bid)
        else:
            pos.mark_price = fill_for_qty(q.ask_levels, pos.qty, q.ask)
        pos.marked_at = now
        pos._mark = mark_position(pos.side, pos.qty, pos.entry_price, pos.mark_price, self.s.fee(pos.exchange))

    async def _close(self, pos: Position, reason: str, now: datetime) -> Event:
        m = pos._mark
        close_fee, result = m.close_fee, m.unrealized
        if reason == "liquidated":
            # A liquidated position loses its whole margin (no separate close fee).
            close_fee, result = ZERO, -pos.margin_tmn
        pos.exit_price = pos.mark_price
        pos.exit_deviation_pct = pos.current_deviation_pct
        pos.close_fee = close_fee
        pos.pnl_tmn = result - pos.open_fee
        pos.fees_tmn = pos.open_fee + close_fee
        pos.status, pos.close_reason, pos.closed_at = "closed", reason, now
        try:
            await self.store.close_position(pos)
        except Exception:
            log.exception("Failed to persist close of position %s", pos.id)
        self.open.pop(pos.id, None)
        self.realized_closed += pos.pnl_tmn
        self.fees_closed += pos.fees_tmn
        self.ex_realized[pos.exchange] = self.ex_realized.get(pos.exchange, ZERO) + pos.pnl_tmn
        self.closed_count += 1
        self.win_count += 1 if pos.pnl_tmn > 0 else 0
        self.cooldown_until[pos.key] = now + timedelta(minutes=self.s.strategy.cooldown_minutes)
        row = pos.to_row()
        self.recent_closed.appendleft(row)
        log.info("Closed #%s %s %s on %s (%s) pnl=%s", pos.id, pos.side, pos.symbol, pos.exchange, reason, pos.pnl_tmn)
        return Event("closed", row)

    def signal_gap(self, opp: Opportunity) -> str | None:
        """Which signal condition fails this tick (None = signal on)."""
        st = self.s.strategy
        if opp.fair is None:
            return "no international price"
        if opp.side is None:
            return f"baseline warming up ({opp.samples}/{st.baseline_min_samples})"
        if opp.lead_move_pct is None:
            return "leader history warming up"
        if abs(opp.lead_move_pct) < st.lead_min_move_pct:
            return "leader move below entry"
        if not opp.lead_ok:
            return "leader moved the other way"
        if opp.expected_net_pct < st.entry_min_net_pct:
            return "expected net below entry"
        return None

    def plan_entry(self, opp: Opportunity, view: MarketView) -> tuple[str | None, dict | None]:
        """Check a confirmed signal against the book and the portfolio.

        Returns (reason it can't open, None) or (None, fill) where fill holds the average price
        and quantity from walking the order book for the trade size.
        """
        st, p = self.s.strategy, self.s.paper
        for pos in self.open.values():
            # one_position_per_coin: one leader move, one bet. Otherwise one per (coin, exchange).
            if pos.symbol == opp.symbol and (st.one_position_per_coin or pos.exchange == opp.exchange):
                return f"{opp.symbol} already open on {pos.exchange}", None
        if len(self.open) >= st.max_open_positions:
            return "max open positions", None
        until = self.cooldown_until.get(opp.key)
        if until and view.now < until:
            return "cooldown", None
        if st.enforce_margin_support and not self.s.exchange(opp.exchange).supports(opp.side, opp.symbol):
            what = "leveraged long" if opp.side == "long" else "short"
            return f"{opp.exchange} has no {what} for {opp.symbol}", None
        q = view.local.get(opp.symbol, {}).get(opp.exchange)
        if q is None:
            return "stale quote", None
        width = (q.ask - q.bid) / q.bid * HUNDRED
        if width > st.max_book_spread_pct:
            return f"{opp.exchange} book too wide ({width:.2f}%)", None

        notional = p.margin_per_trade_tmn * p.leverage
        fill = entry_fill(q, opp.side, notional)
        if fill is None:
            return f"{opp.exchange} {'ask' if opp.side == 'long' else 'bid'} depth too thin", None
        price, qty = fill
        exit_ = target_exit_price(opp.side, q, opp.fair, opp.baseline_pct, qty)
        net = expected_gross_pct(opp.side, price, exit_) - opp.fee_pct
        if net < st.entry_min_net_pct:
            return "expected net at fill prices below entry", None
        if self.exchange_balances().get(opp.exchange, {}).get("free_margin", ZERO) < p.margin_per_trade_tmn:
            return f"not enough free margin on {opp.exchange}", None
        return None, {"price": price, "qty": qty, "notional": notional, "expected_net_pct": net}

    def block_reason(self, opp: Opportunity, view: MarketView) -> str | None:
        """Why a confirmed signal can't be opened right now (None = it can)."""
        return self.plan_entry(opp, view)[0]

    async def _consider(self, opp: Opportunity, view: MarketView) -> Event | None:
        st = self.s.strategy
        ckey = (opp.symbol, opp.exchange, opp.side)
        gap = self.signal_gap(opp)
        if gap is None:
            self.confirm[ckey] = self.confirm.get(ckey, 0) + 1
        else:
            self.confirm.pop(ckey, None)
        opp.confirm_ticks = self.confirm.get(ckey, 0)
        if gap is not None:
            opp.blocked = gap
            return None
        if opp.confirm_ticks < st.entry_confirm_ticks:
            opp.blocked = f"confirming {opp.confirm_ticks}/{st.entry_confirm_ticks}"
            return None
        opp.blocked, fill = self.plan_entry(opp, view)
        if opp.blocked:
            return None
        return await self._open(opp, view, fill)

    async def _open(self, opp: Opportunity, view: MarketView, fill: dict) -> Event | None:
        p = self.s.paper
        pos = Position(
            symbol=opp.symbol, exchange=opp.exchange, side=opp.side, leverage=p.leverage,
            margin_tmn=p.margin_per_trade_tmn, notional_tmn=fill["notional"], qty=fill["qty"],
            entry_price=fill["price"], entry_fair=opp.fair, entry_deviation_pct=opp.deviation_pct,
            entry_lead_move_pct=opp.lead_move_pct, entry_expected_net_pct=fill["expected_net_pct"],
            entry_leader_price=leader_price(view, opp.symbol),
            open_fee=fill["notional"] * self.s.fee(opp.exchange),
            liq_price=liquidation_price(opp.side, fill["price"], p.leverage, p.maintenance_margin_rate),
            opened_at=view.now,
        )
        try:
            pos.id = await self.store.insert_position(pos)
        except Exception:
            log.exception("Failed to persist new position; not opening it")
            opp.blocked = "could not save the position (database error)"
            return None
        # Mark immediately at the price we'd close at.
        self._mark(pos, view.local[opp.symbol][opp.exchange], view.now)
        pos.current_deviation_pct = opp.deviation_pct
        self.open[pos.id] = pos
        self.confirm.pop((opp.symbol, opp.exchange, opp.side), None)
        if self.first_opened_at is None:
            self.first_opened_at = view.now
        log.info("Opened #%s %s %s on %s @ %s (leader %+.2f%%, lag %+.2f%%, expected net %.3f%%)",
                 pos.id, pos.side, pos.symbol, pos.exchange, round(pos.entry_price), opp.lead_move_pct,
                 opp.deviation_pct, fill["expected_net_pct"])
        return Event("opened", pos.to_row())

    # ---- accounting
    def exchange_balances(self) -> dict[str, dict[str, Decimal]]:
        out = {}
        for ex in self.locals:
            mine = [p for p in self.open.values() if p.exchange == ex]
            open_fees = sum((p.open_fee for p in mine), ZERO)
            used = sum((p.margin_tmn for p in mine), ZERO)
            unreal = sum((p._mark.unrealized for p in mine if p._mark), ZERO)
            allocation = self.s.capital_for(ex)
            balance = allocation + self.ex_realized.get(ex, ZERO) - open_fees
            equity = balance + unreal
            out[ex] = {
                "allocation": allocation, "balance": balance, "unrealized": unreal,
                "equity": equity, "used_margin": used, "free_margin": equity - used,
            }
        return out

    def totals(self, now: datetime) -> dict:
        open_fees = sum((p.open_fee for p in self.open.values()), ZERO)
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
            row["unrealized"] = m.unrealized if m else None
            row["unrealized_pct_margin"] = (m.unrealized / p.margin_tmn * HUNDRED) if m else None
            # Distance to liquidation: how far the price must move against the position, in %.
            if p.mark_price:
                if p.side == "long":
                    row["liq_distance_pct"] = (p.mark_price - p.liq_price) / p.mark_price * HUNDRED
                else:
                    row["liq_distance_pct"] = (p.liq_price - p.mark_price) / p.mark_price * HUNDRED
            out.append(row)
        return out
