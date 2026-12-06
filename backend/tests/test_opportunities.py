from datetime import timedelta
from decimal import Decimal as D

from app.opportunities import (LeadTracker, RollingStats, compute_opportunities, expected_gross_pct,
                               fee_report, round_trip_fee_pct, target_exit_price)
from app.pricing import build_view

from .conftest import T0, q


def test_round_trip_fee_is_two_fills():
    assert round_trip_fee_pct(D("0.0025")) == D("0.5")      # open 0.25% + close 0.25%


def test_rolling_stats_use_history_and_window():
    t = RollingStats(window_minutes=60, min_samples=3)
    key = ("BTC", "nobitex")
    for i, v in enumerate(["1", "2", "3"]):
        t.add(key, T0 + timedelta(minutes=i), D(v))
    st = t.stats(key, T0 + timedelta(minutes=3))
    assert st.mean == D("2") and st.samples == 3
    assert t.stats(key, T0 + timedelta(minutes=120)).samples == 0     # all out of the window


def test_lead_tracker_measures_the_move_over_the_lookback():
    lt = LeadTracker(lookback_seconds=30, max_gap_seconds=15)
    for i, px in enumerate(["100", "100.2", "100.4"]):
        lt.add("BTC", T0 + timedelta(seconds=10 * i), D(px))
    assert lt.move_pct("BTC", T0 + timedelta(seconds=20), D("100.4")) is None     # no sample 30 s old yet
    assert lt.move_pct("BTC", T0 + timedelta(seconds=30, milliseconds=7), D("101")) == D("1")   # vs 100 @ T0
    lt.add("BTC", T0 + timedelta(seconds=30), D("101"))
    # 40 s later the reference moves forward to the sample at T0+10 s
    assert lt.move_pct("BTC", T0 + timedelta(seconds=40), D("100.2")) == 0
    # a gap in the data (nothing between 30 and 45 s old) gives no move
    assert lt.move_pct("BTC", T0 + timedelta(seconds=100), D("100")) is None
    assert lt.move_pct("ETH", T0, D("1")) is None


def test_target_exit_keeps_the_exchange_own_bid_ask_gap():
    qt = q("nobitex", "BTC", "999", "1000")                    # mid 999.5
    # fair 1010 and usual premium 0: once caught up the mid is 1010, the bid keeps its distance to the mid
    exit_long = target_exit_price("long", qt, D("1010"), D("0"))
    assert exit_long == D("1010") * D("999") / D("999.5")
    assert expected_gross_pct("long", D("1000"), exit_long) == (exit_long - 1000) / 1000 * 100
    # with a usual premium of +1% the target mid is 1% above fair
    assert target_exit_price("short", qt, D("1000"), D("1")) == D("1010") * D("1000") / D("999.5")
    assert expected_gross_pct("short", D("1000"), D("990")) == D("1")


def market(t, local_btc, intl_btc, usdt=("100000", "100000")):
    """One local exchange (nobitex) + one international; USDT/TMN = 100,000."""
    quotes = {
        ("nobitex", "BTC"): q("nobitex", "BTC", *local_btc, ts=t),
        ("nobitex", "USDT"): q("nobitex", "USDT", *usdt, ts=t),
        ("binance", "BTC"): q("binance", "BTC", *intl_btc, ts=t, ccy="USDT"),
    }
    return build_view(quotes, locals_=["nobitex"], intls=["binance"], coins=["BTC"], stable="USDT",
                      now=t, stale_seconds=15)


def test_compute_follower_signal(settings):
    base, lead = RollingStats(60, 3), LeadTracker(30, 15)
    # 4 calm ticks: local mid 9,995,000 vs fair 10,000,000 -> usual premium -0.05%
    for i in range(4):
        t = T0 + timedelta(seconds=10 * i)
        opps = compute_opportunities(market(t, ("9990000", "10000000"), ("99.99", "100.01")), settings, base, lead)
    o = opps[0]
    assert o.side is not None and abs(o.deviation_pct) < D("0.0001") and o.lead_move_pct == 0
    assert not o.flagged
    # the leader jumps +1% (100 -> 101), the local exchange hasn't moved yet
    t = T0 + timedelta(seconds=40)
    o = compute_opportunities(market(t, ("9990000", "10000000"), ("100.99", "101.01")), settings, base, lead)[0]
    assert o.side == "long"
    assert o.lead_move_pct == D("1")                                       # vs the price 30 s earlier
    assert o.fair == D("10100000")
    assert o.baseline_pct == D("-0.05")
    assert o.deviation_pct == o.premium_pct - D("-0.05")
    # catching up: target mid = 10.1M x (1 - 0.05%); exit at that x bid/mid; entry at the ask
    exit_ = D("10100000") * (1 + D("-0.05") / 100) * D("9990000") / D("9995000")
    assert o.expected_gross_pct == (exit_ - D("10000000")) / D("10000000") * 100
    assert o.expected_net_pct == o.expected_gross_pct - D("0.5")
    assert o.fee_pct == D("0.5") and o.flagged and o.lead_ok


def test_no_baseline_no_side(settings):
    o = compute_opportunities(market(T0, ("9990000", "10000000"), ("99.99", "100.01")), settings,
                              RollingStats(60, 3), LeadTracker(30, 15))[0]
    assert o.side is None and o.expected_net_pct is None and o.samples == 0 and not o.flagged


def test_fee_report_per_exchange(settings):
    rows = {r["exchange"]: r for r in fee_report(settings, settings.local_exchanges)}
    assert rows["nobitex"]["round_trip_fee_pct"] == D("0.5")
    assert rows["bitpin"]["round_trip_fee_pct"] == D("0.4")                # taker 0.20% in the test config
    assert rows["nobitex"]["gross_needed_pct"] == D("0.8")                 # + entry_min_net_pct 0.3


async def test_baselines_are_warmed_up_from_stored_quotes(settings):
    from types import SimpleNamespace
    from app.adapters.base import now_utc
    from app.collector import Collector, Hub

    start = now_utc() - timedelta(minutes=5)
    stored = []
    for i in range(10):
        t = start + timedelta(seconds=10 * i)
        stored += [q("nobitex", "BTC", "9990000", "10000000", ts=t), q("nobitex", "USDT", "100000", "100000", ts=t),
                   q("binance", "BTC", "99.99", "100.01", ts=t, ccy="USDT")]

    class FakeDb:
        async def load_quotes_since(self, since, exchanges):
            assert set(exchanges) == {"nobitex", "binance"}
            return stored

    c = Collector(settings, FakeDb(), Hub())
    c.locals, c.intls = [SimpleNamespace(name="nobitex")], [SimpleNamespace(name="binance")]
    await c.warm_up_baselines()
    st = c.baseline.stats(("BTC", "nobitex"), now_utc())
    assert st.samples == 10 and st.mean == D("-0.05")


def test_expected_net_uses_the_fill_for_the_trade_size(settings):
    """A tiny best ask must not make the signal look better than the 50M trade would fill."""
    from dataclasses import replace
    base, lead = RollingStats(60, 3), LeadTracker(30, 15)
    for i in range(4):
        t = T0 + timedelta(seconds=10 * i)
        compute_opportunities(market(t, ("9990000", "10000000"), ("99.99", "100.01")), settings, base, lead)
    t = T0 + timedelta(seconds=40)
    view = market(t, ("9990000", "10000000"), ("100.99", "101.01"))
    best_only = compute_opportunities(view, settings, *(_copy(base, lead)))[0]
    # same market, but only 1M Toman for sale at the best ask; the rest 0.5% higher
    q0 = view.local["BTC"]["nobitex"]
    thin = replace(q0, ask_levels=((D("10000000"), D("0.1")), (D("10050000"), D("100"))),
                   bid_levels=((D("9990000"), D("100")),))
    view.local["BTC"]["nobitex"] = thin
    o = compute_opportunities(view, settings, base, lead)[0]
    notional = settings.paper.margin_per_trade_tmn * settings.paper.leverage           # 50M
    assert o.entry_price == notional / (D("0.1") + (notional - D("1000000")) / D("10050000"))
    assert o.entry_price > thin.ask and abs(o.entry_qty * o.entry_price - notional) < D("0.000001")
    assert o.expected_net_pct < best_only.expected_net_pct
    # a book that can't fill the size: no entry price, never flagged
    view.local["BTC"]["nobitex"] = replace(q0, ask_levels=((D("10000000"), D("0.1")),))
    o = compute_opportunities(view, settings, *(_copy(base, lead)))[0]
    assert o.entry_price is None and not o.flagged


def _copy(base, lead):
    import copy
    return copy.deepcopy(base), copy.deepcopy(lead)
