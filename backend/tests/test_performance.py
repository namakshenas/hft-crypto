"""Performance numbers (app/performance.py) with fixed values."""
from datetime import timedelta
from decimal import Decimal as D

from app.performance import (band, bucket_equity, daily_returns, drawdown, hourly_returns, performance, rate,
                             round_trips, sharpe_sortino, streaks, trip_stats, underwater, value_at_risk, volatility)

from .conftest import T0

START = D("100000000")


def fill(minute, side, notional, realized=0, reason="quote", liquidity="maker", after=0, ex="nobitex", coin="BTC"):
    return {"ts": T0 + timedelta(minutes=minute), "exchange": ex, "symbol": coin, "side": side,
            "notional_tmn": D(str(notional)), "fee_tmn": D(str(notional)) * D("0.002"), "liquidity": liquidity,
            "reason": reason, "realized_tmn": D(str(realized)), "inv_qty_after": D(str(after))}


def test_rating_is_a_straight_line_between_the_anchors():
    assert rate(D("1"), D("0.5"), D("1.5")) == 50                    # profit factor 1 = break-even
    assert rate(D("0.2"), D("0.5"), D("1.5")) == 0 and rate(D("9"), D("0.5"), D("1.5")) == 100
    assert rate(D("0.25"), D("1"), D("0")) == 75                     # drawdown: smaller is better
    assert rate(None, D("0"), D("1")) is None
    assert [band(D(x)) for x in (0, 19, 20, 50, 79, 80, 100)] == ["Poor", "Poor", "Weak", "Flat", "Good", "Strong", "Strong"]
    assert band(None) is None


def test_drawdown_is_the_largest_fall_from_an_earlier_high():
    eq = [(T0 + timedelta(minutes=i), D(v)) for i, v in enumerate((101_000_000, 99_000_000, 100_500_000, 98_980_000, 100_000_000))]
    d = drawdown(eq, START)
    assert d["peak_equity"] == D("101000000") and d["max_drawdown_tmn"] == D("2020000")
    assert d["max_drawdown_pct"] == 2 and d["max_drawdown_at"] == T0 + timedelta(minutes=3)
    assert d["current_drawdown_tmn"] == D("1000000")
    # never above the start: the starting capital is the high
    d = drawdown([(T0, D("99000000"))], START)
    assert d["max_drawdown_pct"] == 1 and d["peak_equity"] == START
    assert drawdown([], START)["max_drawdown_tmn"] == 0


def test_hourly_returns_and_sharpe():
    # T0 is 12:00. Hour closes: 12h -> 100.1M, 13h -> 100.0M (two points: the last one counts);
    # 14h is still running at `now` and is left out.
    eq = [(T0 + timedelta(minutes=30), D("100100000")), (T0 + timedelta(minutes=70), D("100500000")),
          (T0 + timedelta(minutes=110), D("100000000")), (T0 + timedelta(minutes=130), D("90000000"))]
    r = hourly_returns(eq, START, T0 + timedelta(minutes=140))
    assert r == [D("0.001"), D("100000000") / D("100100000") - 1]
    assert sharpe_sortino(r) == (None, None)                         # fewer than 12 hours: no verdict
    # 12 hours alternating +0.2% / -0.1%: mean 0.05%, sample deviation 0.15667%
    r = [D("0.002"), D("-0.001")] * 6
    sharpe, sortino = sharpe_sortino(r)
    mean, n = D("0.0005"), 12
    var = sum((x - mean) ** 2 for x in r) / (n - 1)
    assert sharpe == mean / var.sqrt() * D(8760).sqrt() and round(sharpe, 2) == D("29.87")
    assert sortino == mean / (D("0.000001") * 6 / 12).sqrt() * D(8760).sqrt() and sortino > sharpe
    assert sharpe_sortino([D("0.001")] * 12) == (None, None)        # no ups and downs: nothing to divide by


def test_round_trips_run_from_the_first_buy_to_flat():
    fills = [
        fill(0, "buy", 5_000_000, after=50),
        fill(2, "sell", 2_000_000, 4_000, after=30),                   # partly sold
        fill(4, "buy", 1_000_000, after=40),                           # topped up
        fill(9, "sell", 4_030_000, 8_000, after=0),                    # flat: +12,000 in 9 minutes
        fill(10, "buy", 5_000_000, after=50),
        fill(70, "sell", 4_950_000, -72_000, "timeout", "taker", 0),   # forced, at market
        fill(11, "buy", 5_000_000, after=9, ex="wallex", coin="ETH"),  # still open
    ]
    trips, still_open = round_trips(fills)
    assert still_open == 1
    assert [(t["result"], t["minutes"], t["buys"], t["ending"], t["forced"]) for t in trips] == [
        (D("12000"), 9, 2, "ask filled", False), (D("-72000"), 60, 1, "timeout: sold at market", True)]
    s = trip_stats(trips)
    assert (s["count"], s["wins"], s["losses"], s["win_rate_pct"], s["forced"]) == (2, 1, 1, 50, 1)
    assert s["avg_win"] == 12000 and s["avg_loss"] == -72000 and s["payoff_ratio"] == D(12000) / D(72000)
    assert s["expectancy"] == -30000 and s["median_minutes"] == D("34.5")
    assert trip_stats([])["win_rate_pct"] is None


def many_trips(n_win, n_loss, win=20_000, loss=-10_000, gap_minutes=30):
    """One closed round trip every `gap_minutes`: first the winners, then the losers."""
    fills = []
    for i in range(n_win + n_loss):
        won = i < n_win
        t = i * gap_minutes
        fills.append(fill(t, "buy", 5_000_000, after=50))
        fills.append(fill(t + 5, "sell", 5_000_000 + (win if won else loss), win if won else loss,
                          "quote" if won else "stop_loss", "maker" if won else "taker", 0))
    return fills


def test_performance_score_from_fixed_numbers():
    fills = many_trips(9, 3)                                           # +180,000 - 30,000 = +150,000
    now = T0 + timedelta(hours=24)
    totals = {"starting_capital": START, "equity": START + 150_000, "realized_pnl": D("150000"),
              "unrealized_pnl": D("0"), "fees_paid": D("240000")}
    # the profit fell 500,000 from its high of +200,000 on the way (equity 100.2M -> 99.7M); an
    # older row from before the first fill is ignored
    eq = [(T0 - timedelta(days=3), D("-50000000")), (T0 + timedelta(hours=1), D("200000")),
          (T0 + timedelta(hours=2), D("-300000")), (T0 + timedelta(hours=3), D("150000"))]
    p = performance(fills, eq, totals, now)
    assert p["started_at"] == T0 and p["hours"] == 24
    assert p["net_pnl"] == 150000 and p["return_pct"] == D("0.15") and p["return_per_day_pct"] == D("0.15")
    assert p["max_drawdown_tmn"] == 500000 and p["max_drawdown_pct"] == D("500000") / D("100200000") * 100
    assert p["profit_factor"] == 6 and p["round_trips"]["count"] == 12 and p["round_trips"]["win_rate_pct"] == 75
    assert p["sharpe"] is None and p["hourly_returns"] == 3            # 3 finished hours: too few
    assert p["pnl_before_fees"] == 390000 and p["fees_share_pct"] == D("240000") / D("390000") * 100
    assert p["forced_sold_pct"] == D("14970000") / D("60150000") * 100
    assert p["pnl_per_turnover_bps"] == D("150000") / D("120150000") * 10000
    r = {x["key"]: x for x in p["ratings"]}
    assert r["return_per_day_pct"]["rating"] == 80                     # 0.15% a day, between -0.25 and +0.25
    assert r["profit_factor"]["rating"] == 100 and r["sharpe"]["rating"] is None
    dd_rating = 100 - p["max_drawdown_pct"] * 100
    assert r["max_drawdown_pct"]["rating"] == dd_rating
    # Sharpe is not rated yet: the other three keep their weights (35, 35, 10)
    assert p["score"] == (80 * 35 + 100 * 35 + dd_rating * 10) / 80 and p["band"] == "Strong"
    assert [g["ending"] for g in p["by_ending"]] == ["ask filled", "stop loss: sold at market"]
    assert p["by_exchange"][0]["exchange"] == "nobitex" and p["by_market"][0]["symbol"] == "BTC"
    # the other return, risk and trade numbers of the same run
    assert p["return_per_year_pct"] == D("54.75")                      # 0.15% a day x 365, after a full day
    assert p["calmar"] == D("54.75") / p["max_drawdown_pct"] and p["recovery_factor"] == D("0.3")
    assert p["longest_drawdown_hours"] == 23 == p["current_drawdown_hours"]    # under the high of hour 1 since
    assert p["daily_returns"] == 1 and p["best_day_pct"] == D("0.15") == p["worst_day_pct"]
    assert p["positive_days_pct"] == 100
    assert p["volatility_year_pct"] is None and p["var_95_hour"] is None       # 3 finished hours: too few
    assert p["round_trips_per_day"] == 12 and p["turnover_per_day_x"] == D("1.2015")
    assert (p["max_win_streak"], p["max_loss_streak"]) == streaks(round_trips(fills)[0])
    assert p["avg_exposure_pct"] is None and p["return_on_exposure_pct"] is None   # the store gave no exposure
    p = performance(fills, eq, totals, now, (D("5000000"), D("10000000")))
    assert (p["avg_exposure_pct"], p["max_exposure_pct"]) == (5, 10)
    assert p["return_on_exposure_pct"] == 3                            # 150,000 on 5,000,000 held on average
    # less than a day of trading is not put on a year
    early = performance(fills, eq, totals, T0 + timedelta(hours=23))
    assert early["return_per_year_pct"] is None and early["calmar"] is None and early["return_per_day_pct"] is not None


def test_time_under_water():
    at = lambda h, v: (T0 + timedelta(hours=h), D(v))      # noqa: E731
    eq = [at(0, 100), at(1, 102), at(2, 101), at(4, 102), at(5, 103), at(6, 100), at(9, 101)]
    u = underwater(eq, D(100))
    assert u == {"longest_drawdown_hours": 4, "current_drawdown_hours": 4}      # under 103 since hour 5
    u = underwater(eq[:5], D(100))
    assert u == {"longest_drawdown_hours": 3, "current_drawdown_hours": 0}      # hour 1 to hour 4, then a new high
    # never above the start: under water from the first point on; a flat line is not under water
    assert underwater([at(0, 99), at(2, 99)], D(100))["current_drawdown_hours"] == 2
    assert underwater([at(0, 100), at(5, 100)], D(100)) == {"longest_drawdown_hours": 0, "current_drawdown_hours": 0}
    assert underwater([], D(100))["longest_drawdown_hours"] == 0


def test_volatility_and_value_at_risk():
    swing = [D("0.01"), D("-0.01")] * 6                                 # 12 hours, mean 0
    assert volatility(swing[:11]) is None                               # too few
    assert volatility(swing) == (D("0.0012") / 11).sqrt()
    calm = [D("0.001")] * 19
    assert value_at_risk(calm) == (None, None)                          # 19 hours: too few
    assert value_at_risk(calm + [D("-0.02")]) == (D("0.02"), D("0.02"))  # the worst 5% of 20 hours = 1 hour
    # 40 hours: the worst two. VaR is the milder of them, the shortfall their average
    assert value_at_risk(calm * 2 + [D("-0.03"), D("-0.01")]) == (D("0.01"), D("0.02"))
    assert value_at_risk(calm + [D("0.002")]) == (0, 0)                 # even the worst hours earned
    p = performance([], [], {"starting_capital": D(600), "equity": D(600), "realized_pnl": D(0),
                             "unrealized_pnl": D(0), "fees_paid": D(0)}, T0)
    assert p["var_95_hour"] is None and p["volatility_hour_pct"] is None and p["round_trips_per_day"] is None


def test_daily_returns_use_finished_days_only():
    eq = [(T0, D(101)), (T0 + timedelta(hours=13), D(102)), (T0 + timedelta(hours=30), D(100))]
    # T0 is 1 Jan 12:00: 1 Jan closed at 101, 2 Jan at 100 (its last point); 3 Jan is still running
    assert daily_returns(eq, D(100), T0 + timedelta(hours=40)) == [D("0.01"), D(100) / D(101) - 1]
    assert daily_returns(eq, D(100), T0 + timedelta(hours=5)) == []


def test_streaks_and_the_extremes_of_the_round_trips():
    trips = [{"result": D(r), "minutes": D(m), "bought_tmn": D(20), "forced": False}
             for r, m in ((1, 5), (2, 10), (-3, 60), (1, 5), (1, 5), (4, 20), (-1, 30), (-2, 45), (0, 5), (-1, 15))]
    assert streaks(trips) == (3, 2)                                     # a round trip at 0 ends both runs
    assert streaks([]) == (0, 0)
    s = trip_stats(trips)
    assert (s["largest_win"], s["largest_loss"]) == (4, -3)
    assert (s["avg_minutes"], s["max_minutes"], s["median_minutes"]) == (20, 60, D("12.5"))
    assert s["bought"] == 200 and s["return_pct"] == 1                  # +2 on 200 bought
    empty = trip_stats([])
    assert empty["largest_win"] is None and empty["return_pct"] is None and empty["avg_minutes"] is None


def test_losing_run_is_poor_and_too_little_data_gives_no_score():
    fills = many_trips(2, 10, win=5_000, loss=-60_000)                 # -590,000 in under 6 hours
    now = T0 + timedelta(hours=6)
    totals = {"starting_capital": START, "equity": START - 590_000, "realized_pnl": D("-590000"),
              "unrealized_pnl": D("0"), "fees_paid": D("240000")}
    p = performance(fills, [], totals, now)
    assert p["band"] == "Poor" and p["fees_share_pct"] is None        # nothing earned before fees
    assert {x["key"]: x["rating"] for x in p["ratings"]}["return_per_day_pct"] == 0
    # no fills at all: nothing to rate
    flat = {"starting_capital": START, "equity": START, "realized_pnl": D("0"), "unrealized_pnl": D("0"), "fees_paid": D("0")}
    p = performance([], [(T0, D(0))], flat, now)
    assert p["score"] is None and p["band"] is None and p["started_at"] is None and p["round_trips"]["count"] == 0
    # winners only: the profit factor has nothing to divide by and is rated 100
    p = performance(many_trips(12, 0), [], {**totals, "equity": START + 240_000, "realized_pnl": D("240000")}, now)
    assert p["profit_factor"] is None and p["no_losing_round_trips"]
    assert {x["key"]: x["rating"] for x in p["ratings"]}["profit_factor"] == 100


def test_equity_is_bucketed_to_the_last_point():
    pts = [(T0 + timedelta(seconds=10 * i), D(100 + i)) for i in range(61)]      # 10 minutes of ticks
    out = bucket_equity(pts, 5)
    assert [e for _, e in out] == [D(129), D(159), D(160)]


def test_a_soft_stop_sale_is_its_own_ending_and_a_forced_exit():
    fills = [fill(0, "buy", 5_000_000, after=1),
             fill(5, "sell", 4_950_000, realized=-60_000, reason="stop_loss", liquidity="maker"),
             fill(10, "buy", 5_000_000, after=1),
             fill(12, "sell", 4_900_000, realized=-120_000, reason="stop_loss", liquidity="taker")]
    trips, _ = round_trips(fills)
    assert [t["ending"] for t in trips] == ["soft stop: sold by our ask below break-even", "stop loss: sold at market"]
    assert all(t["forced"] for t in trips)


def test_removing_an_exchange_is_not_read_as_a_loss():
    """The run started with 300M on three exchanges; one was removed later, so the capital in
    use is 200M. The history is the profit of then on today's capital: no fall of 100M."""
    fills = many_trips(9, 3)
    now = T0 + timedelta(hours=24)
    totals = {"starting_capital": D("200000000"), "equity": D("200150000"), "realized_pnl": D("150000"),
              "unrealized_pnl": D("0"), "fees_paid": D("240000")}
    pnl = [(T0 + timedelta(hours=h), D(v)) for h, v in ((1, "200000"), (2, "-300000"), (3, "150000"))]
    p = performance(fills, pnl, totals, now)
    assert p["starting_capital"] == D("200000000") and p["net_pnl"] == 150000
    assert p["max_drawdown_tmn"] == 500000                              # the real fall, nothing more
    assert p["max_drawdown_pct"] == D("500000") / D("200200000") * 100
    assert p["return_pct"] == D("0.075")                                # on the capital in use now
