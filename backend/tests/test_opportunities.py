from datetime import timedelta
from decimal import Decimal as D

from app.opportunities import (ZScoreTracker, compute_opportunities, direction_hint, gross_spread_pct,
                               net_spread_pct, round_trip_fee_pct)
from app.pricing import MarketView

from .conftest import T0, q


def test_spread_and_fee_math():
    assert gross_spread_pct(D("100"), D("102")) == D("2")
    # 4 fills: (0.25% + 0.25%) x 2 = 1%
    assert round_trip_fee_pct(D("0.0025"), D("0.0025")) == D("1.0000")
    assert net_spread_pct(D("100"), D("102"), D("0.0025"), D("0.0025")) == D("1")
    assert net_spread_pct(D("100"), D("102"), D("0.0025"), D("0.002")) == D("1.1")


def test_compute_opportunities_all_ordered_pairs(settings):
    view = MarketView(now=T0, local={"BTC": {
        "nobitex": q("nobitex", "BTC", "99", "100"),
        "wallex": q("wallex", "BTC", "102", "103"),
    }})
    opps = compute_opportunities(view, settings)
    assert len(opps) == 2
    best = opps[0]
    assert (best.buy_exchange, best.sell_exchange) == ("nobitex", "wallex")
    assert best.gross_pct == D("2")
    assert best.net_pct == D("1")
    assert best.flagged
    worst = opps[1]
    assert worst.gross_pct == (D("99") - D("103")) / D("103") * 100
    assert not worst.flagged


def test_zscore_tracker_uses_history_and_window():
    t = ZScoreTracker(window_minutes=60, min_samples=3)
    key = ("BTC", "a", "b")
    for i, v in enumerate(["1", "2", "3"]):
        t.add(key, T0 + timedelta(minutes=i), D(v))
    st = t.stats(key, T0 + timedelta(minutes=3))
    assert st.mean == D("2")
    assert st.zscore(D("2")) == 0
    assert st.zscore(D("4")) > D("2.4")  # std = sqrt(2/3) ~ 0.816
    # everything falls out of the window
    assert t.stats(key, T0 + timedelta(minutes=120)).samples == 0


def test_direction_hint_picks_leg_out_of_line():
    view = MarketView(now=T0, premium={"BTC": {"a": D("-0.2"), "b": D("1.5")}})
    assert direction_hint(view, "BTC", "a", "b") == {"exchange": "b", "side": "rich", "deviation_pct": D("1.5")}
    view.premium["BTC"] = {"a": D("-2"), "b": D("0.1")}
    assert direction_hint(view, "BTC", "a", "b")["side"] == "cheap"
    assert direction_hint(MarketView(now=T0), "BTC", "a", "b") is None


def test_expected_net_to_mean(settings):
    from app.opportunities import ZScoreTracker, compute_opportunities
    from app.pricing import MarketView
    from .conftest import T0, q
    from datetime import timedelta
    tr = ZScoreTracker(60, 3)
    for i in range(4):
        t = T0 + timedelta(seconds=10 * i)
        bid_b = "1010" if i < 3 else "1030"           # usual gross 1%, then 3%
        view = MarketView(now=t, local={"BTC": {"nobitex": q("nobitex", "BTC", "999", "1000", ts=t),
                                                "wallex": q("wallex", "BTC", bid_b, "1031", ts=t)}})
        opps = compute_opportunities(view, settings, tr)
    o = next(o for o in opps if o.buy_exchange == "nobitex")
    assert o.mean_pct == D("1")
    assert o.expected_net_pct == o.gross_pct - D("1") - o.fee_pct


async def test_zscore_history_is_warmed_up_from_stored_quotes(settings):
    from types import SimpleNamespace
    from app.collector import Collector, Hub
    from app.adapters.base import now_utc

    start = now_utc() - timedelta(minutes=5)
    stored = []
    for i in range(10):
        t = start + timedelta(seconds=10 * i)
        stored += [q("nobitex", "BTC", "999", "1000", ts=t), q("wallex", "BTC", "1010", "1011", ts=t)]

    class FakeDb:
        async def load_local_quotes_since(self, since, exchanges):
            assert set(exchanges) == {"nobitex", "wallex"}
            return stored

    c = Collector(settings, FakeDb(), Hub())
    c.locals = [SimpleNamespace(name="nobitex"), SimpleNamespace(name="wallex")]
    await c.warm_up_zscores()
    st = c.tracker.stats(("BTC", "nobitex", "wallex"), now_utc())
    assert st.samples == 10 and st.mean == D("1")
