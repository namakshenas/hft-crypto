"""Replay: run the real market maker (`mm.py`, unchanged) over the order books and trades the
server stored, with any setting changed. It is the only way to test LOOSENING a rule: the fills
show only the buys that happened, the stored books and trades show every market all the time.

    uv run python -m app.replay closes                       # once: download the 1-minute candles
    uv run python -m app.replay                              # the settings in config.yaml
    uv run python -m app.replay --set min_price_move_pct=0   # ... with one setting changed
    uv run python -m app.replay --rules                      # every rule switched off in turn
    uv run python -m app.replay --also imbalance_pull=0.6 --also min_buyer_share_pct=40,imbalance_pull=0.6
    uv run python -m app.replay --from "2026-12-11 22:06" --restore --compare   # against the real run
    uv run python -m app.replay --from "2026-12-12 13:41" --restore --markets   # why each market got no bid

Data (`backend/replay_data/`, written by `replay_export.sh`, never committed):
  quotes.csv.gz  ts, exchange, symbol, bid, ask, bid_qty, ask_qty, imbalance   (table `quotes`)
  trades.csv.gz  ts, received_at, exchange, symbol, price, qty, trade_key      (table `market_trades`)
  fills.csv.gz   the real run's fills (table `mm_fills`), for --restore and --compare
  closes.json.gz 1-minute closes per market, downloaded by `closes` (they are not stored)

What a replay can and cannot tell (keep this in mind when reading a result):
  - Only the BEST bid and ask of each book were stored, with the imbalance over the top levels. So
    the depth check never blocks here, and a market sale is priced at the best bid (the real one
    walks the bids: a little worse).
  - A trade is in the data only if the real run fetched that market's list while the trade was
    still on it. Markets the real run was not watching (switched off, still price, gap too narrow,
    in cooldown) have holes: there a replayed quote fills only when the book trades through it.
    Since 11 Dec 12:38 (proven markets) and 22:05 (lively markets) those holes are large, so
    loosening THOSE rules is only replayable before then.
  - It is the same paper model with the same optimism (no queue, no competition, our quotes move
    nothing). A replay says what the paper model would have done, not what a real account would.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import json
import os
import sys
from bisect import bisect_left, bisect_right
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from .adapters import LOCAL_ADAPTERS
from .adapters.base import Quote, Trade
from .book import HUNDRED, ZERO, is_fresh
from .config import BACKEND_DIR, Settings, load_settings
from .mm import MarketMaker, MemoryStore
from .performance import round_trips, trip_stats

DATA_DIR = BACKEND_DIR / "replay_data"
TICK_SPAN = 9.0             # one tick's books arrive within this many seconds (ticks are 10 s apart)
TRADE_LIST = {"nobitex": 20, "wallex": 50}   # length of each exchange's recent-trades list
STATUS_EVERY = 6            # the markets' statuses are counted every 6th tick (once a minute)
MATCH_SECONDS = 120         # --compare: a replayed buy "matches" a real one this close in time
USER_AGENT = "TraderBot/paper-market-maker-1.0 (read-only public market data)"   # as the collector sends

# --rules: every rule that can be switched off by a setting, each on its own, then all together.
# A rule that is already off in the settings replayed is left out (to try it switched ON, give its
# value with --also, e.g. `--also imbalance_pull=0.6`).
# (The depth check is missing: the stored books have one level, so it can't be replayed.)
RULES: dict[str, dict[str, str]] = {
    "lively markets": {"min_price_move_pct": "0"},
    "proven markets": {"proven_min_trips": "0"},
    "memory": {"learning_weight": "0"},
    "adaptive edge": {"adaptive_edge_max_pct": "0"},
    "buyer share": {"min_buyer_share_pct": "0"},
    "activity minimum": {"min_trades_per_minute": "0"},
    "imbalance": {"imbalance_pull": "0"},
    "re-entry cooldown": {"reentry_cooldown_minutes": "0"},
    "minimum buy": {"min_buy_tmn": "0"},
    "soft stop": {"hard_stop_loss_pct": "2"},
    "stop confirmation": {"stop_loss_confirm_ticks": "1"},
}

Key = tuple[str, str]


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


def _open(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="")


def stored_book(key: Key, ts: float, bid: Decimal, ask: Decimal, bid_qty: Decimal, ask_qty: Decimal,
                imbalance: Decimal | None, step: Decimal) -> Quote:
    """One stored book row as a Quote. Only the best level of each side was stored, so a second
    level one price step behind it carries what is needed to give back the two numbers the engine
    reads from the deeper levels: the market's price step and the stored imbalance."""
    more_bids = more_asks = ZERO
    if imbalance is not None and bid_qty + ask_qty > 0:
        i = max(Decimal("-0.999"), min(Decimal("0.999"), imbalance))
        bids = max(bid_qty, ask_qty * (1 + i) / (1 - i))       # totals with (bids - asks) / (bids + asks) = i,
        more_bids, more_asks = bids - bid_qty, bids * (1 - i) / (1 + i) - ask_qty   # each at least its best level
    bid_levels = ((bid, bid_qty), (bid - step, more_bids))
    ask_levels = ((ask, ask_qty), (ask + step, more_asks))
    return Quote(exchange=key[0], symbol=key[1], quote_ccy="USDT", bid=bid, ask=ask, bid_qty=bid_qty,
                 ask_qty=ask_qty, ts=_utc(ts), bid_depth=bid_qty + more_bids, ask_depth=ask_qty + more_asks,
                 bid_levels=bid_levels, ask_levels=ask_levels)


@dataclass
class Data:
    """The stored market data. Books are streamed from the file (1.2M rows a few days), the rest
    is kept in memory."""
    quotes_path: Path
    exchanges: list[str] = field(default_factory=list)
    coins: list[str] = field(default_factory=list)
    first_ts: float = 0.0
    last_ts: float = 0.0
    steps: dict[Key, Decimal] = field(default_factory=dict)                 # smallest price step seen per market
    tape: dict[Key, tuple[list[float], list[Trade]]] = field(default_factory=dict)   # trades by exchange time
    closes: dict[Key, tuple[list[int], list[Decimal]]] = field(default_factory=dict)
    real_fills: list[dict] = field(default_factory=list)

    @classmethod
    def load(cls, folder: Path = DATA_DIR) -> "Data":
        d = cls(quotes_path=folder / "quotes.csv.gz")
        exps: dict[Key, int] = {}
        with _open(d.quotes_path) as fh:
            for r in csv.DictReader(fh):
                key = (r["exchange"], r["symbol"])
                e = min(Decimal(r["bid"]).normalize().as_tuple().exponent,
                        Decimal(r["ask"]).normalize().as_tuple().exponent)
                if e < exps.get(key, 99):
                    exps[key] = e
                d.last_ts = float(r["ts"])
                d.first_ts = d.first_ts or d.last_ts
        d.steps = {k: Decimal(1).scaleb(e) for k, e in exps.items()}
        # Books stored for an exchange the app no longer has (no adapter, no fees in config.yaml)
        # are left out: it could only be replayed with made-up fees.
        exps = {k: e for k, e in exps.items() if k[0] in LOCAL_ADAPTERS}
        d.exchanges = sorted({k[0] for k in exps})
        d.coins = sorted({k[1] for k in exps})
        if (folder / "trades.csv.gz").exists():
            d.tape = load_trades(folder / "trades.csv.gz")
        if (folder / "closes.json.gz").exists():
            with _open(folder / "closes.json.gz") as fh:
                for name, rows in json.load(fh).items():
                    ex, coin = name.split("/")
                    d.closes[(ex, coin)] = ([int(t) for t, _ in rows], [Decimal(c) for _, c in rows])
        if (folder / "fills.csv.gz").exists():
            d.real_fills = load_fills(folder / "fills.csv.gz")
        return d

    def ticks(self, start: float | None = None, end: float | None = None) -> Iterator[tuple[float, list[Quote]]]:
        """(time of the tick's last book, its books), oldest first. A tick ends when a market comes
        up a second time (each market has one book a tick) or after `TICK_SPAN` seconds."""
        seen: dict[Key, Quote] = {}
        first = last = 0.0
        keep = set(self.exchanges)
        with _open(self.quotes_path) as fh:
            rows = csv.reader(fh)
            next(rows)                                  # header
            for ts_s, ex, sym, bid, ask, bid_qty, ask_qty, imb in rows:
                ts = float(ts_s)
                if (keep and ex not in keep) or (start is not None and ts < start):
                    continue
                if end is not None and ts > end:
                    break
                key = (ex, sym)
                if seen and (key in seen or ts - first > TICK_SPAN):
                    yield last, list(seen.values())
                    seen = {}
                if not seen:
                    first = ts
                seen[key] = stored_book(key, ts, Decimal(bid), Decimal(ask), Decimal(bid_qty or 0),
                                        Decimal(ask_qty or 0), Decimal(imb) if imb else None, self.steps[key])
                last = ts
        if seen:
            yield last, list(seen.values())

    def recent_trades(self, key: Key, at: float) -> list[Trade]:
        """What the exchange's recent-trades list would have held at `at`: its last trades up to
        then, newest first. Never a trade from after `at` (exchange clocks are within a second of
        ours in the stored data: the smallest gap between a trade's time and our fetch is ~0)."""
        times, trades = self.tape.get(key, ((), ()))
        i = bisect_right(times, at)
        return list(reversed(trades[max(0, i - TRADE_LIST.get(key[0], 50)): i]))

    def closes_at(self, key: Key, at: float, minutes: int) -> list[tuple[int, Decimal]]:
        """The market's 1-minute candles the history call would have returned at `at`."""
        times, closes = self.closes.get(key, ((), ()))
        lo, hi = bisect_left(times, int(at) - (minutes + 3) * 60), bisect_right(times, int(at))
        return list(zip(times[lo:hi], closes[lo:hi]))


def load_trades(path: Path) -> dict[Key, tuple[list[float], list[Trade]]]:
    rows: dict[Key, dict[str, tuple[float, Trade]]] = {}
    with _open(path) as fh:
        for r in csv.DictReader(fh):
            key = (r["exchange"], r["symbol"])
            # a trade can't have been on the list after we received it: a clock running ahead is cut there
            ts = min(float(r["ts"]), float(r["received_at"]))
            rows.setdefault(key, {}).setdefault(r["trade_key"], (ts, Trade(
                exchange=key[0], symbol=key[1], price=Decimal(r["price"]), qty=Decimal(r["qty"]),
                ts=_utc(float(r["ts"])), key=r["trade_key"])))
    out = {}
    for key, by_id in rows.items():
        ordered = sorted(by_id.values(), key=lambda x: x[0])
        out[key] = ([t for t, _ in ordered], [tr for _, tr in ordered])
    return out


def load_fills(path: Path) -> list[dict]:
    """The real run's fills, shaped like the rows `MarketMaker.restore` and `round_trips` read."""
    out = []
    with _open(path) as fh:
        for r in csv.DictReader(fh):
            out.append({"id": int(r["id"]), "ts": _utc(float(r["ts"])), "exchange": r["exchange"],
                        "symbol": r["symbol"], "side": r["side"], "liquidity": r["liquidity"], "reason": r["reason"],
                        **{k: Decimal(r[k] or 0) for k in ("price", "qty", "notional_tmn", "fee_tmn",
                                                           "realized_tmn", "inv_qty_after")},
                        "inv_cost_after": ZERO})
    return out


# ---------------------------------------------------------------------------- settings
def settings_for(data: Data, overrides: dict[str, str] | None = None) -> Settings:
    """config.yaml as it is, for the exchanges and coins found in the data, with `mm.` settings
    replaced by `overrides` (`{"min_price_move_pct": "0"}`)."""
    os.environ["LOCAL_EXCHANGES"], os.environ["COINS"] = ",".join(data.exchanges), ",".join(data.coins)
    s = load_settings()
    kinds = {f.name: type(getattr(s.mm, f.name)) for f in fields(s.mm)}
    changed = {}
    for name, value in (overrides or {}).items():
        name = name.removeprefix("mm.")
        if name not in kinds:
            raise SystemExit(f"Unknown setting {name!r}. The mm settings: {', '.join(sorted(kinds))}")
        changed[name] = kinds[name](value)          # Decimal or int, as the setting is
    return replace(s, mm=replace(s.mm, **changed))


def parse_sets(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep:
            raise SystemExit(f"--set wants name=value, got {item!r}")
        out[name.strip()] = value.strip()
    return out


# ---------------------------------------------------------------------------- the replay
@dataclass
class Run:
    start: datetime
    end: datetime
    ticks: int
    fills: list[dict]                   # every fill, the restored ones included (see `seeded`)
    seeded: int                         # how many of them were restored from the real run
    totals: dict
    statuses: Counter                   # market-minutes per status (what held the markets back)
    by_market: dict[Key, Counter] = field(default_factory=dict)   # the same, per market
    last_status: dict[Key, str] = field(default_factory=dict)     # each market's status at the end


async def replay(data: Data, s: Settings, start: float | None = None, end: float | None = None,
                 restore: bool = False) -> Run:
    """Feed the stored ticks to a fresh engine, as the collector does live: books, then the trades
    and price-history calls the engine asks for (within each exchange's budget), then `on_tick`.
    `restore`: begin from the real run's state at `start` (its fills until then)."""
    store = MemoryStore()
    begin = start if start is not None else data.first_ts
    if restore:
        store.fills = [dict(f) for f in data.real_fills if f["ts"].timestamp() < begin]
    seeded = len(store.fills)
    engine = MarketMaker(s, store, data.exchanges)
    await engine.restore()
    per_tick = lambda rpm: max(1, int(rpm * s.fetch_interval_seconds / 60)) if rpm > 0 else 0   # noqa: E731
    trade_cap = {ex: per_tick(s.exchange(ex).trade_requests_per_minute) for ex in data.exchanges}
    history_cap = {ex: per_tick(s.exchange(ex).history_requests_per_minute)
                   for ex in data.exchanges if any(k[0] == ex for k in data.closes)}
    engine.history_exchanges = {ex for ex, n in history_cap.items() if n > 0}

    latest: dict[Key, Quote] = {}
    statuses: Counter = Counter()
    by_market: dict[Key, Counter] = {k: Counter() for k in engine.markets}
    n, now = 0, _utc(begin)
    for t, quotes in data.ticks(start, end):
        for q in quotes:
            latest[(q.exchange, q.symbol)] = q
        now = _utc(t + 1)                           # the engine runs about a second after the books
        books = {k: q for k, q in latest.items() if is_fresh(q, now, s.stale_threshold_seconds)}
        wants = engine.trade_requests(books, now)
        due = engine.history_requests(books, now)
        trades = {(ex, c): data.recent_trades((ex, c), t + 0.5)
                  for ex in data.exchanges for c in wants.get(ex, [])[: trade_cap[ex]]}
        for ex in engine.history_exchanges:
            for c in due.get(ex, [])[: history_cap[ex]]:
                engine.note_closes((ex, c), data.closes_at((ex, c), t + 0.5, s.mm.price_move_window_minutes), now)
        await engine.on_tick(books, trades, now)
        if n % STATUS_EVERY == 0:
            for m in engine.markets.values():
                head = _status_head(m.status)
                statuses[head] += 1
                by_market[m.key][head] += 1
        n += 1
    return Run(start=_utc(begin), end=now, ticks=n, fills=store.fills, seeded=seeded,
               totals=engine.totals(now), statuses=statuses, by_market=by_market,
               last_status={k: m.status for k, m in engine.markets.items()})


def _status_head(status: str) -> str:
    """'quiet: 0.12 trades/min' -> 'quiet' (the numbers differ every tick)."""
    for cut in (":", " (", ", tick", " until"):
        status = status.split(cut)[0]
    return status.strip() or "quoting"


# ---------------------------------------------------------------------------- results
def summary(fills: list[dict], start: datetime, end: datetime) -> dict:
    """The round trips BOUGHT between `start` and `end` and finished by `end` (one still open at
    the end is counted in `open`, not judged). The same round trips as the Performance page."""
    trips, _ = round_trips([f for f in fills if f["ts"] <= end])
    mine = [t for t in trips if t["start"] >= start]
    st = trip_stats(mine)
    hours = Decimal(str(max(1.0, (end - start).total_seconds()))) / 3600
    bought = sum((t["bought_tmn"] for t in mine), ZERO)
    days = Counter()
    for t in mine:
        days[int((t["start"] - start).total_seconds() // 86400)] += t["result"]
    endings: dict[str, list] = {}
    for t in mine:
        e = endings.setdefault(t["ending"], [0, ZERO])
        e[0] += 1
        e[1] += t["result"]
    opened = {(f["exchange"], f["symbol"]) for f in fills if start <= f["ts"] <= end and f["side"] == "buy"}
    closed_last = {(t["exchange"], t["symbol"]): t["end"] for t in trips}
    last_buy = {}
    for f in fills:
        if f["side"] == "buy" and start <= f["ts"] <= end:
            last_buy[(f["exchange"], f["symbol"])] = f["ts"]
    still_open = sum(1 for k in opened if k not in closed_last or closed_last[k] < last_buy[k])
    return {
        "trips": st["count"], "won_pct": st["win_rate_pct"], "forced": st["forced"],
        "forced_pct": Decimal(st["forced"]) / st["count"] * HUNDRED if st["count"] else None,
        "result": st["result"], "per_day": st["result"] / hours * 24, "bought": bought,
        "return_pct": st["result"] / bought * HUNDRED if bought else None,
        "profit_factor": st["gross_win"] / st["gross_loss"] if st["gross_loss"] else None,
        "avg_win": st["avg_win"], "avg_loss": st["avg_loss"],
        "days": [days[i] for i in range(int(hours // 24) + 1)],
        "endings": endings, "open": still_open, "starts": [(t["exchange"], t["symbol"], t["start"]) for t in mine],
    }


def match_share(a: list[tuple], b: list[tuple]) -> Decimal | None:
    """Share of the round trips in `a` whose market was also bought in `b` within MATCH_SECONDS."""
    by_market: dict[Key, list[float]] = {}
    for ex, sym, ts in b:
        by_market.setdefault((ex, sym), []).append(ts.timestamp())
    hit = sum(1 for ex, sym, ts in a
              if any(abs(x - ts.timestamp()) <= MATCH_SECONDS for x in by_market.get((ex, sym), [])))
    return Decimal(hit) / len(a) * HUNDRED if a else None


def _n(x, digits: int = 0, sign: bool = False) -> str:
    if x is None:
        return "-"
    return f"{x:{'+' if sign else ''},.{digits}f}"


def _m(x) -> str:
    """An amount in USDT, signed: +1.570."""
    return _n(x, 3, True)


def print_table(rows: list[tuple[str, dict]]) -> None:
    width = max(len(name) for name, _ in rows) + 2
    days = max(len(r["days"]) for _, r in rows)
    head = (f"{'':{width}}{'trips':>6}{'won':>6}{'forced':>8}{'bought':>9}{'result':>12}{'a day':>11}"
            f"{'on bought':>11}{'PF':>6}{'open':>6}  " + "".join(f"{'day ' + str(i + 1):>11}" for i in range(days)))
    print(head)
    print("-" * len(head))
    for name, r in rows:
        print(f"{name:{width}}{r['trips']:>6}{_n(r['won_pct']):>5}%{_n(r['forced_pct']):>7}%"
              f"{_n(r['bought']):>9}{_m(r['result']):>12}{_m(r['per_day']):>11}"
              f"{_n(r['return_pct'], 3, True):>10}%{_n(r['profit_factor'], 2):>6}{r['open']:>6}  "
              + "".join(f"{_m(d):>11}" for d in r["days"]))


def print_endings(name: str, r: dict) -> None:
    print(f"\nHow the round trips ended ({name}):")
    for ending, (count, result) in sorted(r["endings"].items(), key=lambda kv: kv[1][1], reverse=True):
        print(f"  {ending:<46}{count:>5}{_m(result):>13}{_m(result / count):>10}")


def _worker(job: tuple[str, str, dict[str, str], float | None, float | None, bool]) -> tuple[str, Run]:
    name, folder, overrides, start, end, restore = job
    data = Data.load(Path(folder))
    return name, asyncio.run(replay(data, settings_for(data, overrides), start, end, restore))


def _when(text: str | None) -> float | None:
    """A time typed on the command line: ISO, read in this computer's time zone when it has none."""
    return None if not text else datetime.fromisoformat(text).astimezone().timestamp()


# ---------------------------------------------------------------------------- 1-minute candles
async def download_closes(folder: Path, chunk_minutes: int = 480, pause: float = 1.0) -> None:
    """The 1-minute closes of every market over the period of the stored books, from the exchanges'
    public chart history (not stored by the app: only the lively-market check reads them). One
    request a second per exchange, `chunk_minutes` candles each (Nobitex answers at most 500)."""
    import httpx

    from .adapters import build_adapters

    data = Data.load(folder)
    s = settings_for(data)
    first = int(data.first_ts) - (s.mm.price_move_window_minutes + 5) * 60
    ends = list(range(int(data.last_ts) + 60, first, -chunk_minutes * 60))
    out: dict[str, list] = {}

    async def one_exchange(adapter) -> None:
        await adapter.maybe_refresh_status()
        try:
            await adapter.fetch(data.coins)             # resolves each coin's own symbol (GRAM / TON)
        except Exception as exc:
            print(f"{adapter.name}: books call failed ({exc}); using the default symbols", file=sys.stderr)
        for coin in data.coins:
            if (adapter.name, coin) not in data.steps:
                continue
            got: dict[int, Decimal] = {}
            for end in ends:
                for attempt in range(3):
                    try:
                        got.update(await adapter.fetch_closes(coin, chunk_minutes, end))
                        break
                    except Exception as exc:
                        print(f"{adapter.name} {coin}: {type(exc).__name__}: {exc} (try {attempt + 1})", file=sys.stderr)
                        await asyncio.sleep(5)
                await asyncio.sleep(pause)
            out[f"{adapter.name}/{coin}"] = [[t, str(c)] for t, c in sorted(got.items())]
            print(f"{adapter.name} {coin}: {len(got)} candles", file=sys.stderr)

    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": USER_AGENT}) as client:
        adapters = [a for a in build_adapters(s, client) if a.has_history]
        await asyncio.gather(*(one_exchange(a) for a in adapters))
    with gzip.open(folder / "closes.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(out, fh)
    print(f"Saved {len(out)} markets to {folder / 'closes.json.gz'}")


# ---------------------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m app.replay", description=__doc__.split("\n\n")[0])
    p.add_argument("command", nargs="?", choices=["run", "closes"], default="run")
    p.add_argument("--data", type=Path, default=DATA_DIR, help="folder with the exported files")
    p.add_argument("--from", dest="start", help='start, e.g. "2026-12-10 13:25" (this computer\'s time zone)')
    p.add_argument("--to", dest="end", help="end (same form)")
    p.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="an mm setting to change")
    p.add_argument("--also", action="append", default=[], metavar="NAME=VALUE[,NAME=VALUE]",
                   help="one more replay beside it, with these settings changed (may be given several times)")
    p.add_argument("--rules", action="store_true", help="also replay with every rule switched off in turn")
    p.add_argument("--restore", action="store_true", help="begin from the real run's state at --from")
    p.add_argument("--compare", action="store_true", help="show the real run's round trips of the same period")
    p.add_argument("--markets", action="store_true", help="list every market: what held it back, and its status at the end")
    p.add_argument("--jobs", type=int, default=min(6, os.cpu_count() or 1), help="replays run at the same time")
    a = p.parse_args(argv)
    if a.command == "closes":
        asyncio.run(download_closes(a.data))
        return

    base = parse_sets(a.set)
    start, end = _when(a.start), _when(a.end)
    names = {"as configured" + (f" + {', '.join(a.set)}" if a.set else ""): base}
    for extra in a.also:
        names[f"with {extra}"] = {**base, **parse_sets(extra.split(","))}
    if a.rules:
        mm = load_settings().mm
        now = {**{f.name: getattr(mm, f.name) for f in fields(mm)},
               **{k.removeprefix("mm."): v for k, v in base.items()}}
        is_off = lambda off: all(type(getattr(mm, k))(now[k]) == type(getattr(mm, k))(v) for k, v in off.items())  # noqa: E731
        already = [rule for rule, off in RULES.items() if is_off(off)]
        names.update({f"without {rule}": {**base, **off} for rule, off in RULES.items() if rule not in already})
        names["only the gap rule"] = {**base, **{k: v for off in RULES.values() for k, v in off.items()}}
        if already:
            print(f"Already off, so not replayed on their own: {', '.join(already)}")
    jobs = [(name, str(a.data), overrides, start, end, a.restore) for name, overrides in names.items()]
    if len(jobs) == 1:
        runs = dict([_worker(jobs[0])])
    else:
        with ProcessPoolExecutor(max_workers=max(1, a.jobs)) as pool:
            runs = dict(pool.map(_worker, jobs))

    first = next(iter(runs.values()))
    hours = (first.end - first.start).total_seconds() / 3600
    print(f"Replay {first.start.astimezone():%d %b %H:%M} to {first.end.astimezone():%d %b %H:%M} "
          f"({hours:.1f} h, {first.ticks:,} ticks)" + (f", restored from {first.seeded} real fills" if a.restore else ""))
    rows = [(name, summary(run.fills, run.start, run.end)) for name, run in runs.items()]
    if a.compare:
        data = Data.load(a.data)
        real = summary(data.real_fills, first.start, first.end)
        rows.insert(0, ("the real run", real))
    print_table(rows)
    if a.compare:
        mine = rows[1][1]
        print(f"\nSame buys: {_n(match_share(real['starts'], mine['starts']))}% of the real round trips were also "
              f"bought in the replay within {MATCH_SECONDS} s; {_n(match_share(mine['starts'], real['starts']))}% "
              f"of the replayed ones were real.")
        print_endings("the real run", real)
    name, run = next(iter(runs.items()))
    print_endings(name, rows[1 if a.compare else 0][1])
    print(f"\nWhat the markets were doing ({name}; market-minutes, % of all):")
    total = sum(run.statuses.values()) or 1
    for status, count in run.statuses.most_common(14):
        print(f"  {count / total * 100:5.1f}%  {status}")
    if a.markets:
        print(f"\nEvery market ({name}): its two most frequent statuses (% of its minutes), then its status at the end")
        for key in sorted(run.by_market):
            minutes = sum(run.by_market[key].values()) or 1
            top = ", ".join(f"{count / minutes * 100:.0f}% {status}" for status, count in run.by_market[key].most_common(2))
            print(f"  {key[0]:<8} {key[1]:<5} {top:<70} | {run.last_status[key][:110]}")
    print(f"\nAt the end: realized {_m(run.totals.get('realized_pnl'))}, "
          f"unrealized {_m(run.totals.get('unrealized_pnl'))} (restored fills included).")


if __name__ == "__main__":
    main()
