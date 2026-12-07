from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.opportunities import Opportunity, expected_gross_pct, round_trip_fee_pct, target_exit_price
from app.paper import MemoryStore, PaperEngine, liquidation_price, mark_position
from app.pricing import MarketView

from .conftest import T0, q

FEE = D("0.0025")


def test_liquidation_price():
    assert liquidation_price("long", D("1000"), D("10"), D("0.005")) == D("905")
    assert liquidation_price("short", D("1000"), D("10"), D("0.005")) == D("1095")


def test_mark_position_long_at_bid_short_at_ask():
    m = mark_position("long", D("50000"), D("1000"), D("1010"), FEE)
    assert m.price_pnl == D("500000") and m.close_fee == D("126250") and m.unrealized == D("373750")
    m = mark_position("short", D("50000"), D("1000"), D("990"), FEE)
    assert m.price_pnl == D("500000") and m.close_fee == D("123750")


# ---------------------------------------------------------------- engine

def view_at(ts, bid, ask, coin="BTC", ex="nobitex", depth="1000000", extra=None):
    local = {coin: {ex: q(ex, coin, bid, ask, ts=ts, depth=depth)}}
    for (c, e), (b, a) in (extra or {}).items():
        local.setdefault(c, {})[e] = q(e, c, b, a, ts=ts, depth=depth)
    return MarketView(now=ts, local=local)


def sig(view, fair, side=None, baseline="0", lead="1", coin="BTC", ex="nobitex", fee=FEE):
    """A follower signal consistent with the view, as compute_opportunities would build it."""
    qt = view.local[coin][ex]
    fair, base = D(fair), D(baseline)
    prem = (qt.mid - fair) / fair * 100
    dev = prem - base
    side = side or ("long" if dev < 0 else "short")
    entry = qt.ask if side == "long" else qt.bid
    gross = expected_gross_pct(side, entry, target_exit_price(side, qt, fair, base))
    feep = round_trip_fee_pct(fee)
    return Opportunity(symbol=coin, exchange=ex, side=side, bid=qt.bid, ask=qt.ask, fair=fair, premium_pct=prem,
                       baseline_pct=base, deviation_pct=dev, lead_move_pct=D(lead) if lead is not None else None,
                       fee_pct=feep, expected_gross_pct=gross, expected_net_pct=gross - feep, samples=100)


@pytest.fixture
def engine(settings):
    return PaperEngine(settings, MemoryStore(), settings.local_exchanges)


async def open_long(engine, t=T0):
    # leader +1%: fair 1010, nobitex still at 999 / 1000 -> expected net ~0.45%
    v = view_at(t, "999", "1000")
    return await engine.on_tick(v, [sig(v, "1010")])


async def test_opens_long_on_the_lagging_exchange(engine):
    events = await open_long(engine)
    assert [e.kind for e in events] == ["opened"]
    pos = next(iter(engine.open.values()))
    assert (pos.exchange, pos.side) == ("nobitex", "long")
    assert pos.qty == D("50000")                              # 5M margin x 10 = 50M notional / ask 1000
    assert pos.entry_price == D("1000") and pos.notional_tmn == D("50000000")
    assert pos.open_fee == D("125000")                        # 50M x 0.25%
    assert pos.liq_price == D("905")
    assert pos.entry_expected_net_pct > D("0.3")
    t = engine.totals(T0)
    assert t["fees_paid"] == D("125000") and t["used_margin"] == D("5000000")
    assert t["realized_pnl"] == D("-125000")                  # the open fee is already paid


async def test_opens_short_when_the_leader_drops(engine):
    v = view_at(T0, "1000", "1001")
    o = sig(v, "990", lead="-1")
    assert o.side == "short"
    await engine.on_tick(v, [o])
    pos = next(iter(engine.open.values()))
    assert pos.side == "short" and pos.entry_price == D("1000")     # sold at the bid
    assert pos.liq_price == D("1095")
    assert pos.mark_price == D("1001")                              # marked at the ask


@pytest.mark.parametrize("lead, fair, reason", [
    ("0.3", "1010", "leader move below entry"),
    ("-1", "1010", "leader moved the other way"),     # local below fair, but the leader went down
    (None, "1010", "leader history warming up"),
    ("1", "1003", "expected net below entry"),        # lag too small to pay 0.5% fees + the bid/ask gap
])
async def test_signal_conditions(engine, lead, fair, reason):
    v = view_at(T0, "999", "1000")
    o = sig(v, fair, lead=lead)
    await engine.on_tick(v, [o])
    assert not engine.open and o.blocked == reason


async def test_baseline_warming_up_blocks(engine):
    v = view_at(T0, "999", "1000")
    o = sig(v, "1010")
    o.side, o.samples = None, 2
    await engine.on_tick(v, [o])
    assert o.blocked == "baseline warming up (2/3)"


async def test_take_profit_when_caught_up_and_profitable(engine):
    await open_long(engine)
    t = T0 + timedelta(minutes=2)
    v = view_at(t, "1010", "1011")
    events = await engine.on_tick(v, [sig(v, "1010", lead="0")])    # mid 1010.5 >= fair: caught up
    assert [e.kind for e in events] == ["closed"]
    closed = events[0].position
    assert closed["close_reason"] == "take_profit"
    close_fee = D("50000") * D("1010") * FEE                        # 126,250
    expected = D("50000") * D("10") - close_fee - D("125000")       # 248,750
    assert closed["pnl_tmn"] == expected and closed["fees_tmn"] == D("125000") + close_fee
    totals = engine.totals(t)
    assert totals["realized_pnl"] == expected and totals["unrealized_pnl"] == 0
    assert totals["equity"] == D("100000000") + expected and totals["win_rate_pct"] == 100
    assert engine.exchange_balances()["nobitex"]["balance"] == D("25000000") + expected


async def test_take_profit_needs_profit_after_all_fees(engine):
    await open_long(engine)
    v = view_at(T0 + timedelta(minutes=1), "1003", "1004")          # caught up, but +150k < 125k + 125k fees
    events = await engine.on_tick(v, [sig(v, "1003.5", lead="0")])
    pos = next(iter(engine.open.values()))
    assert pos._mark.unrealized > 0 > pos._mark.unrealized - pos.open_fee
    assert events == [] and engine.open


async def test_stop_loss(engine):
    await open_long(engine)
    v = view_at(T0 + timedelta(minutes=1), "980", "981")             # -1M price loss + close fee >= 20% of 5M
    events = await engine.on_tick(v, [sig(v, "1000", lead="-2")])
    assert events[0].position["close_reason"] == "stop_loss"
    assert events[0].position["pnl_tmn"] <= D("-1000000")


async def test_liquidation_loses_the_margin(engine):
    await open_long(engine)
    v = view_at(T0 + timedelta(seconds=20), "900", "901")            # below the 905 liquidation price
    events = await engine.on_tick(v, [sig(v, "900", lead="-5")])
    closed = events[0].position
    assert closed["close_reason"] == "liquidated"
    assert closed["pnl_tmn"] == -D("5000000") - D("125000") and closed["close_fee"] == 0


async def test_timeout_and_cooldown(engine):
    await open_long(engine)
    v = view_at(T0 + timedelta(minutes=5), "1000", "1001")
    events = await engine.on_tick(v, [sig(v, "1010", lead="0")])    # still lagging after 5 min
    assert events[0].position["close_reason"] == "timeout"
    v = view_at(T0 + timedelta(minutes=6), "999", "1000")
    o = sig(v, "1010")
    await engine.on_tick(v, [o])
    assert not engine.open and o.blocked == "cooldown"
    await open_long(engine, T0 + timedelta(minutes=10, seconds=10))
    assert len(engine.open) == 1


async def test_stale_quote_keeps_mark_and_skips_decisions(engine):
    await open_long(engine)
    pos = next(iter(engine.open.values()))
    await engine.on_tick(MarketView(now=T0 + timedelta(minutes=200)), [])
    assert pos.stale and pos.id in engine.open and pos.mark_price == D("999")


async def test_one_position_per_coin(engine):
    v = view_at(T0, "999", "1000", extra={("BTC", "wallex"): ("998", "999")})
    best = sig(v, "1010", ex="wallex")
    other = sig(v, "1010")
    assert best.expected_net_pct > other.expected_net_pct
    await engine.on_tick(v, [best, other])                          # sorted best first, as computed
    assert len(engine.open) == 1 and next(iter(engine.open.values())).exchange == "wallex"
    assert other.blocked == "BTC already open on wallex"


async def test_blocks(engine, settings):
    v = view_at(T0, "999", "1000", depth="10")
    o = sig(v, "1010")
    await engine.on_tick(v, [o])
    assert o.blocked == "nobitex ask depth too thin"
    v = view_at(T0, "1000", "1001", coin="ETH", ex="bitpin")      # bitpin can't short ETH (margin_short: [BTC])
    o = sig(v, "990", lead="-1", coin="ETH", ex="bitpin", fee=D("0.002"))
    await engine.on_tick(v, [o])
    assert o.blocked == "bitpin has no short for ETH"
    v = view_at(T0, "985", "1000")                                  # 1.52% wide book
    o = sig(v, "1030")
    assert engine.block_reason(o, v) == "nobitex book too wide (1.52%)"
    assert not engine.open


async def test_confirm_ticks_must_be_consecutive_on_the_same_side(settings):
    s = replace(settings, strategy=replace(settings.strategy, entry_confirm_ticks=2))
    eng = PaperEngine(s, MemoryStore(), s.local_exchanges)
    v = view_at(T0, "999", "1000")
    o = sig(v, "1010")
    await eng.on_tick(v, [o])
    assert o.blocked == "confirming 1/2"
    await eng.on_tick(view_at(T0 + timedelta(seconds=10), "999", "1000"), [])   # quote stale: starts over
    v = view_at(T0 + timedelta(seconds=20), "999", "1000")
    o = sig(v, "1010")
    await eng.on_tick(v, [o])
    assert o.blocked == "confirming 1/2"
    v = view_at(T0 + timedelta(seconds=30), "999", "1000")
    await eng.on_tick(v, [sig(v, "1010")])
    assert len(eng.open) == 1


async def test_restore_from_store(settings):
    store = MemoryStore()
    e1 = PaperEngine(settings, store, settings.local_exchanges)
    await open_long(e1)
    v = view_at(T0 + timedelta(minutes=2), "1010", "1011")
    await e1.on_tick(v, [sig(v, "1010", lead="0")])                 # take profit
    await open_long(e1, T0 + timedelta(minutes=10))
    e2 = PaperEngine(settings, store, settings.local_exchanges)
    await e2.restore()
    assert e2.closed_count == 1 and len(e2.open) == 1
    assert e2.realized_closed == e1.realized_closed and e2.ex_realized == e1.ex_realized
    assert e2.cooldown_until == e1.cooldown_until


async def test_reset_clears_everything(engine):
    await open_long(engine)
    v = view_at(T0 + timedelta(minutes=2), "1010", "1011")
    await engine.on_tick(v, [sig(v, "1010", lead="0")])
    await open_long(engine, T0 + timedelta(minutes=20))
    assert engine.open and engine.closed_count == 1
    await engine.reset()
    t = engine.totals(T0 + timedelta(minutes=21))
    assert not engine.open and not engine.recent_closed and not engine.cooldown_until
    assert t["equity"] == D("100000000") and t["fees_paid"] == 0 and t["closed_positions"] == 0
    assert t["win_rate_pct"] is None and t["trades_per_day"] is None
    assert all(b["balance"] == b["allocation"] for b in engine.exchange_balances().values())
    assert not engine.store.positions and not engine.store.snapshots
    fresh = PaperEngine(engine.s, engine.store, engine.locals)
    await fresh.restore()
    assert not fresh.open and fresh.closed_count == 0
    events = await open_long(engine, T0 + timedelta(minutes=30))
    assert [e.kind for e in events] == ["opened"] and next(iter(engine.open)) == 1


# ---------------------------------------------------------------- order-book fills

def book(ex, coin, bids, asks, ts=T0):
    from app.adapters.base import quote_from_book
    return quote_from_book(exchange=ex, symbol=coin, quote_ccy="TMN", bids=bids, asks=asks, levels=5, ts=ts)


def test_fill_helpers_walk_the_book():
    from app.pricing import fill_for_notional, fill_for_qty
    levels = ((D("100"), D("1")), (D("110"), D("2")))
    assert fill_for_notional(levels, D("100")) == (D("100"), D("1"))
    px, qty = fill_for_notional(levels, D("320"))            # 1 @ 100 + 2 @ 110
    assert qty == D("3") and px == D("320") / D("3")
    assert fill_for_notional(levels, D("321")) is None        # more than the book holds
    assert fill_for_qty(levels, D("2"), D("100")) == D("105")
    assert fill_for_qty(levels, D("4"), D("100")) == (D("100") + D("220") + D("110")) / 4   # rest at worst level
    assert fill_for_qty((), D("4"), D("99")) == D("99")


def sol_view(ts, asks):
    return MarketView(now=ts, local={"SOL": {
        "wallex": book("wallex", "SOL", [("17600000", "1"), ("17590000", "50")], asks, ts)}})


async def test_entry_and_mark_use_book_fill_prices(engine):
    # 50M notional: 1 SOL @ 17,610,000 then the rest @ 17,650,000 -> average just under 17.65M
    v = sol_view(T0, [("17610000", "1"), ("17650000", "50")])
    o = sig(v, "17900000", coin="SOL", ex="wallex")
    await engine.on_tick(v, [o])
    pos = next(iter(engine.open.values()))
    assert D("17610000") < pos.entry_price < D("17650000")
    assert pos.qty * pos.entry_price == pytest.approx(D("50000000"))
    # closing sells ~2.83 SOL: 1 @ 17,600,000 and the rest @ 17,590,000
    assert D("17590000") < pos.mark_price < D("17600000")


async def test_tiny_best_level_is_not_traded(engine):
    # A tiny ask far below the rest of the book looks like a big lag at the best price,
    # but walking the book for 50M shows the real fill: no trade.
    v = sol_view(T0, [("17605000", "0.01"), ("17890000", "50")])
    o = sig(v, "17900000", coin="SOL", ex="wallex")
    assert o.expected_net_pct > D("0.3")
    await engine.on_tick(v, [o])
    assert not engine.open and o.blocked == "expected net at fill prices below entry"


def test_capital_per_exchange_gives_each_local_the_same_amount(tmp_path):
    from app.config import load_settings
    from .conftest import TEST_CONFIG
    p = tmp_path / "config.yaml"
    p.write_text(TEST_CONFIG.replace("starting_capital_tmn: 100000000",
                                     "capital_per_exchange_tmn: 100000000\n  starting_capital_tmn: 100000000"))
    s = load_settings(p)
    assert s.paper.starting_capital_tmn == D("400000000")             # 4 local exchanges x 100M
    assert all(s.capital_for(ex) == D("100000000") for ex in s.local_exchanges)


def test_capital_split_of_the_total_without_per_exchange(settings):
    assert settings.paper.starting_capital_tmn == D("100000000")
    assert settings.capital_for("nobitex") == D("25000000")


async def test_same_coin_on_several_exchanges_when_allowed(settings):
    from dataclasses import replace
    s = replace(settings, strategy=replace(settings.strategy, one_position_per_coin=False))
    engine = PaperEngine(s, MemoryStore(), s.local_exchanges)
    v = view_at(T0, "999", "1000", extra={("BTC", "wallex"): ("998", "999")})
    best, other = sig(v, "1010", ex="wallex"), sig(v, "1010")
    await engine.on_tick(v, [best, other])
    assert sorted(p.exchange for p in engine.open.values()) == ["nobitex", "wallex"]
    again = sig(v, "1010", ex="wallex")                              # but never twice on one exchange
    await engine.on_tick(v, [again])
    assert len(engine.open) == 2 and again.blocked == "BTC already open on wallex"


async def test_failed_save_does_not_open_and_says_why(settings):
    class BrokenStore(MemoryStore):
        async def insert_position(self, pos):
            raise RuntimeError("db down")
    engine = PaperEngine(settings, BrokenStore(), settings.local_exchanges)
    v = view_at(T0, "999", "1000")
    o = sig(v, "1010")
    await engine.on_tick(v, [o])
    assert not engine.open and o.blocked == "could not save the position (database error)"


# ---------------------------------------------------------------- leader reversal / per-exchange timeout

def with_leader(view, *mids, coin="BTC"):
    """Add international quotes (USDT) whose median mid is the middle one of `mids`."""
    view.intl[coin] = {ex: q(ex, coin, m, m, ts=view.now, ccy="USDT") for ex, m in zip(("binance", "okx", "bybit"), mids)}
    return view


def reversal_engine(settings, pct="50"):
    st = replace(settings.strategy, leader_reversal_exit_pct=D(pct))
    return PaperEngine(replace(settings, strategy=st), MemoryStore(), settings.local_exchanges)


async def test_leader_reversal_closes_a_long(settings):
    engine = reversal_engine(settings)
    v = with_leader(view_at(T0, "999", "1000"), "100", "100", "100")
    await engine.on_tick(v, [sig(v, "1010", lead="1")])                       # opened on a +1% leader move
    pos = next(iter(engine.open.values()))
    assert pos.entry_leader_price == D("100")
    v = with_leader(view_at(T0 + timedelta(seconds=10), "999", "1000"), "99.6", "99.6", "99.6")
    assert not await engine.on_tick(v, [sig(v, "1006", lead="-0.4")])          # gave back 0.4% < half: hold
    v = with_leader(view_at(T0 + timedelta(seconds=20), "999", "1000"), "99.5", "99.4", "99.9")
    events = await engine.on_tick(v, [sig(v, "1005", lead="-0.5")])            # median 99.5: -0.5% = half
    assert events[0].position["close_reason"] == "leader_reversal" and not engine.open


async def test_leader_reversal_closes_a_short(settings):
    engine = reversal_engine(settings)
    v = with_leader(view_at(T0, "1000", "1001"), "100", "100", "100")
    await engine.on_tick(v, [sig(v, "990", lead="-1")])
    v = with_leader(view_at(T0 + timedelta(seconds=10), "1000", "1001"), "100.6", "100.6", "100.6")
    events = await engine.on_tick(v, [sig(v, "996", lead="0.6")])               # +0.6% against a -1% entry
    assert events[0].position["close_reason"] == "leader_reversal"


async def test_leader_reversal_off_or_without_data_holds(settings):
    engine = reversal_engine(settings, "0")                                     # disabled
    v = with_leader(view_at(T0, "999", "1000"), "100", "100", "100")
    await engine.on_tick(v, [sig(v, "1010", lead="1")])
    v = with_leader(view_at(T0 + timedelta(seconds=10), "999", "1000"), "98", "98", "98")
    assert not await engine.on_tick(v, [sig(v, "990", lead="-2")])
    engine = reversal_engine(settings)
    await engine.on_tick(view_at(T0, "999", "1000"), [sig(view_at(T0, "999", "1000"), "1010")])
    pos = next(iter(engine.open.values()))
    assert pos.entry_leader_price is None                                       # no international price
    assert not await engine.on_tick(v, [sig(v, "990", lead="-2")])              # restored/old position: no decision
    v = view_at(T0 + timedelta(seconds=20), "999", "1000")                      # leader not fresh now
    pos.entry_leader_price = D("100")
    assert not await engine.on_tick(v, [sig(v, "990", lead=None)])


async def test_leader_moving_our_way_does_not_close(settings):
    engine = reversal_engine(settings)
    v = with_leader(view_at(T0, "999", "1000"), "100", "100", "100")
    await engine.on_tick(v, [sig(v, "1010", lead="1")])
    v = with_leader(view_at(T0 + timedelta(seconds=10), "999", "1000"), "101", "101", "101")
    assert not await engine.on_tick(v, [sig(v, "1020", lead="1")]) and engine.open


async def test_max_hold_per_exchange(tmp_path):
    from app.config import load_settings
    from .conftest import TEST_CONFIG
    p = tmp_path / "config.yaml"
    p.write_text(TEST_CONFIG.replace('bitpin:  {fees: {maker: 0.002, taker: 0.0020},',
                                     'bitpin:  {max_hold_minutes: 1, fees: {maker: 0.002, taker: 0.0020},')
                            .replace("depth_levels: 5", "depth_levels: 5\n  leader_reversal_exit_pct: 50"))
    s = load_settings(p)
    assert s.exchange("bitpin").max_hold_minutes == 1.0 and s.exchange("nobitex").max_hold_minutes is None
    assert s.strategy.leader_reversal_exit_pct == D("50")
    engine = PaperEngine(s, MemoryStore(), s.local_exchanges)
    assert engine.max_hold_minutes("bitpin") == 1.0 and engine.max_hold_minutes("nobitex") == 5
    v = view_at(T0, "999", "1000", ex="bitpin", extra={("ETH", "nobitex"): ("999", "1000")})
    await engine.on_tick(v, [sig(v, "1010", ex="bitpin", fee=D("0.002")), sig(v, "1010", coin="ETH")])
    assert len(engine.open) == 2
    v = view_at(T0 + timedelta(seconds=50), "999", "1000", ex="bitpin", extra={("ETH", "nobitex"): ("999", "1000")})
    assert not await engine.on_tick(v, [])
    v = view_at(T0 + timedelta(minutes=1), "999", "1000", ex="bitpin", extra={("ETH", "nobitex"): ("999", "1000")})
    events = await engine.on_tick(v, [])
    assert [(e.position["exchange"], e.position["close_reason"]) for e in events] == [("bitpin", "timeout")]
    assert [p.exchange for p in engine.open.values()] == ["nobitex"]           # the default 5 min still runs
