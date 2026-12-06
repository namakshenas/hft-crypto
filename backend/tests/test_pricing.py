from datetime import timedelta
from decimal import Decimal as D

from app.adapters.base import quote_from_book
from app.adapters.nobitex import RIAL_PER_TOMAN
from app.pricing import build_view, is_fresh, synthetic_price

from .conftest import T0, q


def test_nobitex_rial_is_divided_by_10():
    quote = quote_from_book(
        exchange="nobitex", symbol="BTC", quote_ccy="TMN",
        bids=[["132700000010", "0.5"], ["132700000000", "1"]],
        asks=[["132803347420", "0.4"]],
        levels=5, ts=T0, price_divisor=RIAL_PER_TOMAN,
    )
    assert quote.bid == D("13270000001")
    assert quote.ask == D("13280334742")
    assert quote.bid_qty == D("0.5")
    assert quote.bid_depth == D("1.5")


def test_book_sorting_and_crossed_or_empty_books():
    quote = quote_from_book(exchange="x", symbol="BTC", quote_ccy="TMN",
                            bids=[["99", "1"], ["100", "2"]], asks=[["102", "1"], ["101", "3"]], levels=1, ts=T0)
    assert (quote.bid, quote.ask, quote.bid_qty, quote.ask_qty) == (D("100"), D("101"), D("2"), D("3"))
    assert quote_from_book(exchange="x", symbol="BTC", quote_ccy="TMN", bids=[["101", "1"]], asks=[["100", "1"]],
                           levels=1, ts=T0) is None
    assert quote_from_book(exchange="x", symbol="BTC", quote_ccy="TMN", bids=[], asks=[["100", "1"]],
                           levels=1, ts=T0) is None


def test_synthetic_price_uses_bid_with_bid_and_ask_with_ask():
    intl = q("binance", "BTC", "44000", "44001", ccy="USDT")
    usdt = q("nobitex", "USDT", "300000", "300100")
    bid, ask = synthetic_price(intl, usdt)
    assert bid == D("13200000000")
    assert ask == D("13204700100")


def test_staleness():
    quote = q("nobitex", "BTC", 1, 2)
    assert is_fresh(quote, T0 + timedelta(seconds=15), 15)
    assert not is_fresh(quote, T0 + timedelta(seconds=15.1), 15)


def test_view_premium_uses_each_locals_own_usdt_rate():
    quotes = {}
    for qt in [
        q("nobitex", "USDT", "100", "100"), q("wallex", "USDT", "110", "110"),
        q("binance", "BTC", "10", "10", ccy="USDT"), q("okx", "BTC", "11", "11", ccy="USDT"),
        q("nobitex", "BTC", "1155", "1155"), q("wallex", "BTC", "1155", "1155"),
        q("bitpin", "BTC", "1", "2", ts=T0 - timedelta(seconds=60)),  # stale -> dropped
    ]:
        quotes[(qt.exchange, qt.symbol)] = qt
    view = build_view(quotes, locals_=["nobitex", "wallex", "bitpin"], intls=["binance", "okx"],
                      coins=["BTC"], stable="USDT", now=T0, stale_seconds=15)
    # nobitex USDT 100: internationals -> 1000, 1100 -> reference 1050; 1155 is +10%
    assert view.reference["BTC"]["nobitex"] == (D("1050"), D("1050"), D("1050"))
    assert view.premium["BTC"]["nobitex"] == D("10")
    # wallex USDT 110: internationals -> 1100, 1210 -> reference 1155; same price is 0%
    assert view.reference["BTC"]["wallex"][2] == D("1155")
    assert view.premium["BTC"]["wallex"] == D("0")
    # global fair value: median of all four synthetic mids
    assert view.fair["BTC"] == D("1100")
    assert "bitpin" not in view.local["BTC"]
    assert view.synthetic["BTC"]["okx"]["wallex"] == (D("1210"), D("1210"))


def test_symbol_candidates(settings):
    assert settings.symbol_candidates("tabdeal", "GRAM") == ["TON", "GRAM"]
    assert settings.symbol_candidates("nobitex", "GRAM") == ["GRAM", "TON"]
    assert settings.symbol_candidates("nobitex", "BTC") == ["BTC"]
