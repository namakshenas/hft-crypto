import os
import textwrap
from datetime import datetime, timezone
from decimal import Decimal

import pytest

# Deterministic env before any app import (env wins over the root .env).
os.environ.update({
    "LOCAL_EXCHANGES": "nobitex,wallex,bitpin,tabdeal",
    "COINS": "BTC,ETH,GRAM",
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
    symbol_fallbacks: {GRAM: [TON]}
    paper:
      capital_per_exchange_tmn: 100000000
    mm:
      order_size_tmn: 5000000
      max_inventory_tmn: 15000000
      min_edge_pct: 0.1
      max_spread_pct: 3
      min_trades_per_minute: 0.5
      min_buyer_share_pct: 40
      activity_window_minutes: 10
      imbalance_levels: 5
      imbalance_pull: 0.6
      max_quoted_markets: 3
      inventory_max_hold_minutes: 30
      inventory_hard_exit_minutes: 60
      stop_loss_pct: 2
      hard_stop_loss_pct: 2
      stop_loss_confirm_ticks: 1
      depth_levels: 20
      learning_weight: 0
      proven_min_trips: 0
      min_price_move_pct: 0
      adaptive_edge_max_pct: 0
    exchanges:
      nobitex: {fees: {maker: 0.002, taker: 0.0025}, trade_requests_per_minute: 36, max_quoted_markets: 2}
      wallex:  {fees: {maker: 0.002, taker: 0.0025}}
      bitpin:  {fees: {maker: 0.002, taker: 0.0025}, max_requests_per_minute: 48, trade_requests_per_minute: 18}
      tabdeal: {fees: {maker: 0.002, taker: 0.0025}, symbol_map: {GRAM: TON}}
""")



@pytest.fixture
def settings(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(TEST_CONFIG)
    return load_settings(p)


def q(exchange, symbol, bid, ask, *, ts=T0, ccy="TMN", depth="1000000", bids=None, asks=None):
    """A quote; `bids` / `asks` = [(price, qty), ...] levels (default: one level of `depth`)."""
    D = lambda x: Decimal(str(x))  # noqa: E731
    bl = tuple((D(p), D(s)) for p, s in bids) if bids else ((D(bid), D(depth)),)
    al = tuple((D(p), D(s)) for p, s in asks) if asks else ((D(ask), D(depth)),)
    return Quote(exchange=exchange, symbol=symbol, quote_ccy=ccy, bid=D(bid), ask=D(ask),
                 bid_qty=bl[0][1], ask_qty=al[0][1], ts=ts,
                 bid_depth=sum(s for _, s in bl), ask_depth=sum(s for _, s in al), bid_levels=bl, ask_levels=al)


@pytest.fixture
def make_quote():
    return q
