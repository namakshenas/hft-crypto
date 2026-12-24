"""The app's own settings (config.yaml as it is): every market is <coin>/USDT, with its own
database name, sizes, fees and request budgets; and the adapters read only the USDT markets."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.adapters.base import OrderRule
from app.config import app_database_url, load_settings
from app.export import fills_filename, fills_xlsx
from app.mm import MarketMaker, MemoryStore

from .conftest import T0
from .test_adapters import adapter_with


# ---------------------------------------------------------------- settings

def test_sizes_rules_and_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_DB", "arb")
    monkeypatch.setenv("SIMULATION", "tmn")                 # from an old environment: ignored
    s = load_settings()
    assert (s.quote_ccy, s.currency) == ("USDT", "USDT")
    # the stored fills are in arb_usdt: the name must never change
    assert s.database_url.endswith("/arb_usdt")
    assert s.capital_for("nobitex") == s.capital_for("wallex") == D("300")
    mm = s.mm
    assert (mm.order_size_tmn, mm.max_inventory_tmn, mm.min_buy_tmn, mm.min_sell_tmn) == (D("20"), D("20"), D("10"), D("5"))
    assert (mm.inventory_max_hold_minutes, mm.inventory_hard_exit_minutes) == (30, 60)
    assert (mm.min_trades_per_minute, mm.min_price_move_pct) == (D("0.5"), D("0.2"))
    assert (mm.max_bid_drop_pct, mm.bid_drop_block_hours) == (D("4"), D("6"))       # steady bids
    assert (mm.stop_loss_pct, mm.hard_stop_loss_pct, mm.stop_loss_confirm_ticks) == (D("2"), D("4"), 2)
    assert not hasattr(s, "simulation") and not hasattr(s, "simulations")


def test_fees_and_request_budgets_fit_the_exchanges_limits(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    s = load_settings()
    for ex in ("nobitex", "wallex"):                        # each exchange's basic level, USDT pairs
        assert (s.maker_fee(ex), s.taker_fee(ex)) == (D("0.0010"), D("0.0013")), ex
    nobitex, wallex = s.exchange("nobitex"), s.exchange("wallex")
    books = len(s.coins) * 6 if len(s.coins) >= 12 else 72  # one request per market per tick
    assert nobitex.trade_requests_per_minute == 12 <= 0.85 * 60         # Nobitex: trades 60 a minute
    assert s.max_quoted("nobitex") == 1 and s.max_quoted("wallex") == 4
    # a quoted market needs a trades call every tick
    assert s.max_quoted("nobitex") * 6 <= nobitex.trade_requests_per_minute
    assert s.max_quoted("wallex") * 6 <= wallex.trade_requests_per_minute == 36
    assert books + wallex.trade_requests_per_minute + wallex.history_requests_per_minute <= 0.85 * 600
    assert books <= 0.85 * 300 and nobitex.history_requests_per_minute <= 0.85 * 60


def test_database_name():
    assert app_database_url("postgresql://u:p@db:5432/arb") == "postgresql://u:p@db:5432/arb_usdt"
    assert app_database_url("memory://") == "memory://" and app_database_url("") == ""


def test_our_own_limits_are_capped(tmp_path):
    p = tmp_path / "config.yaml"
    # never above half an order: a new bid must still fit beside a leftover
    p.write_text("mm: {order_size_tmn: 20, min_sell_tmn: 50}\n")
    assert load_settings(p).mm.min_sell_tmn == D("10")
    # the startup query of the steady-bid check is bounded: at most a day of books
    p.write_text("mm: {max_bid_drop_pct: 4, bid_drop_block_hours: 100}\n")
    assert load_settings(p).mm.bid_drop_block_hours == D("24")
    p.write_text("mm: {}\n")                                # both off unless config.yaml sets them
    assert load_settings(p).mm.max_bid_drop_pct == 0 and load_settings(p).mm.min_sell_tmn == 0


def test_ticks_sit_on_the_clock_whenever_the_process_started(settings):
    from app.collector import Collector
    c = Collector(replace(settings, fetch_interval_seconds=10.0), None, None)
    for now in (1_800_000_000.0, 1_800_000_003.2, 1_800_000_007.9, 1_800_000_009.99):
        at = now + c.until_next_tick(now)
        assert at % 10 == pytest.approx(0, abs=1e-6) or at % 10 == pytest.approx(10, abs=1e-6)
        assert 0 < c.until_next_tick(now) <= 10


# ---------------------------------------------------------------- adapters: USDT markets only

BOOK = {"bids": [["45380", "0.5"], ["45351.1", "1"]], "asks": [["45400.5", "0.4"], ["45410", "2"]]}


async def test_nobitex_usdt_books_and_trades(settings):
    a, urls, client = adapter_with("Nobitex", settings, BOOK)
    a.tradable = None
    a._status_loaded_at = 1e18                       # skip the market-status call
    quotes = await a.fetch(["BTC"])
    assert len(quotes) == 1 and quotes[0].quote_ccy == "USDT" and urls[0].endswith("/v3/orderbook/BTCUSDT")
    assert quotes[0].bid == D("45380") and quotes[0].ask == D("45400.5")       # as the exchange gives them
    await client.aclose()

    payload = {"status": "ok", "trades": [{"time": 1797333615377, "price": "45400", "volume": "0.000121", "type": "sell"}]}
    a, urls, client = adapter_with("Nobitex", settings, payload)
    tr = await a.fetch_trades("BTC")
    assert urls[0].endswith("/v2/trades/BTCUSDT") and tr[0].price == D("45400")
    await client.aclose()


async def test_nobitex_lists_only_its_open_usdt_markets(settings):
    stats = {"stats": {"btc-rls": {"isClosed": False}, "btc-usdt": {"isClosed": False}, "eth-usdt": {"isClosed": True}}}
    a, _, client = adapter_with("Nobitex", settings, stats)
    assert await a.load_tradable() == {"BTCUSDT"}
    await client.aclose()


async def test_wallex_usdt_symbols(settings):
    payload = {"result": {"latestTrades": [{"quantity": "0.5", "price": "45391.01", "isBuyOrder": True,
                                            "timestamp": "2026-12-15T11:18:32Z"}]}}
    a, urls, client = adapter_with("Wallex", settings, payload)
    tr = await a.fetch_trades("BTC")
    assert "symbol=BTCUSDT" in urls[0] and len(tr) == 1 and tr[0].price == D("45391.01")
    await client.aclose()


# ---------------------------------------------------------------- the exchanges' own order rules

NOBITEX_OPTIONS = {"nobitex": {"minOrders": {"rls": "500000", "usdt": "0.5"},
                               "amountPrecisions": {"GRAMIRT": "0.001", "GRAMUSDT": "0.001", "BTCIRT": "0.000001"}}}
WALLEX_MARKETS = {"result": {"symbols": {
    "GRAMTMN": {"quoteAsset": "TMN", "stepSize": 2, "minQty": 0.01, "minNotional": 50000},
    "GRAMUSDT": {"quoteAsset": "USDT", "stepSize": 2, "minQty": 0.01, "minNotional": 1},
    "DOGEUSDT": {"quoteAsset": "USDT", "stepSize": 1, "minQty": 0.1, "minNotional": 1}}}}


async def test_each_exchanges_order_rules_of_its_usdt_markets(settings):
    """Quantity step and smallest order come from the exchange itself. Its markets in other
    currencies are in the same answer and are not read."""
    want = {"Nobitex": OrderRule(D("0.001"), D("0.5")), "Wallex": OrderRule(D("0.01"), D("1"))}
    payloads = {"Nobitex": NOBITEX_OPTIONS, "Wallex": WALLEX_MARKETS}
    for name, rule in want.items():
        a, urls, client = adapter_with(name, settings, payloads[name])
        assert a.has_rules and a.rule("GRAM") is None           # nothing known before the first load
        await a.maybe_refresh_rules()
        assert a.rule("GRAM") == rule, name
        assert a.rules_error is None and len(urls) == 1
        await a.maybe_refresh_rules()                           # known: not asked again within the hour
        assert len(urls) == 1
        assert a.rules and all(sym.endswith("USDT") for sym in a.rules), name
        await client.aclose()


async def test_order_rules_that_do_not_load_keep_the_old_ones_and_are_retried(settings):
    a, urls, client = adapter_with("Wallex", settings, {"result": {"symbols": {}}})
    await a.maybe_refresh_rules()
    assert a.rules == {} and "no order rules" in a.rules_error
    a.rules = {"GRAMUSDT": OrderRule(D("0.01"), D("1"))}        # what an earlier load found
    a._rules_loaded_at = 0.0
    await a.maybe_refresh_rules()
    assert a.rule("GRAM") == OrderRule(D("0.01"), D("1")) and a.rules_error
    await a.maybe_refresh_rules()                               # tried again in a minute, not at once
    assert len(urls) == 2
    await client.aclose()


# ---------------------------------------------------------------- engine and export

def test_small_amounts_are_not_forgotten(settings):
    """The adaptive edge drops amounts under a five-millionth of one order: 0.4 USDT is a whole
    stop loss beside a 20 USDT order, and must be kept."""
    s = replace(settings, mm=replace(settings.mm, order_size_tmn=D("20"), max_inventory_tmn=D("20"),
                                     adaptive_edge_max_pct=D("0.3"), adaptive_edge_half_life_hours=D("2")))
    assert s.money_unit == D("20") / D("5000000")
    e = MarketMaker(s, MemoryStore(), ["nobitex"])
    e.edge_loss["nobitex"], e.edge_sold["nobitex"], e.edge_at["nobitex"] = D("0.4"), D("0"), T0
    e._edge_fade("nobitex", T0 + timedelta(minutes=1))
    assert e.edge_loss["nobitex"] > 0


def test_export_keeps_decimals_and_names_the_currency():
    row = {"id": 1, "ts": T0, "exchange": "wallex", "symbol": "DOGE", "side": "sell", "price": D("0.13456"),
           "qty": D("126.3"), "notional_tmn": D("16.995"), "fee_tmn": D("0.034"), "liquidity": "maker",
           "reason": "quote", "realized_tmn": D("0.017"), "inv_qty_after": D("0"), "inv_cost_after": D("0")}
    ws = load_workbook(BytesIO(fills_xlsx([row], 210)))["Fills"]
    assert ws["F1"].value == "Price (USDT)" and ws["H1"].value == "USDT" and ws["L1"].value == "Realized PnL (USDT)"
    assert ws["F2"].value == 0.13456 and ws["F2"].number_format == "#,##0.00000"
    assert ws["H2"].number_format == "#,##0.000" and ws["L2"].value == 0.017
    assert fills_filename(T0, 210) == "fills-2026-01-01-1530.xlsx"
