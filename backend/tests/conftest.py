import os
import textwrap
from datetime import datetime, timezone
from decimal import Decimal

import pytest

# Deterministic env before any app import (env wins over the root .env).
os.environ.update({
    "LOCAL_EXCHANGES": "nobitex,wallex,bitpin,tabdeal",
    "INTERNATIONAL_EXCHANGES": "binance,okx,bybit",
    "COINS": "BTC,ETH,GRAM",
    "QUOTE_STABLECOIN": "USDT",
    "DATABASE_URL": "memory://",
    "COLLECTOR_ENABLED": "false",
    "ADMIN_USERNAME": "admin",
    "ADMIN_PASSWORD": "test-password",
    "SESSION_SECRET": "x" * 40,
    "SESSION_HOURS": "24",
    "COOKIE_SECURE": "auto",
})

from app.adapters.base import Quote  # noqa: E402
from app.config import load_settings  # noqa: E402

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

TEST_CONFIG = textwrap.dedent("""
    fetch_interval_seconds: 10
    stale_threshold_seconds: 15
    min_net_spread_pct: 0
    symbol_fallbacks: {GRAM: [TON]}
    paper:
      starting_capital_tmn: 100000000
      capital_split: {}
      leverage: 10
      margin_per_trade_tmn: 10000000
      long_leg_share: 0.5
      maintenance_margin_rate: 0.005
      fee_type: taker
    strategy:
      entry_min_net_spread_pct: 0.5
      entry_min_zscore: 2.0
      zscore_window_minutes: 60
      zscore_min_samples: 3
      entry_confirm_ticks: 2
      max_open_positions: 5
      cooldown_minutes: 5
      exit_spread_pct: 0.0
      stop_loss_pct_of_margin: 20
      max_hold_minutes: 120
      depth_levels: 5
      enforce_margin_support: true
    exchanges:
      nobitex: {fees: {maker: 0.002, taker: 0.0025}, margin_long: "*", margin_short: "*"}
      wallex:  {fees: {maker: 0.002, taker: 0.0025}, margin_long: "*", margin_short: "*"}
      bitpin:  {fees: {maker: 0.002, taker: 0.0020}, margin_long: "*", margin_short: [BTC]}
      tabdeal: {fees: {maker: 0.002, taker: 0.0025}, margin_long: "*", margin_short: "*", symbol_map: {GRAM: TON}}
""")


@pytest.fixture
def settings(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(TEST_CONFIG)
    return load_settings(p)


def q(exchange, symbol, bid, ask, *, ts=T0, ccy="TMN", depth="1000000"):
    return Quote(exchange=exchange, symbol=symbol, quote_ccy=ccy, bid=Decimal(str(bid)), ask=Decimal(str(ask)),
                 bid_qty=Decimal("1"), ask_qty=Decimal("1"), ts=ts,
                 bid_depth=Decimal(depth), ask_depth=Decimal(depth))


@pytest.fixture
def make_quote():
    return q
