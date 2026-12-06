from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.opportunities import Opportunity, round_trip_fee_pct
from app.paper import MemoryStore, PaperEngine, leg_sizes, liquidation_prices, mark_position
from app.pricing import MarketView

from .conftest import T0, q

FEE = D("0.0025")


def test_leg_sizes():
    s = leg_sizes(D("10000000"), D("10"), D("0.5"))
    assert (s.long_margin, s.short_margin) == (D("5000000"), D("5000000"))
    assert (s.long_notional, s.short_notional) == (D("50000000"), D("50000000"))


def test_liquidation_prices():
    long_liq, short_liq = liquidation_prices(D("1000"), D("1250"), D("10"), D("0.005"))
    assert long_liq == D("905")
    assert short_liq == D("1368.75")


def test_mark_position_closes_long_at_bid_short_at_ask():
    m = mark_position(D("50000"), D("40000"), D("1000"), D("1250"), D("1010"), D("1240"), FEE, FEE)
    assert m.long_pnl == D("500000")
    assert m.short_pnl == D("400000")
    assert m.close_fee_long == D("126250")
    assert m.close_fee_short == D("124000")
    assert m.unrealized == D("649750")


# ---------------------------------------------------------------- engine

def view_at(ts, a_bid, a_ask, b_bid, b_ask, coin="BTC", a="nobitex", b="wallex", depth="1000000"):
    return MarketView(now=ts, local={coin: {
        a: q(a, coin, a_bid, a_ask, ts=ts, depth=depth),
        b: q(b, coin, b_bid, b_ask, ts=ts, depth=depth),
    }})


def opp(view, z="3", mean="0", coin="BTC", a="nobitex", b="wallex"):
    qa, qb = view.local[coin][a], view.local[coin][b]
    gross = (qb.bid - qa.ask) / qa.ask * 100
    fee = round_trip_fee_pct(FEE, FEE)
    return Opportunity(symbol=coin, buy_exchange=a, sell_exchange=b, buy_ask=qa.ask, sell_bid=qb.bid,
                       gross_pct=gross, fee_pct=fee, net_pct=gross - fee, flagged=True,
                       zscore=D(z) if z is not None else None, mean_pct=D(mean), samples=100,
                       expected_net_pct=gross - max(D(mean), D("0")) - fee)


@pytest.fixture
def engine(settings):
    return PaperEngine(settings, MemoryStore(), settings.local_exchanges)


async def open_one(engine, t=T0):
    # long nobitex at ask 1000, short wallex at bid 1020 -> gross 2%, net 1%
    for i in range(2):
        v = view_at(t + timedelta(seconds=10 * i), "999", "1000", "1020", "1021")
        events = await engine.on_tick(v, [opp(v)])
    return events


async def test_needs_confirm_ticks_then_opens(engine):
    v = view_at(T0, "999", "1000", "1020", "1021")
    assert await engine.on_tick(v, [opp(v)]) == []
    assert not engine.open
    v = view_at(T0 + timedelta(seconds=10), "999", "1000", "1020", "1021")
    events = await engine.on_tick(v, [opp(v)])
    assert [e.kind for e in events] == ["opened"]
    pos = next(iter(engine.open.values()))
    assert pos.long_qty == D("50000")                       # 50M / 1000
    assert pos.short_qty == D("50000000") / D("1020")
    assert pos.open_fee_long == D("125000")                 # 50M x 0.25%
    assert pos.open_fee_short == D("125000")
    t = engine.totals(T0)
    assert t["fees_paid"] == D("250000")
    assert t["used_margin"] == D("10000000")
    assert t["realized_pnl"] == D("-250000")                # open fees are already paid


async def test_low_zscore_or_net_blocks_entry(engine):
    for i in range(3):
        v = view_at(T0 + timedelta(seconds=10 * i), "999", "1000", "1020", "1021")
        await engine.on_tick(v, [opp(v, z="1.5")])
    assert not engine.open
    for i in range(3):
        v = view_at(T0 + timedelta(seconds=10 * i), "999", "1000", "1012", "1013")  # net 0.2%
        await engine.on_tick(v, [opp(v)])
    assert not engine.open


async def test_take_profit_realized_pnl(engine):
    await open_one(engine)
    pos = next(iter(engine.open.values()))
    t = T0 + timedelta(minutes=5)
    # converged: nobitex bid 1010 (long closes here), wallex ask 1010 (short closes here)
    v = view_at(t, "1010", "1011", "1009", "1010")
    events = await engine.on_tick(v, [opp(v, z="0", mean="0.5")])
    assert [e.kind for e in events] == ["closed"]
    closed = events[0].position
    assert closed["close_reason"] == "take_profit"
    long_pnl = D("50000") * (D("1010") - D("1000"))                     # 500,000
    short_pnl = pos.short_qty * (D("1020") - D("1010"))                 # ~490,196
    close_fees = D("50000") * D("1010") * FEE + pos.short_qty * D("1010") * FEE
    expected = long_pnl + short_pnl - D("250000") - close_fees
    assert closed["pnl_tmn"] == expected
    assert closed["fees_tmn"] == D("250000") + close_fees
    totals = engine.totals(t)
    assert totals["realized_pnl"] == expected
    assert totals["unrealized_pnl"] == 0
    assert totals["equity"] == D("100000000") + expected
    assert totals["win_rate_pct"] == 100
    bal = engine.exchange_balances()
    assert bal["nobitex"]["balance"] + bal["wallex"]["balance"] == D("50000000") + expected


async def test_take_profit_needs_positive_pnl(engine):
    await open_one(engine)
    # spread back below its mean (2%), but price gain (~196k) < close fees (~252k)
    v = view_at(T0 + timedelta(minutes=1), "1000", "1001", "1015", "1016")
    events = await engine.on_tick(v, [opp(v, z="0", mean="2")])
    assert events == [] and engine.open


async def test_stop_loss(engine):
    await open_one(engine)
    # spread widens: long loses, short loses -> unrealized <= -2M (20% of 10M margin)
    v = view_at(T0 + timedelta(minutes=1), "980", "981", "1040", "1041")
    events = await engine.on_tick(v, [opp(v, z="3", mean="0")])
    assert events[0].position["close_reason"] == "stop_loss"
    assert events[0].position["pnl_tmn"] <= D("-2000000")


async def test_liquidation_loses_leg_margin(engine, settings):
    await open_one(engine)
    v = view_at(T0 + timedelta(minutes=1), "900", "901", "900", "901")  # long below 905 liq
    events = await engine.on_tick(v, [opp(v, z="0", mean="0")])
    closed = events[0].position
    assert closed["close_reason"] == "liquidated"
    assert closed["pnl_long"] == -D("5000000") - D("125000")
    assert closed["close_fee_long"] == 0


async def test_timeout_and_cooldown(engine):
    await open_one(engine)
    v = view_at(T0 + timedelta(minutes=121), "1000", "1001", "1019", "1020")
    events = await engine.on_tick(v, [opp(v, z="3", mean="2")])
    assert events[0].position["close_reason"] == "timeout"
    # cooldown: even a confirmed signal won't reopen for 5 minutes
    for i in range(3):
        v = view_at(T0 + timedelta(minutes=121, seconds=10 * (i + 1)), "999", "1000", "1020", "1021")
        await engine.on_tick(v, [opp(v)])
    assert not engine.open
    for i in range(2):
        v = view_at(T0 + timedelta(minutes=127, seconds=10 * i), "999", "1000", "1020", "1021")
        await engine.on_tick(v, [opp(v)])
    assert len(engine.open) == 1


async def test_stale_leg_keeps_marks_and_skips_decisions(engine):
    await open_one(engine)
    pos = next(iter(engine.open.values()))
    v = MarketView(now=T0 + timedelta(minutes=200), local={"BTC": {"nobitex": q("nobitex", "BTC", 1, 2)}})
    await engine.on_tick(v, [])
    assert pos.stale and pos.id in engine.open
    assert pos.mark_short_ask == D("1021")


async def test_blocks(engine, settings):
    # thin depth
    for i in range(2):
        v = view_at(T0 + timedelta(seconds=10 * i), "999", "1000", "1020", "1021", depth="10")
        await engine.on_tick(v, [opp(v)])
    assert not engine.open
    # bitpin can't short ETH (margin_short: [BTC])
    for i in range(2):
        v = view_at(T0 + timedelta(seconds=10 * i), "999", "1000", "1020", "1021", coin="ETH", b="bitpin")
        o = opp(v, coin="ETH", b="bitpin")
        await engine.on_tick(v, [o])
        assert engine.block_reason(o, v, leg_sizes(D("10000000"), D("10"), D("0.5"))) is not None
    assert not engine.open


async def test_restore_from_store(settings):
    store = MemoryStore()
    e1 = PaperEngine(settings, store, settings.local_exchanges)
    await open_one(e1)
    v = view_at(T0 + timedelta(minutes=5), "1010", "1011", "1009", "1010")
    await e1.on_tick(v, [opp(v, z="0", mean="0.5")])
    await open_one(e1, t=T0 + timedelta(minutes=10))
    e2 = PaperEngine(settings, store, settings.local_exchanges)
    await e2.restore()
    assert e2.closed_count == 1 and len(e2.open) == 1
    assert e2.realized_closed == e1.realized_closed
    assert e2.ex_realized == e1.ex_realized


async def test_entry_needs_net_to_the_mean(engine):
    # gross 2%, fees 1% -> net 1%, but the spread's usual level is 1.8%: only 0.2% would be captured
    for i in range(3):
        v = view_at(T0 + timedelta(seconds=10 * i), "999", "1000", "1020", "1021")
        o = opp(v, z="3", mean="1.8")
        await engine.on_tick(v, [o])
    assert not engine.open
    assert o.blocked == "net to mean below entry"


async def test_entry_net_to_mean_can_be_switched_off(settings):
    from dataclasses import replace
    s = replace(settings, strategy=replace(settings.strategy, entry_net_to_mean=False))
    eng = PaperEngine(s, MemoryStore(), s.local_exchanges)
    for i in range(2):
        v = view_at(T0 + timedelta(seconds=10 * i), "999", "1000", "1020", "1021")
        await eng.on_tick(v, [opp(v, z="3", mean="1.8")])
    assert eng.open


async def test_take_profit_must_cover_open_fees_too(engine):
    await open_one(engine)
    # long +250k, short ~+245k; close fees ~252k -> +243k after close fees, but open fees were 250k
    v = view_at(T0 + timedelta(minutes=1), "1005", "1006", "1014", "1015")
    events = await engine.on_tick(v, [opp(v, z="0", mean="1")])
    pos = next(iter(engine.open.values()))
    assert pos._mark.unrealized > 0 > pos._mark.unrealized - pos.open_fees
    assert events == [] and engine.open


async def test_confirm_ticks_must_be_consecutive(engine):
    v = view_at(T0, "999", "1000", "1020", "1021")
    await engine.on_tick(v, [opp(v)])
    await engine.on_tick(view_at(T0 + timedelta(seconds=10), "999", "1000", "1020", "1021"), [])  # pair stale
    v = view_at(T0 + timedelta(seconds=20), "999", "1000", "1020", "1021")
    o = opp(v)
    assert await engine.on_tick(v, [o]) == []
    assert o.confirm_ticks == 1 and o.blocked == "confirming 1/2"


async def test_reset_clears_everything(engine):
    await open_one(engine)
    v = view_at(T0 + timedelta(minutes=5), "1010", "1011", "1009", "1010")
    await engine.on_tick(v, [opp(v, z="0", mean="0.5")])          # closes with take-profit
    await open_one(engine, T0 + timedelta(minutes=20))             # and a new open one
    assert engine.open and engine.closed_count == 1
    await engine.reset()
    t = engine.totals(T0 + timedelta(minutes=21))
    assert not engine.open and not engine.recent_closed and not engine.cooldown_until
    assert t["equity"] == D("100000000") and t["fees_paid"] == 0 and t["closed_positions"] == 0
    assert t["win_rate_pct"] is None and t["trades_per_day"] is None
    assert all(b["balance"] == b["allocation"] for b in engine.exchange_balances().values())
    assert not engine.store.positions and not engine.store.snapshots
    # restoring from the (now empty) store gives the same clean state
    fresh = PaperEngine(engine.s, engine.store, engine.locals)
    await fresh.restore()
    assert not fresh.open and fresh.closed_count == 0
    # and trading works again; ids restart at 1
    events = await open_one(engine, T0 + timedelta(minutes=30))
    assert [e.kind for e in events] == ["opened"] and next(iter(engine.open)) == 1
