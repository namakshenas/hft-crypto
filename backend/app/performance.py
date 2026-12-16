"""Trading performance of the paper simulation, from its own fills and equity history.

Round trip = one market from buying coin until all of it is sold again (flat -> holding -> flat).
The score (0-100) is the weighted mean of four ratings, each a straight line between a "poor"
and a "strong" anchor with 50 at break-even (see RATINGS). It summarizes the past of a paper
model; it is not a forecast.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

ZERO = Decimal("0")
HUNDRED = Decimal("100")
HOURS_PER_YEAR = Decimal(24 * 365)      # crypto trades around the clock
MIN_HOURLY_RETURNS = 12                 # fewer say nothing about Sharpe / Sortino
MIN_ROUND_TRIPS = 10                    # fewer say nothing about the profit factor
MIN_HOURS_RUNNING = Decimal("1")        # before that a return per day is noise

# key: (label, weight, value rated 0, value rated 100). Break-even sits at 50 for the first three.
# Earning comes first (70%). The drawdown weighs least: it is measured against the whole capital,
# most of which sits in Toman, so a slow, steady loss still shows a small drawdown.
RATINGS = {
    "return_per_day_pct": ("Return per day", Decimal("0.35"), Decimal("-0.25"), Decimal("0.25")),
    "profit_factor": ("Profit factor", Decimal("0.35"), Decimal("0.5"), Decimal("1.5")),
    "sharpe": ("Sharpe ratio", Decimal("0.20"), Decimal("-3"), Decimal("3")),
    "max_drawdown_pct": ("Max drawdown", Decimal("0.10"), Decimal("1"), Decimal("0")),
}
BANDS = ((20, "Poor"), (40, "Weak"), (60, "Flat"), (80, "Good"), (101, "Strong"))
ENDINGS = {
    ("quote", "maker"): "ask filled",
    ("timeout", "maker"): "timeout: sold by our ask below break-even",
    ("timeout", "taker"): "timeout: sold at market",
    ("stop_loss", "maker"): "soft stop: sold by our ask below break-even",
    ("stop_loss", "taker"): "stop loss: sold at market",
}


def rate(value: Decimal | None, poor: Decimal, strong: Decimal) -> Decimal | None:
    """0 at `poor`, 100 at `strong`, a straight line between, clamped."""
    if value is None:
        return None
    return max(ZERO, min(HUNDRED, (value - poor) / (strong - poor) * HUNDRED))


def band(score: Decimal | None) -> str | None:
    if score is None:
        return None
    return next(name for limit, name in BANDS if score < limit)


def drawdown(equity: list[tuple[datetime, Decimal]], start: Decimal) -> dict:
    """Largest fall of the equity from an earlier high (the starting capital counts as one)."""
    peak, peak_at = start, None
    worst = worst_pct = ZERO
    worst_from = worst_at = None
    for ts, e in equity:
        if e > peak:
            peak, peak_at = e, ts
        if peak - e > worst:
            worst, worst_pct, worst_from, worst_at = peak - e, (peak - e) / peak * HUNDRED, peak_at, ts
    last = equity[-1][1] if equity else start
    return {
        "max_drawdown_tmn": worst, "max_drawdown_pct": worst_pct, "max_drawdown_from": worst_from,
        "max_drawdown_at": worst_at, "peak_equity": peak,
        "current_drawdown_tmn": peak - last, "current_drawdown_pct": (peak - last) / peak * HUNDRED if peak else ZERO,
    }


def hourly_returns(equity: list[tuple[datetime, Decimal]], start: Decimal, now: datetime) -> list[Decimal]:
    """Return of each finished clock hour: the last equity of the hour against the hour before
    (the first hour against the starting capital). The hour still running is left out."""
    this_hour = now.replace(minute=0, second=0, microsecond=0)
    closes: dict[datetime, Decimal] = {}
    for ts, e in equity:
        hour = ts.replace(minute=0, second=0, microsecond=0)
        if hour < this_hour:
            closes[hour] = e                    # equity is ordered: the last one of the hour stays
    out, prev = [], start
    for hour in sorted(closes):
        if prev > 0:
            out.append(closes[hour] / prev - 1)
        prev = closes[hour]
    return out


def sharpe_sortino(returns: list[Decimal]) -> tuple[Decimal | None, Decimal | None]:
    """Annualized from hourly returns, risk-free rate 0. Sharpe = mean / standard deviation,
    Sortino = mean / downside deviation, both x sqrt(hours per year)."""
    n = len(returns)
    if n < MIN_HOURLY_RETURNS:
        return None, None
    mean = sum(returns, ZERO) / n
    var = sum(((r - mean) ** 2 for r in returns), ZERO) / (n - 1)
    down = sum((r ** 2 for r in returns if r < 0), ZERO) / n
    year = HOURS_PER_YEAR.sqrt()
    return (mean / var.sqrt() * year if var > 0 else None,
            mean / down.sqrt() * year if down > 0 else None)


def round_trips(fills: list[dict]) -> tuple[list[dict], int]:
    """Closed round trips (oldest first) and the number of markets still holding coin."""
    open_: dict[tuple[str, str], dict] = {}
    done: list[dict] = []
    for f in fills:
        key = (f["exchange"], f["symbol"])
        if f["side"] == "buy":
            trip = open_.setdefault(key, {"exchange": key[0], "symbol": key[1], "start": f["ts"], "buys": 0,
                                          "bought_tmn": ZERO, "result": ZERO})
            trip["buys"] += 1
            trip["bought_tmn"] += f["notional_tmn"]
        else:
            trip = open_.get(key)
            if trip is None:        # a sell without its buy in the list: nothing to measure
                continue
            trip["result"] += f["realized_tmn"]
            if f["inv_qty_after"] <= 0:
                trip.update(end=f["ts"], minutes=Decimal(str((f["ts"] - trip["start"]).total_seconds())) / 60,
                            ending=ENDINGS.get((f["reason"], f["liquidity"]), f["reason"]),
                            forced=f["reason"] != "quote")
                done.append(open_.pop(key))
    return done, len(open_)


def trip_stats(trips: list[dict]) -> dict:
    wins = [t["result"] for t in trips if t["result"] > 0]
    losses = [t["result"] for t in trips if t["result"] < 0]
    gross_win, gross_loss = sum(wins, ZERO), -sum(losses, ZERO)
    n = len(trips)
    return {
        "count": n, "wins": len(wins), "losses": len(losses),
        "win_rate_pct": Decimal(len(wins)) / n * HUNDRED if n else None,
        "result": gross_win - gross_loss,
        "gross_win": gross_win, "gross_loss": gross_loss,
        "avg_win": gross_win / len(wins) if wins else None,
        "avg_loss": -gross_loss / len(losses) if losses else None,
        "payoff_ratio": (gross_win / len(wins)) / (gross_loss / len(losses)) if wins and losses else None,
        "expectancy": (gross_win - gross_loss) / n if n else None,
        "median_minutes": median(t["minutes"] for t in trips) if trips else None,
        "forced": sum(1 for t in trips if t["forced"]),
    }


def _group(trips: list[dict], *fields: str) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for t in trips:
        groups.setdefault(tuple(t[f] for f in fields), []).append(t)
    return [{**dict(zip(fields, k)), **trip_stats(v)} for k, v in groups.items()]


def performance(fills: list[dict], pnl: list[tuple[datetime, Decimal]], totals: dict, now: datetime) -> dict:
    """`fills`: every stored fill, oldest first. `pnl`: (time, profit since the start = realized +
    unrealized) points, oldest first. `totals`: MarketMaker.totals() (starting capital, equity
    now, realized, unrealized, fees).
    Everything is measured from the first fill: before it the equity is the starting capital.

    The equity history is the profit history on top of the capital in use NOW. So a change of
    the capital (an exchange removed from the list, another amount per exchange) is not read as
    a loss or a gain: the stored equity itself would step down by the capital taken out."""
    start = totals["starting_capital"]
    started_at = fills[0]["ts"] if fills else None
    equity = [(ts, start + p) for ts, p in pnl if started_at is not None and ts >= started_at]
    equity.append((now, start + totals["realized_pnl"] + totals["unrealized_pnl"]))
    hours = Decimal(str((now - started_at).total_seconds())) / 3600 if started_at else ZERO
    net = totals["equity"] - start
    ret = net / start * HUNDRED if start else None
    per_day = ret / (hours / 24) if ret is not None and hours >= MIN_HOURS_RUNNING else None

    dd = drawdown(equity, start)
    returns = hourly_returns(equity, start, now)
    sharpe, sortino = sharpe_sortino(returns)

    trips, still_open = round_trips(fills)
    stats = trip_stats(trips)
    enough = stats["count"] >= MIN_ROUND_TRIPS
    profit_factor = stats["gross_win"] / stats["gross_loss"] if enough and stats["gross_loss"] > 0 else None
    no_losses = enough and stats["gross_loss"] == 0 and stats["gross_win"] > 0

    sells = [f for f in fills if f["side"] == "sell"]
    sold = sum((f["notional_tmn"] for f in sells), ZERO)
    bought = sum((f["notional_tmn"] for f in fills if f["side"] == "buy"), ZERO)
    forced_sold = sum((f["notional_tmn"] for f in sells if f["reason"] != "quote"), ZERO)
    fees, realized = totals["fees_paid"], totals["realized_pnl"]
    before_fees = realized + fees

    values = {"return_per_day_pct": per_day, "profit_factor": profit_factor, "sharpe": sharpe,
              "max_drawdown_pct": dd["max_drawdown_pct"] if len(equity) > 1 and hours >= MIN_HOURS_RUNNING else None}
    ratings = []
    for key, (label, weight, poor, strong) in RATINGS.items():
        rating = rate(values[key], poor, strong)
        if key == "profit_factor" and no_losses:
            rating = HUNDRED                    # no losing round trip: nothing to divide by
        ratings.append({"key": key, "label": label, "weight_pct": weight * HUNDRED, "value": values[key],
                        "rating": rating, "poor_at": poor, "strong_at": strong})
    rated = [r for r in ratings if r["rating"] is not None]
    score = None
    if len(rated) >= 2:     # one number alone is not a verdict
        score = sum((r["rating"] * r["weight_pct"] for r in rated), ZERO) / sum((r["weight_pct"] for r in rated), ZERO)

    return {
        "as_of": now, "started_at": started_at, "hours": hours,
        "score": score, "band": band(score), "ratings": ratings,
        "starting_capital": start, "equity": totals["equity"],
        "net_pnl": net, "return_pct": ret, "return_per_day_pct": per_day,
        "pnl_per_day": net / (hours / 24) if hours >= MIN_HOURS_RUNNING else None,
        "realized_pnl": realized, "unrealized_pnl": totals["unrealized_pnl"],
        "fees_paid": fees, "pnl_before_fees": before_fees,
        "fees_share_pct": fees / before_fees * HUNDRED if before_fees > 0 else None,
        **dd,
        "sharpe": sharpe, "sortino": sortino, "hourly_returns": len(returns),
        "best_hour_pct": max(returns) * HUNDRED if returns else None,
        "worst_hour_pct": min(returns) * HUNDRED if returns else None,
        "positive_hours_pct": Decimal(sum(1 for r in returns if r > 0)) / len(returns) * HUNDRED if returns else None,
        "profit_factor": profit_factor, "no_losing_round_trips": no_losses,
        "round_trips": stats, "open_round_trips": still_open,
        "fills": len(fills), "bought_tmn": bought, "sold_tmn": sold, "turnover_tmn": bought + sold,
        "pnl_per_turnover_bps": net / (bought + sold) * 10000 if bought + sold > 0 else None,
        "forced_sold_pct": forced_sold / sold * HUNDRED if sold > 0 else None,
        "by_ending": sorted(_group(trips, "ending"), key=lambda g: -g["count"]),
        "by_exchange": sorted(_group(trips, "exchange"), key=lambda g: g["result"], reverse=True),
        "by_market": sorted(_group(trips, "exchange", "symbol"), key=lambda g: g["result"], reverse=True),
        "needs": {"hourly_returns": MIN_HOURLY_RETURNS, "round_trips": MIN_ROUND_TRIPS},
    }


def bucket_equity(points: list[tuple[datetime, Decimal]], minutes: int) -> list[tuple[datetime, Decimal]]:
    """The last value of every `minutes` bucket (what the database query returns)."""
    size = timedelta(minutes=minutes).total_seconds()
    out: dict[int, tuple[datetime, Decimal]] = {}
    for ts, e in points:
        out[int(ts.timestamp() // size)] = (ts, e)
    return [out[k] for k in sorted(out)]
