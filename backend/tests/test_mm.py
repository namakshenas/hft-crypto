"""Paper market making on one market at a time (app/mm.py), with fixed numbers.

Test settings: maker 0.2%, taker 0.25% -> a market needs a captured gap >= 2 x 0.2 + 0.1 = 0.5%.
Book used below: bid 99,900 / ask 100,500 (price step 1) -> our bid 99,901, our ask 100,499,
captured (100,499 - 99,901) / 100,200 = 0.597%.
"""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

from app.adapters.base import OrderRule, Trade
from app.book import fill_for_qty, imbalance, price_step, spread_pct
from app.mm import MarketMaker, MemoryStore, buyer_seller_counts, price_move_pct

from .conftest import T0, q

EX, COIN = "nobitex", "BTC"
KEY = (EX, COIN)


def book(bid=99900, ask=100500, t=T0, bq=1, aq=1, ex=EX, coin=COIN):
    return q(ex, coin, bid, ask, ts=t, bids=[(bid, bq), (bid - 1, 2)], asks=[(ask, aq), (ask + 1, 2)])


def tr(key, price, qty, t, ex=EX, coin=COIN):
    return Trade(exchange=ex, symbol=coin, price=D(str(price)), qty=D(str(qty)), ts=t, key=key)


def history(t, n=10, ex=EX, coin=COIN):
    """n trades over the last minutes, priced inside the gap (they fill nothing): ~1 trade/min.
    All at the mid, so they say nothing about buyers or sellers dominating."""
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
    assert abs(t["equity"] - (D("200000000") + expected)) < D("1e-12")   # cash adds up (28-digit Decimal)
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
    e = engine(replace(settings, mm=replace(settings.mm, imbalance_pull=D("0"))))     # 0 = off
    await e.on_tick({KEY: book(aq=20)}, {KEY: history(T0)}, T0)
    assert e.markets[KEY].bid is not None
    e = engine(settings)
    await e.on_tick({KEY: book()}, {KEY: history(T0, n=3)}, T0)     # 0.3 trades/min
    assert e.markets[KEY].bid is None and e.markets[KEY].status.startswith("quiet")
    e = engine(settings)
    await e.on_tick({KEY: book(bid=100000, ask=100300)}, {KEY: history(T0)}, T0)
    assert e.markets[KEY].bid is None and e.markets[KEY].status == "gap too narrow for 2 maker fees + edge"
    e = engine(settings)
    await e.on_tick({KEY: book(bid=90000, ask=100000)}, {KEY: history(T0)}, T0)
    assert e.markets[KEY].status.startswith("gap wider than")


async def test_the_ask_stays_out_when_buyers_are_heavy(settings):
    e = engine(settings)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1, bq=20)}, {KEY: hist}, t1)       # bought; the book is now buyer-heavy
    m = e.markets[KEY]
    assert e.evaluate(m, book(bq=20)).imbalance >= D("0.6")
    assert m.ask is not None and m.ask.price == D("100499")          # coin held is always for sale
    # and sellers heavy still pulls only the bid
    t2 = T0 + timedelta(seconds=20)
    await e.on_tick({KEY: book(t=t2, aq=20)}, {KEY: hist}, t2)
    assert m.bid is None and m.ask is not None and m.status == "selling inventory (bid pulled: sellers heavy)"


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
    # past the hold limit (30 min): no market sell yet and no new bid; the ask still pays, so it
    # stays an ordinary quote
    t2 = T0 + timedelta(minutes=30, seconds=10)
    hist = history(t2) + [tr("s1", 99900, 100, t1)]
    assert await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2) == []
    assert m.bid is None and (m.ask.price, m.ask.reason) == (D("100499"), "quote")
    assert m.status == "selling inventory (held over 30 min: no new bid)"
    # past the hard limit (60 min): everything is sold at market, taker fee
    t3 = T0 + timedelta(minutes=60, seconds=10)
    ev = await e.on_tick({KEY: book(t=t3)}, {KEY: hist}, t3)
    assert [(x["reason"], x["liquidity"], x["price"]) for x in ev] == [("timeout", "taker", fill_for_qty(
        book().bid_levels, qty, D("99900")))]
    assert ev[0]["fee_tmn"] == ev[0]["price"] * qty * D("0.0025") and m.inv_qty == 0

    e = engine(settings)
    await start(e)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0) + [tr("s1", 99900, 100, t1)]}, t1)
    t2 = T0 + timedelta(seconds=20)
    ev = await e.on_tick({KEY: book(bid=97500, ask=98000, t=t2)}, {KEY: history(T0)}, t2)   # -2.4%
    # (test config: up to 3 orders held per market) the crash traded through our resting bid first (filled again: adverse selection), then the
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
    assert again.totals(t1)["equity"] == D("200000000")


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


# ---------------------------------------------------------------- rules from the first live night

async def test_one_order_per_market_no_buying_more_of_what_is_held(settings):
    one = replace(settings, mm=replace(settings.mm, max_inventory_tmn=D("5000000")))
    e = engine(one)
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 10, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)             # a small partial fill: 10 coin
    # topped up to one order, not a second full one
    assert m.inv_cost == D("999010") and m.bid.qty == (D("5000000") - D("999010")) / D("99901")
    t2 = T0 + timedelta(seconds=20)
    hist += [tr("s2", 99900, 1000, t2)]
    await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2)             # the rest fills: one order held
    assert m.inv_cost == D("5000000")
    assert m.bid is None and m.status == "selling inventory (inventory full)"
    # sellers keep hitting the bids: nothing more is bought
    t3 = T0 + timedelta(seconds=30)
    ev = await e.on_tick({KEY: book(t=t3)}, {KEY: hist + [tr("s3", 99900, 1000, t3)]}, t3)
    assert ev == [] and m.inv_cost == D("5000000")


async def test_past_the_hold_limit_the_ask_sells_below_break_even_as_a_maker(settings):
    store = MemoryStore()
    e = MarketMaker(settings, store, settings.local_exchanges)
    await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)             # bought 5M at 99,901
    m = e.markets[KEY]
    qty = m.inv_qty
    low = dict(bid=99500, ask=99950)                                # the market slipped ~0.4%
    t2 = T0 + timedelta(minutes=29)
    await e.on_tick({KEY: book(t=t2, **low)}, {KEY: hist}, t2)
    assert (m.ask.price, m.ask.reason) == (D("100302"), "quote")    # before the limit: break-even floor
    t3 = T0 + timedelta(minutes=30, seconds=10)
    assert await e.on_tick({KEY: book(t=t3, **low)}, {KEY: hist}, t3) == []      # no market sell
    assert (m.ask.price, m.ask.reason) == (D("99949"), "timeout") and m.bid is None
    assert m.status == "selling inventory (held over 30 min: ask below break-even)"
    # a buyer lifts it: a maker sale at our ask, not a taker sale into the bids
    t4 = t3 + timedelta(seconds=10)
    ev = await e.on_tick({KEY: book(t=t4, **low)}, {KEY: hist + [tr("b1", 99950, 1000, t4)]}, t4)
    assert [(x["side"], x["reason"], x["liquidity"], x["price"]) for x in ev] == [("sell", "timeout", "maker", D("99949"))]
    sell = D("99949") * qty
    assert ev[0]["fee_tmn"] == sell * D("0.002")
    assert ev[0]["realized_tmn"] == sell - D("5000000") - sell * D("0.002") - D("10000") < 0
    at_market = D("99500") * qty * (1 - D("0.0025")) - D("5000000") - D("10000")
    assert ev[0]["realized_tmn"] - at_market > D("24000")          # ~0.5% of 5M saved against the bids
    # a forced exit all the same: no bid during the cooldown, also after a restart
    assert m.inv_qty == 0 and m.bid is None and m.cooldown_reason == "timeout"
    again = MarketMaker(settings, store, settings.local_exchanges)
    await again.restore()
    assert again.markets[KEY].cooldown_until == m.cooldown_until == t4 + timedelta(minutes=10)


def flow(prices, t, newest_first=True):
    """One trade a minute at `prices` (oldest first), listed the way an exchange would."""
    n = len(prices)
    seq = [tr(f"f{i}", p, "0.01", t - timedelta(seconds=50 * (n - 1 - i))) for i, p in enumerate(prices)]
    return seq[::-1] if newest_first else seq


def test_buyers_and_sellers_are_told_apart_by_the_tick_rule():
    start = T0 - timedelta(minutes=10)
    # oldest first: 100,300 is above the mid (buyer); up = buyer, down = seller, same = as before
    prices = [100300, 100100, 100100, 100400, 100400, 100150]
    assert buyer_seller_counts(flow(prices, T0), D("100200"), start) == (3, 3)
    assert buyer_seller_counts(flow(prices, T0, newest_first=False), D("100200"), start) == (3, 3)
    # only the trades inside the window count (the older ones still give the direction)
    assert buyer_seller_counts(flow(prices, T0), D("100200"), T0 - timedelta(seconds=120)) == (2, 1)
    # one price, at the mid or without a book: no side; without trade times: no order
    assert buyer_seller_counts(flow([100200] * 5, T0), D("100200"), start) == (0, 0)
    assert buyer_seller_counts(flow([100300] * 5, T0), None, start) == (0, 0)
    assert buyer_seller_counts([replace(t, ts=None) for t in flow(prices, T0)], D("100200"), start) == (0, 0)


async def test_no_bid_where_sellers_dominate_the_trades(settings):
    e = engine(settings)
    falling = flow([100290 - 10 * i for i in range(10)], T0)        # 1 buyer (above the mid), 9 sellers
    await e.on_tick({KEY: book()}, {KEY: falling}, T0)
    m = e.markets[KEY]
    assert m.activity == D("1") and m.buyer_share == D("10")
    assert m.bid is None and m.status == "sellers dominate: buyers started 10% of the trades"
    assert not e.markets_view({KEY: book()})[0]["eligible"]
    assert e.trade_requests({KEY: book()}, T0)[EX] == [COIN]        # still measured again in its turn
    # both sides trade again: 5 of 10 started by buyers -> bid
    t1 = T0 + timedelta(minutes=11)
    await e.on_tick({KEY: book(t=t1)}, {KEY: flow([100150, 100250] * 5, t1)}, t1)
    assert m.buyer_share == D("50") and m.bid is not None
    # the filter can be switched off
    off = engine(replace(settings, mm=replace(settings.mm, min_buyer_share_pct=D("0"))))
    await off.on_tick({KEY: book()}, {KEY: falling}, T0)
    assert off.markets[KEY].bid is not None


# ---------------------------------------------------------------- memory (learning)
# Test settings switch it off (learning_weight 0); these tests use weight 0.5, half-life 24 h and
# 5 prior round trips. Book used: captured 0.597%, gap needed without a memory 0.5%.

def learner(settings):
    return replace(settings, mm=replace(settings.mm, learning_weight=D("0.5"), learning_half_life_hours=D("24"),
                                        learning_prior_trips=D("5")))


def trip(e, m, pct, t, sells=1):
    """One finished round trip on `m`: 5M Toman bought, `pct` % of it realized (no fees)."""
    e._book(m, "buy", D("100000"), D("50"), D(0), "maker", t)
    for _ in range(sells):
        e._book(m, "sell", D("100000") * (1 + D(str(pct)) / 100), D("50") / sells, D(0), "maker", t)


def test_memory_is_the_faded_average_of_a_markets_own_round_trips(settings):
    e = engine(learner(settings))
    m = e.markets[KEY]
    assert e.learned_pct(m) == 0
    trip(e, m, "-0.8", T0)
    assert e.learned_pct(m) == D("-0.8") / 6                       # 1 trip + 5 prior trips at 0
    assert e.learned_pct(e.markets[(EX, "ETH")]) == 0             # every market has its own memory
    e._fade(m, T0 + timedelta(hours=24))                           # one half-life: the trip counts half
    assert (m.mem_sum, m.mem_trips) == (D("-0.4"), D("0.5"))
    assert e.learned_pct(m) == D("-0.4") / D("5.5")
    trip(e, m, "0.2", T0 + timedelta(hours=24), sells=2)           # sold in two parts: still one trip
    assert (m.mem_sum, m.mem_trips) == (D("-0.2"), D("1.5"))
    assert (m.trip_bought, m.trip_realized) == (0, 0)
    e._fade(m, T0 + timedelta(days=30))                            # long forgotten
    assert (m.mem_sum, m.mem_trips) == (0, 0)
    # half-life 0 = never forgets
    keep = engine(replace(settings, mm=replace(settings.mm, learning_half_life_hours=D("0"))))
    trip(keep, keep.markets[KEY], "-0.8", T0)
    keep._fade(keep.markets[KEY], T0 + timedelta(days=30))
    assert keep.markets[KEY].mem_trips == 1


async def test_a_market_that_lost_needs_a_wider_gap_until_the_memory_fades(settings):
    e = engine(learner(settings))
    m = e.markets[KEY]
    trip(e, m, "-0.8", T0)
    trip(e, m, "-0.8", T0)                                         # two market exits in a row
    learned = D("-1.6") / 7
    ev = e.evaluate(m, book())
    assert ev.learned_pct == learned and ev.required_pct == D("0.5") + D("0.5") * -learned   # 0.614%
    assert not ev.eligible and ev.reason.startswith("memory: its round trips averaged -0.23%")
    await e.on_tick({KEY: book()}, {KEY: history(T0)}, T0)
    assert m.bid is None and m.status.startswith("memory:")
    assert e.trade_requests({KEY: book()}, T0)[EX] == []           # and no trades call for it
    row = next(r for r in e.markets_view({KEY: book()}) if (r["exchange"], r["symbol"]) == KEY)
    assert (row["learned_pct"], row["learned_trips"]) == (learned, 2)
    # a day later the two trips count half: -0.8 / 6 -> needs 0.567%, and the gap is 0.597%
    t1 = T0 + timedelta(hours=24)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(t1)}, t1)
    assert m.bid is not None
    assert abs(e.evaluate(m, book(t=t1)).required_pct - (D("0.5") + D("0.4") / 6)) < D("1e-20")
    # with the weight at 0 the same memory changes nothing
    off = engine(settings)
    trip(off, off.markets[KEY], "-0.8", T0)
    trip(off, off.markets[KEY], "-0.8", T0)
    ev = off.evaluate(off.markets[KEY], book())
    assert ev.learned_pct == learned and ev.required_pct == D("0.5")
    await off.on_tick({KEY: book()}, {KEY: history(T0)}, T0)
    assert off.markets[KEY].bid is not None


async def test_a_good_memory_lifts_the_ranking_but_never_the_gap_needed(settings):
    e = engine(learner(settings))                              # nobitex: max_quoted_markets 2
    coins = ["BTC", "ETH", "GRAM"]
    for i in range(10):
        trip(e, e.markets[KEY], "0.3", T0)                     # BTC: 10 winning trips -> +3.0 / 15 = +0.2%
    books = {(EX, c): book(coin=c) for c in coins}
    trades = {(EX, c): history(T0, n=n, coin=c) for c, n in zip(coins, (10, 20, 15))}
    await e.on_tick(books, trades, T0)
    # without the memory BTC trades least and is left out (test_only_the_best_markets...)
    assert e.markets[KEY].bid is not None
    assert sum(1 for c in coins if e.markets[(EX, c)].bid) == 2
    ev = e.evaluate(e.markets[KEY], books[KEY])
    assert ev.required_pct == D("0.5")
    assert ev.score == (ev.captured_pct - D("0.4") + D("0.5") * D("0.2")) * e.markets[KEY].activity
    # a gap that doesn't pay the fees stays too narrow, whatever the memory says
    narrow = e.evaluate(e.markets[KEY], book(bid=99900, ask=100300))
    assert not narrow.eligible and narrow.reason == "gap too narrow for 2 maker fees + edge"


async def test_memory_is_rebuilt_from_the_stored_fills_and_cleared_by_a_reset(settings):
    store = MemoryStore()
    e = MarketMaker(learner(settings), store, settings.local_exchanges)
    await start(e)
    t1, t2, t3 = (T0 + timedelta(seconds=s) for s in (10, 20, 30))
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)                                  # bought
    await e.on_tick({KEY: book(bid=97500, ask=98000, t=t2)}, {KEY: hist}, t2)            # stop loss
    m = e.markets[KEY]
    assert m.mem_trips == 1 and m.mem_sum < D("-2") and m.trip_bought == 0
    await e.on_tick({(EX, "ETH"): book(coin="ETH", t=t2)}, {(EX, "ETH"): history(t2, coin="ETH")}, t2)
    await e.on_tick({(EX, "ETH"): book(coin="ETH", t=t3)},
                    {(EX, "ETH"): history(t2, coin="ETH") + [tr("s2", 99900, 100, t3, coin="ETH")]}, t3)
    assert e.markets[(EX, "ETH")].trip_bought == D("5000000")                            # a trip still open
    again = MarketMaker(learner(settings), store, settings.local_exchanges)
    await again.restore()
    assert again.markets[KEY].mem_at == t2                       # faded to its last round trip
    for key in (KEY, (EX, "ETH")):
        a, b = e.markets[key], again.markets[key]
        again._fade(b, a.mem_at)                                   # the live one has faded on since
        assert abs(a.mem_sum - b.mem_sum) < D("1e-20") and abs(a.mem_trips - b.mem_trips) < D("1e-20")
        assert (a.trip_bought, a.trip_realized) == (b.trip_bought, b.trip_realized)
    await again.reset()
    assert again.markets[KEY].mem_trips == 0 and again.learned_pct(again.markets[KEY]) == 0


# ---------------------------------------------------------------- smallest buy

async def test_no_buy_smaller_than_the_minimum(settings):
    assert settings.mm.min_buy_tmn == D("500000")                  # the default
    e = engine(settings)
    m = await start(e)
    hist = history(T0)
    # 4 x 99,850 = 399,400 Toman traded at or below our bid: too small, nothing is bought
    t1 = T0 + timedelta(seconds=10)
    hist = hist + [tr("s1", 99850, 4, t1)]
    assert await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1) == []
    assert m.inv_qty == 0 and m.bid is not None
    # two new trades together worth 599,100 Toman: bought, at our price
    t2 = T0 + timedelta(seconds=20)
    hist = hist + [tr("s2", 99850, 3, t2), tr("s3", 99900, 3, t2)]
    ev = await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2)
    assert [(x["side"], x["qty"], x["price"]) for x in ev] == [("buy", D("6"), D("99901"))]
    assert ev[0]["notional_tmn"] >= D("500000")
    # a book that traded through the bid fills it in full, as before
    t3 = T0 + timedelta(seconds=30)
    bid = m.bid
    ev = await e.on_tick({KEY: book(bid=99800, ask=99901, t=t3)}, {KEY: hist}, t3)
    assert ev[0]["qty"] == bid.qty


async def test_no_top_up_bid_smaller_than_the_minimum(settings):
    # one order per market, minimum 3M: a partial fill of 2.4M leaves 2.6M to top up -> no bid
    s = replace(settings, mm=replace(settings.mm, max_inventory_tmn=D("5000000"), min_buy_tmn=D("3000000")))
    e = engine(s)
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99850, 30, t1)]                 # 30 x 99,901 = 2,997,030: under 3M
    assert await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1) == []
    t2 = T0 + timedelta(seconds=20)
    hist = hist + [tr("s2", 99850, 24, t2), tr("s3", 99850, 7, t2)]   # 31 x 99,901 = 3,096,931
    ev = await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2)
    assert [x["qty"] for x in ev] == [D("31")]
    assert m.bid is None and "inventory full" in m.status         # 5M - 3.1M = 1.9M left: under 3M
    assert m.ask is not None                                       # the ask still sells it


def test_minimum_buy_is_never_above_the_quote_size(tmp_path):
    from app.config import load_settings
    from .conftest import TEST_CONFIG
    p = tmp_path / "config.yaml"
    p.write_text(TEST_CONFIG.replace("order_size_tmn: 5000000", "order_size_tmn: 5000000\n  min_buy_tmn: 9000000"))
    assert load_settings(p).mm.min_buy_tmn == D("5000000")


# ---------------------------------------------------------------- adaptive edge
# Test settings switch it off (adaptive_edge_max_pct 0); these tests use max 0.3%, half-life 2 h
# and 10 prior orders (10 x 5M = 50M Toman). Fixed edge: 0.1%.

def adaptive(settings, **mm):
    return replace(settings, mm=replace(settings.mm, adaptive_edge_max_pct=D("0.3"), adaptive_edge_half_life_hours=D("2"),
                                        adaptive_edge_prior_orders=D("10"), **mm))


def sale(e, m, price, t, reason="quote"):
    """Buy 50 coin at 100,000 (5M Toman) and sell it at `price`, without fees."""
    e._book(m, "buy", D("100000"), D("50"), D(0), "maker", t)
    e._book(m, "sell", D(str(price)), D("50"), D(0), "maker" if reason == "quote" else "taker", t, reason)


def test_edge_rises_with_an_exchanges_own_forced_exit_losses(settings):
    e = engine(adaptive(settings))
    m = e.markets[KEY]
    assert e.edge_pct(EX) == D("0.1")                              # nothing sold yet: the fixed edge
    sale(e, m, 99200, T0, "timeout")                               # a market exit: -40,000 Toman
    assert e.edge_loss[EX] == D("40000") and e.edge_pct(EX) == D("0.1")   # 40,000 / 50M = 0.08%: no change
    sale(e, m, 99200, T0, "timeout")
    sale(e, e.markets[(EX, "ETH")], 99200, T0, "stop_loss")        # any market of the exchange counts
    assert e.edge_pct(EX) == D("0.24")                             # 120,000 / 50M
    assert e.edge_pct("wallex") == D("0.1")                        # every exchange on its own
    sale(e, m, 100100, T0)                                         # an ordinary ask sale: 5,005,000 Toman
    assert e.edge_sold[EX] == D("5005000") and e.edge_pct(EX) == D("120000") / D("55005000") * 100
    sale(e, m, 101000, T0, "timeout")                              # a forced exit that lost nothing adds nothing
    assert e.edge_loss[EX] == D("120000") and e.edge_sold[EX] == D("5005000")
    sale(e, m, 96000, T0, "stop_loss")                             # -200,000: capped at the highest edge
    assert e.edge_pct(EX) == D("0.3")
    assert e.exchange_balances()[EX]["edge_pct"] == D("0.3") and e.exchange_balances()["wallex"]["edge_pct"] == D("0.1")
    # two hours later losses and sales count half; the prior orders don't fade, so the edge falls
    e._edge_fade(EX, T0 + timedelta(hours=2))
    assert (e.edge_loss[EX], e.edge_sold[EX]) == (D("160000"), D("2502500"))
    assert e.edge_pct(EX) == D("0.3")                              # 160,000 / 52.5M = 0.305%: still capped
    e._edge_fade(EX, T0 + timedelta(hours=4))
    assert e.edge_pct(EX) == D("80000") / D("51251250") * 100      # 0.156%
    e._edge_fade(EX, T0 + timedelta(days=3))
    assert e.edge_pct(EX) == D("0.1") and (e.edge_loss[EX], e.edge_sold[EX]) == (0, 0)
    # switched off (highest edge not above the fixed one): the same losses change nothing
    off = engine(settings)
    for _ in range(3):
        sale(off, off.markets[KEY], 99200, T0, "timeout")
    assert off.edge_pct(EX) == D("0.1") and off.evaluate(off.markets[KEY], book()).required_pct == D("0.5")
    # half-life 0: never fades
    on = adaptive(settings)
    keep = engine(replace(on, mm=replace(on.mm, adaptive_edge_half_life_hours=D("0"))))
    sale(keep, keep.markets[KEY], 96000, T0, "stop_loss")
    keep._edge_fade(EX, T0 + timedelta(days=30))
    assert keep.edge_loss[EX] == D("200000")


async def test_a_raised_edge_holds_back_every_market_of_that_exchange_until_it_fades(settings):
    e = engine(adaptive(settings))
    for _ in range(3):
        sale(e, e.markets[(EX, "GRAM")], 99200, T0, "timeout")     # edge on nobitex: 0.24%
    w = ("wallex", COIN)
    books = {KEY: book(), (EX, "ETH"): book(coin="ETH"), w: book(ex="wallex")}
    trades = {KEY: history(T0), (EX, "ETH"): history(T0, coin="ETH"), w: history(T0, ex="wallex")}
    ev = e.evaluate(e.markets[KEY], books[KEY])
    assert ev.required_pct == D("0.4") + D("0.24") and not ev.eligible       # gap 0.597% < 0.64%
    assert ev.reason == "gap too narrow for 2 maker fees + edge (edge here is 0.24% after recent forced exits)"
    await e.on_tick(books, trades, T0)
    assert e.markets[KEY].bid is None and e.markets[(EX, "ETH")].bid is None
    assert e.markets[w].bid is not None                            # wallex is not touched by nobitex's losses
    assert e.trade_requests(books, T0)[EX] == []                   # no trades calls for markets under the need
    row = next(r for r in e.markets_view(books) if (r["exchange"], r["symbol"]) == KEY)
    assert row["required_pct"] == D("0.64") and row["eligible"] is False
    # a gap that is wide enough for the raised edge is still quoted
    wide = {KEY: book(bid=99850, ask=100550, t=T0 + timedelta(seconds=10))}  # captured 0.697%, same mid
    await e.on_tick(wide, {KEY: history(T0)}, T0 + timedelta(seconds=10))
    assert e.markets[KEY].bid is not None
    # four hours later the losses count a quarter: 30,000 / 50M = 0.06% -> back at the fixed 0.1%
    t1 = T0 + timedelta(hours=4)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(t1)}, t1)
    assert e.edge_pct(EX) == D("0.1") and e.markets[KEY].bid is not None


def test_adaptive_edge_and_memory_add_up(settings):
    s = adaptive(settings, learning_weight=D("0.5"), learning_half_life_hours=D("24"), learning_prior_trips=D("5"))
    e = engine(s)
    m = e.markets[KEY]
    for _ in range(3):
        sale(e, m, 99200, T0, "timeout")                           # edge 0.24%; memory 3 x -0.8 / 8 = -0.3%
    ev = e.evaluate(m, book())
    assert ev.learned_pct == D("-2.4") / 8
    assert ev.required_pct == D("0.4") + D("0.24") + D("0.5") * D("0.3")     # fees + edge + memory = 0.79%
    other = e.evaluate(e.markets[(EX, "ETH")], book(coin="ETH"))
    assert other.required_pct == D("0.64") and other.learned_pct == 0        # the memory is the market's own


async def test_adaptive_edge_is_rebuilt_from_the_stored_fills_and_cleared_by_a_reset(settings):
    store = MemoryStore()
    e = MarketMaker(adaptive(settings), store, settings.local_exchanges)
    await start(e)
    t1, t2 = T0 + timedelta(seconds=10), T0 + timedelta(seconds=20)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)                                  # bought
    ev = await e.on_tick({KEY: book(bid=97500, ask=98000, t=t2)}, {KEY: hist}, t2)       # stop loss
    assert ev[-1]["reason"] == "stop_loss" and e.edge_loss[EX] == -ev[-1]["realized_tmn"] > 0
    assert e.edge_pct(EX) == D("0.3")
    t3 = T0 + timedelta(minutes=30)
    await e.on_tick({}, {}, t3)                                                         # time passes
    again = MarketMaker(adaptive(settings), store, settings.local_exchanges)
    await again.restore()
    assert again.edge_at[EX] == t2 and again.edge_loss[EX] == -ev[-1]["realized_tmn"]
    again._edge_fade(EX, t3)
    assert abs(again.edge_loss[EX] - e.edge_loss[EX]) < D("1e-15") and again.edge_pct(EX) == e.edge_pct(EX)
    await again.reset()
    assert again.edge_loss == {} and again.edge_pct(EX) == D("0.1")


async def test_after_a_restart_edge_and_memory_are_faded_before_the_first_trades_calls(settings):
    s = adaptive(settings, learning_weight=D("0.5"))
    store = MemoryStore()
    e = MarketMaker(s, store, settings.local_exchanges)
    await start(e)
    t1, t2 = T0 + timedelta(seconds=10), T0 + timedelta(seconds=20)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)
    await e.on_tick({KEY: book(bid=97500, ask=98000, t=t2)}, {KEY: hist}, t2)            # stop loss
    again = MarketMaker(s, store, settings.local_exchanges)
    await again.restore()
    assert again.edge_pct(EX) == D("0.3")                          # as it was at the last fill
    # the server comes back two days later: the first thing the tick asks is which trades to fetch
    t3 = T0 + timedelta(days=2)
    assert again.trade_requests({KEY: book(t=t3)}, t3)[EX] == [COIN]
    assert again.edge_pct(EX) == D("0.1") and again.markets[KEY].mem_at == t3


# ---------------------------------------------------------------- depth check (thin bid side)

def thin(t=T0, deep_at=98000, ex=EX, coin=COIN):
    """Best bid 99,900 with only 1 coin behind it; the rest of the bids sit at `deep_at`."""
    return q(ex, coin, 99900, 100500, ts=t, bids=[(99900, 1), (deep_at, 1000)], asks=[(100500, 1), (100501, 2)])


async def test_no_bid_where_the_bid_side_is_too_thin(settings):
    assert settings.mm.max_exit_drop_pct == D("0.5")               # the default
    e = engine(settings)
    m = e.markets[KEY]
    # one order = 5M / 99,901 = 50.05 coin: 1 sells at 99,900, the other 49.05 at 98,000
    qty = D("5000000") / D("99901")
    walk = (D("99900") + (qty - 1) * D("98000")) / qty
    ev = e.evaluate(m, thin())
    assert ev.exit_drop_pct == (D("99901") - walk) / D("99901") * 100 and D("1.8") < ev.exit_drop_pct < D("1.9")
    await e.on_tick({KEY: thin()}, {KEY: history(T0)}, T0)
    assert m.bid is None and not e.evaluate(m, thin()).eligible
    assert m.status == "bid side too thin: selling one order into it now would drop 1.86% (limit 0.5%)"
    row = next(r for r in e.markets_view({KEY: thin()}) if (r["exchange"], r["symbol"]) == KEY)
    assert row["exit_drop_pct"] == ev.exit_drop_pct and row["eligible"] is False
    # bids close behind the best one (99,500 = 0.40% lower): deep enough, quoted
    t1 = T0 + timedelta(seconds=10)
    ok = thin(t1, deep_at=99500)
    assert D("0.39") < e.evaluate(m, ok).exit_drop_pct < D("0.5")
    await e.on_tick({KEY: ok}, {KEY: history(T0)}, t1)
    assert m.bid is not None
    # the usual test book has little quantity but its levels are one step apart: no drop to speak of
    assert e.evaluate(m, book()).exit_drop_pct < D("0.01")
    # switched off
    off = engine(replace(settings, mm=replace(settings.mm, max_exit_drop_pct=D("0"))))
    await off.on_tick({KEY: thin()}, {KEY: history(T0)}, T0)
    assert off.markets[KEY].bid is not None


async def test_a_thin_bid_side_never_stops_the_ask_and_frees_its_quoting_slot(settings):
    e = engine(settings)                                           # nobitex: max_quoted_markets 2
    m = await start(e)
    t1, t2 = T0 + timedelta(seconds=10), T0 + timedelta(seconds=20)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)            # bought one order
    assert m.inv_qty > 0
    # the bid side thins out (still above the stop loss): no new bid, but the coin stays for sale
    await e.on_tick({KEY: thin(t2, deep_at=99000)}, {KEY: hist}, t2)
    assert m.bid is None and m.ask is not None and m.ask.price == D("100499")
    # a thin market doesn't take a slot from the markets that can be quoted
    e = engine(settings)
    coins = ["BTC", "ETH", "GRAM"]
    books = {(EX, "BTC"): book(), (EX, "ETH"): thin(coin="ETH"), (EX, "GRAM"): book(coin="GRAM")}
    trades = {(EX, c): history(T0, n=n, coin=c) for c, n in zip(coins, (10, 20, 15))}
    await e.on_tick(books, trades, T0)
    assert {c for c in coins if e.markets[(EX, c)].bid} == {"BTC", "GRAM"}   # ETH trades most but is thin


# ---------------------------------------------------------------- stop loss confirmed on the next tick
# Test settings sell at once (stop_loss_confirm_ticks 1); these tests use 2, the real default.

def confirming(settings, ticks=2, **mm):
    return replace(settings, mm=replace(settings.mm, stop_loss_confirm_ticks=ticks, max_inventory_tmn=D("5000000"), **mm))


CRASH = dict(bid=97500, ask=98000)      # 2.4% under our buy at 99,901: past the 2% stop loss


async def bought(e):
    """One order bought at 99,901 on the usual book. Returns (market, trades list, time)."""
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)
    assert m.inv_cost == D("5000000")
    return m, hist, t1


async def test_stop_loss_waits_for_the_next_tick_and_sells_if_the_loss_is_still_there(settings):
    e = engine(confirming(settings))
    m, hist, t1 = await bought(e)
    t2, t3 = t1 + timedelta(seconds=10), t1 + timedelta(seconds=20)
    assert await e.on_tick({KEY: book(t=t2, **CRASH)}, {KEY: hist}, t2) == []      # seen once: not sold yet
    assert m.stop_ticks == 1 and m.inv_qty > 0 and m.unrealized <= -m.inv_cost * D("0.02")
    assert m.bid is None and m.ask is not None                    # no new bid; the coin stays for sale
    assert m.status == "selling inventory (ask held at break-even; at the stop loss, tick 1 of 2: sold at market if it stays there)"
    ev = await e.on_tick({KEY: book(t=t3, **CRASH)}, {KEY: hist}, t3)             # still there: sold
    assert [(x["side"], x["reason"], x["liquidity"]) for x in ev] == [("sell", "stop_loss", "taker")]
    assert m.inv_qty == 0 and m.stop_ticks == 0 and "cooldown after stop_loss" in m.status


async def test_a_swept_book_that_refills_by_the_next_tick_is_not_sold(settings):
    e = engine(confirming(settings))
    m, hist, t1 = await bought(e)
    t2, t3, t4 = (t1 + timedelta(seconds=s) for s in (10, 20, 30))
    assert await e.on_tick({KEY: book(t=t2, **CRASH)}, {KEY: hist}, t2) == [] and m.stop_ticks == 1
    assert await e.on_tick({KEY: book(t=t3)}, {KEY: hist}, t3) == []              # the bids are back
    assert m.stop_ticks == 0 and m.inv_cost == D("5000000") and "stop loss" not in m.status
    assert m.ask is not None and m.ask.price == D("100499")
    # the count starts again: one more bad tick alone does not sell
    assert await e.on_tick({KEY: book(t=t4, **CRASH)}, {KEY: hist}, t4) == [] and m.stop_ticks == 1
    # and the ask still sells it in the ordinary way
    t5 = t4 + timedelta(seconds=10)
    ev = await e.on_tick({KEY: book(t=t5)}, {KEY: hist + [tr("b1", 100600, 100, t5)]}, t5)
    assert [(x["side"], x["reason"]) for x in ev] == [("sell", "quote")] and ev[0]["realized_tmn"] > 0
    assert m.stop_ticks == 0


async def test_a_buy_and_its_stop_loss_no_longer_come_in_the_same_tick(settings):
    # 3 orders per market here, as in the old same-tick case: the crash trades through the resting bid
    e = engine(replace(settings, mm=replace(settings.mm, stop_loss_confirm_ticks=2)))
    m = await start(e)
    t1, t2, t3 = (T0 + timedelta(seconds=s) for s in (10, 20, 30))
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)
    ev = await e.on_tick({KEY: book(t=t2, **CRASH)}, {KEY: hist}, t2)
    assert [(x["side"], x["reason"]) for x in ev] == [("buy", "quote")]           # bought again, not sold
    assert m.stop_ticks == 1 and m.inv_cost == D("10000000")
    assert m.bid is None                                           # and no third order while it waits
    ev = await e.on_tick({KEY: book(t=t3)}, {KEY: hist}, t3)                      # the book is back
    assert ev == [] and m.stop_ticks == 0 and m.inv_cost == D("10000000")


async def test_a_stale_book_neither_confirms_nor_clears_a_pending_stop_loss(settings):
    e = engine(confirming(settings))
    m, hist, t1 = await bought(e)
    t2, t3, t4 = (t1 + timedelta(seconds=s) for s in (10, 20, 30))
    await e.on_tick({KEY: book(t=t2, **CRASH)}, {KEY: hist}, t2)
    assert await e.on_tick({}, {KEY: hist}, t3) == [] and m.stop_ticks == 1 and m.stale    # no fresh book
    ev = await e.on_tick({KEY: book(t=t4, **CRASH)}, {KEY: hist}, t4)
    assert [x["reason"] for x in ev] == ["stop_loss"]


async def test_the_hard_limit_never_waits_and_three_ticks_can_be_asked_for(settings):
    e = engine(confirming(settings, ticks=3))
    m, hist, t1 = await bought(e)
    for i, n in ((1, 1), (2, 2)):
        t = t1 + timedelta(seconds=10 * i)
        assert await e.on_tick({KEY: book(t=t, **CRASH)}, {KEY: hist}, t) == [] and m.stop_ticks == n
    t = t1 + timedelta(seconds=30)
    assert [x["reason"] for x in await e.on_tick({KEY: book(t=t, **CRASH)}, {KEY: hist}, t)] == ["stop_loss"]
    # the hard limit (60 min) sells at market on the first tick past it, whatever the count is
    e = engine(confirming(settings))
    m, hist, t1 = await bought(e)
    t = T0 + timedelta(minutes=60, seconds=10)
    ev = await e.on_tick({KEY: book(t=t)}, {KEY: history(t) + hist[-1:]}, t)
    assert [(x["reason"], x["liquidity"]) for x in ev] == [("timeout", "taker")]


def test_stop_loss_confirmation_is_at_least_one_tick(tmp_path):
    from app.config import load_settings
    from .conftest import TEST_CONFIG
    p = tmp_path / "config.yaml"
    p.write_text(TEST_CONFIG.replace("stop_loss_confirm_ticks: 1", "stop_loss_confirm_ticks: 0"))
    assert load_settings(p).mm.stop_loss_confirm_ticks == 1
    p.write_text(TEST_CONFIG.replace("      stop_loss_confirm_ticks: 1\n", "").replace("  stop_loss_confirm_ticks: 1\n", ""))
    assert load_settings(p).mm.stop_loss_confirm_ticks == 2       # the default when the key is missing


# ---------------------------------------------------------------- soft stop and hard stop
# Test settings have no soft phase (hard stop = stop loss = 2%); these tests use the real 2% / 4%.

def soft(settings, **mm):
    return confirming(settings, hard_stop_loss_pct=D("4"), **mm)


async def test_soft_stop_sells_by_our_ask_below_break_even_and_not_at_market(settings):
    e = engine(soft(settings))
    m, hist, t1 = await bought(e)
    t2, t3, t4 = (t1 + timedelta(seconds=s) for s in (10, 20, 30))
    floor = e.break_even(m, D("1"))
    assert await e.on_tick({KEY: book(t=t2, **CRASH)}, {KEY: hist}, t2) == []      # seen once
    assert m.stop_ticks == 1 and m.bid is None and m.ask.price == floor and m.ask.reason == "quote"
    assert m.status == "selling inventory (ask held at break-even; at the soft stop, tick 1 of 2)"
    assert await e.on_tick({KEY: book(t=t3, **CRASH)}, {KEY: hist}, t3) == []      # confirmed: still no market sale
    assert m.inv_cost == D("5000000") and m.bid is None
    assert m.ask.price == D("97999") < floor and m.ask.reason == "stop_loss"       # best ask - step
    assert m.status == "selling inventory (soft stop: ask below break-even (sold at market at a 4% loss))"
    at_market = m.unrealized                                                       # what the old stop would have lost
    ev = await e.on_tick({KEY: book(t=t4, **CRASH)}, {KEY: hist + [tr("b1", 98000, 100, t4)]}, t4)
    assert [(x["side"], x["reason"], x["liquidity"]) for x in ev] == [("sell", "stop_loss", "maker")]
    assert at_market < ev[0]["realized_tmn"] < 0                                   # a loss, but a smaller one
    assert m.inv_qty == 0 and m.stop_ticks == 0 and "cooldown after stop_loss" in m.status


async def test_soft_stop_ends_when_the_loss_shrinks_and_the_ask_returns_to_break_even(settings):
    e = engine(soft(settings))
    m, hist, t1 = await bought(e)
    t2, t3, t4, t5 = (t1 + timedelta(seconds=s) for s in (10, 20, 30, 40))
    for t in (t2, t3):
        await e.on_tick({KEY: book(t=t, bid=97500, ask=99000)}, {KEY: hist}, t)
    assert m.ask.reason == "stop_loss" and m.ask.price == D("98999")
    # half way back: the loss is under 2% again, but the best ask is still under break-even
    # (bids that rose past our resting ask would have bought it: that is an ordinary fill)
    assert await e.on_tick({KEY: book(t=t4, bid=98900, ask=99500)}, {KEY: hist}, t4) == []
    assert m.stop_ticks == 0 and m.ask.price == e.break_even(m, D("1")) and m.ask.reason == "quote"
    assert m.status == "selling inventory (inventory full; ask held at break-even)"
    # at the soft stop with the asks untouched (the bids emptied, the price did not fall): an ordinary ask
    hollow = q(EX, COIN, 97500, 100500, ts=t5, bids=[(97500, 1000)], asks=[(100500, 1), (100501, 2)])
    await e.on_tick({KEY: hollow}, {KEY: hist}, t5)
    t6 = t5 + timedelta(seconds=10)
    hollow = q(EX, COIN, 97500, 100500, ts=t6, bids=[(97500, 1000)], asks=[(100500, 1), (100501, 2)])
    assert await e.on_tick({KEY: hollow}, {KEY: hist}, t6) == []
    assert m.stop_ticks == 2 and m.ask.price == D("100499") and m.ask.reason == "quote" and m.bid is None
    assert m.status == "selling inventory (at the soft stop)"


async def test_hard_stop_sells_at_market_once_confirmed(settings):
    e = engine(soft(settings))
    m, hist, t1 = await bought(e)
    t2, t3 = t1 + timedelta(seconds=10), t1 + timedelta(seconds=20)
    deep = dict(bid=95500, ask=96000)                             # 4.4% under our buy
    assert await e.on_tick({KEY: book(t=t2, **deep)}, {KEY: hist}, t2) == []
    assert m.hard_ticks == 1 and m.stop_ticks == 1 and m.unrealized <= -m.inv_cost * D("0.04")
    ev = await e.on_tick({KEY: book(t=t3, **deep)}, {KEY: hist}, t3)
    assert [(x["side"], x["reason"], x["liquidity"]) for x in ev] == [("sell", "stop_loss", "taker")]
    assert m.inv_qty == 0 and m.hard_ticks == 0 and m.stop_ticks == 0
    # one deep tick followed by a soft one: the hard count starts again, the soft one goes on
    e = engine(soft(settings))
    m, hist, t1 = await bought(e)
    await e.on_tick({KEY: book(t=t2, **deep)}, {KEY: hist}, t2)
    assert await e.on_tick({KEY: book(t=t3, **CRASH)}, {KEY: hist}, t3) == []
    assert m.hard_ticks == 0 and m.stop_ticks == 2 and m.ask.reason == "stop_loss"


async def test_soft_stop_sale_starts_the_cooldown_and_counts_as_a_forced_exit_after_a_restart(settings):
    s = soft(settings, adaptive_edge_max_pct=D("0.3"))
    store = MemoryStore()
    e = MarketMaker(s, store, [EX])
    await e.restore()
    m, hist, t1 = await bought(e)
    t2, t3, t4 = (t1 + timedelta(seconds=x) for x in (10, 20, 30))
    for t in (t2, t3):
        await e.on_tick({KEY: book(t=t, **CRASH)}, {KEY: hist}, t)
    await e.on_tick({KEY: book(t=t4, **CRASH)}, {KEY: hist + [tr("b1", 98000, 100, t4)]}, t4)
    again = MarketMaker(s, store, [EX])
    await again.restore()
    b = again.markets[KEY]
    assert b.inv_qty == 0 and b.cooldown_reason == "stop_loss" and b.cooldown_until == m.cooldown_until
    assert again.edge_loss[EX] == e.edge_loss[EX] > 0 and again.realized == e.realized < 0


def test_hard_stop_is_never_under_the_soft_stop(tmp_path):
    from app.config import load_settings
    from .conftest import TEST_CONFIG
    p = tmp_path / "config.yaml"
    p.write_text(TEST_CONFIG.replace("hard_stop_loss_pct: 2", "hard_stop_loss_pct: 1"))
    assert load_settings(p).mm.hard_stop_loss_pct == D("2")       # clamped: equal = no soft phase
    p.write_text(TEST_CONFIG.replace("      hard_stop_loss_pct: 2\n", "").replace("  hard_stop_loss_pct: 2\n", ""))
    assert load_settings(p).mm.hard_stop_loss_pct == D("4")       # the default when the key is missing


# ---------------------------------------------------------------- proven markets
# Off in the test settings (proven_min_trips 0); these tests use the real defaults: 3 trips, above 0.

def proving(settings, **mm):
    return replace(settings, mm=replace(settings.mm, proven_min_trips=D("3"), proven_min_memory_pct=D("0"), **mm))


async def test_a_market_whose_own_round_trips_lost_gets_no_bid_but_still_sells(settings):
    e = engine(proving(settings))
    m = e.markets[KEY]
    trip(e, m, "0.3", T0)
    trip(e, m, "-0.8", T0)                                         # 2 trips, net -0.5: too few to judge
    assert not e.switched_off(m) and e.evaluate(m, book()).off is False
    await e.on_tick({KEY: book()}, {KEY: history(T0)}, T0)         # baseline
    t1 = T0 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0)}, t1)
    assert m.bid is not None                                       # still quoted
    trip(e, m, "0.2", t1)                                          # a third trip 10 s later: the first two have
    assert D("2.99") < m.mem_trips < 3 and not e.switched_off(m)   # faded a little, so it is not 3 yet
    trip(e, m, "0", t1)                                            # a fourth: -0.3 in all, 3.99 trips
    assert e.switched_off(m) and D("-0.034") < e.learned_pct(m) < D("-0.033")
    t2 = t1 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t2)}, {KEY: history(T0)}, t2)
    ev = e.evaluate(m, book(t=t2))
    assert m.bid is None and ev.off and not ev.eligible
    assert m.status == ("switched off: its round trips averaged -0.03% (must be above 0% after 3 round trips); "
                        "tried again as they fade")
    row = next(r for r in e.markets_view({KEY: book(t=t2)}) if (r["exchange"], r["symbol"]) == KEY)
    assert row["off"] is True and row["eligible"] is False
    assert e.evaluate(e.markets[(EX, "ETH")], book(coin="ETH")).off is False      # every market on its own record
    # coin it holds is still offered for sale
    e._book(m, "buy", D("99901"), D("50"), D(0), "maker", t2)
    t3 = t2 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t3)}, {KEY: history(T0)}, t3)
    assert m.bid is None and m.ask is not None and m.ask.price == D("100499")


async def test_a_switched_off_market_is_tried_again_when_its_trips_have_faded(settings):
    e = engine(proving(settings))
    m = e.markets[KEY]
    for pct in ("-0.8", "0.1", "0.1"):
        trip(e, m, pct, T0)
    assert e.switched_off(m)
    later = T0 + timedelta(hours=1)                                # 3 trips count as 2.9: under 3 again
    e._fade(m, later)
    assert m.mem_trips < 3 and e.learned_pct(m) < 0 and not e.switched_off(m)
    await e.on_tick({KEY: book(t=later)}, {KEY: history(later)}, later)
    t = later + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t)}, {KEY: history(later)}, t)
    assert m.bid is not None
    # a market that earned stays on, however many trips it has
    good = e.markets[(EX, "ETH")]
    for _ in range(6):
        trip(e, good, "0.1", T0)
    assert not e.switched_off(good)
    # exactly at the limit is not above it
    flat = e.markets[(EX, "GRAM")]
    for pct in ("0.2", "-0.2", "0"):
        trip(e, flat, pct, T0)
    assert e.learned_pct(flat) == 0 and e.switched_off(flat)


async def test_proven_markets_free_the_slot_spend_no_trades_call_and_survive_a_restart(settings):
    s = proving(settings)
    store = MemoryStore()
    e = MarketMaker(s, store, [EX])
    await e.restore()
    m = e.markets[KEY]
    for i, price in enumerate((99200, 100100, 100100, 100000)):   # four stored round trips, -0.6% in all
        t = T0 + timedelta(minutes=i)
        await e._fill(m, "buy", D("100000"), D("50"), "maker", "quote", t)
        await e._fill(m, "sell", D(price), D("50"), "maker", "quote", t)
    assert e.switched_off(m)
    again = MarketMaker(s, store, [EX])
    await again.restore()
    assert again.switched_off(again.markets[KEY]) and again.markets[KEY].mem_trips == m.mem_trips
    now = T0 + timedelta(minutes=5)
    books = {(EX, c): book(t=now, coin=c) for c in ("BTC", "ETH", "GRAM")}
    assert COIN not in again.trade_requests(books, now)[EX]        # neither a candidate nor scanned
    # switched off in the settings: quoted like any other
    off = MarketMaker(replace(s, mm=replace(s.mm, proven_min_trips=D("0"))), store, [EX])
    await off.restore()
    assert not off.switched_off(off.markets[KEY]) and COIN in off.trade_requests(books, now)[EX]


# ---------------------------------------------------------------- lively markets

def lively(settings, **mm):
    """The lively-market check on, for Nobitex (its adapter can fetch the 1-minute price history)."""
    e = engine(replace(settings, mm=replace(settings.mm, **{"min_price_move_pct": D("0.25"),
                                                            "price_move_window_minutes": 60, **mm})))
    e.history_exchanges = {EX}
    return e


def candles(t, prices):
    """One finished 1-minute candle per price, the last one starting 60 s before `t`."""
    end = int(t.timestamp()) - 60
    return [(end - 60 * (len(prices) - 1 - i), D(str(p))) for i, p in enumerate(prices)]


STILL = [100000] * 60                                   # the price never changed
JUMPY = [100000, 100500] * 30                           # +0.5% / -0.4975% every minute


def test_price_move_is_the_typical_change_from_one_minute_to_the_next():
    now = T0.timestamp()
    # one change of 1% in a 5-minute window: sqrt(1 / 4 minutes) = 0.5
    assert price_move_pct(candles(T0, [100, 101]), now, 5) == D("0.5")
    assert price_move_pct(candles(T0, [100, 100, 100, 101, 101]), now, 5) == D("0.5")
    assert price_move_pct(candles(T0, STILL), now, 60) == 0
    assert D("0.49") < price_move_pct(candles(T0, JUMPY), now, 60) < D("0.5")
    # the candle still being built and candles before the window are left out
    unfinished = [(int(now) - 30, D("200"))]
    old = [(int(now) - 3600, D("50"))]
    assert price_move_pct(candles(T0, [100, 101]) + unfinished + old, now, 5) == D("0.5")
    assert price_move_pct([], now, 60) == 0 and price_move_pct(candles(T0, [100]), now, 60) == 0
    # a market that hardly trades (few candles) counts its missing minutes as no change
    assert price_move_pct(candles(T0, [100, 101]), now, 60) < D("0.14")


async def test_no_bid_while_the_markets_own_price_stands_still(settings):
    e = lively(settings)
    m = e.markets[KEY]
    books = {KEY: book()}
    assert e.history_requests(books, T0) == {EX: [COIN]}            # its gap pays: measure it
    await e.on_tick(books, {KEY: history(T0)}, T0)
    assert m.bid is None and m.status == "price movement not measured yet"
    e.note_closes(KEY, candles(T0, STILL), T0)
    assert m.move_pct == 0 and e.too_still(m)
    t1 = T0 + timedelta(seconds=10)
    assert e.history_requests({KEY: book(t=t1)}, t1) == {EX: []}    # measured 10 s ago: not due yet
    assert e.trade_requests({KEY: book(t=t1)}, t1)[EX] == []        # and no trades call spent on it
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(T0)}, t1)
    ev = e.evaluate(m, book(t=t1))
    assert m.bid is None and ev.gap_ok and not ev.eligible
    assert m.status == "still price: it moved 0.00% a minute over the last 60 min (needs 0.25%)"
    row = next(r for r in e.markets_view({KEY: book(t=t1)}) if (r["exchange"], r["symbol"]) == KEY)
    assert row["move_pct"] == 0 and row["move_at"] == T0 and row["eligible"] is False
    # coin it holds is still offered for sale
    e._book(m, "buy", D("99901"), D("50"), D(0), "maker", t1)
    t2 = t1 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t2)}, {KEY: history(T0)}, t2)
    assert m.bid is None and m.ask is not None and m.ask.price == D("100499")


async def test_a_lively_market_is_bid_and_an_old_measure_is_forgotten(settings):
    e = lively(settings)
    m = e.markets[KEY]
    e.note_closes(KEY, candles(T0, JUMPY), T0)
    assert D("0.49") < m.move_pct < D("0.5") and not e.too_still(m)
    assert e.trade_requests({KEY: book()}, T0)[EX] == [COIN]
    await e.on_tick({KEY: book()}, {KEY: history(T0)}, T0)
    assert m.bid is not None and m.bid.price == D("99901")
    t1 = T0 + timedelta(seconds=70)
    assert e.history_requests({KEY: book(t=t1)}, t1) == {EX: [COIN]}     # a new candle can exist: measure again
    # the history calls keep failing: after 10 minutes the old measure says nothing any more
    e.note_history_error(KEY, "ReadTimeout")
    t2 = T0 + timedelta(minutes=10, seconds=10)
    await e.on_tick({KEY: book(t=t2)}, {KEY: history(t2)}, t2)
    assert m.move_pct is None and m.bid is None
    assert m.status == "price movement not measured yet (ReadTimeout)"
    e.note_closes(KEY, candles(t2, JUMPY), t2)
    assert m.move_error is None
    t3 = t2 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t3)}, {KEY: history(t3)}, t3)
    assert m.bid is not None


async def test_price_history_is_asked_only_where_the_gap_pays_never_measured_first(settings):
    e = lively(settings)
    eth, xrp = (EX, "ETH"), (EX, "XRP")
    books = {KEY: book(), eth: book(coin="ETH"), xrp: book(99900, 100100, coin="XRP")}     # XRP: gap too narrow
    e.note_closes(KEY, candles(T0, JUMPY), T0 - timedelta(minutes=2))
    assert e.history_requests(books, T0) == {EX: ["ETH", COIN]}
    e.note_closes(eth, candles(T0, STILL), T0 - timedelta(minutes=5))
    assert e.history_requests(books, T0) == {EX: ["ETH", COIN]}          # oldest measure first
    # an exchange whose adapter has no price history is not held back, and the check can be switched off
    wal = ("wallex", COIN)
    await e.on_tick({wal: book(ex="wallex")}, {wal: history(T0, ex="wallex")}, T0)
    assert e.markets[wal].bid is not None and "wallex" not in e.history_requests({wal: book(ex="wallex")}, T0)
    off = lively(settings, min_price_move_pct=D("0"))
    assert off.history_requests({KEY: book()}, T0) == {}
    await off.on_tick({KEY: book()}, {KEY: history(T0)}, T0)
    assert off.markets[KEY].bid is not None


# ---------------------------------------------------------------- the exchange's own order rules

def ruled(settings, step="0.01", low="50000"):
    """One order per market on an exchange whose rules are read: quantity step 0.01 coin, smallest
    order 50,000."""
    e = engine(replace(settings, mm=replace(settings.mm, max_inventory_tmn=D("5000000"))))
    e.rule_exchanges = {EX}
    e.rules[KEY] = OrderRule(D(step) if step else None, D(low) if low else None)
    return e


async def test_a_buy_is_a_whole_number_of_the_exchanges_quantity_steps(settings):
    e = ruled(settings)
    m = await start(e)
    # 5,000,000 / 99,901 = 50.0495...: rounded DOWN to the step, never up over the order
    assert m.bid.qty == D("50.04") and m.bid.qty * m.bid.price <= D("5000000")
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    ev = await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)
    assert ev[0]["qty"] == D("50.04") and m.inv_cost == D("50.04") * D("99901")
    assert m.ask.qty == D("50.04") and m.bid is None                # all of it out, nothing more bought
    # an exchange whose rules are not read is quoted as before, to the last decimal
    e = engine(settings)
    m = await start(e)
    assert m.bid.qty == D("5000000") / D("99901")


async def test_no_bid_until_the_exchanges_order_rules_are_known(settings):
    e = engine(settings)
    e.rule_exchanges = {EX}                                         # rules are read here, none known yet
    m = await start(e)
    assert m.bid is None and m.status == "no bid: the exchange's order rules for this market are not known yet"
    e.rules[KEY] = OrderRule(D("0.001"), D("50000"))
    t1 = T0 + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(t1)}, t1)
    assert m.bid.qty == D("50.049") and m.status == "bidding"
    # a buy under the exchange's smallest order is not placed either
    e = ruled(settings, low="6000000")
    m = await start(e)
    assert m.bid is None and "under the exchange's smallest order (6000000 Toman)" in m.status


async def test_a_leftover_under_the_smallest_order_is_not_sold_alone(settings):
    e = ruled(settings)
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)             # bought 50.04 at 99,901
    assert m.ask.qty == D("50.04")
    t2 = T0 + timedelta(seconds=20)
    hist += [tr("b1", 100499, "49.8", t2)]                          # buyers take 49.8 of our ask
    ev = await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2)
    assert [(x["side"], x["qty"]) for x in ev] == [("sell", D("49.8"))]
    # 0.24 coin is left, worth 23,976: the exchange takes no order under 50,000
    assert m.inv_qty == D("0.24") and m.ask is None
    assert "leftover under the exchange's smallest order (50000 Toman): sold with this market's next buy" in m.status
    # ... but the market is bought again: the bid tops the leftover up to one order
    assert m.bid.qty == D("49.80") and m.bid.qty * m.bid.price + m.inv_cost <= D("5000000")
    # neither the hold limit nor the hard limit acts on a leftover: nothing is sold at market
    t3 = T0 + timedelta(minutes=61)
    assert await e.on_tick({KEY: book(t=t3)}, {KEY: history(t3)}, t3) == []
    assert m.inv_qty == D("0.24") and m.ask is None and m.bid is not None and m.stop_ticks == 0
    # the bid fills: the leftover is sold together with the new coin, and the hold limit counts
    # from this buy, not from the first one an hour ago
    t4 = t3 + timedelta(seconds=10)
    ev = await e.on_tick({KEY: book(t=t4)}, {KEY: history(t3) + [tr("s2", 99900, 100, t4)]}, t4)
    assert [(x["side"], x["qty"]) for x in ev] == [("buy", D("49.80"))]
    assert m.inv_qty == D("50.04") and m.inv_since == t4
    assert m.ask.qty == D("50.04") and m.ask.reason == "quote"
    # the same after a restart: replaying the fills finds the same start of the position
    store = e.store
    again = MarketMaker(e.s, store, e.s.local_exchanges)
    again.rule_exchanges, again.rules = {EX}, dict(e.rules)
    await again.restore()
    assert again.markets[KEY].inv_qty == D("50.04") and again.markets[KEY].inv_since == t4


async def test_coin_worth_the_smallest_order_is_still_sold(settings):
    e = ruled(settings)
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)
    t2 = T0 + timedelta(seconds=20)
    hist += [tr("b1", 100499, "49", t2)]                            # 1.04 coin left: 103,896 at the bid
    await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2)
    assert m.inv_qty == D("1.04") and m.ask.qty == D("1.04")
    assert "leftover" not in m.status


async def test_fills_of_an_exchange_that_was_removed_keep_their_result(settings):
    """An exchange taken out of the app: no reset is needed. Its stored fills still count in the
    realized PnL and in the cash, its capital no longer does, it is not quoted, and the profit
    stored with each snapshot stays equity minus the capital."""
    store = MemoryStore()
    for side, price, realized in (("buy", "1000", "0"), ("sell", "1010", "10")):
        store.fills.append({"id": len(store.fills) + 1, "ts": T0, "exchange": "oldex", "symbol": "BTC", "side": side,
                            "price": D(price), "qty": D("5"), "notional_tmn": D(price) * 5, "fee_tmn": D("20"),
                            "liquidity": "maker", "reason": "quote", "realized_tmn": D(realized),
                            "inv_qty_after": D("0"), "inv_cost_after": D("0")})
    e = MarketMaker(settings, store, ["nobitex", "wallex"])
    await e.restore()
    t = e.totals(T0)
    assert t["starting_capital"] == D("200000000")
    assert t["realized_pnl"] == D("10") and t["equity"] == D("200000010")      # 50 - 2 x 20
    assert t["equity"] == t["starting_capital"] + t["realized_pnl"] + t["unrealized_pnl"]
    assert set(e.exchange_balances()) == {"nobitex", "wallex"}
    await e.on_tick({("oldex", "BTC"): q("oldex", "BTC", "1000", "1020")}, {}, T0 + timedelta(seconds=10))
    assert e.markets[("oldex", "BTC")].bid is None and e.fill_count == 2      # never quoted again


async def test_our_own_smallest_sell_is_used_where_it_is_larger_than_the_exchanges(settings):
    """`min_sell_tmn` above the exchange's own smallest order: coin worth less than it is a
    leftover (no ask, no market sale, no hold limit) and is sold with the market's next buy."""
    own = replace(settings, mm=replace(settings.mm, min_sell_tmn=D("500000")))
    e = ruled(own)                                                  # the exchange itself: 50,000
    m = await start(e)
    assert e.min_sell(m) == D("500000")
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)             # bought 50.04 at 99,901
    t2 = T0 + timedelta(seconds=20)
    hist += [tr("b1", 100499, "47", t2)]                            # 3.04 coin left: 303,696 at the bid
    await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2)
    assert m.inv_qty == D("3.04") and m.ask is None and m.bid is not None
    assert "leftover under the smallest sell (500000 Toman): sold with this market's next buy" in m.status
    t3 = T0 + timedelta(minutes=61)                                 # past the hard limit: nothing is sold
    assert await e.on_tick({KEY: book(t=t3)}, {KEY: history(t3)}, t3) == []
    assert m.inv_qty == D("3.04") and m.ask is None
    t4 = t3 + timedelta(seconds=10)                                 # the next buy: all of it is for sale again
    await e.on_tick({KEY: book(t=t4)}, {KEY: history(t3) + [tr("s2", 99900, 100, t4)]}, t4)
    assert m.inv_qty == D("50.04") and m.ask.qty == D("50.04") and m.inv_since == t4

    # coin worth more than our minimum is still sold on its own
    e = ruled(own)
    m = await start(e)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)
    hist += [tr("b1", 100499, "44", t2)]                            # 6.04 coin left: 603,396 at the bid
    await e.on_tick({KEY: book(t=t2)}, {KEY: hist}, t2)
    assert m.inv_qty == D("6.04") and m.ask.qty == D("6.04") and "leftover" not in m.status

    # off (0), or smaller than the exchange's own: the exchange's own smallest order stands
    assert ruled(settings).min_sell(m) == D("50000")
    assert ruled(replace(settings, mm=replace(settings.mm, min_sell_tmn=D("1000")))).min_sell(m) == D("50000")


# ---------------------------------------------------------------- steady bids

def steady(settings, pct="4", hours="6"):
    return replace(settings, mm=replace(settings.mm, max_bid_drop_pct=D(pct), bid_drop_block_hours=D(hours)))


async def ticks(e, books, t0=T0):
    """One tick every 10 s with these (bid, ask) books; returns the time of the last one."""
    t = t0
    for i, (bid, ask) in enumerate(books):
        t = t0 + timedelta(seconds=10 * i)
        await e.on_tick({KEY: book(bid=bid, ask=ask, t=t)}, {KEY: history(t)}, t)
    return t


async def test_no_new_bid_after_the_best_bid_collapsed(settings):
    """20 Dec 2026, Wallex LTC/USDT: the best bid went from 43.77 to 36.01 for two ticks and came
    back; coin held was sold there by the hard stop. Such a market gets no new bid for a while."""
    e = engine(steady(settings))
    m = e.markets[KEY]
    calm = [(99900, 100500)] * 4
    t = await ticks(e, calm + [(90000, 100500)])
    assert m.bid is None and m.status.startswith("gap wider than")      # the tick of the collapse
    assert m.drop_pct == (D(99900) - D(90000)) / D(99900) * 100 and m.drop_until == t + timedelta(hours=6)
    t1 = t + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t1)}, {KEY: history(t1)}, t1)          # the bid is back
    assert m.bid is None and m.status.startswith("bid collapsed: its best bid fell 9.9% under")
    assert not e.evaluate(m, book(t=t1)).eligible
    assert e.trade_requests({KEY: book(t=t1)}, t1)[EX] == []            # no trades call spent on it
    assert e.history_requests({KEY: book(t=t1)}, t1).get(EX, []) == []
    t2 = t + timedelta(hours=5, minutes=59)
    await e.on_tick({KEY: book(t=t2)}, {KEY: history(t2)}, t2)
    assert m.bid is None
    t3 = t + timedelta(hours=6, seconds=10)
    await e.on_tick({KEY: book(t=t3)}, {KEY: history(t3)}, t3)
    assert m.bid is not None and m.drop_until is None and m.status == "bidding"


async def test_steady_bids_off_by_default_and_a_slow_fall_is_not_a_collapse(settings):
    assert settings.mm.max_bid_drop_pct == 0
    e = engine(settings)                                                 # off: bid again at once
    await ticks(e, [(99900, 100500)] * 4 + [(90000, 100500), (99900, 100500)])
    assert e.markets[KEY].bid is not None and e.markets[KEY].drop_until is None
    e = engine(steady(settings))                                         # 0.5% a tick, 4% in 80 s
    await ticks(e, [(99900 - 500 * i, 100500 - 500 * i) for i in range(9)])
    assert e.markets[KEY].drop_until is None and e.markets[KEY].bid is not None
    e = engine(steady(settings))                                         # too little history: no verdict
    await ticks(e, [(99900, 100500)] * 2 + [(90000, 100500)])
    assert e.markets[KEY].drop_until is None
    e = engine(steady(settings))                                         # old bids say nothing about now
    t = await ticks(e, [(99900, 100500)] * 4)
    late = t + timedelta(minutes=30)
    await e.on_tick({KEY: book(bid=90000, ask=90500, t=late)}, {KEY: history(late)}, late)
    assert e.markets[KEY].drop_until is None


async def test_a_collapsed_bid_never_holds_back_the_ask(settings):
    settings = steady(settings)
    e = engine(replace(settings, mm=replace(settings.mm, stop_loss_confirm_ticks=2)))
    m = await start(e)
    t1 = T0 + timedelta(seconds=10)
    hist = history(T0) + [tr("s1", 99900, 100, t1)]
    await e.on_tick({KEY: book(t=t1)}, {KEY: hist}, t1)                  # our bid is filled
    assert m.inv_qty > 0 and m.ask is not None
    for i, bid in enumerate((99900, 99900, 99000, 99900)):               # the bid drops 0.9%: no collapse
        t = t1 + timedelta(seconds=10 * (i + 1))
        await e.on_tick({KEY: book(bid=bid, t=t)}, {KEY: hist}, t)
    assert m.drop_until is None
    t = t + timedelta(seconds=10)
    await e.on_tick({KEY: book(bid=95000, t=t)}, {KEY: hist}, t)         # one tick 4.9% under: a collapse
    assert m.drop_until is not None and m.inv_qty > 0                    # (the stop needs two ticks)
    t = t + timedelta(seconds=10)
    await e.on_tick({KEY: book(t=t)}, {KEY: hist}, t)
    assert m.ask is not None and m.bid is None                           # the coin is still for sale


async def test_a_collapsed_bid_survives_a_restart(settings):
    class Stored(MemoryStore):
        async def load_bids(self, hours):
            assert hours == D("6")
            rows = [(T0 + timedelta(seconds=10 * i), EX, COIN, D(99900)) for i in range(4)]
            return rows + [(T0 + timedelta(seconds=40), EX, COIN, D(90000)), (T0 + timedelta(seconds=40), "gone", "X", D(1))]
    e = MarketMaker(steady(settings), Stored(), settings.local_exchanges)
    await e.restore()
    m = e.markets[KEY]
    assert m.drop_until == T0 + timedelta(seconds=40, hours=6)
    t = T0 + timedelta(minutes=5)
    await e.on_tick({KEY: book(t=t)}, {KEY: history(t)}, t)
    assert m.bid is None and m.status.startswith("bid collapsed")
    off = MarketMaker(settings, Stored(), settings.local_exchanges)      # rule off: the books are not read
    await off.restore()
    assert off.markets[KEY].drop_until is None
