"""Settings: lists from .env, everything else from config.yaml."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml
from dotenv import load_dotenv

log = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent

# In development the root .env holds everything; in Docker the env is injected.
load_dotenv(ROOT_DIR / ".env", override=False)


def _csv(name: str, default: str = "") -> list[str]:
    raw = os.getenv(name, default)
    out: list[str] = []
    for item in raw.split(","):
        item = item.strip()
        if item and item not in out:
            out.append(item)
    return out


def D(value: Any) -> Decimal:
    """Decimal from config values without float artifacts."""
    return Decimal(str(value))


TMN = "TMN"
# With no `simulations:` section in config.yaml there is one simulation: the Toman pairs.
# An amount under one order ÷ this is treated as nothing (`Settings.money_unit`).
TINY_SHARE = Decimal(5_000_000)
DEFAULT_SIMULATIONS = {"tmn": {"name": "Toman pairs", "quote": TMN}}
SIMULATION_KEYS = ("name", "quote")     # the rest of a simulation's block overrides config.yaml


def merge(base: dict, over: dict) -> dict:
    """`over` laid on `base`, dictionaries merged key by key (a simulation's own values)."""
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def simulation_database_url(url: str, sim: str) -> str:
    """The database of a simulation that is not the first one: the same server, the database
    name + "_<simulation>" (arb -> arb_usdt). Its tables never mix with the first one's."""
    if not url or url.startswith("memory"):
        return url
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"{parts.path.rstrip('/')}_{sim}"))


@dataclass(frozen=True)
class ExchangeConfig:
    name: str
    maker_fee: Decimal = Decimal("0")
    taker_fee: Decimal = Decimal("0")
    symbol_map: dict[str, str] = field(default_factory=dict)
    # Minimum seconds between request starts (per-market APIs with tight rate limits).
    request_interval_seconds: float = 0.0
    max_requests_per_minute: int = 0      # every request (books + trades); 0 = no overall cap
    trade_requests_per_minute: int = 30   # recent-trades calls (fills of our quotes)
    history_requests_per_minute: int = 6   # 1-minute price-history calls (lively-market check)
    max_quoted_markets: int | None = None  # None = mm.max_quoted_markets


@dataclass(frozen=True)
class MMConfig:
    """Market making, one exchange and one coin at a time (see mm.py). No other exchange is used."""
    # Names ending in _tmn are amounts in the simulation's own currency (Toman, or USDT in the
    # USDT simulation). The names are from when there was one simulation; they are config keys.
    order_size_tmn: Decimal             # Toman per quote
    max_inventory_tmn: Decimal          # coin held per market, at cost (one order: no adding to it)
    min_edge_pct: Decimal               # captured gap must be >= 2 maker fees + this
    max_spread_pct: Decimal             # a wider book is treated as dead
    min_trades_per_minute: Decimal      # the market's own trades: quiet markets are skipped
    min_buyer_share_pct: Decimal        # buyer-started share of its own trades; below it: no bid (0 = off)
    activity_window_minutes: int
    imbalance_levels: int               # book levels per side for the imbalance
    imbalance_pull: Decimal             # imbalance <= -this (sellers heavy): no bid (0 = off)
    max_quoted_markets: int             # per exchange (an exchange can set its own)
    inventory_max_hold_minutes: int     # then the ask may go below break-even (a maker exit)
    inventory_hard_exit_minutes: int    # then sell at market (taker)
    stop_loss_pct: Decimal              # soft stop: unrealized loss, % of cost, where the ask may go below break-even
    hard_stop_loss_pct: Decimal         # hard stop: sell at market (never less than the soft stop; equal = no soft phase)
    stop_loss_confirm_ticks: int        # ... once seen on this many ticks in a row (1 = at once)
    depth_levels: int                   # book levels kept from each fetch
    reentry_cooldown_minutes: int = 10  # no new bid on a market this long after a forced exit
    min_buy_tmn: Decimal = Decimal("500000")  # smallest buy: no bid and no bid fill for less
    min_sell_tmn: Decimal = Decimal("0")      # smallest sell order of our own (0 = only the exchange's)
    max_exit_drop_pct: Decimal = Decimal("0.5")  # thin bid side: no bid when selling one order back drops more (0 = off)
    # adaptive edge: per exchange the edge rises with its own recent forced-exit losses (see mm.py)
    adaptive_edge_max_pct: Decimal = Decimal("0.3")         # highest edge (<= min_edge_pct = off)
    adaptive_edge_half_life_hours: Decimal = Decimal("2")   # losses and sales halve this often (0 = never)
    adaptive_edge_prior_orders: Decimal = Decimal("10")     # orders of ordinary sales assumed on top
    # memory: each market learns from its own finished round trips (see mm.py)
    learning_weight: Decimal = Decimal("0.25")         # how much of the remembered result counts (0 = off)
    learning_half_life_hours: Decimal = Decimal("24")  # a round trip's weight halves this often (0 = never)
    learning_prior_trips: Decimal = Decimal("5")       # imaginary trips at 0: little history = near neutral
    proven_min_trips: Decimal = Decimal("3")           # proven markets: judged from this many remembered trips (0 = off)
    proven_min_memory_pct: Decimal = Decimal("0")      # ... and bid only while the memory is above this
    min_price_move_pct: Decimal = Decimal("0.25")      # lively markets: no bid when its price moved less a minute (0 = off)
    price_move_window_minutes: int = 60                # ... measured over this many 1-minute candles
    max_bid_drop_pct: Decimal = Decimal("0")           # steady bids: no bid after its best bid fell this far in a minute (0 = off)
    bid_drop_block_hours: Decimal = Decimal("6")       # ... for this long


@dataclass(frozen=True)
class PaperConfig:
    starting_capital_tmn: Decimal
    capital_split: dict[str, Decimal]


@dataclass(frozen=True)
class Settings:
    local_exchanges: list[str]
    coins: list[str]

    fetch_interval_seconds: float
    stale_threshold_seconds: float
    http_timeout_seconds: float
    market_status_refresh_seconds: float
    symbol_fallbacks: dict[str, list[str]]
    exchanges: dict[str, ExchangeConfig]
    paper: PaperConfig
    mm: MMConfig

    database_url: str
    admin_username: str
    admin_password: str
    session_secret: str
    session_hours: int
    cookie_secure: str  # auto | true | false
    collector_enabled: bool

    # The simulation this process runs (SIMULATION in its environment; default: the first one in
    # config.yaml). Each one is a backend process of its own, with its own database.
    simulation: str = "tmn"
    simulation_name: str = "Toman pairs"
    quote_ccy: str = TMN                  # every market of this simulation is <coin>/<quote_ccy>
    simulations: dict[str, dict[str, str]] = field(default_factory=dict)   # id -> {name, quote}, all of them
    tick_offset_seconds: float = 0.0      # ticks sit this long after the round time (spreads the requests)

    @property
    def currency(self) -> str:
        """The quote currency as written in sentences."""
        return "Toman" if self.quote_ccy == TMN else self.quote_ccy

    @property
    def money_unit(self) -> Decimal:
        """A five-millionth of one order, in the simulation's own currency. Amounts under it are
        treated as nothing: it is the same share of an order in every simulation."""
        return self.mm.order_size_tmn / TINY_SHARE

    def exchange(self, name: str) -> ExchangeConfig:
        return self.exchanges.get(name) or ExchangeConfig(name=name)

    def maker_fee(self, name: str) -> Decimal:
        return self.exchange(name).maker_fee

    def taker_fee(self, name: str) -> Decimal:
        return self.exchange(name).taker_fee

    def max_quoted(self, name: str) -> int:
        own = self.exchange(name).max_quoted_markets
        return own if own is not None else self.mm.max_quoted_markets

    def symbol_candidates(self, exchange: str, coin: str) -> list[str]:
        """Names to try for `coin` on `exchange`, in order."""
        mapped = self.exchange(exchange).symbol_map.get(coin)
        names = [mapped] if mapped else []
        names.append(coin)
        names.extend(self.symbol_fallbacks.get(coin, []))
        out: list[str] = []
        for n in names:
            if n and n not in out:
                out.append(n)
        return out

    def capital_for(self, exchange: str) -> Decimal:
        return self.paper.capital_split.get(exchange, Decimal("0"))


def _capital_split(raw: dict[str, Any], locals_: list[str], total: Decimal) -> dict[str, Decimal]:
    split: dict[str, Decimal] = {}
    given = {k: D(v) for k, v in (raw or {}).items() if k in locals_}
    for k, share in given.items():
        split[k] = total * share
    rest = [x for x in locals_ if x not in given]
    if rest:
        remaining = total - sum(split.values(), Decimal("0"))
        each = remaining / len(rest)
        for k in rest:
            split[k] = each
    return split


def load_settings(config_path: Path | None = None) -> Settings:
    path = config_path or Path(os.getenv("CONFIG_PATH", BACKEND_DIR / "config.yaml"))
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}

    sims = {str(k).lower(): (v or {}) for k, v in (cfg.get("simulations") or DEFAULT_SIMULATIONS).items()}
    first = next(iter(sims))
    sim = (os.getenv("SIMULATION") or first).strip().lower()
    if sim not in sims:
        raise ValueError(f"SIMULATION={sim!r} is not in config.yaml (simulations: {', '.join(sims)})")
    # Everything in the simulation's block except its name and quote currency overrides the
    # same key of config.yaml for this simulation only.
    cfg = merge(cfg, {k: v for k, v in sims[sim].items() if k not in SIMULATION_KEYS})
    quote_of = {k: str(v.get("quote") or TMN).upper() for k, v in sims.items()}

    locals_ = _csv("LOCAL_EXCHANGES", "nobitex,wallex")
    coins = [c.upper() for c in _csv("COINS", "BTC,ETH")]

    exchanges: dict[str, ExchangeConfig] = {}
    for name, ex in (cfg.get("exchanges") or {}).items():
        ex = ex or {}
        fees = ex.get("fees") or {}
        exchanges[name] = ExchangeConfig(
            name=name,
            maker_fee=D(fees.get("maker", 0)),
            taker_fee=D(fees.get("taker", 0)),
            symbol_map={str(k).upper(): str(v).upper() for k, v in (ex.get("symbol_map") or {}).items()},
            request_interval_seconds=float(ex.get("request_interval_seconds", 0) or 0),
            max_requests_per_minute=int(ex.get("max_requests_per_minute", 0) or 0),
            trade_requests_per_minute=int(ex.get("trade_requests_per_minute", 30) or 0),
            history_requests_per_minute=max(0, int(ex.get("history_requests_per_minute", 6) or 0)),
            max_quoted_markets=int(ex["max_quoted_markets"]) if ex.get("max_quoted_markets") is not None else None,
        )
    for name in locals_:
        if name not in exchanges:
            log.warning("No config.yaml entry for local exchange %r: fees default to 0", name)

    p = cfg.get("paper") or {}
    per_exchange = D(p.get("capital_per_exchange_tmn") or 0)
    if per_exchange > 0:
        # Every local exchange starts with the same amount; the total follows the .env list.
        capital = per_exchange * len(locals_)
        split = {ex: per_exchange for ex in locals_}
    else:
        capital = D(p.get("starting_capital_tmn", 100_000_000))
        split = _capital_split(p.get("capital_split") or {}, locals_, capital)
    paper = PaperConfig(starting_capital_tmn=capital, capital_split=split)

    m = cfg.get("mm") or {}
    hold_minutes = int(m.get("inventory_max_hold_minutes", 30))
    soft_stop = D(m.get("stop_loss_pct", "2"))
    mm = MMConfig(
        order_size_tmn=D(m.get("order_size_tmn", 5_000_000)),
        max_inventory_tmn=D(m.get("max_inventory_tmn", 5_000_000)),
        min_edge_pct=D(m.get("min_edge_pct", "0.1")),
        max_spread_pct=D(m.get("max_spread_pct", "3")),
        min_trades_per_minute=D(m.get("min_trades_per_minute", "0.5")),
        min_buyer_share_pct=D(m.get("min_buyer_share_pct", "40")),
        activity_window_minutes=int(m.get("activity_window_minutes", 10)),
        imbalance_levels=int(m.get("imbalance_levels", 5)),
        imbalance_pull=D(m.get("imbalance_pull", "0.6")),
        max_quoted_markets=int(m.get("max_quoted_markets", 3)),
        inventory_max_hold_minutes=hold_minutes,
        # never before the maker phase starts: equal values = sell at market straight away
        inventory_hard_exit_minutes=max(hold_minutes, int(m.get("inventory_hard_exit_minutes", 60))),
        stop_loss_pct=soft_stop,
        hard_stop_loss_pct=max(soft_stop, D(m.get("hard_stop_loss_pct", "4"))),
        stop_loss_confirm_ticks=max(1, int(m.get("stop_loss_confirm_ticks", 2))),
        depth_levels=int(m.get("depth_levels", 20)),
        reentry_cooldown_minutes=int(m.get("reentry_cooldown_minutes", 10)),
        # never above the quote size: a bid of one order must still be able to fill
        min_buy_tmn=min(max(D(0), D(m.get("min_buy_tmn", 500_000))), D(m.get("order_size_tmn", 5_000_000))),
        # never above half an order: beside a leftover that large a new bid (at least half an
        # order) must still fit under the one-order cap, or the leftover would never be sold
        min_sell_tmn=min(max(D(0), D(m.get("min_sell_tmn", 0))), D(m.get("order_size_tmn", 5_000_000)) / 2),
        max_exit_drop_pct=max(D(0), D(m.get("max_exit_drop_pct", "0.5"))),
        adaptive_edge_max_pct=max(D(0), D(m.get("adaptive_edge_max_pct", "0.3"))),
        adaptive_edge_half_life_hours=max(D(0), D(m.get("adaptive_edge_half_life_hours", "2"))),
        adaptive_edge_prior_orders=max(D(0), D(m.get("adaptive_edge_prior_orders", "10"))),
        learning_weight=max(D(0), D(m.get("learning_weight", "0.25"))),
        learning_half_life_hours=max(D(0), D(m.get("learning_half_life_hours", "24"))),
        learning_prior_trips=max(D(0), D(m.get("learning_prior_trips", "5"))),
        proven_min_trips=max(D(0), D(m.get("proven_min_trips", "3"))),
        proven_min_memory_pct=D(m.get("proven_min_memory_pct", "0")),
        min_price_move_pct=max(D(0), D(m.get("min_price_move_pct", "0.25"))),
        price_move_window_minutes=max(10, int(m.get("price_move_window_minutes", 60))),
        max_bid_drop_pct=max(D(0), D(m.get("max_bid_drop_pct", "0"))),
        bid_drop_block_hours=min(D(24), max(D(0), D(m.get("bid_drop_block_hours", "6")))),
    )

    user = os.getenv("POSTGRES_USER", "arb")
    pw = os.getenv("POSTGRES_PASSWORD", "arb")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    name = os.getenv("POSTGRES_DB", "arb")
    database_url = os.getenv("DATABASE_URL") or f"postgresql://{user}:{pw}@{host}:{port}/{name}"
    if sim != first:
        database_url = simulation_database_url(database_url, sim)

    return Settings(
        local_exchanges=locals_,
        coins=coins,
        fetch_interval_seconds=float(cfg.get("fetch_interval_seconds", 10)),
        stale_threshold_seconds=float(cfg.get("stale_threshold_seconds", 15)),
        http_timeout_seconds=float(cfg.get("http_timeout_seconds", 8)),
        market_status_refresh_seconds=float(cfg.get("market_status_refresh_seconds", 300)),
        symbol_fallbacks={
            str(k).upper(): [str(x).upper() for x in (v or [])]
            for k, v in (cfg.get("symbol_fallbacks") or {}).items()
        },
        exchanges=exchanges,
        paper=paper,
        mm=mm,
        database_url=database_url,
        admin_username=os.getenv("ADMIN_USERNAME", "admin"),
        admin_password=os.getenv("ADMIN_PASSWORD", "change-me"),
        session_secret=os.getenv("SESSION_SECRET", ""),
        session_hours=int(os.getenv("SESSION_HOURS", "24")),
        cookie_secure=os.getenv("COOKIE_SECURE", "auto").lower(),
        collector_enabled=os.getenv("COLLECTOR_ENABLED", "true").lower() not in ("0", "false", "no"),
        simulation=sim,
        simulation_name=str(sims[sim].get("name") or sim),
        quote_ccy=quote_of[sim],
        simulations={k: {"name": str(v.get("name") or k), "quote": quote_of[k]} for k, v in sims.items()},
        tick_offset_seconds=max(0.0, float(cfg.get("tick_offset_seconds", 0) or 0)),
    )
