"""Paper market making. Every market is ONE coin on ONE local exchange, run on its own.

Only that market's own data is used: its order book and its own recent trades. There is no other
exchange, no fair price and no comparison between exchanges.

Every tick (10 s), per market:
1. Fills of the quotes resting since the last tick. A resting bid at P is filled by the market's
   NEW trades (not seen before the quote was placed) at a price <= P: someone sold at P or lower,
   so our better-priced bid would have been hit first (the quote sits one step inside the best
   bid, so no queue is ahead of it). Also filled in full if the book now shows an ask <= P (the
   market traded through it). Asks mirror this (trades >= P, or a bid >= P). Fills pay the
   maker fee at the quote's own price. Trades are matched by identity, not by timestamp, because
   exchange clocks differ from ours by seconds.
2. Inventory risk: held longer than `inventory_hard_exit_minutes`, or an unrealized loss of
   `hard_stop_loss_pct` of its cost (the hard stop) seen on `stop_loss_confirm_ticks` ticks in
   a row -> sell everything at market (walking the bids, taker fee). A loss of `stop_loss_pct`
   (the soft stop, confirmed the same way) sells nothing at market: while it lasts the ask may
   rest below break-even (step 3), because a market sale there sold near the low: under the
   last traded price, into bids that had emptied for a moment.
3. Cancel every quote and quote again from the current book:
   - our bid = best bid + one price step, our ask = best ask - one price step;
   - a market is eligible when that captured gap is >= 2 maker fees + the edge (`min_edge_pct`,
     more on an exchange after forced exits: the adaptive edge below), its own
     gap is <= `max_spread_pct`, it trades >= `min_trades_per_minute`, and buyers start at
     least `min_buyer_share_pct` of its own trades (our ask is filled by buyers: where sellers
     dominate, the bid fills and the ask doesn't);
   - per exchange the best `max_quoted_markets` (captured gap after fees x trades per minute)
     get a bid, up to `max_inventory_tmn` held (one order: no buying more of what is held);
   - no bid on a thin bid side: when selling one order straight back into the current bids
     would bring an average price more than `max_exit_drop_pct` below our bid (the stop loss
     and the mark walk those same bids, so such a buy would start out as a loss);
   - no bid for `bid_drop_block_hours` after the market's best bid suddenly fell more than
     `max_bid_drop_pct` under its own level of the minute before (steady bids, `_note_bid`);
   - no buy smaller than `min_buy_tmn`: no bid for less, and a bid fills from trades only when
     they add up to at least that much (a book that traded through it fills it in full);
   - any market holding coin gets an ask to sell it, never below break-even (cost + buy fees +
     the sell's maker fee). Held longer than `inventory_max_hold_minutes`: no new bid, and the
     ask follows the best ask even below break-even (a maker exit, reason `timeout`: it saves
     crossing the gap and the taker fee). The same while its loss is at the soft stop (reason
     `stop_loss`);
   - the book's imbalance pulls the bid: sellers heavy (<= -imbalance_pull; 0 = off) -> no bid. The ask
     is never pulled: coin held is the risk, and every sale at or above break-even ends it;
   - a quote is only placed on a market whose trades were fetched this tick, so the next tick
     can tell which trades came after it.

Memory (learning): every market remembers how its own finished round trips ended, as an average
in % of the USDT bought in which a trip's weight halves every `learning_half_life_hours` and
`learning_prior_trips` imaginary trips at 0 keep a market with little history near neutral.
Proven markets: once a market has `proven_min_trips` round trips in that memory, it gets a bid
only while the memory is above `proven_min_memory_pct`; its trips fade, so it is tried again.
`learning_weight` x that average is added to the market's edge: a market that lost needs a wider
gap before it is bid again (until the memory fades), one that earned ranks higher. A good memory
never lowers the gap needed: the fees must still be paid by the gap.

Lively markets: a market gets a new bid only while its own price has been moving. From the
exchange's 1-minute price history of that market (its own last trades, one small request every
couple of minutes), the typical change from one minute to the next over the last
`price_move_window_minutes` must be at least `min_price_move_pct`. A price that jumps back and
forth means trades on both sides, so after our bid fills our ask fills too; a still price means
the bid fills and then nothing happens until the timeout. It prices nothing (prices come from
the book) and never holds back the ask.

Adaptive edge: the edge a market needs over the fees is not fixed at `min_edge_pct`. Per exchange
it rises to what would have paid for that exchange's own recent forced exits: their losses
divided by the USDT its ordinary ask sales brought in (plus `adaptive_edge_prior_orders` orders,
so a single exit moves it little), both fading with `adaptive_edge_half_life_hours`. Never below
`min_edge_pct`, never above `adaptive_edge_max_pct`. With no new forced exits it falls back.

Spot only: it starts with USDT on each exchange and can only sell coin it has bought.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from statistics import median
from typing import Protocol

from .adapters.base import OrderRule, Quote, Trade
from .book import HUNDRED, ZERO, fill_for_qty, imbalance, price_step, spread_pct
from .config import Settings
from .performance import bucket_equity

log = logging.getLogger(__name__)

SEEN_KEYS = 2000          # trade identities remembered per market
HALF = Decimal("0.5")
FORGOTTEN = Decimal("0.001")  # a memory worth less than this many round trips is dropped
FULL_LIST = 20            # a recent-trades list this long may not reach back to the window start
FLOW_MIN_TRADES = 4       # fewer trades with a known side say nothing about who dominates
MOVE_REFRESH_SECONDS = 60     # a market's price move is measured again once a new candle can exist
MOVE_MAX_AGE_SECONDS = 600    # a measure older than this is forgotten (then: not measured, no bid)
BID_LEVEL_TICKS = 6           # steady bids: a market's bid level = the median of its last 6 best bids
BID_LEVEL_SECONDS = 90        # ... of the last minute and a half (6 ticks, one may be late)
BID_LEVEL_MIN = 3             # ... and at least this many of them, else nothing is judged


@dataclass
class Order:
    side: str                 # buy | sell
    price: Decimal
    qty: Decimal              # remaining base quantity
    placed_at: datetime
    reason: str = "quote"     # quote | timeout (an ask below break-even after the hold limit)


@dataclass
class Fill:
    ts: datetime
    exchange: str
    symbol: str
    side: str                 # buy | sell
    price: Decimal
    qty: Decimal
    notional_tmn: Decimal
    fee_tmn: Decimal
    liquidity: str            # maker (a resting quote) | taker (a market exit)
    reason: str               # quote | timeout (maker below break-even, or at market) | stop_loss
    realized_tmn: Decimal     # sells: proceeds - cost - this fee - the buy fees of what was sold
    inv_qty_after: Decimal
    inv_cost_after: Decimal
    id: int | None = None


@dataclass
class Market:
    exchange: str
    symbol: str
    inv_qty: Decimal = ZERO
    inv_cost: Decimal = ZERO          # USDT paid for the coin held (without fees)
    inv_fees: Decimal = ZERO          # buy fees of the coin held (counted when it is sold)
    inv_since: datetime | None = None
    bid: Order | None = None
    ask: Order | None = None
    synced: bool = False              # trades fetched this tick: later trades are after our quotes
    activity: Decimal | None = None   # its own trades per minute
    activity_at: datetime | None = None
    buyer_share: Decimal | None = None  # % of its own trades started by a buyer (None: can't tell)
    move_pct: Decimal | None = None   # its price's typical 1-minute change, % (lively-market check)
    move_at: datetime | None = None
    move_error: str | None = None
    seen: set[str] = field(default_factory=set)
    seen_order: deque = field(default_factory=lambda: deque(maxlen=SEEN_KEYS))
    trades_error: str | None = None
    cooldown_until: datetime | None = None   # no new bid before this (after a forced market exit)
    cooldown_reason: str | None = None
    # steady bids (see `MarketMaker._note_bid`): its last best bids, and its last sudden drop
    bids: deque = field(default_factory=lambda: deque(maxlen=BID_LEVEL_TICKS))
    drop_pct: Decimal | None = None   # how far the best bid fell under its level of the minute before
    drop_until: datetime | None = None    # no new bid before this
    stop_ticks: int = 0               # ticks in a row (with a fresh book) at or under the soft stop
    hard_ticks: int = 0               # ... at or under the hard stop
    # memory of its own finished round trips (see `MarketMaker.learned_pct`)
    trip_bought: Decimal = ZERO       # USDT bought in the round trip now open
    trip_realized: Decimal = ZERO     # realized PnL of its sells so far
    mem_sum: Decimal = ZERO           # sum of the trips' results (% of the USDT bought), faded
    mem_trips: Decimal = ZERO         # number of trips, faded the same way
    mem_at: datetime | None = None    # the time both are faded to
    # live view
    book: dict | None = None
    status: str = "waiting for data"
    mark_price: Decimal | None = None
    mark_value: Decimal | None = None
    marked_at: datetime | None = None
    stale: bool = False
    fills: int = 0
    realized_tmn: Decimal = ZERO
    fees_tmn: Decimal = ZERO

    @property
    def key(self) -> tuple[str, str]:
        return (self.exchange, self.symbol)

    def remember(self, trades: list[Trade]) -> list[Trade]:
        """Trades not seen before (all of them on the very first fetch), and remember them."""
        new = [t for t in trades if t.key not in self.seen]
        for t in new:
            if len(self.seen_order) == self.seen_order.maxlen:
                self.seen.discard(self.seen_order[0])
            self.seen_order.append(t.key)
            self.seen.add(t.key)
        return new

    @property
    def unrealized(self) -> Decimal | None:
        if self.inv_qty <= 0:
            return ZERO
        if self.mark_value is None:
            return None
        return self.mark_value - self.inv_cost - self.inv_fees


@dataclass
class Eval:
    """What one market's own book allows right now."""
    our_bid: Decimal | None = None
    our_ask: Decimal | None = None
    spread_pct: Decimal | None = None
    captured_pct: Decimal | None = None
    required_pct: Decimal | None = None   # 2 maker fees + edge, + what a bad memory adds
    learned_pct: Decimal = ZERO           # the market's memory: average round-trip result, %
    exit_drop_pct: Decimal | None = None  # selling one order into the bids now: % below our bid
    off: bool = False                     # proven markets: switched off by its own record
    gap_ok: bool = False                  # the book alone allows a bid (gap, memory, proven markets)
    imbalance: Decimal | None = None
    score: Decimal | None = None
    eligible: bool = False
    reason: str = ""


def buyer_seller_counts(trades: list[Trade], mid: Decimal | None, start: datetime) -> tuple[int, int]:
    """How many of one market's own trades since `start` were started by a buyer / by a seller.

    The tick rule, from the trade prices alone: a trade above the previous trade's price was a
    buyer lifting an ask, one below it a seller hitting a bid, and one at the same price keeps
    the previous side. Trades before the first price change are judged by the market's own mid
    (above = buyer, below = seller; at the mid or without a book: not counted).
    Without trade times the order can't be told: (0, 0)."""
    if not trades or any(t.ts is None for t in trades):
        return 0, 0
    seq = list(trades)
    if seq[0].ts > seq[-1].ts:          # most exchanges list the newest trade first
        seq.reverse()
    seq.sort(key=lambda t: t.ts)        # stable: trades of the same instant keep their order
    buys = sells = 0
    side = prev = None
    for t in seq:
        if prev is not None and t.price != prev:
            side = "buy" if t.price > prev else "sell"
        elif side is None and mid is not None and t.price != mid:
            side = "buy" if t.price > mid else "sell"
        prev = t.price
        if t.ts >= start:
            buys += side == "buy"
            sells += side == "sell"
    return buys, sells


def price_move_pct(closes: list[tuple[int, Decimal]], now_ts: float, window_minutes: int) -> Decimal:
    """How much a market's price moves from one minute to the next: the root mean square of the
    % changes between the closes of its finished 1-minute candles over the last `window_minutes`.
    A minute without a candle is a minute without a change, so a market that hardly trades comes
    out near 0. `closes`: (candle start in seconds, close), any order."""
    start, end = now_ts - window_minutes * 60, now_ts - 60      # a candle starting later isn't finished
    prices = [c for t, c in sorted(closes) if start <= t <= end and c > 0]
    changes = [(b - a) / a * HUNDRED for a, b in zip(prices, prices[1:])]
    if not changes:
        return ZERO
    return (sum((x * x for x in changes), ZERO) / max(len(changes), window_minutes - 1)).sqrt()


class Store(Protocol):
    async def insert_fill(self, fill: Fill) -> int: ...
    async def load_fills(self) -> list[dict]: ...
    async def load_bids(self, hours: Decimal) -> list[tuple[datetime, str, str, Decimal]]: ...
    async def insert_snapshot(self, ts: datetime, equity: Decimal, realized: Decimal, unrealized: Decimal,
                              fees: Decimal, inventory: Decimal) -> None: ...
    async def load_pnl(self, since: datetime, bucket_minutes: int) -> list[tuple[datetime, Decimal]]: ...
    async def load_exposure(self, since: datetime) -> tuple[Decimal, Decimal] | None: ...
    async def reset(self) -> None: ...


class MemoryStore:
    """In-memory store (tests and DATABASE_URL=memory)."""

    def __init__(self):
        self.fills: list[dict] = []
        self.snapshots: list[tuple] = []

    async def insert_fill(self, fill: Fill) -> int:
        fid = len(self.fills) + 1
        self.fills.append({**asdict(fill), "id": fid})
        return fid

    async def load_fills(self) -> list[dict]:
        return list(self.fills)

    async def load_bids(self, hours: Decimal) -> list[tuple[datetime, str, str, Decimal]]:
        return []

    async def insert_snapshot(self, *row) -> None:
        self.snapshots.append(row)

    async def load_pnl(self, since: datetime, bucket_minutes: int) -> list[tuple[datetime, Decimal]]:
        return bucket_equity([(r[0], r[2] + r[3]) for r in self.snapshots if r[0] >= since], bucket_minutes)

    async def load_exposure(self, since: datetime) -> tuple[Decimal, Decimal] | None:
        held = [r[5] for r in self.snapshots if r[0] >= since]
        return (sum(held, ZERO) / len(held), max(held)) if held else None

    async def reset(self) -> None:
        self.fills.clear()
        self.snapshots.clear()


class MarketMaker:
    def __init__(self, settings: Settings, store: Store, exchanges: list[str]):
        self.s = settings
        self.store = store
        self.exchanges = list(exchanges)
        # exchanges whose adapter can fetch a market's 1-minute price history (set by the collector):
        # the lively-market check applies only there
        self.history_exchanges: set[str] = set()
        # exchanges whose adapter reads the exchange's own order rules, and the rule of each
        # market (both set by the collector): there a buy is a multiple of the market's quantity
        # step and no order, buy or sell, is smaller than the exchange's smallest order. On such
        # an exchange a market whose rule is not known gets no bid.
        self.rule_exchanges: set[str] = set()
        self.rules: dict[tuple[str, str], OrderRule] = {}
        self._init_state()

    def _init_state(self) -> None:
        self.markets: dict[tuple[str, str], Market] = {
            (ex, c): Market(ex, c) for ex in self.exchanges for c in self.s.coins
        }
        self.cash: dict[str, Decimal] = {ex: self.s.capital_for(ex) for ex in self.exchanges}
        self.fees_paid = ZERO
        self.realized = ZERO
        self.fill_count = 0
        self.sell_count = 0
        self.winning_sells = 0
        self.maker_fills = 0
        self.first_fill_at: datetime | None = None
        # adaptive edge, per exchange (see `edge_pct`): faded USDT lost by forced exits, faded
        # USDT brought in by ordinary ask sales, and the time both are faded to
        self.edge_loss: dict[str, Decimal] = {}
        self.edge_sold: dict[str, Decimal] = {}
        self.edge_at: dict[str, datetime] = {}
        self.recent_fills: deque[dict] = deque(maxlen=200)
        self.new_trades: list[Trade] = []          # this tick's new trades (stored by the collector)

    @property
    def starting_capital(self) -> Decimal:
        return sum((self.s.capital_for(ex) for ex in self.exchanges), ZERO)

    # ------------------------------------------------------------------ persistence
    async def restore(self) -> None:
        """Rebuild cash, inventory and totals by replaying the stored fills in order."""
        rows = await self.store.load_fills()
        for r in rows:
            m = self.markets.get((r["exchange"], r["symbol"]))
            if m is None:   # an exchange or coin no longer in .env: still count its cash and PnL
                m = self.markets.setdefault((r["exchange"], r["symbol"]), Market(r["exchange"], r["symbol"]))
                self.cash.setdefault(r["exchange"], ZERO)
            self._book(m, r["side"], r["price"], r["qty"], r["fee_tmn"], r["liquidity"], r["ts"], r["reason"])
            if r["reason"] != "quote":          # a forced exit: its re-entry cooldown survives a restart
                self._start_cooldown(m, r["reason"], r["ts"])
            self.recent_fills.appendleft(r)
        if rows:
            log.info("Restored %d fills", len(rows))
        mm = self.s.mm
        if mm.max_bid_drop_pct > 0 and mm.bid_drop_block_hours > 0:
            # steady bids: a market whose bid collapsed before the restart stays without a bid
            for ts, ex, symbol, bid in await self.store.load_bids(mm.bid_drop_block_hours):
                m = self.markets.get((ex, symbol))
                if m is not None:
                    self._note_bid(m, bid, ts)
            held = [m for m in self.markets.values() if m.drop_until is not None]
            if held:
                log.info("Steady bids: %d markets restored without a bid: %s", len(held),
                         ", ".join(f"{m.exchange} {m.symbol}" for m in held))

    async def reset(self) -> None:
        await self.store.reset()
        self._init_state()

    # ------------------------------------------------------------------ accounting
    def _book(self, m: Market, side: str, price: Decimal, qty: Decimal, fee: Decimal, liquidity: str,
              ts: datetime, reason: str = "quote") -> Decimal:
        """Apply one fill to cash, inventory and totals. Returns the realized PnL (sells)."""
        notional = price * qty
        realized = ZERO
        if side == "buy":
            self.cash[m.exchange] = self.cash.get(m.exchange, ZERO) - notional - fee
            if m.inv_qty <= 0 or self.leftover(m, price):     # a leftover is not a position: the
                m.inv_since = ts                              # hold limits count from this buy
            m.inv_qty += qty
            m.inv_cost += notional
            m.inv_fees += fee
            m.trip_bought += notional
        else:
            frac = Decimal(1) if qty >= m.inv_qty else qty / m.inv_qty
            cost_part, fee_part = m.inv_cost * frac, m.inv_fees * frac
            realized = notional - cost_part - fee - fee_part
            self.cash[m.exchange] = self.cash.get(m.exchange, ZERO) + notional - fee
            m.inv_qty -= qty
            m.inv_cost -= cost_part
            m.inv_fees -= fee_part
            m.trip_realized += realized
            self._edge_note(m.exchange, notional, realized, reason, ts)
            if m.inv_qty <= 0:
                m.inv_qty = m.inv_cost = m.inv_fees = ZERO
                m.inv_since = None
                self._learn(m, ts)              # the round trip is finished
            self.sell_count += 1
            self.winning_sells += realized > 0
            self.realized += realized
            m.realized_tmn += realized
        self.fees_paid += fee
        m.fees_tmn += fee
        m.fills += 1
        self.fill_count += 1
        self.maker_fills += liquidity == "maker"
        if self.first_fill_at is None or ts < self.first_fill_at:
            self.first_fill_at = ts
        return realized

    async def _fill(self, m: Market, side: str, price: Decimal, qty: Decimal, liquidity: str, reason: str,
                    now: datetime) -> dict:
        fee_rate = self.s.maker_fee(m.exchange) if liquidity == "maker" else self.s.taker_fee(m.exchange)
        fee = price * qty * fee_rate
        realized = self._book(m, side, price, qty, fee, liquidity, now, reason)
        fill = Fill(ts=now, exchange=m.exchange, symbol=m.symbol, side=side, price=price, qty=qty,
                    notional_tmn=price * qty, fee_tmn=fee, liquidity=liquidity, reason=reason,
                    realized_tmn=realized, inv_qty_after=m.inv_qty, inv_cost_after=m.inv_cost)
        try:
            fill.id = await self.store.insert_fill(fill)
        except Exception:
            log.exception("Fill not saved (kept in memory): %s %s %s", m.exchange, m.symbol, side)
        row = asdict(fill)
        self.recent_fills.appendleft(row)
        return row

    # ------------------------------------------------------------------ memory
    def _fade(self, m: Market, ts: datetime) -> None:
        """Bring a market's memory forward to `ts`: every trip's weight halves per half-life."""
        if m.mem_at is not None and m.mem_trips > 0 and ts > m.mem_at and self.s.mm.learning_half_life_hours > 0:
            hours = Decimal(str((ts - m.mem_at).total_seconds())) / 3600
            f = HALF ** (hours / self.s.mm.learning_half_life_hours)
            m.mem_sum *= f
            m.mem_trips *= f
            if m.mem_trips < FORGOTTEN:
                m.mem_sum = m.mem_trips = ZERO
        if m.mem_at is None or ts > m.mem_at:
            m.mem_at = ts

    def _learn(self, m: Market, ts: datetime) -> None:
        """A round trip ended (all coin sold): remember its result in % of the USDT bought."""
        if m.trip_bought > 0:
            self._fade(m, ts)
            m.mem_sum += m.trip_realized / m.trip_bought * HUNDRED
            m.mem_trips += 1
        m.trip_bought = m.trip_realized = ZERO

    def learned_pct(self, m: Market) -> Decimal:
        """The market's memory: the average result of its own round trips, in % of the USDT
        bought, recent trips weighing more, pulled towards 0 by `learning_prior_trips`."""
        n = m.mem_trips + self.s.mm.learning_prior_trips
        return m.mem_sum / n if n > 0 else ZERO

    def switched_off(self, m: Market) -> bool:
        """Proven markets: a market with at least `proven_min_trips` round trips in its memory
        (older ones count less) gets a bid only while that memory is above
        `proven_min_memory_pct`. Its trips fade, so it is tried again later."""
        mm = self.s.mm
        return (mm.proven_min_trips > 0 and m.mem_trips >= mm.proven_min_trips
                and self.learned_pct(m) <= mm.proven_min_memory_pct)

    # ------------------------------------------------------------------ adaptive edge

    def _edge_fade(self, ex: str, ts: datetime) -> None:
        """Bring an exchange's forced-exit losses and ask sales forward to `ts` (both halve per
        half-life, so with nothing new the edge falls back as the prior orders take over)."""
        at = self.edge_at.get(ex)
        hl = self.s.mm.adaptive_edge_half_life_hours
        if at is not None and ts > at and hl > 0 and (self.edge_loss.get(ex) or self.edge_sold.get(ex)):
            f = HALF ** (Decimal(str((ts - at).total_seconds())) / 3600 / hl)
            self.edge_loss[ex] = self.edge_loss.get(ex, ZERO) * f
            self.edge_sold[ex] = self.edge_sold.get(ex, ZERO) * f
            unit = self.s.money_unit                                    # a five-millionth of one order
            if self.edge_loss[ex] < unit and self.edge_sold[ex] < unit:  # under it: forgotten
                self.edge_loss[ex] = self.edge_sold[ex] = ZERO
        if at is None or ts > at:
            self.edge_at[ex] = ts

    def _edge_note(self, ex: str, notional: Decimal, realized: Decimal, reason: str, ts: datetime) -> None:
        """One sell: an ordinary ask sale adds its USDT, a forced exit adds what it lost."""
        self._edge_fade(ex, ts)
        if reason == "quote":
            self.edge_sold[ex] = self.edge_sold.get(ex, ZERO) + notional
        elif realized < 0:
            self.edge_loss[ex] = self.edge_loss.get(ex, ZERO) - realized

    def edge_pct(self, ex: str) -> Decimal:
        """The edge a market of `ex` needs over 2 maker fees right now, in %: what would have paid
        for the exchange's own recent forced exits, between `min_edge_pct` and
        `adaptive_edge_max_pct` (max <= min = fixed at `min_edge_pct`)."""
        mm = self.s.mm
        if mm.adaptive_edge_max_pct <= mm.min_edge_pct:
            return mm.min_edge_pct
        base = self.edge_sold.get(ex, ZERO) + mm.adaptive_edge_prior_orders * mm.order_size_tmn
        if base <= 0:
            return mm.min_edge_pct
        return min(mm.adaptive_edge_max_pct, max(mm.min_edge_pct, self.edge_loss.get(ex, ZERO) / base * HUNDRED))

    def _fade_all(self, now: datetime) -> None:
        """Bring every market's memory and every exchange's edge forward to `now`."""
        for m in self.markets.values():
            self._fade(m, now)
        for ex in list(self.edge_at):
            self._edge_fade(ex, now)
        for m in self.markets.values():     # a price move measured too long ago says nothing
            if m.move_at is not None and (now - m.move_at).total_seconds() > MOVE_MAX_AGE_SECONDS:
                m.move_pct = m.move_at = None
            if m.drop_until is not None and now >= m.drop_until:    # its bid has held long enough
                m.drop_until = m.drop_pct = None

    # ------------------------------------------------------------------ steady bids
    def _note_bid(self, m: Market, bid: Decimal, ts: datetime) -> None:
        """Steady bids: a market whose best bid suddenly falls far under its own level of the
        minute before (the median of its last best bids) gets no new bid for
        `bid_drop_block_hours`. Some books do this many times a day: one maker's bid vanishes for
        a few seconds and the next one is far below. Coin held then looks like a large loss and
        the hard stop sells it at that price. Only new bids are held back, never a sale."""
        mm = self.s.mm
        if mm.max_bid_drop_pct > 0 and mm.bid_drop_block_hours > 0 and bid > 0:
            recent = [b for t, b in m.bids if (ts - t).total_seconds() <= BID_LEVEL_SECONDS]
            if len(recent) >= BID_LEVEL_MIN:
                level = median(recent)
                fell = (level - bid) / level * HUNDRED
                if fell > mm.max_bid_drop_pct:
                    m.drop_pct = fell
                    m.drop_until = ts + timedelta(seconds=float(mm.bid_drop_block_hours) * 3600)
        m.bids.append((ts, bid))

    # ------------------------------------------------------------------ lively markets
    def move_applies(self, ex: str) -> bool:
        return self.s.mm.min_price_move_pct > 0 and ex in self.history_exchanges

    def too_still(self, m: Market) -> bool:
        """Measured, and its price moved less than `min_price_move_pct` a minute."""
        return self.move_applies(m.exchange) and m.move_pct is not None and m.move_pct < self.s.mm.min_price_move_pct

    def history_requests(self, books: dict[tuple[str, str], Quote], now: datetime) -> dict[str, list[str]]:
        """Per exchange, the coins whose 1-minute price history to fetch this tick: markets whose
        book alone would allow a bid, never measured first, then the measure made longest ago."""
        out: dict[str, list[str]] = {}
        for ex in self.exchanges:
            if not self.move_applies(ex):
                continue
            due = [m for c in self.s.coins
                   if (m := self.markets[(ex, c)]).key in books and not self._cooling(m, now)
                   and (m.move_at is None or (now - m.move_at).total_seconds() >= MOVE_REFRESH_SECONDS)
                   and self.evaluate(m, books[m.key]).gap_ok]
            due.sort(key=lambda m: (m.move_at is not None, m.move_at or now))
            out[ex] = [m.symbol for m in due]
        return out

    def note_closes(self, key: tuple[str, str], closes: list[tuple[int, Decimal]], now: datetime) -> None:
        m = self.markets.get(key)
        if m is not None:
            m.move_pct = price_move_pct(closes, now.timestamp(), self.s.mm.price_move_window_minutes)
            m.move_at, m.move_error = now, None

    def note_history_error(self, key: tuple[str, str], error: str) -> None:
        m = self.markets.get(key)
        if m is not None:
            m.move_error = error

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, m: Market, q: Quote | None) -> Eval:
        mm = self.s.mm
        e = Eval()
        e.learned_pct = self.learned_pct(m)
        e.off = self.switched_off(m)
        if q is None:
            e.reason = "no fresh order book"
            return e
        e.spread_pct = spread_pct(q)
        e.imbalance = imbalance(q, mm.imbalance_levels)
        step = price_step(q)
        b, a = q.bid + step, q.ask - step
        fees_pct = 2 * self.s.maker_fee(m.exchange) * HUNDRED
        learned = mm.learning_weight * e.learned_pct        # added to the market's edge
        edge = self.edge_pct(m.exchange)                    # min_edge_pct, or more after forced exits
        base = fees_pct + edge
        e.required_pct = base + max(ZERO, -learned)         # a good memory never lowers it
        if b >= a:
            e.reason = "no room inside the best bid and ask"
            return e
        e.our_bid, e.our_ask = b, a
        e.captured_pct = (a - b) / q.mid * HUNDRED
        # what selling one order straight back would bring, walking the bids as the mark does
        e.exit_drop_pct = (b - fill_for_qty(q.bid_levels, mm.order_size_tmn / b, q.bid)) / b * HUNDRED
        if e.spread_pct > mm.max_spread_pct:
            e.reason = f"gap wider than {mm.max_spread_pct}% (dead market)"
        elif m.drop_until is not None:
            e.reason = (f"bid collapsed: its best bid fell {m.drop_pct:.1f}% under its level of the minute before "
                        f"(limit {mm.max_bid_drop_pct}%); no new bid until {m.drop_until:%d %b %H:%M} UTC")
        elif e.off:
            e.reason = (f"switched off: its round trips averaged {e.learned_pct:+.2f}% (must be above "
                        f"{mm.proven_min_memory_pct}% after {mm.proven_min_trips} round trips); tried again as they fade")
        elif e.captured_pct < base:
            e.reason = "gap too narrow for 2 maker fees + edge"
            if e.captured_pct >= fees_pct + mm.min_edge_pct:
                e.reason += f" (edge here is {edge:.2f}% after recent forced exits)"
        elif e.captured_pct < e.required_pct:
            e.reason = (f"memory: its round trips averaged {e.learned_pct:+.2f}%, "
                        f"so it needs a gap of {e.required_pct:.2f}%")
        else:
            e.gap_ok = True
            if self.move_applies(m.exchange) and m.move_pct is None:
                e.reason = "price movement not measured yet" + (f" ({m.move_error})" if m.move_error else "")
            elif self.too_still(m):
                e.reason = (f"still price: it moved {m.move_pct:.2f}% a minute over the last "
                            f"{mm.price_move_window_minutes} min (needs {mm.min_price_move_pct}%)")
            elif mm.max_exit_drop_pct > 0 and e.exit_drop_pct > mm.max_exit_drop_pct:
                e.reason = (f"bid side too thin: selling one order into it now would drop "
                            f"{e.exit_drop_pct:.2f}% (limit {mm.max_exit_drop_pct}%)")
            elif m.activity is None:
                e.reason = "trade activity not measured yet"
            elif m.activity < mm.min_trades_per_minute:
                e.reason = f"quiet: {m.activity:.2f} trades/min"
            elif m.buyer_share is not None and m.buyer_share < mm.min_buyer_share_pct:
                e.reason = f"sellers dominate: buyers started {m.buyer_share:.0f}% of the trades"
            else:
                e.eligible = True
                e.score = (e.captured_pct - fees_pct + learned) * m.activity
        return e

    def _ranked(self, ex: str, books: dict[tuple[str, str], Quote]) -> list[Market]:
        """Eligible markets of one exchange, best score first."""
        scored = []
        for c in self.s.coins:
            m = self.markets[(ex, c)]
            e = self.evaluate(m, books.get(m.key))
            if e.eligible:
                scored.append((e.score, m))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [m for _, m in scored]

    def priority_symbols(self, ex: str) -> tuple[str, ...]:
        """Coins of `ex` that must have a fresh book this tick: quoted or holding coin."""
        return tuple(m.symbol for (e, _), m in self.markets.items()
                     if e == ex and (m.bid or m.ask or m.inv_qty > 0))

    def trade_requests(self, books: dict[tuple[str, str], Quote], now: datetime) -> dict[str, list[str]]:
        """Per exchange, the coins whose recent trades to fetch this tick, most needed first:
        markets with quotes out or coin held, then the best new candidates, then one market whose
        trade activity is unknown or oldest (so every market gets measured in turn)."""
        self._fade_all(now)     # first thing in a tick: also right after a restart, hours later
        out: dict[str, list[str]] = {}
        for ex in self.exchanges:
            first = list(self.priority_symbols(ex))
            slots = max(0, self.s.max_quoted(ex) - sum(1 for c in first if self.markets[(ex, c)].bid))
            cands = [m.symbol for m in self._ranked(ex, books)
                     if m.symbol not in first and not self._cooling(m, now)][:slots]
            scan = [m for c in self.s.coins
                    if (m := self.markets[(ex, c)]).symbol not in first + cands and m.key in books
                    and not self._cooling(m, now)
                    and self.evaluate(m, books[m.key]).gap_ok and not self.too_still(m)]
            scan.sort(key=lambda m: (m.activity_at is not None, m.activity_at or now))
            out[ex] = first + cands + [m.symbol for m in scan[:1]]
        return out

    def _measure_activity(self, m: Market, trades: list[Trade], now: datetime, mid: Decimal | None) -> None:
        """Trades per minute, and the share of them started by a buyer, from the market's own list."""
        window = timedelta(minutes=self.s.mm.activity_window_minutes)
        times = [t.ts for t in trades if t.ts is not None]
        start = now - window
        if len(trades) >= FULL_LIST and times and min(times) > start:
            start = min(times)                      # the list is cut short: rate over what it covers
        minutes = max(Decimal(1), Decimal(str((now - start).total_seconds())) / 60)
        count = sum(1 for t in times if t >= start)
        m.activity = Decimal(count) / minutes
        m.activity_at = now
        buys, sells = buyer_seller_counts(trades, mid, start)
        m.buyer_share = Decimal(buys) / (buys + sells) * HUNDRED if buys + sells >= FLOW_MIN_TRADES else None

    # ------------------------------------------------------------------ tick
    async def on_tick(self, books: dict[tuple[str, str], Quote], trades: dict[tuple[str, str], list[Trade]],
                      now: datetime, errors: dict[tuple[str, str], str] | None = None) -> list[dict]:
        """`books`: fresh quotes only. `trades`: recent trades fetched this tick (missing = not
        fetched). `errors`: markets whose trades call failed. Returns fill events."""
        errors = errors or {}
        events: list[dict] = []
        self.new_trades = []
        mm = self.s.mm
        self._fade_all(now)

        for m in self.markets.values():
            q = books.get(m.key)
            got = trades.get(m.key)
            m.trades_error = errors.get(m.key)
            if q is not None:
                self._note_bid(m, q.bid, now)
            new: list[Trade] = []
            if got is not None:
                first_fetch = not m.seen
                new = m.remember(got)
                if not first_fetch:
                    self.new_trades.extend(new)
                self._measure_activity(m, got, now, q.mid if q is not None else None)
            # 1. fills of the quotes placed last tick (placed only right after a trades fetch)
            if m.bid is not None:
                o = m.bid
                traded = sum((t.qty for t in new if t.price <= o.price), ZERO)
                qty = o.qty if (q is not None and q.ask <= o.price) else min(o.qty, traded)
                if qty > 0 and qty * o.price >= mm.min_buy_tmn:     # smaller trades buy nothing
                    events.append(await self._fill(m, "buy", o.price, qty, "maker", "quote", now))
            if m.ask is not None:
                o = m.ask
                traded = sum((t.qty for t in new if t.price >= o.price), ZERO)
                qty = o.qty if (q is not None and q.bid >= o.price) else min(o.qty, traded)
                qty = min(qty, m.inv_qty)
                if qty > 0:
                    events.append(await self._fill(m, "sell", o.price, qty, "maker", o.reason, now))
                    if o.reason != "quote":     # sold below break-even after the hold limit
                        self._start_cooldown(m, o.reason, now)
            m.bid = m.ask = None
            m.synced = got is not None

            # mark the inventory at what selling it now would bring (walking the bids, taker fee)
            if q is not None:
                m.book = {"bid": q.bid, "ask": q.ask, "ts": q.ts}
                m.stale = False
                if m.inv_qty > 0:
                    m.mark_price = fill_for_qty(q.bid_levels, m.inv_qty, q.bid)
                    m.mark_value = m.mark_price * m.inv_qty * (1 - self.s.taker_fee(m.exchange))
                    m.marked_at = now
            elif m.inv_qty > 0:
                m.stale = True                      # keep the last mark price; no decisions on it
                if m.mark_price is not None:        # but value what is held now (a fill may have changed it)
                    m.mark_value = m.mark_price * m.inv_qty * (1 - self.s.taker_fee(m.exchange))

            # 2. inventory risk: sell at market
            # (the soft stop sells nothing here: it lets the ask go below break-even, in _quote)
            if m.inv_qty <= 0 or (q is not None and self.leftover(m, q.bid)):
                m.stop_ticks = m.hard_ticks = 0     # nothing held, or a leftover too small to sell
            elif q is not None:     # no decision on a stale book: the counts neither grow nor reset
                held = now - m.inv_since if m.inv_since else timedelta(0)
                m.stop_ticks = m.stop_ticks + 1 if self._loss_reached(m, mm.stop_loss_pct) else 0
                m.hard_ticks = m.hard_ticks + 1 if self._loss_reached(m, mm.hard_stop_loss_pct) else 0
                reason = None
                if held >= timedelta(minutes=mm.inventory_hard_exit_minutes):
                    reason = "timeout"
                elif m.hard_ticks >= mm.stop_loss_confirm_ticks:
                    reason = "stop_loss"
                if reason:
                    events.append(await self._fill(m, "sell", m.mark_price, m.inv_qty, "taker", reason, now))
                    m.mark_value = m.mark_price = None
                    m.stop_ticks = m.hard_ticks = 0
                    self._start_cooldown(m, reason, now)

        # 3. quote again. The quoting slots go to the best markets that can quote this tick (trades
        # fetched), and every bid placed reserves its USDT, so bids filling together can't overdraw.
        for ex in self.exchanges:
            able = [m for m in self._ranked(ex, books) if m.synced and not self._cooling(m, now)]
            selected = {m.symbol for m in able[: self.s.max_quoted(ex)]}
            free = self.cash.get(ex, ZERO)
            for c in self.s.coins:
                m = self.markets[(ex, c)]
                free -= self._quote(m, books.get(m.key), m.symbol in selected, now, free)

        await self._snapshot(now)
        return events

    def min_sell(self, m: Market) -> Decimal | None:
        """The smallest sell order in this market: the exchange's own smallest order, or our own
        `min_sell_tmn` where that is set and larger. None = no minimum known."""
        r = self.rules.get(m.key)
        low = r.min_order if r is not None else None
        own = self.s.mm.min_sell_tmn
        return own if own > 0 and (low is None or own > low) else low

    def leftover(self, m: Market, price: Decimal | None) -> bool:
        """Coin held that is worth less than the smallest sell order at `price` (the exchange
        would refuse an order under its own minimum; ours may be set higher). It is not sold on
        its own (no ask, no sale at market, no hold limit, no stop): it waits, and is sold
        together with the market's next buy."""
        low = self.min_sell(m)
        return bool(m.inv_qty > 0 and price is not None and low is not None and m.inv_qty * price < low)

    @staticmethod
    def _loss_reached(m: Market, pct: Decimal) -> bool:
        """Selling everything held at market now would lose at least `pct` % of its cost."""
        return m.unrealized is not None and m.unrealized <= -(m.inv_cost * pct / HUNDRED)

    def _start_cooldown(self, m: Market, reason: str, ts: datetime) -> None:
        minutes = self.s.mm.reentry_cooldown_minutes
        if minutes > 0:
            m.cooldown_until, m.cooldown_reason = ts + timedelta(minutes=minutes), reason

    @staticmethod
    def _cooling(m: Market, now: datetime) -> bool:
        return m.cooldown_until is not None and now < m.cooldown_until

    def break_even(self, m: Market, step: Decimal) -> Decimal:
        """Lowest ask whose proceeds after the maker fee cover the coin's cost and its buy fees,
        rounded up to the price step."""
        p = (m.inv_cost + m.inv_fees) / (m.inv_qty * (1 - self.s.maker_fee(m.exchange)))
        return (p / step).to_integral_value(ROUND_CEILING) * step

    def _quote(self, m: Market, q: Quote | None, selected: bool, now: datetime, free: Decimal) -> Decimal:
        """Place this tick's quotes on one market. `free`: USDT of its exchange not yet reserved
        by other bids this tick. Returns the USDT this market's bid reserves (0 without a bid)."""
        mm = self.s.mm
        e = self.evaluate(m, q)
        if q is None:
            m.status = "holding: no fresh book" if m.inv_qty > 0 else e.reason
            return ZERO
        if not m.synced:   # no trades call this tick: a quote's fills couldn't be told apart
            if m.trades_error:
                m.status = f"trades call failed: {m.trades_error}"
            elif m.inv_qty > 0:
                m.status = "holding: no trades call this tick (request budget)"
            else:
                m.status = e.reason if not e.eligible else "eligible, not in the top markets"
            return ZERO
        notes = []
        reserved = ZERO
        pull_bid = mm.imbalance_pull > 0 and e.imbalance is not None and e.imbalance <= -mm.imbalance_pull
        rule = self.rules.get(m.key)
        left = self.leftover(m, q.bid)      # too small to sell on its own: no ask, and no hold limit
        # held past the hold limit: sell out, buy no more
        exiting = (m.inv_qty > 0 and not left and m.inv_since is not None
                   and now - m.inv_since >= timedelta(minutes=mm.inventory_max_hold_minutes))
        # bid
        if e.eligible and self._cooling(m, now):
            notes.append(f"no bid until {m.cooldown_until:%H:%M:%S} UTC (cooldown after {m.cooldown_reason})")
        elif exiting:
            pass
        elif m.stop_ticks > 0:      # at the soft stop (confirmed or not yet): buy no more
            pass
        elif selected and e.eligible:
            room = mm.max_inventory_tmn - m.inv_cost
            spend = fits = min(mm.order_size_tmn, room)
            qty = spend / e.our_bid
            if rule is not None and rule.qty_step is not None:
                # the exchange takes whole quantity steps only (0.01 GRAM): round down to one
                qty = (qty / rule.qty_step).to_integral_value(ROUND_FLOOR) * rule.qty_step
                spend = qty * e.our_bid
            cost = spend * (1 + self.s.maker_fee(m.exchange))
            if pull_bid:
                notes.append("bid pulled: sellers heavy")
            elif rule is None and m.exchange in self.rule_exchanges:
                notes.append("no bid: the exchange's order rules for this market are not known yet")
            elif fits > 0 and qty <= 0:
                notes.append("no bid: one quantity step costs more than the order")
            elif spend < mm.order_size_tmn / 2 or spend < mm.min_buy_tmn:
                notes.append("inventory full")
            elif rule is not None and rule.min_order is not None and spend < rule.min_order:
                notes.append(f"no bid: under the exchange's smallest order ({rule.min_order.normalize():f} {self.s.currency})")
            elif free < cost:
                notes.append(f"no free {self.s.currency}")
            else:
                m.bid = Order("buy", e.our_bid, qty, now)
                reserved = cost
        # ask: sell what we hold, one step inside the best ask (join it when there's no room), but
        # never below break-even: a resting quote doesn't lock in a loss. Past the hold limit, or
        # while the loss is at the soft stop, it may: selling as a maker near the best ask loses
        # far less than crossing the gap at the taker fee, which is left to the hard limit and
        # the hard stop.
        if left:
            low = self.min_sell(m)
            whose = "the exchange's smallest order" if rule is not None and rule.min_order == low else "the smallest sell"
            notes.append(f"leftover under {whose} ({low.normalize():f} {self.s.currency}): "
                         "sold with this market's next buy")
        elif m.inv_qty > 0:
            price = e.our_ask if e.our_ask is not None and e.our_ask > q.bid else q.ask
            floor = self.break_even(m, price_step(q))
            reason = "quote"
            soft = m.stop_ticks >= mm.stop_loss_confirm_ticks      # confirmed, and not sold at market
            if price < floor and soft:
                reason = "stop_loss"
                notes.append(f"soft stop: ask below break-even (sold at market at a {mm.hard_stop_loss_pct}% loss)")
            elif price < floor and exiting:
                reason = "timeout"
                notes.append(f"held over {mm.inventory_max_hold_minutes} min: ask below break-even")
            elif price < floor:
                price = floor
                notes.append("ask held at break-even")
            elif exiting:
                notes.append(f"held over {mm.inventory_max_hold_minutes} min: no new bid")
            if 0 < m.stop_ticks < mm.stop_loss_confirm_ticks:
                notes.append(f"at the {'soft stop' if mm.hard_stop_loss_pct > mm.stop_loss_pct else 'stop loss'}, "
                             f"tick {m.stop_ticks} of {mm.stop_loss_confirm_ticks}"
                             + ("" if mm.hard_stop_loss_pct > mm.stop_loss_pct else ": sold at market if it stays there"))
            elif soft and reason == "quote":
                notes.append("at the soft stop")
            # always out, also with buyers heavy: waiting for a better price keeps the coin, and
            # coin that isn't sold is what the forced exits lose money on
            size = m.inv_qty
            if m.inv_qty * price > mm.order_size_tmn * Decimal("1.5"):
                size = mm.order_size_tmn / price
                if rule is not None and rule.qty_step is not None:
                    size = (size / rule.qty_step).to_integral_value(ROUND_FLOOR) * rule.qty_step or m.inv_qty
            m.ask = Order("sell", price, size, now, reason)
        if m.bid and m.ask:
            m.status = "quoting both sides"
        elif m.bid:
            m.status = "bidding"
        elif m.ask:
            m.status = "selling inventory"
        elif notes:
            m.status = "; ".join(notes)
        elif e.eligible:
            m.status = "eligible, not in the top markets"
        else:
            m.status = e.reason
        if notes and (m.bid or m.ask):
            m.status += " (" + "; ".join(notes) + ")"
        return reserved

    # ------------------------------------------------------------------ totals and views
    def inventory_value(self) -> Decimal:
        return sum((m.mark_value if m.mark_value is not None else m.inv_cost
                    for m in self.markets.values() if m.inv_qty > 0), ZERO)

    def totals(self, now: datetime) -> dict:
        unrealized = sum((m.unrealized or ZERO for m in self.markets.values()), ZERO)
        inv_cost = sum((m.inv_cost for m in self.markets.values()), ZERO)
        cash = sum(self.cash.values(), ZERO)
        equity = cash + self.inventory_value()
        days = None
        if self.first_fill_at is not None:
            days = max(Decimal("0.0417"), Decimal(str((now - self.first_fill_at).total_seconds() / 86400)))
        return {
            "starting_capital": self.starting_capital,
            "equity": equity,
            "cash": cash,
            "realized_pnl": self.realized,
            "unrealized_pnl": unrealized,
            "fees_paid": self.fees_paid,
            "inventory_cost": inv_cost,
            "inventory_value": self.inventory_value(),
            "fills": self.fill_count,
            "maker_share_pct": (Decimal(self.maker_fills) / self.fill_count * HUNDRED) if self.fill_count else None,
            "sells": self.sell_count,
            "win_rate_pct": (Decimal(self.winning_sells) / self.sell_count * HUNDRED) if self.sell_count else None,
            "fills_per_day": (Decimal(self.fill_count) / days) if days else None,
            "quoting": sum(1 for m in self.markets.values() if m.bid or m.ask),
        }

    def exchange_balances(self) -> dict[str, dict]:
        out = {}
        for ex in self.exchanges:
            ms = [m for m in self.markets.values() if m.exchange == ex]
            value = sum((m.mark_value if m.mark_value is not None else m.inv_cost for m in ms if m.inv_qty > 0), ZERO)
            out[ex] = {
                "allocation": self.s.capital_for(ex),
                "edge_pct": self.edge_pct(ex),      # the edge its markets need now (adaptive)
                **self._rules_view(ex),
                "cash": self.cash.get(ex, ZERO),
                "inventory_cost": sum((m.inv_cost for m in ms), ZERO),
                "inventory_value": value,
                "equity": self.cash.get(ex, ZERO) + value,
                "realized": sum((m.realized_tmn for m in ms), ZERO),
                "fees": sum((m.fees_tmn for m in ms), ZERO),
                "fills": sum(m.fills for m in ms),
            }
        return out

    def _rules_view(self, ex: str) -> dict:
        """The exchange's own order rules as the pages show them: its smallest order (one number
        when every market has the same), and how many of its markets have a known rule."""
        known = [self.rules[(ex, c)] for c in self.s.coins if (ex, c) in self.rules]
        lows = {r.min_order for r in known if r.min_order is not None}
        return {"order_rules": ex in self.rule_exchanges, "rules_known": len(known),
                "min_order": lows.pop() if len(lows) == 1 else None,
                "min_order_varies": len(lows) > 1}

    def markets_view(self, books: dict[tuple[str, str], Quote]) -> list[dict]:
        rows = []
        for m in self.markets.values():
            if m.exchange not in self.exchanges or m.symbol not in self.s.coins:
                continue
            e = self.evaluate(m, books.get(m.key))
            rows.append({
                "exchange": m.exchange, "symbol": m.symbol,
                "bid": m.book["bid"] if m.book else None, "ask": m.book["ask"] if m.book else None,
                "fresh": m.key in books,
                "spread_pct": e.spread_pct, "captured_pct": e.captured_pct, "required_pct": e.required_pct,
                "imbalance": e.imbalance, "activity": m.activity, "activity_at": m.activity_at,
                "buyer_share_pct": m.buyer_share,
                "move_pct": m.move_pct, "move_at": m.move_at,
                "learned_pct": e.learned_pct, "learned_trips": m.mem_trips,
                "exit_drop_pct": e.exit_drop_pct, "off": e.off,
                "qty_step": rule.qty_step if (rule := self.rules.get(m.key)) else None,
                "min_order": rule.min_order if rule else None,
                "eligible": e.eligible, "score": e.score,
                "our_bid": m.bid.price if m.bid else None, "our_bid_qty": m.bid.qty if m.bid else None,
                "our_ask": m.ask.price if m.ask else None, "our_ask_qty": m.ask.qty if m.ask else None,
                "inv_qty": m.inv_qty, "inv_cost": m.inv_cost, "status": m.status,
                "fills": m.fills, "realized": m.realized_tmn,
            })
        return rows

    def inventory_view(self, now: datetime) -> list[dict]:
        out = []
        for m in self.markets.values():
            if m.inv_qty <= 0:
                continue
            u = m.unrealized
            out.append({
                "exchange": m.exchange, "symbol": m.symbol, "qty": m.inv_qty, "cost": m.inv_cost,
                "avg_price": m.inv_cost / m.inv_qty, "buy_fees": m.inv_fees,
                "mark_price": m.mark_price, "mark_value": m.mark_value, "unrealized": u,
                "unrealized_pct": (u / m.inv_cost * HUNDRED) if u is not None and m.inv_cost > 0 else None,
                "since": m.inv_since, "held_seconds": (now - m.inv_since).total_seconds() if m.inv_since else None,
                "stale": m.stale, "ask": m.ask.price if m.ask else None, "status": m.status,
            })
        return out

    async def _snapshot(self, now: datetime) -> None:
        t = self.totals(now)
        try:
            await self.store.insert_snapshot(now, t["equity"], t["realized_pnl"], t["unrealized_pnl"],
                                             t["fees_paid"], t["inventory_cost"])
        except Exception as exc:
            log.warning("Equity snapshot not saved: %s", exc)
