import time

import httpx

from app.adapters.base import BaseAdapter


def make_adapter(settings, handler, interval):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    a = BaseAdapter("bitpin", settings, client)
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
        raise AssertionError("expected HTTPStatusError")
    except httpx.HTTPStatusError as exc:
        assert exc.response.status_code == 429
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


def test_bitpin_limits_from_config():
    from app.config import load_settings
    ex = load_settings().exchange("bitpin")
    assert ex.request_interval_seconds == 0.3 and ex.max_requests_per_minute == 48


def test_request_budget_per_tick_and_per_minute(settings):
    a, _ = make_adapter(settings, lambda r: httpx.Response(200), 0)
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


def make_bitpin(settings, handler, coins, rpm):
    from app.adapters.bitpin import BitpinAdapter
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    a = BitpinAdapter("bitpin", settings, client)
    a.request_interval = 0
    a.max_rpm = rpm
    a.tradable = {f"{c}_IRT" for c in coins}
    a._status_loaded_at = time.monotonic()     # skip the markets call
    return a, client


BOOK = {"bids": [["100", "1"]], "asks": [["101", "1"]]}


async def test_bitpin_rotates_stalest_symbols_within_budget(settings):
    coins = [f"C{i}" for i in range(13)]
    seen = []

    def handler(request):
        seen.append(request.url.path.split("/")[-2].removesuffix("_IRT"))
        return httpx.Response(200, json=BOOK)

    a, client = make_bitpin(settings, handler, coins, 48)
    first = {q.symbol for q in await a.fetch(coins)}
    second = {q.symbol for q in await a.fetch(coins)}
    assert len(first) == 8 and len(second) == 8
    assert first | second == set(coins)        # every symbol refreshed within two ticks
    assert len(seen) == 16
    await client.aclose()


async def test_bitpin_keeps_partial_results(settings):
    def handler(request):
        if "ETH" in request.url.path:
            return httpx.Response(500)
        return httpx.Response(200, json=BOOK)

    a, client = make_bitpin(settings, handler, ["BTC", "ETH"], 0)
    quotes = await a.fetch(["BTC", "ETH"])
    assert [q.symbol for q in quotes] == ["BTC"]
    await client.aclose()
