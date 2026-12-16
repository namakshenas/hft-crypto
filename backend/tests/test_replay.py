"""The replay tool: stored books and trades fed to the real engine (see app/replay.py)."""
import asyncio
import csv
import gzip
from decimal import Decimal

import pytest

from app.book import imbalance, price_step
from app.replay import Data, load_trades, match_share, parse_sets, replay, settings_for, stored_book, summary

D = Decimal
T0 = 1_796_800_000.0        # a round time: every tick below is counted from it


def write(path, header, rows):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
        out = csv.writer(fh)
        out.writerow(header)
        out.writerows(rows)


QUOTES = ["ts", "exchange", "symbol", "bid", "ask", "bid_qty", "ask_qty", "imbalance"]
TRADES = ["ts", "received_at", "exchange", "symbol", "price", "qty", "trade_key"]


def test_stored_book_gives_back_the_stored_imbalance_and_the_price_step():
    """One level a side was stored: the second level carries the stored imbalance and the step."""
    for imb in ("0.3", "-0.7", "0", "0.95"):
        q = stored_book(("wallex", "BTC"), T0, D("1000"), D("1010"), D("2"), D("5"), D(imb), D("0.1"))
        assert abs(imbalance(q, 5) - D(imb)) < D("0.0001")
        assert price_step(q) == D("0.1")                  # 1000 and 1010 alone would say 10
        assert q.bid_levels[0] == (D("1000"), D("2")) and q.ask_levels[0] == (D("1010"), D("5"))
        assert q.bid_levels[1][1] >= 0 and q.ask_levels[1][1] >= 0


def test_ticks_split_when_a_market_comes_up_again(tmp_path):
    write(tmp_path / "quotes.csv.gz", QUOTES, [
        [T0, "nobitex", "BTC", 100, 102, 1, 1, 0], [T0 + 0.2, "wallex", "BTC", 100, 102, 1, 1, 0],
        [T0 + 6, "wallex", "ETH", 100, 102, 1, 1, 0],           # a slow answer: still the first tick
        [T0 + 7, "oldex", "BTC", 100, 102, 1, 1, 0],          # an exchange the app no longer has: left out
        [T0 + 10, "nobitex", "BTC", 101, 103, 1, 1, 0], [T0 + 10.2, "wallex", "BTC", 101, 103, 1, 1, 0],
        [T0 + 25, "wallex", "BTC", 101, 103, 1, 1, 0],          # nobitex missed a tick
    ])
    d = Data.load(tmp_path)
    ticks = list(d.ticks())
    assert [(t, len(qs)) for t, qs in ticks] == [(T0 + 6, 3), (T0 + 10.2, 2), (T0 + 25, 1)]
    assert d.exchanges == ["nobitex", "wallex"] and d.coins == ["BTC", "ETH"]
    assert [len(qs) for _, qs in d.ticks(start=T0 + 9)] == [2, 1]
    assert [len(qs) for _, qs in d.ticks(end=T0 + 9)] == [3]


def test_recent_trades_never_show_the_future(tmp_path):
    """A trade is on the list from its own (exchange) time on, however late the real run fetched
    it; the list holds the exchange's number of trades, newest first."""
    rows = [[T0 + i, T0 + 300, "nobitex", "BTC", 100 + i, 1, f"k{i}"] for i in range(30)]
    rows.append([T0 + 5, T0 + 300, "nobitex", "BTC", 105, 1, "k5"])            # stored twice: one trade
    rows.append([T0 + 400, T0 + 20, "nobitex", "BTC", 999, 1, "ahead"])       # its clock ran ahead of ours
    write(tmp_path / "trades.csv.gz", TRADES, rows)
    tape = load_trades(tmp_path / "trades.csv.gz")
    d = Data(quotes_path=tmp_path / "none", tape=tape)
    got = d.recent_trades(("nobitex", "BTC"), T0 + 9.5)
    assert [t.key for t in got] == [f"k{i}" for i in range(9, -1, -1)]         # newest first, none later
    assert len(d.recent_trades(("nobitex", "BTC"), T0 + 29.5)) == 20           # Nobitex lists 20 (+ "ahead")
    assert d.recent_trades(("nobitex", "BTC"), T0 + 29.5)[0].key == "k29"
    assert "ahead" in {t.key for t in d.recent_trades(("nobitex", "BTC"), T0 + 21)}
    assert d.recent_trades(("wallex", "BTC"), T0 + 50) == []


def test_closes_at_returns_only_candles_up_to_then():
    d = Data(quotes_path=None, closes={("wallex", "BTC"): ([60 * i for i in range(200)], [D(i) for i in range(200)])})
    got = d.closes_at(("wallex", "BTC"), 60 * 150 + 30, 60)
    assert got[0][0] == 60 * 88 and got[-1][0] == 60 * 150     # the last 60 + 3 minutes, nothing after


def test_settings_overrides_keep_each_setting_type():
    d = Data(quotes_path=None, exchanges=["nobitex", "wallex"], coins=["BTC", "ETH"])
    s = settings_for(d, parse_sets(["min_price_move_pct=0", "mm.stop_loss_confirm_ticks=1"]))
    assert s.mm.min_price_move_pct == D("0") and isinstance(s.mm.min_price_move_pct, D)
    assert s.mm.stop_loss_confirm_ticks == 1 and isinstance(s.mm.stop_loss_confirm_ticks, int)
    assert s.local_exchanges == ["nobitex", "wallex"] and s.coins == ["BTC", "ETH"]
    assert s.capital_for("wallex") == D("100000000")
    with pytest.raises(SystemExit):
        settings_for(d, {"no_such_setting": "1"})
    with pytest.raises(SystemExit):
        parse_sets(["min_price_move_pct"])


def test_replay_buys_and_sells_through_the_real_engine(tmp_path):
    """A wide, busy book: our bid fills from a trade at its price, then our ask from one above it.
    The engine, fees and round trips are the real ones; only the data comes from files."""
    quotes, trades = [], []
    for i in range(80):                                   # 80 ticks, 10 s apart: bid 10,003, ask 10,102
        quotes.append([T0 + 10 * i, "wallex", "BTC", "10003", "10102", "50", "50", "0"])
    for i in range(0, 800, 5):                            # a trade every 5 s, alternating bid / ask side
        price = "10003" if (i // 5) % 2 == 0 else "10102"
        trades.append([T0 + i, T0 + i + 1, "wallex", "BTC", price, "600", f"t{i}"])
    write(tmp_path / "quotes.csv.gz", QUOTES, quotes)
    write(tmp_path / "trades.csv.gz", TRADES, trades)
    d = Data.load(tmp_path)
    off = {"min_price_move_pct": "0", "proven_min_trips": "0", "min_buyer_share_pct": "0"}
    run = asyncio.run(replay(d, settings_for(d, off)))
    assert run.ticks == 80 and run.seeded == 0
    buys = [f for f in run.fills if f["side"] == "buy"]
    sells = [f for f in run.fills if f["side"] == "sell"]
    assert buys and sells
    assert buys[0]["price"] == D("10004") and sells[0]["price"] == D("10101")      # one step inside the book
    assert all(f["liquidity"] == "maker" and f["reason"] == "quote" for f in run.fills)
    r = summary(run.fills, run.start, run.end)
    assert r["trips"] >= 1 and r["forced"] == 0 and r["result"] > 0
    assert run.statuses                                   # what the market was doing, per minute


def test_replay_without_trades_buys_nothing(tmp_path):
    """No stored trades = no activity measured = no bid (the holes in the data are conservative)."""
    write(tmp_path / "quotes.csv.gz", QUOTES,
          [[T0 + 10 * i, "wallex", "BTC", "10003", "10102", "50", "50", "0"] for i in range(30)])
    d = Data.load(tmp_path)
    run = asyncio.run(replay(d, settings_for(d, {"min_price_move_pct": "0"})))
    assert run.fills == [] and run.statuses["quiet"] > 0


def test_match_share():
    from datetime import datetime, timezone
    at = lambda s: datetime.fromtimestamp(T0 + s, timezone.utc)   # noqa: E731
    real = [("wallex", "BTC", at(0)), ("wallex", "ETH", at(500)), ("nobitex", "BTC", at(900))]
    mine = [("wallex", "BTC", at(60)), ("wallex", "ETH", at(900))]
    assert round(match_share(real, mine)) == 33 and match_share(mine, real) == 50
    assert match_share([], real) is None
