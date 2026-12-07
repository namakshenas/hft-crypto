from datetime import timedelta
from decimal import Decimal as D

from app.pricing import build_view
from app.usdt import UsdtRates

from .conftest import T0, q


def rates():
    return UsdtRates(freeze_minutes=5, max_hold_hours=16, stale_seconds=15)


def usdt(bid, ask, t):
    return q("nobitex", "USDT", bid, ask, ts=t)


def test_live_while_the_price_moves():
    r = rates()
    for i in range(40):                                   # a new price every tick
        t = T0 + timedelta(seconds=10 * i)
        r.observe("nobitex", usdt(300000 + i, 300500 + i, t), listed=True)
    st = r.status("nobitex", t)
    assert st["state"] == "live" and st["reason"] is None


def test_halted_when_the_price_stops_changing_and_the_rate_is_held():
    r = rates()
    r.observe("nobitex", usdt(300000, 300500, T0), listed=True)
    for i in range(1, 31):                                # same book for 5 minutes
        t = T0 + timedelta(seconds=10 * i)
        r.observe("nobitex", usdt(300000, 300500, t), listed=True)
    st = r.status("nobitex", t)
    assert st["state"] == "halted" and st["reason"] == "price unchanged" and st["since"] == T0
    assert r.rate("nobitex", t).bid == D("300000")
    # trading resumes: the first new price makes it live again
    r.observe("nobitex", usdt(300100, 300600, t + timedelta(seconds=10)), listed=True)
    assert r.status("nobitex", t + timedelta(seconds=10))["state"] == "live"


def test_halted_when_the_market_is_suspended():
    r = rates()
    r.observe("bitpin", q("bitpin", "USDT", 299400, 300000, ts=T0), listed=False)
    assert r.status("bitpin", T0)["reason"] == "market suspended"


def test_no_reply_keeps_the_last_rate_until_max_hold():
    r = rates()
    r.observe("tabdeal", q("tabdeal", "USDT", 299700, 299800, ts=T0), listed=None)
    later = T0 + timedelta(hours=13)                      # the whole night without a reply
    r.observe("tabdeal", None)
    st = r.status("tabdeal", later)
    assert st["state"] == "halted" and st["reason"] == "no reply" and st["rate_ts"] == T0
    assert r.rate("tabdeal", later) is not None
    assert r.rate("tabdeal", T0 + timedelta(hours=17)) is None          # older than usdt_max_hold_hours
    assert r.status("tabdeal", T0 + timedelta(hours=17))["state"] == "none"
    assert r.status("wallex", T0)["state"] == "none"                    # never had one


def test_fair_price_uses_the_held_rate_although_it_is_stale():
    now = T0 + timedelta(hours=2)
    quotes = {
        ("nobitex", "BTC"): q("nobitex", "BTC", "30000000", "30010000", ts=now),
        ("nobitex", "USDT"): q("nobitex", "USDT", "300000", "300000", ts=T0),     # 2 h old: stale
        ("binance", "BTC"): q("binance", "BTC", "100", "100", ts=now, ccy="USDT"),
    }
    kw = dict(locals_=["nobitex"], intls=["binance"], coins=["BTC"], stable="USDT", now=now, stale_seconds=15)
    assert "BTC" not in build_view(quotes, **kw).reference                 # stale USDT: no fair price
    view = build_view(quotes, usdt_rates={"nobitex": quotes[("nobitex", "USDT")]}, **kw)
    assert view.reference["BTC"]["nobitex"][2] == D("30000000")             # 100 USDT x 300,000


def test_stablecoin_is_fetched_even_when_the_market_list_drops_it(settings):
    import httpx
    from app.adapters.tabdeal import TabdealAdapter
    a = TabdealAdapter("tabdeal", settings, httpx.AsyncClient())
    a.tradable = {"BTCIRT"}                                # USDTIRT missing from exchangeInfo
    assert a.resolve("USDT", lambda c: f"{c}IRT") == "USDTIRT" and a.stable_listed is False
    assert a.resolve("ETH", lambda c: f"{c}IRT") is None   # coins still follow the list
    a.tradable = {"BTCIRT", "USDTIRT"}
    a.resolve("USDT", lambda c: f"{c}IRT")
    assert a.stable_listed is True
