// Shapes returned by the backend. Money and prices arrive as decimal strings.
export type Dec = string;

export interface Meta {
  local_exchanges: string[];
  coins: string[];
  fetch_interval_seconds: number;
  stale_threshold_seconds: number;
  symbol_fallbacks: Record<string, string[]>;
  fee_report: { exchange: string; round_trip_fee_pct: Dec; gap_needed_pct: Dec; taker_fee_pct: Dec }[];
  exchanges: Record<string, {
    maker_fee: Dec;
    taker_fee: Dec;
    symbol_map: Record<string, string>;
    max_requests_per_minute: number;
    trade_requests_per_minute: number;
    max_quoted_markets: number;
    own_max_quoted: boolean;
  }>;
  paper: { starting_capital_tmn: Dec; capital_split: Record<string, Dec> };
  mm: {
    order_size_tmn: Dec;
    max_inventory_tmn: Dec;
    min_edge_pct: Dec;
    max_spread_pct: Dec;
    min_trades_per_minute: Dec;
    activity_window_minutes: number;
    imbalance_levels: number;
    imbalance_pull: Dec;
    max_quoted_markets: number;
    inventory_max_hold_minutes: number;
    stop_loss_pct: Dec;
    reentry_cooldown_minutes: number;
    depth_levels: number;
  };
}

/** One market's book top (one coin on one exchange). */
export interface BookCell {
  bid: Dec;
  ask: Dec;
  bid_qty: Dec | null;
  ask_qty: Dec | null;
  ts: string;
  stale: boolean;
  spread_pct: Dec;
  imbalance: Dec | null;
}

export interface PriceRow {
  coin: string;
  exchanges: Record<string, BookCell | null>;
}

/** A market as the market maker sees it (backend/app/mm.py). */
export interface MarketRow {
  exchange: string;
  symbol: string;
  bid: Dec | null;
  ask: Dec | null;
  fresh: boolean;
  spread_pct: Dec | null;
  captured_pct: Dec | null;     // our ask - our bid, one step inside the best prices
  required_pct: Dec | null;     // 2 maker fees + min edge
  imbalance: Dec | null;
  activity: Dec | null;         // its own trades per minute
  activity_at: string | null;
  eligible: boolean;
  score: Dec | null;
  our_bid: Dec | null;
  our_bid_qty: Dec | null;
  our_ask: Dec | null;
  our_ask_qty: Dec | null;
  inv_qty: Dec;
  inv_cost: Dec;
  status: string;
  fills: number;
  realized: Dec;
}

export interface Fill {
  id: number | null;
  ts: string;
  exchange: string;
  symbol: string;
  side: "buy" | "sell";
  price: Dec;
  qty: Dec;
  notional_tmn: Dec;
  fee_tmn: Dec;
  liquidity: "maker" | "taker";
  reason: "quote" | "timeout" | "stop_loss";
  realized_tmn: Dec;
  inv_qty_after: Dec;
  inv_cost_after: Dec;
}

export interface InventoryRow {
  exchange: string;
  symbol: string;
  qty: Dec;
  cost: Dec;
  avg_price: Dec;
  buy_fees: Dec;
  mark_price: Dec | null;
  mark_value: Dec | null;
  unrealized: Dec | null;
  unrealized_pct: Dec | null;
  since: string | null;
  held_seconds: number | null;
  stale: boolean;
  ask: Dec | null;
  status: string;
}

export interface ExchangeBalance {
  allocation: Dec;
  cash: Dec;
  inventory_cost: Dec;
  inventory_value: Dec;
  equity: Dec;
  realized: Dec;
  fees: Dec;
  fills: number;
}

export interface Portfolio {
  totals: {
    starting_capital: Dec;
    equity: Dec;
    cash: Dec;
    realized_pnl: Dec;
    unrealized_pnl: Dec;
    fees_paid: Dec;
    inventory_cost: Dec;
    inventory_value: Dec;
    fills: number;
    maker_share_pct: Dec | null;
    sells: number;
    win_rate_pct: Dec | null;
    fills_per_day: Dec | null;
    quoting: number;
  };
  exchanges: Record<string, ExchangeBalance>;
  inventory: InventoryRow[];
  fills: Fill[];
}

export interface ExchangeHealth {
  exchange: string;
  status: "pending" | "ok" | "error";
  last_success: string | null;
  last_attempt: string | null;
  last_error: string | null;
  last_error_at: string | null;
  error_count: number;
  consecutive_errors: number;
  quote_count: number;
  latency_ms: number | null;
  trade_calls: number;
  trade_errors: number;
  last_trade_error: string | null;
  trade_requests_last_minute: number;
}

export interface Snapshot {
  ts: string;
  prices: { rows: PriceRow[] };
  markets: MarketRow[];
  portfolio: Portfolio;
  health: {
    exchanges: ExchangeHealth[];
    last_tick_at: string | null;
    last_tick_ms: number | null;
    ticks: number;
    sse_clients: number;
  };
}
