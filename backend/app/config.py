"""Settings: lists from .env, everything else from config.yaml."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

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


@dataclass(frozen=True)
class ExchangeConfig:
    name: str
    maker_fee: Decimal = Decimal("0")
    taker_fee: Decimal = Decimal("0")
    margin_long: Any = "*"
    margin_short: Any = "*"
    symbol_map: dict[str, str] = field(default_factory=dict)
    # Minimum seconds between request starts (per-market APIs with tight rate limits).
    request_interval_seconds: float = 0.0
    max_requests_per_minute: int = 0   # 0 = no budget (fetch every symbol every tick)
    max_hold_minutes: float | None = None  # local exchanges: own timeout (None = strategy default)

    def supports(self, side: str, coin: str) -> bool:
        allowed = self.margin_long if side == "long" else self.margin_short
        if allowed == "*":
            return True
        return coin in (allowed or [])


@dataclass(frozen=True)
class StrategyConfig:
    """Follower strategy: one local exchange per position (see opportunities.py / paper.py)."""
    entry_min_net_pct: Decimal          # expected net % after the 2 fills (open + close)
    lead_min_move_pct: Decimal          # international (leader) move needed, in %
    lead_lookback_seconds: int          # ... over this many seconds
    baseline_window_minutes: int        # rolling window of each exchange's usual premium
    baseline_min_samples: int           # samples needed before the baseline is trusted
    entry_confirm_ticks: int
    max_open_positions: int
    cooldown_minutes: int
    stop_loss_pct_of_margin: Decimal
    max_hold_minutes: int
    depth_levels: int
    enforce_margin_support: bool
    max_book_spread_pct: Decimal = Decimal("1")
    one_position_per_coin: bool = True  # False: a coin may be open on several exchanges at once
    leader_reversal_exit_pct: Decimal = Decimal("0")  # close when the leader gives back this % of its entry move (0 = off)


@dataclass(frozen=True)
class PaperConfig:
    starting_capital_tmn: Decimal
    capital_split: dict[str, Decimal]
    leverage: Decimal
    margin_per_trade_tmn: Decimal
    maintenance_margin_rate: Decimal
    fee_type: str


@dataclass(frozen=True)
class Settings:
    local_exchanges: list[str]
    international_exchanges: list[str]
    coins: list[str]
    quote_stablecoin: str

    fetch_interval_seconds: float
    stale_threshold_seconds: float
    http_timeout_seconds: float
    market_status_refresh_seconds: float
    min_net_spread_pct: Decimal
    symbol_fallbacks: dict[str, list[str]]
    exchanges: dict[str, ExchangeConfig]
    paper: PaperConfig
    strategy: StrategyConfig

    database_url: str
    admin_username: str
    admin_password: str
    session_secret: str
    session_hours: int
    cookie_secure: str  # auto | true | false
    collector_enabled: bool
    # USDT/TMN halts nightly by regulation: hold the last rate (see usdt.py).
    usdt_freeze_minutes: float = 5
    usdt_max_hold_hours: float = 16

    def exchange(self, name: str) -> ExchangeConfig:
        return self.exchanges.get(name) or ExchangeConfig(name=name)

    def fee(self, name: str) -> Decimal:
        ex = self.exchange(name)
        return ex.maker_fee if self.paper.fee_type == "maker" else ex.taker_fee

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

    locals_ = _csv("LOCAL_EXCHANGES", "nobitex,wallex,bitpin,tabdeal")
    intls = _csv("INTERNATIONAL_EXCHANGES", "binance,okx,bybit")
    coins = [c.upper() for c in _csv("COINS", "BTC,ETH")]
    stable = os.getenv("QUOTE_STABLECOIN", "USDT").strip().upper() or "USDT"

    exchanges: dict[str, ExchangeConfig] = {}
    for name, ex in (cfg.get("exchanges") or {}).items():
        ex = ex or {}
        fees = ex.get("fees") or {}
        exchanges[name] = ExchangeConfig(
            name=name,
            maker_fee=D(fees.get("maker", 0)),
            taker_fee=D(fees.get("taker", 0)),
            margin_long=ex.get("margin_long", "*"),
            margin_short=ex.get("margin_short", "*"),
            symbol_map={str(k).upper(): str(v).upper() for k, v in (ex.get("symbol_map") or {}).items()},
            request_interval_seconds=float(ex.get("request_interval_seconds", 0) or 0),
            max_requests_per_minute=int(ex.get("max_requests_per_minute", 0) or 0),
            max_hold_minutes=float(ex["max_hold_minutes"]) if ex.get("max_hold_minutes") is not None else None,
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
    paper = PaperConfig(
        starting_capital_tmn=capital,
        capital_split=split,
        leverage=D(p.get("leverage", 10)),
        margin_per_trade_tmn=D(p.get("margin_per_trade_tmn", 5_000_000)),
        maintenance_margin_rate=D(p.get("maintenance_margin_rate", "0.005")),
        fee_type=str(p.get("fee_type", "taker")),
    )

    s = cfg.get("strategy") or {}
    strategy = StrategyConfig(
        entry_min_net_pct=D(s.get("entry_min_net_pct", "0.3")),
        lead_min_move_pct=D(s.get("lead_min_move_pct", "0.5")),
        lead_lookback_seconds=int(s.get("lead_lookback_seconds", 30)),
        baseline_window_minutes=int(s.get("baseline_window_minutes", 60)),
        baseline_min_samples=int(s.get("baseline_min_samples", 30)),
        entry_confirm_ticks=int(s.get("entry_confirm_ticks", 1)),
        max_open_positions=int(s.get("max_open_positions", 5)),
        cooldown_minutes=int(s.get("cooldown_minutes", 5)),
        stop_loss_pct_of_margin=D(s.get("stop_loss_pct_of_margin", 20)),
        max_hold_minutes=int(s.get("max_hold_minutes", 5)),
        depth_levels=int(s.get("depth_levels", 5)),
        enforce_margin_support=bool(s.get("enforce_margin_support", True)),
        max_book_spread_pct=D(s.get("max_book_spread_pct", "1")),
        one_position_per_coin=bool(s.get("one_position_per_coin", True)),
        leader_reversal_exit_pct=D(s.get("leader_reversal_exit_pct", 0)),
    )

    user = os.getenv("POSTGRES_USER", "arb")
    pw = os.getenv("POSTGRES_PASSWORD", "arb")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    name = os.getenv("POSTGRES_DB", "arb")
    database_url = os.getenv("DATABASE_URL") or f"postgresql://{user}:{pw}@{host}:{port}/{name}"

    return Settings(
        local_exchanges=locals_,
        international_exchanges=intls,
        coins=coins,
        quote_stablecoin=stable,
        fetch_interval_seconds=float(cfg.get("fetch_interval_seconds", 10)),
        stale_threshold_seconds=float(cfg.get("stale_threshold_seconds", 15)),
        http_timeout_seconds=float(cfg.get("http_timeout_seconds", 8)),
        market_status_refresh_seconds=float(cfg.get("market_status_refresh_seconds", 300)),
        usdt_freeze_minutes=float(cfg.get("usdt_freeze_minutes", 5)),
        usdt_max_hold_hours=float(cfg.get("usdt_max_hold_hours", 16)),
        min_net_spread_pct=D(cfg.get("min_net_spread_pct", 0)),
        symbol_fallbacks={
            str(k).upper(): [str(x).upper() for x in (v or [])]
            for k, v in (cfg.get("symbol_fallbacks") or {}).items()
        },
        exchanges=exchanges,
        paper=paper,
        strategy=strategy,
        database_url=database_url,
        admin_username=os.getenv("ADMIN_USERNAME", "admin"),
        admin_password=os.getenv("ADMIN_PASSWORD", "change-me"),
        session_secret=os.getenv("SESSION_SECRET", ""),
        session_hours=int(os.getenv("SESSION_HOURS", "24")),
        cookie_secure=os.getenv("COOKIE_SECURE", "auto").lower(),
        collector_enabled=os.getenv("COLLECTOR_ENABLED", "true").lower() not in ("0", "false", "no"),
    )
