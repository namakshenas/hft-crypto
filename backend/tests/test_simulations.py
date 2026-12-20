"""The two simulations: Toman pairs (the first, the default) and USDT pairs. Each is a backend
process of its own (SIMULATION=<id>) with its own database; these tests cover what differs."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.config import load_settings, merge, simulation_database_url
from app.export import fills_filename, fills_xlsx
from app.adapters.base import OrderRule
from app.mm import MarketMaker, MemoryStore

from .conftest import T0
from .test_adapters import adapter_with


@pytest.fixture
def usdt(settings):
    return replace(settings, simulation="usdt", simulation_name="USDT pairs", quote_ccy="USDT",
                   mm=replace(settings.mm, order_size_tmn=D("20"), max_inventory_tmn=D("20"), min_buy_tmn=D("10")))


# ---------------------------------------------------------------- settings

def test_the_first_simulation_is_the_default_and_unchanged(monkeypatch):
    monkeypatch.delenv("SIMULATION", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("LOCAL_EXCHANGES", "nobitex,wallex")
    s = load_settings()
    assert (s.simulation, s.quote_ccy, s.currency) == ("tmn", "TMN", "Toman")
    assert s.mm.order_size_tmn == D("5000000") and s.capital_for("nobitex") == D("100000000")
    assert s.exchange("nobitex").trade_requests_per_minute == 36 and s.max_quoted("nobitex") == 4
    assert s.exchange("wallex").max_requests_per_minute == 0           # no cap: every book every tick
    assert s.tick_offset_seconds == 0 and s.money_unit == 1
    assert not s.database_url.endswith("_tmn") and not s.database_url.endswith("_usdt")
    assert list(s.simulations) == ["tmn", "usdt"]


def test_the_usdt_simulation_has_its_own_sizes_budgets_and_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SIMULATION", raising=False)
    monkeypatch.setenv("LOCAL_EXCHANGES", "nobitex,wallex")
    first = load_settings()
    monkeypatch.setenv("SIMULATION", "usdt")
    s = load_settings()
    assert (s.simulation, s.simulation_name, s.quote_ccy, s.currency) == ("usdt", "USDT pairs", "USDT", "USDT")
    assert s.mm.order_size_tmn == D("20") and s.mm.max_inventory_tmn == D("20") and s.mm.min_buy_tmn == D("5")
    assert s.capital_for("wallex") == D("300")
    assert s.database_url == first.database_url + "_usdt"
    assert s.tick_offset_seconds == 5
    # everything it does not override is the same rule set
    assert s.mm.min_price_move_pct == first.mm.min_price_move_pct and s.mm.min_edge_pct == first.mm.min_edge_pct
    # both simulations call from one IP: together at most ~85% of Nobitex's 60 trades calls a minute
    both = s.exchange("nobitex").trade_requests_per_minute + first.exchange("nobitex").trade_requests_per_minute
    assert both <= 51
    assert s.max_quoted("nobitex") == 1


def test_fees_are_each_exchanges_basic_level_per_currency(monkeypatch):
    """Level 1 (no VIP) of each exchange's own fee table, read on 15 Dec 2026. Nobitex and
    Wallex charge less on USDT pairs than on Toman pairs."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("LOCAL_EXCHANGES", "nobitex,wallex")
    want = {
        "tmn": {"nobitex": ("0.0025", "0.0025"), "wallex": ("0.0025", "0.0030")},
        "usdt": {"nobitex": ("0.0010", "0.0013"), "wallex": ("0.0010", "0.0013")},
    }
    gap = {"tmn": {"nobitex": "0.6", "wallex": "0.6"}, "usdt": {"nobitex": "0.3", "wallex": "0.3"}}
    for sim, fees in want.items():
        monkeypatch.setenv("SIMULATION", sim)
        s = load_settings()
        for ex, (maker, taker) in fees.items():
            assert (s.maker_fee(ex), s.taker_fee(ex)) == (D(maker), D(taker)), (sim, ex)
            assert s.taker_fee(ex) >= s.maker_fee(ex), (sim, ex)
            # the gap a market needs: two maker fills + the minimum edge
            assert 2 * s.maker_fee(ex) * 100 + s.mm.min_edge_pct == D(gap[sim][ex]), (sim, ex)


def test_an_unknown_simulation_stops_the_start(monkeypatch):
    monkeypatch.setenv("SIMULATION", "eur")
    with pytest.raises(ValueError, match="eur"):
        load_settings()


def test_a_config_without_simulations_is_the_toman_one(settings):
    assert (settings.simulation, settings.quote_ccy) == ("tmn", "TMN")
    assert settings.simulations == {"tmn": {"name": "Toman pairs", "quote": "TMN"}}


def test_merge_and_database_names():
    assert merge({"mm": {"a": 1, "b": 2}, "x": 1}, {"mm": {"b": 3}}) == {"mm": {"a": 1, "b": 3}, "x": 1}
    assert simulation_database_url("postgresql://u:p@db:5432/arb", "usdt") == "postgresql://u:p@db:5432/arb_usdt"
    assert simulation_database_url("memory", "usdt") == "memory"


# ---------------------------------------------------------------- adapters

BOOK = {"bids": [["45380", "0.5"], ["45351.1", "1"]], "asks": [["45400.5", "0.4"], ["45410", "2"]]}


async def test_nobitex_usdt_pairs_are_not_divided_by_10(usdt):
    a, urls, client = adapter_with("Nobitex", usdt, BOOK)
    a.tradable = None
    a._status_loaded_at = 1e18                       # skip the market-status call
    quotes = await a.fetch(["BTC"])
    assert len(quotes) == 1 and quotes[0].quote_ccy == "USDT" and urls[0].endswith("/v3/orderbook/BTCUSDT")
    assert quotes[0].bid == D("45380") and quotes[0].ask == D("45400.5")
    await client.aclose()

    payload = {"status": "ok", "trades": [{"time": 1797333615377, "price": "45400", "volume": "0.000121", "type": "sell"}]}
    a, urls, client = adapter_with("Nobitex", usdt, payload)
    tr = await a.fetch_trades("BTC")
    assert urls[0].endswith("/v2/trades/BTCUSDT") and tr[0].price == D("45400")
    await client.aclose()


async def test_nobitex_usdt_tradable_list(usdt):
    stats = {"stats": {"btc-rls": {"isClosed": False}, "btc-usdt": {"isClosed": False}, "eth-usdt": {"isClosed": True}}}
    a, _, client = adapter_with("Nobitex", usdt, stats)
    assert await a.load_tradable() == {"BTCUSDT"}
    await client.aclose()


async def test_wallex_usdt_symbols(usdt):
    payload = {"result": {"latestTrades": [{"quantity": "0.5", "price": "45391.01", "isBuyOrder": True,
                                            "timestamp": "2026-12-15T11:18:32Z"}]}}
    a, urls, client = adapter_with("Wallex", usdt, payload)
    tr = await a.fetch_trades("BTC")
    assert "symbol=BTCUSDT" in urls[0] and len(tr) == 1 and tr[0].price == D("45391.01")
    await client.aclose()


async def test_usdt_books_are_asked_for_by_their_usdt_symbols(usdt):
    from .test_adapters import NOBITEX_BOOK, WALLEX_BOOK, book_adapter
    for name, book, url, bid in (("Wallex", WALLEX_BOOK, "https://api.wallex.ir/v1/depth?symbol=BTCUSDT", "100"),
                                 ("Nobitex", NOBITEX_BOOK, "https://apiv2.nobitex.ir/v3/orderbook/BTCUSDT", "1000")):
        a, urls, client = book_adapter(name, usdt, ["BTC"], book=book)
        quotes = await a.fetch(["BTC"])
        assert urls == [url] and quotes[0].quote_ccy == "USDT"
        assert quotes[0].bid == D(bid), name                # USDT markets: nothing is divided
        await client.aclose()


# ---------------------------------------------------------------- engine and export

def test_small_usdt_amounts_are_not_forgotten(settings, usdt):
    """The adaptive edge drops amounts under a five-millionth of one order, in the simulation's
    own currency: 0.4 is nothing beside a 5,000,000 order and a whole stop loss beside a 20 one."""
    assert settings.money_unit == 1 and usdt.money_unit == D("20") / D("5000000")
    for s, kept in ((usdt, True), (settings, False)):
        e = MarketMaker(replace(s, mm=replace(s.mm, adaptive_edge_max_pct=D("0.3"), adaptive_edge_half_life_hours=D("2"))),
                        MemoryStore(), ["nobitex"])
        e.edge_loss["nobitex"], e.edge_sold["nobitex"], e.edge_at["nobitex"] = D("0.4"), D("0"), T0
        e._edge_fade("nobitex", T0 + timedelta(minutes=1))
        assert (e.edge_loss["nobitex"] > 0) is kept


def test_usdt_export_keeps_decimals_and_names_the_currency():
    row = {"id": 1, "ts": T0, "exchange": "wallex", "symbol": "DOGE", "side": "sell", "price": D("0.13456"),
           "qty": D("126.3"), "notional_tmn": D("16.995"), "fee_tmn": D("0.034"), "liquidity": "maker",
           "reason": "quote", "realized_tmn": D("0.017"), "inv_qty_after": D("0"), "inv_cost_after": D("0")}
    ws = load_workbook(BytesIO(fills_xlsx([row], 210, "USDT")))["Fills"]
    assert ws["F1"].value == "Price (USDT)" and ws["H1"].value == "USDT" and ws["L1"].value == "Realized PnL (USDT)"
    assert ws["F2"].value == 0.13456 and ws["F2"].number_format == "#,##0.00000"
    assert ws["H2"].number_format == "#,##0.000" and ws["L2"].value == 0.017
    assert fills_filename(T0, 210, "usdt") == "fills-usdt-2026-01-01-1530.xlsx"
    ws = load_workbook(BytesIO(fills_xlsx([row], 210)))["Fills"]         # the Toman export: as before
    assert ws["F1"].value == "Price (TMN)" and ws["H1"].value == "Toman" and ws["H2"].number_format == "#,##0"


# ---------------------------------------------------------------- the exchanges' own order rules

NOBITEX_OPTIONS = {"nobitex": {"minOrders": {"rls": "500000", "usdt": "0.5"},
                               "amountPrecisions": {"GRAMIRT": "0.001", "GRAMUSDT": "0.001", "BTCIRT": "0.000001"}}}
WALLEX_MARKETS = {"result": {"symbols": {
    "GRAMTMN": {"quoteAsset": "TMN", "stepSize": 2, "minQty": 0.01, "minNotional": 50000},
    "GRAMUSDT": {"quoteAsset": "USDT", "stepSize": 2, "minQty": 0.01, "minNotional": 1},
    "DOGEUSDT": {"quoteAsset": "USDT", "stepSize": 1, "minQty": 0.1, "minNotional": 1}}}}

async def test_each_exchanges_order_rules_in_the_simulations_own_currency(settings, usdt):
    """Quantity step and smallest order come from the exchange itself, for the markets of the
    simulation's own quote currency. Nobitex states its Toman minimum in Rial: divided by 10."""
    want = {
        ("Nobitex", "tmn"): OrderRule(D("0.001"), D("50000")), ("Nobitex", "usdt"): OrderRule(D("0.001"), D("0.5")),
        ("Wallex", "tmn"): OrderRule(D("0.01"), D("50000")), ("Wallex", "usdt"): OrderRule(D("0.01"), D("1")),
    }
    payloads = {"Nobitex": NOBITEX_OPTIONS, "Wallex": WALLEX_MARKETS}
    for (name, sim), rule in want.items():
        a, urls, client = adapter_with(name, usdt if sim == "usdt" else settings, payloads[name])
        assert a.has_rules and a.rule("GRAM") is None           # nothing known before the first load
        await a.maybe_refresh_rules()
        assert a.rule("GRAM") == rule, (name, sim)
        assert a.rules_error is None and len(urls) == 1
        await a.maybe_refresh_rules()                           # known: not asked again within the hour
        assert len(urls) == 1
        # only this simulation's markets: the other currency's are not read
        assert all(sym.endswith(a.suffix) for sym in a.rules), (name, sim)
        await client.aclose()


async def test_order_rules_that_do_not_load_keep_the_old_ones_and_are_retried(settings):
    a, urls, client = adapter_with("Wallex", settings, {"result": {"symbols": {}}})
    await a.maybe_refresh_rules()
    assert a.rules == {} and "no order rules" in a.rules_error
    a.rules = {"GRAMTMN": OrderRule(D("0.01"), D("50000"))}     # what an earlier load found
    a._rules_loaded_at = 0.0
    await a.maybe_refresh_rules()
    assert a.rule("GRAM") == OrderRule(D("0.01"), D("50000")) and a.rules_error
    await a.maybe_refresh_rules()                               # tried again in a minute, not at once
    assert len(urls) == 2
    await client.aclose()


def test_the_usdt_simulation_states_every_amount_and_fee_itself():
    """An independent simulation: none of its money amounts or fees is inherited from the values
    the first simulation uses."""
    import yaml
    from app.config import BACKEND_DIR
    block = yaml.safe_load((BACKEND_DIR / "config.yaml").read_text())["simulations"]["usdt"]
    assert block["paper"]["capital_per_exchange_tmn"] == 300
    assert {"order_size_tmn", "max_inventory_tmn", "min_buy_tmn", "min_sell_tmn"} <= set(block["mm"])
    for ex in ("nobitex", "wallex"):
        assert set(block["exchanges"][ex]["fees"]) == {"maker", "taker"}, ex


def test_the_two_simulations_tick_half_an_interval_apart_whenever_they_started(settings, usdt):
    """Both call the same exchanges from one IP. Their ticks sit on the clock (:00, :10 ... and
    :05, :15 ...), not on the moment each process happened to start."""
    from app.collector import Collector
    first, second = Collector(replace(settings, fetch_interval_seconds=10.0), None, None), \
        Collector(replace(usdt, fetch_interval_seconds=10.0, tick_offset_seconds=5.0), None, None)
    for now in (1_800_000_000.0, 1_800_000_003.2, 1_800_000_007.9, 1_800_000_009.99):
        a, b = now + first.until_next_tick(now), now + second.until_next_tick(now)
        assert a % 10 == pytest.approx(0, abs=1e-6) or a % 10 == pytest.approx(10, abs=1e-6)
        assert b % 10 == pytest.approx(5, abs=1e-6)
        assert 0 < first.until_next_tick(now) <= 10 and 0 < second.until_next_tick(now) <= 10


def test_the_smallest_sell_is_5_usdt_in_the_usdt_simulation_only(monkeypatch, tmp_path):
    """The user's choice (16 Dec 2026): no sell order under 5 USDT on any exchange. The Toman
    simulation has no minimum of its own: there the exchange's own smallest order applies."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SIMULATION", "usdt")
    s = load_settings()
    assert s.mm.min_sell_tmn == D("5") and s.mm.min_sell_tmn <= s.mm.order_size_tmn / 2
    monkeypatch.setenv("SIMULATION", "tmn")
    assert load_settings().mm.min_sell_tmn == 0
    # never above half an order: a new bid must still fit beside a leftover
    p = tmp_path / "config.yaml"
    p.write_text("mm: {order_size_tmn: 20, min_sell_tmn: 50}\n")
    assert load_settings(p).mm.min_sell_tmn == D("10")


def test_the_usdt_simulation_holds_coin_60_and_120_minutes(monkeypatch):
    """The user's choice (20 Dec 2026), from a replay of the USDT simulation's own data. The Toman
    simulation keeps the limits of `mm:`."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SIMULATION", "usdt")
    mm = load_settings().mm
    assert (mm.inventory_max_hold_minutes, mm.inventory_hard_exit_minutes) == (60, 120)
    monkeypatch.setenv("SIMULATION", "tmn")
    mm = load_settings().mm
    assert (mm.inventory_max_hold_minutes, mm.inventory_hard_exit_minutes) == (30, 60)


def test_the_usdt_simulation_trades_more_often(monkeypatch):
    """The user's choice (20 Dec 2026): a market needs 0.25 trades a minute and a bid fills from
    5 USDT of trades. The Toman simulation keeps the values of `mm:`."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SIMULATION", "usdt")
    mm = load_settings().mm
    assert (mm.min_trades_per_minute, mm.min_buy_tmn) == (D("0.25"), D("5"))
    assert mm.min_buy_tmn <= mm.order_size_tmn / 2      # a bid is never under half an order anyway
    monkeypatch.setenv("SIMULATION", "tmn")
    mm = load_settings().mm
    assert (mm.min_trades_per_minute, mm.min_buy_tmn) == (D("0.5"), D("500000"))
