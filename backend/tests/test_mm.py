"""Paper market making on one market at a time (app/mm.py), with fixed numbers.

Test settings: maker 0.2%, taker 0.25% -> a market needs a captured gap >= 2 x 0.2 + 0.1 = 0.5%.
Book used below: bid 99,900 / ask 100,500 (price step 1) -> our bid 99,901, our ask 100,499,
captured (100,499 - 99,901) / 100,200 = 0.597%.
"""
from datetime import timedelta
from decimal import Decimal as D

from app.adapters.base import Trade
from app.book import fill_for_qty, imbalance, price_step, spread_pct
from app.mm import MarketMaker, MemoryStore

from .conftest import T0, q

EX, COIN = "nobitex", "BTC"
KEY = (EX, COIN)


def book(bid=99900, ask=100500, t=T0, bq=1, aq=1, ex=EX, coin=COIN):
    return q(ex, coin, bid, ask, ts=t, bids=[(bid, bq), (bid - 1, 2)], asks=[(ask, aq), (ask + 1, 2)])


def tr(key, price, qty, t, ex=EX, coin=COIN):
    return Trade(exchange=ex, symbol=coin, price=D(str(price)), qty=D(str(qty)), ts=t, key=key)


def history(t, n=10, ex=EX, coin=COIN):
    """n trades over the last minutes, priced inside the gap (they fill nothing): ~1 trade/min."""
    return [tr(f"h{i}", 100200, "0.01", t - timedelta(seconds=50 * i), ex, coin) for i in range(n)]


def engine(settings):
    return MarketMaker(settings, MemoryStore(), settings.local_exchanges)


async def start(e, t=T0):
    """First tick: measures activity from the trades list and places the first bid."""
    await e.on_tick({KEY: book(t=t)}, {KEY: history(t)}, t)
    return e.markets[KEY]


# ---------------------------------------------------------------- book helpers

def test_book_helpers():
    b = book()
    assert price_step(b) == D("1")
    assert price_step(q(EX, COIN, "14229000000", "14239000000")) == D("1000000")
    assert price_step(q(EX, COIN, "1422001101.1", "1423000000")) == D("0.1")     # Nobitex Rial / 10
    assert spread_pct(b) == D("600") / D("100200") * 100
    assert imbalance(book(bq=7, aq=1), 5) == D("6") / D("12")                   # (9 - 3) / (9 + 3)
    assert fill_for_qty(((D(100), D(1)), (D(90), D(1))), D(2), D(100)) == D(95)
    assert fill_for_qty(((D(100), D(1)),), D(3), D(100)) == D(100)               # rest at the worst level


def test_nobitex_rial_is_divided_by_10_and_crossed_books_are_dropped():
    from app.adapters.base import quote_from_book
    qt = quote_from_book(exchange=EX, symbol=COIN, quote_ccy="TMN", bids=[["10000", "1"]], asks=[["10010", "2"]],
                         levels=20, ts=T0, price_divisor=D(10))
    assert (qt.bid, qt.ask) == (D(1000), D(1001))
    assert quote_from_book(exchange=EX, symbol=COIN, quote_ccy="TMN", bids=[["10", "1"]], asks=[["9", "1"]],
                           levels=5, ts=T0) is None
    assert quote_from_book(exchange=EX, symbol=COIN, quote_ccy="TMN", bids=[], asks=[["9", "1"]],
                           levels=5, ts=T0) is None


# ---------------------------------------------------------------- quoting

async def test_first_tick_measures_activity_and_bids_one_step_inside(settings):
    e = engine(settings)
    assert e.trade_requests({KEY: book()}, T0)[EX] == [COIN]      # activity unknown: measured first
    m = await start(e)
    assert m.activity == D("1")                                    # 10 trades / 10 minutes
    assert m.bid.price == D("99901") and m.bid.qty == D("5000000") / D("99901")
    assert m.ask is None                                           # spot: nothing to sell yet
    assert m.status == "bidding"
    ev = e.evaluate(m, book())
    assert ev.captured_pct == D("598") / D("100200") * 100 and ev.required_pct == D("0.5")


async def test_old_trades_never_fill_a_new_quote(settings):
    e = engine(settings)
    old = history(T0) + [tr("cheap", 99000, 100, T0 - timedelta(seconds=5))]     # below our bid, but old
    await e.on_tick({KEY: book()}, {KEY: old}, T0)
    t1 = T0 + timedelta(seconds=10)
    assert await e.on_tick({KEY: book(t=t1)}, {KEY: old}, t1) == []
    assert e.markets[KEY].inv_qty == 0


async def test_buy_then_sell_round_trip_pays_two_maker_fees(settings):
    e = engine(settings)
    await start(e)
    t1, t2 = T0 + timedelta(seconds=10), T0 + timedelta(seconds=20)
    hist = history(T0)
    # a seller hits the old best bid (99,900): our better bid at 99,901 would have been hit first
    ev = await e.on_tick({KEY: book(t=t1)}, {KEY: hist + [tr("s1", 99900, 100, t1)]}, t1)
    qty = D("5000000") / D("99901")
    assert [(x["side"], x["price"], x["qty"], x["liquidity"]) for x in ev] == [("buy", D("99901"), qty, "maker")]
    assert ev[0]["fee_tmn"] == D("10000.000")                      # 5M x 0.2%
    m = e.markets[KEY]
    assert m.inv_cost == D("5000000") and e.cash[EX] == D("100000000") - D("5000000") - D("10000")
    assert m.ask.price == D("100499") and m.ask.qty == qty and m.bid is not None
    assert m.status == "quoting both sides"
    # a buyer lifts the ask above ours: our ask at 100,499 is sold
    ev = await e.on_tick({KEY: book(t=t2)}, {KEY: hist + [tr("s1", 99900, 100, t1), tr("b1", 100600, 100, t2)]}, t2)
    assert [x["side"] for x in ev] == ["sell"]
    sell = D("100499") * qty
    expected = sell - D("5000000") - sell * D("0.002") - D("10000")
    assert ev[0]["realized_tmn"] == expected and expected > 0
    assert m.inv_qty == 0 and m.ask is None
    t = e.totals(t2)
    assert abs(t["equity"] - (D("400000000") + expected)) < D("1e-12")   # cash adds up (28-digit Decimal)
    assert t["realized_pnl"] == expected
    assert t["fees_paid"] == D("10000") + sell * D("0.002") and t["win_rate_pct"] == 100


async def test_partial_fill_and_trade_through(settings):
    e = engine(settings)
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    ev = await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99850, 10, t1)]}, t1)
    assert ev[0]["qty"] == D("10")                                 # only 10 traded at <= our price
    # the book now shows an ask at our bid: the market traded through it -> filled in full
    t2 = T0 + timedelta(seconds=20)
    bid = m.bid
    ev = await e.on_tick({KEY: book(bid=99800, ask=99901, t=t2)}, {KEY: history(T0) + [tr("s1", 99850, 10, t1)]}, t2)
    assert ev[0]["side"] == "buy" and ev[0]["qty"] == bid.qty and ev[0]["price"] == bid.price


async def test_imbalance_pulls_the_bid_and_quiet_or_narrow_markets_are_skipped(settings):
    e = engine(settings)
    await e.on_tick({KEY: book(aq=20)}, {KEY: history(T0)}, T0)
    m = e.markets[KEY]
    assert m.bid is None and m.status == "bid pulled: sellers heavy"
    e = engine(settings)
    await e.on_tick({KEY: book()}, {KEY: history(T0, n=3)}, T0)     # 0.3 trades/min
    assert e.markets[KEY].bid is None and e.markets[KEY].status.startswith("quiet")
    e = engine(settings)
    await e.on_tick({KEY: book(bid=100000, ask=100300)}, {KEY: history(T0)}, T0)
    assert e.markets[KEY].bid is None and e.markets[KEY].status == "gap too narrow for 2 maker fees + edge"
    e = engine(settings)
    await e.on_tick({KEY: book(bid=90000, ask=100000)}, {KEY: history(T0)}, T0)
    assert e.markets[KEY].status.startswith("gap wider than")


async def test_only_the_best_markets_per_exchange_are_quoted(settings):
    e = engine(settings)                                       # nobitex: max_quoted_markets 2
    coins = ["BTC", "ETH", "GRAM"]
    books = {(EX, c): book(coin=c) for c in coins}
    trades = {(EX, c): history(T0, n=n, coin=c) for c, n in zip(coins, (10, 20, 15))}
    await e.on_tick(books, trades, T0)
    bidding = {c for c in coins if e.markets[(EX, c)].bid}
    assert bidding == {"ETH", "GRAM"}                          # most trades per minute at the same gap
    assert e.markets[(EX, "BTC")].status == "eligible, not in the top markets"


async def test_market_exit_on_timeout_and_stop_loss(settings):
    e = engine(settings)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99900, 100, t1)]}, t1)
    m = e.markets[KEY]
    qty = m.inv_qty
    t2 = T0 + timedelta(minutes=30, seconds=10)
    ev = await e.on_tick({KEY: book(t=t2)}, {KEY: history(T0)}, t2)
    assert [(x["reason"], x["liquidity"], x["price"]) for x in ev] == [("timeout", "taker", fill_for_qty(
        book().bid_levels, qty, D("99900")))]
    assert ev[0]["fee_tmn"] == ev[0]["price"] * qty * D("0.0025") and m.inv_qty == 0

    e = engine(settings)
    await start(e)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99900, 100, t1)]}, t1)
    t2 = T0 + timedelta(seconds=20)
    ev = await e.on_tick({KEY: book(bid=97500, ask=98000, t=t2)}, {KEY: history(T0)}, t2)   # -2.4%
    # the crash traded through our resting bid first (filled again: adverse selection), then the
    # stop loss sells everything at market
    assert [(x["side"], x["reason"]) for x in ev] == [("buy", "quote"), ("sell", "stop_loss")]
    assert ev[1]["qty"] == ev[1]["inv_qty_after"] + ev[1]["qty"] and e.markets[KEY].inv_qty == 0
    assert ev[1]["realized_tmn"] < 0


async def test_failed_trades_call_cancels_quotes_and_book_still_fills(settings):
    e = engine(settings)
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    ev = await e.on_tick({KEY: book(t=t1)}, {}, t1, {KEY: "HTTP 500"})
    assert ev == [] and m.bid is None and m.status == "trades call failed: HTTP 500"
    # next tick: trades come back, but the market has no quote out -> nothing fills from them
    t2 = T0 + timedelta(seconds=20)
    ev = await e.on_tick({KEY: book(t=t2)}, {KEY: history(T0) + [tr("s9", 99000, 100, t1)]}, t2)
    assert ev == [] and m.bid is not None
    # trades not fetched, but the book trades through the bid: still a fill
    t3 = T0 + timedelta(seconds=30)
    ev = await e.on_tick({KEY: book(bid=99000, ask=99901, t=t3)}, {}, t3)
    assert [x["side"] for x in ev] == ["buy"]


async def test_held_markets_come_first_for_trades_and_books(settings):
    e = engine(settings)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99900, 100, t1)]}, t1)
    assert e.priority_symbols(EX) == ("BTC",)
    books = {KEY: book(t=t1), (EX, "ETH"): book(t=t1, coin="ETH")}
    assert e.trade_requests(books, t1)[EX][0] == "BTC"


async def test_restore_replays_fills_and_reset_clears(settings):
    store = MemoryStore()
    e = MarketMaker(settings, store, settings.local_exchanges)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99900, 100, t1)]}, t1)
    again = MarketMaker(settings, store, settings.local_exchanges)
    await again.restore()
    a, b = e.markets[KEY], again.markets[KEY]
    assert (a.inv_qty, a.inv_cost, a.inv_fees, a.inv_since) == (b.inv_qty, b.inv_cost, b.inv_fees, b.inv_since)
    assert again.cash == e.cash and again.fees_paid == e.fees_paid
    await again.reset()
    assert not store.fills and again.markets[KEY].inv_qty == 0
    assert again.totals(t1)["equity"] == D("400000000")


async def test_ask_never_sells_more_than_held(settings):
    e = engine(settings)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99900, 10, t1)]}, t1)   # bought 10
    t2 = T0 + timedelta(seconds=20)
    ev = await e.on_tick({KEY: book(t=t2)}, {KEY: history(T0) + [tr("s1", 99900, 10, t1),
                                                                   tr("b1", 101000, 1000, t2)]}, t2)
    assert [(x["side"], x["qty"]) for x in ev] == [("sell", D("10"))] and e.markets[KEY].inv_qty == 0


async def test_ask_never_rests_below_break_even(settings):
    e = engine(settings)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99900, 100, t1)]}, t1)   # bought at 99,901
    m = e.markets[KEY]
    # the gap closes in below our cost: one step inside would be 99,949, a sure loss after fees
    t2 = T0 + timedelta(seconds=20)
    ev = await e.on_tick({KEY: book(bid=99500, ask=99950, t=t2)}, {KEY: history(T0) + [tr("s1", 99900, 100, t1)]}, t2)
    assert ev == []
    be = D("99901") * D("1.002") / D("0.998")                     # 100,301.4 -> rounded up to the step
    assert m.ask.price == D("100302") and m.ask.price >= be > m.ask.price - 1
    assert m.status == "selling inventory (ask held at break-even)"
    # sold there: proceeds after the maker fee cover cost and both fees
    t3 = T0 + timedelta(seconds=30)
    ev = await e.on_tick({KEY: book(bid=99500, ask=99950, t=t3)},
                         {KEY: history(T0) + [tr("s1", 99900, 100, t1), tr("b1", 100302, 100, t3)]}, t3)
    assert [x["side"] for x in ev] == ["sell"] and ev[0]["realized_tmn"] >= 0


# ---------------------------------------------------------------- review fixes

def three_markets(t, ns=(12, 10, 8)):
    """BTC, ETH, GRAM on one exchange, all eligible; more trades = better score (BTC best)."""
    coins = ("BTC", "ETH", "GRAM")
    books = {(EX, c): book(t=t, coin=c) for c in coins}
    trades = {(EX, c): history(t, n, coin=c) for c, n in zip(coins, ns)}
    return books, trades


async def test_bids_filling_together_never_overdraw_the_exchange(settings):
    e = engine(settings)                                   # nobitex quotes 2 markets in the test config
    e.cash[EX] = D("7000000")                              # enough for one 5M bid, not two
    books, trades = three_markets(T0)
    await e.on_tick(books, trades, T0)
    bids = [c for c in ("BTC", "ETH", "GRAM") if e.markets[(EX, c)].bid]
    assert bids == ["BTC"] and e.markets[(EX, "ETH")].status == "no free Toman"
    # both would have filled in the same tick: the cash can't go below zero
    t1 = T0 + timedelta(seconds=10)
    books1, _ = three_markets(t1)
    sells = {k: v + [tr(f"s-{k[1]}", 99000, 1000, t1, coin=k[1])] for k, v in trades.items()}
    await e.on_tick(books1, sells, t1)
    assert e.cash[EX] >= 0


async def test_quoting_slots_skip_markets_without_a_trades_call(settings):
    e = engine(settings)
    books, trades = three_markets(T0)
    await e.on_tick(books, trades, T0)
    assert {c for c in ("BTC", "ETH", "GRAM") if e.markets[(EX, c)].bid} == {"BTC", "ETH"}
    # BTC (the best) misses its trades call: its slot goes to GRAM instead of staying empty
    t1 = T0 + timedelta(seconds=10)
    books1, _ = three_markets(t1)
    await e.on_tick(books1, {k: v for k, v in trades.items() if k[1] != "BTC"}, t1)
    assert {c for c in ("BTC", "ETH", "GRAM") if e.markets[(EX, c)].bid} == {"ETH", "GRAM"}


async def test_fill_without_a_fresh_book_revalues_the_coin_held(settings):
    e = engine(settings)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 10, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)       # bought 10, marked; bid placed again
    m = e.markets[KEY]
    t2 = T0 + timedelta(seconds=20)
    await e.on_tick({}, {KEY: hist + [tr("s2", 99900, 10, t2)]}, t2)   # book stale, bought 10 more
    assert m.inv_qty == 20 and m.stale
    assert m.mark_value == m.mark_price * m.inv_qty * (1 - D("0.0025"))
    assert e.totals(t2)["equity"] == e.cash[EX] + sum(e.cash[x] for x in e.cash if x != EX) + m.mark_value


async def test_no_bid_right_after_a_stop_loss_until_the_cooldown_ends(settings):
    store = MemoryStore()
    e = MarketMaker(settings, store, settings.local_exchanges)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)
    t2 = T0 + timedelta(seconds=20)
    ev = await e.on_tick({KEY: book(bid=97500, ask=98000, t=t2)}, {KEY: hist}, t2)
    assert ev[-1]["reason"] == "stop_loss"
    # the market is still wide and active, but it gets no bid for 10 minutes
    t3 = T0 + timedelta(minutes=5)
    await e.on_tick({KEY: book(t=t3)}, {KEY: hist}, t3)
    m = e.markets[KEY]
    assert m.bid is None and "cooldown after stop_loss" in m.status
    assert e.trade_requests({KEY: book(t=t3)}, t3)[EX] == []   # and no trades call as a candidate
    # the cooldown survives a restart (rebuilt from the stored fills)
    again = MarketMaker(settings, store, settings.local_exchanges)
    await again.restore()
    assert again.markets[KEY].cooldown_until == m.cooldown_until
    t4 = T0 + timedelta(minutes=10, seconds=30)
    await e.on_tick({KEY: book(t=t4)}, {KEY: history(t4)}, t4)
    assert m.bid is not None
