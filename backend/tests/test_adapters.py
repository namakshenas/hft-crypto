import time
from decimal import Decimal

import httpx
import pytest

from app.adapters.base import BaseAdapter, RateLimited


def make_adapter(settings, handler, interval):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    a = BaseAdapter("wallex", settings, client)
    a.request_interval = interval
    return a, client


async def test_429_is_retried_once_after_retry_after(settings):
    calls = []

    def handler(request):
        calls.append(time.monotonic())
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "0.2"})
        return httpx.Response(200, json={"ok": True})

    a, client = make_adapter(settings, handler, 0)
    assert await a.get_json("https://x/ob") == {"ok": True}
    assert len(calls) == 2 and calls[1] - calls[0] >= 0.19
    await client.aclose()


async def test_second_429_raises(settings):
    a, client = make_adapter(settings, lambda r: httpx.Response(429, headers={"retry-after": "0"}), 0)
    try:
        await a.get_json("https://x/ob")
        raise AssertionError("expected RateLimited")
    except RateLimited:
        pass
    await client.aclose()


async def test_nobitex_backoff_stops_every_request_until_it_passes(settings):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, json={"status": "failed", "code": "TooManyRequests", "backOff": 12})

    a, client = make_adapter(settings, handler, 0)
    for _ in range(2):
        try:
            await a.get_json("https://x/trades")
            raise AssertionError("expected RateLimited")
        except RateLimited:
            pass
    assert len(calls) == 1                       # no retry within 12 s, and the 2nd call never left
    assert a._next_request_at - time.monotonic() > 10
    await client.aclose()


async def test_requests_are_spaced(settings):
    import asyncio
    starts = []

    def handler(request):
        starts.append(time.monotonic())
        return httpx.Response(200, json={})

    a, client = make_adapter(settings, handler, 0.1)
    await asyncio.gather(*(a.get_json(f"https://x/{i}") for i in range(4)))
    gaps = [b - a_ for a_, b in zip(starts, starts[1:])]
    assert all(g >= 0.095 for g in gaps), gaps
    await client.aclose()


def test_limits_from_config():
    """config.yaml names only exchanges that have an adapter, and stays inside their limits with
    both simulations added up (they call from one IP)."""
    import yaml
    from app.adapters import LOCAL_ADAPTERS
    from app.config import BACKEND_DIR, load_settings
    raw = yaml.safe_load((BACKEND_DIR / "config.yaml").read_text())
    assert set(raw["exchanges"]) == set(LOCAL_ADAPTERS) == {"nobitex", "wallex"}
    for block in raw["simulations"].values():
        assert set(block.get("exchanges") or {}) <= set(LOCAL_ADAPTERS)
    s = load_settings()
    assert s.local_exchanges == ["nobitex", "wallex"]
    assert s.exchange("nobitex").trade_requests_per_minute <= 60    # Nobitex docs: trades 60/min
    # one book request per market per tick, in each of the two simulations: Nobitex allows 300
    books = 2 * len(raw_coins()) * 60 / s.fetch_interval_seconds
    assert books <= 0.85 * 300


def raw_coins():
    from pathlib import Path
    line = next(x for x in (Path(__file__).parents[2] / ".env.example").read_text().splitlines() if x.startswith("COINS="))
    return line.split("=", 1)[1].split(",")


def test_trade_budget_shares_the_overall_cap(settings):
    a, _ = make_adapter(settings, lambda r: httpx.Response(200), 0)
    a.max_rpm, a.trade_rpm = 0, 36
    assert a.trade_budget() == 6                 # 36/min at 10 s ticks
    now = time.monotonic()
    a._recent_trade_requests.extend([now - 1] * 33)
    assert a.trade_budget() == 3                 # what's left of the minute
    a.max_rpm = 48
    a._recent_requests.extend([now - 1] * 47)
    assert a.trade_budget() == 1                 # and of the overall cap
    a.trade_rpm = 0
    assert a.trade_budget() == 0


def test_request_budget_per_tick_and_per_minute(settings):
    a, _ = make_adapter(settings, lambda r: httpx.Response(200), 0)
    a.max_rpm = 0
    assert a.request_budget() is None          # no limit configured
    a.max_rpm = 48                             # 10 s ticks -> 8 per tick
    assert a.request_budget() == 8
    now = time.monotonic()
    a._recent_requests.extend([now - 70] * 5 + [now - 1] * 44)   # 5 expire, 44 still count
    assert a.request_budget() == 4


def test_steady_ticks_always_get_the_full_budget(settings):
    a, _ = make_adapter(settings, lambda r: httpx.Response(200), 0)
    a.max_rpm = 48
    now = time.monotonic()
    # Six earlier ticks of 8 requests, 10 s apart; the oldest started exactly 60 s ago.
    a._recent_requests.extend(now - 60 + 10 * k + 0.3 * i for k in range(6) for i in range(8))
    assert a.request_budget() == 8


# ---------------------------------------------------------------- order books, one request per market

WALLEX_BOOK = {"result": {"bid": [{"price": 100, "quantity": 1, "sum": "100"}, {"price": 99, "quantity": 2}],
                          "ask": [{"price": 101, "quantity": 1}, {"price": 102, "quantity": 3}]}, "success": True}
NOBITEX_BOOK = {"status": "ok", "lastUpdate": 1797403078398, "bids": [["1000", "1"], ["990", "2"]],
                "asks": [["1010", "1"], ["1020", "3"]]}


def book_adapter(cls_name, settings, coins, rpm=0, handler=None, book=None):
    """An adapter whose market list is known (no status call), answering every book request."""
    import importlib
    cls = getattr(importlib.import_module(f"app.adapters.{cls_name.lower()}"), f"{cls_name}Adapter")
    urls = []

    def default(request):
        urls.append(str(request.url))
        return httpx.Response(200, json=book)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler or default))
    a = cls(cls_name.lower(), settings, client)
    a.max_rpm = rpm
    a.tradable = {a.symbol_of(c) for c in coins}
    a._status_loaded_at = time.monotonic()     # the market list is known: no status call
    return a, urls, client


async def test_only_the_markets_we_trade_are_downloaded(settings):
    """One small request per market. Never an exchange's all-markets answer: Wallex's is 1 MB
    each time, which at one every 10 s used up the server's traffic."""
    a, urls, client = book_adapter("Wallex", settings, ["BTC", "ETH"], book=WALLEX_BOOK)
    quotes = await a.fetch(["BTC", "ETH", "GRAM"])           # GRAM is not listed there: skipped
    assert sorted(q.symbol for q in quotes) == ["BTC", "ETH"]
    assert sorted(urls) == ["https://api.wallex.ir/v1/depth?symbol=BTCTMN", "https://api.wallex.ir/v1/depth?symbol=ETHTMN"]
    q = quotes[0]
    assert (q.bid, q.ask, q.bid_qty) == (Decimal("100"), Decimal("101"), Decimal("1")) and len(q.bid_levels) == 2
    await client.aclose()

    a, urls, client = book_adapter("Nobitex", settings, ["BTC"], book=NOBITEX_BOOK)
    quotes = await a.fetch(["BTC", "ETH"])
    assert urls == ["https://apiv2.nobitex.ir/v3/orderbook/BTCIRT"]
    q = quotes[0]                                            # Toman markets are in Rial: divided by 10
    assert (q.bid, q.ask) == (Decimal("100"), Decimal("101")) and q.exchange_ts is not None
    await client.aclose()
    assert not any("all" in u for u in urls)


async def test_a_coin_listed_under_its_old_name_is_found(settings):
    # GRAM is the former TON: the exchange's own market list says which name it trades under
    a, urls, client = book_adapter("Wallex", settings, ["BTC", "TON"], book=WALLEX_BOOK)
    assert [q.symbol for q in await a.fetch(["GRAM"])] == ["GRAM"]
    assert urls == ["https://api.wallex.ir/v1/depth?symbol=TONTMN"] and a.native["GRAM"] == "TONTMN"
    await client.aclose()


async def test_wallex_reads_its_market_list_and_order_rules_in_one_call(settings):
    markets = {"result": {"symbols": {"BTCTMN": {"quoteAsset": "TMN", "stepSize": 6, "minNotional": 50000},
                                      "BTCUSDT": {"quoteAsset": "USDT", "stepSize": 6, "minNotional": 1}}}}
    a, urls, client = adapter_with("Wallex", settings, markets)
    assert await a.load_tradable() == {"BTCTMN"} and len(urls) == 1
    assert a.rules["BTCTMN"].min_order == Decimal("50000")
    await client.aclose()


async def test_books_rotate_stalest_first_under_a_request_cap(settings):
    coins = [f"C{i}" for i in range(13)]
    a, urls, client = book_adapter("Wallex", settings, coins, rpm=48, book=WALLEX_BOOK)
    first = {q.symbol for q in await a.fetch(coins)}
    second = {q.symbol for q in await a.fetch(coins)}
    assert len(first) == 8 and len(second) == 8             # 48 a minute = 8 a tick
    assert first | second == set(coins)                     # every market refreshed within two ticks
    assert len(urls) == 16
    await client.aclose()


async def test_quoted_markets_come_first_and_room_is_left_for_trades(settings):
    coins = [f"C{i}" for i in range(13)]
    a, _, client = book_adapter("Wallex", settings, coins, rpm=48, book=WALLEX_BOOK)
    for _ in range(3):                         # C12 was fetched most recently, yet it comes first
        await a.fetch(coins)
    got = [q.symbol for q in await a.fetch(coins, priority=("C12",), reserve=3)]
    assert "C12" in got
    assert len(got) == 5                       # 8 per tick - 3 kept for recent-trades calls
    await client.aclose()


async def test_one_failing_or_slow_book_does_not_cost_the_others(settings):
    import asyncio

    async def handler(request):
        if "ETH" in str(request.url):
            return httpx.Response(500)
        if "GRAM" in str(request.url):
            await asyncio.sleep(30)            # never answers within the tick
        return httpx.Response(200, json=WALLEX_BOOK)

    fast = replace_interval(settings, 1.2)     # the wait for books is under half a tick
    a, _, client = book_adapter("Wallex", fast, ["BTC", "ETH", "GRAM"], handler=handler)
    t0 = time.monotonic()
    quotes = await a.fetch(["BTC", "ETH", "GRAM"])
    assert [q.symbol for q in quotes] == ["BTC"] and time.monotonic() - t0 < 1.0
    await client.aclose()

    # every book failing is an error of the exchange (Health shows it)
    a, _, client = book_adapter("Wallex", settings, ["BTC"], handler=lambda r: httpx.Response(500))
    with pytest.raises(RuntimeError):
        await a.fetch(["BTC"])
    await client.aclose()


def replace_interval(settings, seconds):
    from dataclasses import replace
    return replace(settings, fetch_interval_seconds=seconds)


# ---------------------------------------------------------------- recent trades parsing

def adapter_with(cls_name, settings, payload):
    import importlib
    mod = importlib.import_module(f"app.adapters.{cls_name.lower()}")
    cls = getattr(mod, f"{cls_name}Adapter")
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, json=payload)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return cls(cls_name.lower(), settings, client), urls, client


async def test_nobitex_trades_are_divided_by_10_and_keyed(settings):
    payload = {"status": "ok", "trades": [
        {"time": 1796661854126, "price": "142200110110", "volume": "0.000056", "type": "sell"},
        {"time": 1796661854126, "price": "142200110110", "volume": "0.000056", "type": "sell"},
        {"time": 1796661845606, "price": "142200100000", "volume": "0.000077", "type": "buy"}]}
    a, urls, client = adapter_with("Nobitex", settings, payload)
    tr = await a.fetch_trades("BTC")
    assert urls[0].endswith("/v2/trades/BTCIRT")
    assert tr[0].price == Decimal("14220011011") and tr[0].qty == Decimal("0.000056")
    assert len({t.key for t in tr}) == 3        # identical twin trades both count
    assert a._recent_trade_requests             # counted against the trades budget
    await client.aclose()


async def test_wallex_trades(settings):
    payload = {"result": {"latestTrades": [{"symbol": "BTCTMN", "quantity": "0.5", "price": "14229000000.00",
                                            "isBuyOrder": False, "timestamp": "2026-12-07T16:44:21Z"}]}}
    a, urls, client = adapter_with("Wallex", settings, payload)
    tr = await a.fetch_trades("BTC")
    assert "symbol=BTCTMN" in urls[0]
    assert len(tr) == 1 and tr[0].qty == Decimal("0.5") and tr[0].ts is not None and tr[0].key
    assert tr[0].price == Decimal("14229000000.00")
    await client.aclose()


def test_bad_trade_rows_are_skipped():
    from app.adapters.base import make_trades
    tr = make_trades("x", "BTC", [("0", "1", None, "a"), ("abc", "1", None, "b"), ("10", "-1", None, "c"),
                                  ("10", "2", None, "d")])
    assert [t.key for t in tr] == ["d"]


# ---------------------------------------------------------------- 1-minute price history

async def test_price_history_of_one_market_per_exchange(settings):
    udf = {"s": "ok", "t": [1797012600, 1797012660, 1797012720], "c": ["13868410186", 13860000002.0, "13850000000"],
           "o": [1, 1, 1], "h": [1, 1, 1], "l": [1, 1, 1], "v": [0, 0, 0]}
    cases = {"Nobitex": (udf, "/market/udf/history?symbol=BTCIRT&resolution=1&from=", 3),
             "Wallex": (udf, "/v1/udf/history?symbol=BTCTMN&resolution=1&from=", 3)}
    for name, (payload, url_part, n) in cases.items():
        a, urls, client = adapter_with(name, settings, payload)
        closes = await a.fetch_closes("BTC", 60)
        assert url_part in urls[0] and "&to=" in urls[0], (name, urls)
        assert len(closes) == n and closes == sorted(closes), name
        assert closes[0] == (1797012600, Decimal("13868410186")), name
        assert len(a._recent_history_requests) == 1 and not a._recent_trade_requests, name
        assert a.history_rpm == 6 and a.history_budget() == 1, name      # 6 a minute = one per 10 s tick
        await client.aclose()


async def test_price_history_no_data_is_empty_and_an_error_is_raised(settings):
    a, _, client = adapter_with("Nobitex", settings, {"s": "no_data"})
    assert await a.fetch_closes("BTC", 60) == []
    await client.aclose()
    a, _, client = adapter_with("Wallex", settings, {"s": "error", "errmsg": "Invalid resolution!"})
    with pytest.raises(RuntimeError):
        await a.fetch_closes("BTC", 60)
    await client.aclose()
    # a coin listed under another name keeps that name
    a, urls, client = adapter_with("Nobitex", settings, {"s": "no_data"})
    a.native["GRAM"] = "TONIRT"
    await a.fetch_closes("GRAM", 60)
    assert "symbol=TONIRT" in urls[0]
    await client.aclose()
    # an adapter without a price history has no budget for it, so the check is not applied there
    base, client = make_adapter(settings, lambda r: httpx.Response(200), 0)
    assert base.has_history is False and base.history_rpm == 0 and base.history_budget() == 0
    await client.aclose()
