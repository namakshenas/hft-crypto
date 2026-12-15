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
from app.mm import MarketMaker, MemoryStore

from .conftest import T0
from .test_adapters import adapter_with


@pytest.fixture
def usdt(settings):
    return replace(settings, simulation="usdt", simulation_name="USDT pairs", quote_ccy="USDT",
                   mm=replace(settings.mm, order_size_tmn=D("17"), max_inventory_tmn=D("17"), min_buy_tmn=D("1.7")))


# ---------------------------------------------------------------- settings

def test_the_first_simulation_is_the_default_and_unchanged(monkeypatch):
    monkeypatch.delenv("SIMULATION", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("LOCAL_EXCHANGES", "nobitex,wallex,tabdeal")
    s = load_settings()
    assert (s.simulation, s.quote_ccy, s.currency) == ("tmn", "TMN", "Toman")
    assert s.mm.order_size_tmn == D("5000000") and s.capital_for("nobitex") == D("100000000")
    assert s.exchange("nobitex").trade_requests_per_minute == 36 and s.max_quoted("nobitex") == 4
    assert s.exchange("tabdeal").max_requests_per_minute == 0          # no cap: every book every tick
    assert s.tick_offset_seconds == 0 and s.money_unit == 1
    assert not s.database_url.endswith("_tmn") and not s.database_url.endswith("_usdt")
    assert list(s.simulations) == ["tmn", "usdt"]


def test_the_usdt_simulation_has_its_own_sizes_budgets_and_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SIMULATION", raising=False)
    monkeypatch.setenv("LOCAL_EXCHANGES", "nobitex,wallex,tabdeal")
    first = load_settings()
    monkeypatch.setenv("SIMULATION", "usdt")
    s = load_settings()
    assert (s.simulation, s.simulation_name, s.quote_ccy, s.currency) == ("usdt", "USDT pairs", "USDT", "USDT")
    assert s.mm.order_size_tmn == D("17") and s.mm.max_inventory_tmn == D("17") and s.mm.min_buy_tmn == D("1.7")
    assert s.capital_for("wallex") == D("300")
    assert s.database_url == first.database_url + "_usdt"
    assert s.tick_offset_seconds == 5
    # everything it does not override is the same rule set
    assert s.mm.min_price_move_pct == first.mm.min_price_move_pct and s.mm.min_edge_pct == first.mm.min_edge_pct
    # both simulations call from one IP: together at most ~85% of Nobitex's 60 trades calls a minute
    both = s.exchange("nobitex").trade_requests_per_minute + first.exchange("nobitex").trade_requests_per_minute
    assert both <= 51
    assert s.max_quoted("nobitex") == 1 and s.exchange("tabdeal").max_requests_per_minute == 72


def test_fees_are_each_exchanges_basic_level_per_currency(monkeypatch):
    """Level 1 (no VIP) of each exchange's own fee table, read on 15 Dec 2026. Nobitex and
    Wallex charge less on USDT pairs than on Toman pairs; Tabdeal charges the same on both."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("LOCAL_EXCHANGES", "nobitex,wallex,tabdeal")
    want = {
        "tmn": {"nobitex": ("0.0025", "0.0025"), "wallex": ("0.0025", "0.0030"), "tabdeal": ("0.0033", "0.0035")},
        "usdt": {"nobitex": ("0.0010", "0.0013"), "wallex": ("0.0010", "0.0013"), "tabdeal": ("0.0033", "0.0035")},
    }
    gap = {"tmn": {"nobitex": "0.6", "wallex": "0.6", "tabdeal": "0.76"},
           "usdt": {"nobitex": "0.3", "wallex": "0.3", "tabdeal": "0.76"}}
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
    a, urls, client = adapter_with("Nobitex", usdt, {"BTCUSDT": BOOK, "BTCIRT": {"bids": [["1", "1"]], "asks": [["2", "1"]]}})
    a.tradable = None
    a._status_loaded_at = 1e18                       # skip the market-status call
    quotes = await a.fetch(["BTC"])
    assert len(quotes) == 1 and quotes[0].quote_ccy == "USDT"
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


async def test_wallex_tabdeal_bitpin_usdt_symbols(usdt):
    cases = {
        "Wallex": ({"result": {"latestTrades": [{"quantity": "0.5", "price": "45391.01", "isBuyOrder": True,
                                                 "timestamp": "2026-12-15T11:18:32Z"}]}}, "symbol=BTCUSDT"),
        "Bitpin": ([{"id": "1_2", "price": "45390", "base_amount": "0.5", "time": 1797333513.6}], "/mth/matches/BTC_USDT/"),
        "Tabdeal": ([{"id": 207899854, "price": "45390.84", "qty": "0.5", "time": 1797333513651}], "symbol=BTCUSDT"),
    }
    for name, (payload, url_part) in cases.items():
        a, urls, client = adapter_with(name, usdt, payload)
        tr = await a.fetch_trades("BTC")
        assert url_part in urls[0], (name, urls)
        assert len(tr) == 1 and D("45000") < tr[0].price < D("46000"), name
        await client.aclose()
    plots = {"data": [{"time": 1797329160, "close": 45060.37}, {"time": 1797329220, "close": 45070.0}]}
    a, urls, client = adapter_with("Tabdeal", usdt, plots)
    assert len(await a.fetch_closes("BTC", 60)) == 2 and "symbol=BTC_USDT&" in urls[0]
    await client.aclose()


async def test_tabdeal_fetches_every_book_without_a_cap_and_rotates_under_one(settings, usdt):
    coins = [f"C{i}" for i in range(12)]

    async def books(s, cap, **kw):
        a, urls, client = adapter_with("Tabdeal", replace(s, coins=coins), BOOK)
        a.tradable, a._status_loaded_at, a.max_rpm = None, 1e18, cap
        got = [q.symbol for q in await a.fetch(coins, **kw)]
        again = [q.symbol for q in await a.fetch(coins, **kw)] if cap else []
        await client.aclose()
        return got, again

    got, _ = await books(settings, 0)
    assert got == coins                                    # the Toman simulation: as before
    got, again = await books(usdt, 72, priority=("C11",), reserve=3)
    assert len(got) == 9 and got[0] == "C11"                # 12 a tick, 3 kept for trades / history
    assert {"C9", "C10"} <= set(again) and "C11" in again   # the ones left out come first next time


# ---------------------------------------------------------------- engine and export

def test_small_usdt_amounts_are_not_forgotten(settings, usdt):
    """The adaptive edge drops amounts "under one Toman". In USDT a whole stop loss is under 1."""
    assert settings.money_unit == 1 and usdt.money_unit == D("17") / D("5000000")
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
