// Shapes returned by the backend. Money and prices arrive as decimal strings.
export type Dec = string;

export interface Meta {
  local_exchanges: string[];
  international_exchanges: string[];
  coins: string[];
  quote_stablecoin: string;
  fetch_interval_seconds: number;
  stale_threshold_seconds: number;
  min_net_spread_pct: Dec;
  fee_type: string;
  fees: Record<string, { maker: Dec; taker: Dec }>;
  paper: {
    starting_capital_tmn: Dec;
    capital_split: Record<string, Dec>;
    leverage: Dec;
    margin_per_trade_tmn: Dec;
    long_leg_share: Dec;
  };
  strategy: {
    entry_min_net_spread_pct: Dec;
    entry_min_zscore: Dec;
    zscore_window_minutes: number;
    entry_confirm_ticks: number;
    max_open_positions: number;
    cooldown_minutes: number;
    exit_spread_pct: Dec;
    stop_loss_pct_of_margin: Dec;
    max_hold_minutes: number;
  };
}

export interface QuoteView {
  bid: Dec;
  ask: Dec;
  bid_qty: Dec | null;
  ask_qty: Dec | null;
  ts: string;
  stale: boolean;
  premium_pct?: Dec | null;
}

export interface PriceRow {
  coin: string;
  locals: Record<string, QuoteView | null>;
  intl: Record<string, QuoteView | null>;
  synthetic: Record<string, Record<string, { bid: Dec; ask: Dec }>>; // intl -> local -> converted at that local's USDT
  reference: Record<string, { bid: Dec; ask: Dec; fair: Dec }>;    // local -> median of internationals at its own USDT
  fair: Dec | null;
}

export interface Opportunity {
  symbol: string;
  buy_exchange: string;
  sell_exchange: string;
  buy_ask: Dec;
  sell_bid: Dec;
  gross_pct: Dec;
  fee_pct: Dec;
  net_pct: Dec;
  flagged: boolean;
  zscore: Dec | null;
  mean_pct: Dec | null;
  samples: number;
  confirm_ticks: number;
  expected_net_pct: Dec | null;
  blocked: string | null;
  hint: { exchange: string; side: "rich" | "cheap"; deviation_pct: Dec } | null;
}

export interface Position {
  id: number;
  symbol: string;
  long_exchange: string;
  short_exchange: string;
  leverage: Dec;
  margin_tmn: Dec;
  long_margin: Dec;
  short_margin: Dec;
  long_notional: Dec;
  short_notional: Dec;
  long_qty: Dec;
  short_qty: Dec;
  entry_long_price: Dec;
  entry_short_price: Dec;
  entry_spread_pct: Dec;
  entry_net_pct: Dec;
  entry_zscore: Dec | null;
  open_fee_long: Dec;
  open_fee_short: Dec;
  long_liq_price: Dec;
  short_liq_price: Dec;
  opened_at: string;
  status: "open" | "closed";
  mark_long_bid?: Dec | null;
  mark_short_ask?: Dec | null;
  current_spread_pct?: Dec | null;
  stale?: boolean;
  unrealized?: Dec | null;
  unrealized_long?: Dec | null;
  unrealized_short?: Dec | null;
  unrealized_pct_margin?: Dec | null;
  unrealized_long_pct_margin?: Dec | null;
  unrealized_short_pct_margin?: Dec | null;
  liq_distance_pct?: Dec | null;
  exit_long_price?: Dec | null;
  exit_short_price?: Dec | null;
  exit_spread_pct?: Dec | null;
  fees_tmn?: Dec | null;
  pnl_tmn?: Dec | null;
  close_reason?: "take_profit" | "stop_loss" | "timeout" | "liquidated" | null;
  closed_at?: string | null;
}

export interface ExchangeBalance {
  allocation: Dec;
  balance: Dec;
  unrealized: Dec;
  equity: Dec;
  used_margin: Dec;
  free_margin: Dec;
}

export interface Portfolio {
  totals: {
    starting_capital: Dec;
    equity: Dec;
    realized_pnl: Dec;
    unrealized_pnl: Dec;
    fees_paid: Dec;
    used_margin: Dec;
    free_margin: Dec;
    open_positions: number;
    closed_positions: number;
    win_rate_pct: Dec | null;
    trades_per_day: Dec | null;
  };
  exchanges: Record<string, ExchangeBalance>;
  open: Position[];
  closed: Position[];
}

export interface ExchangeHealth {
  exchange: string;
  kind: "local" | "international";
  status: "pending" | "ok" | "error";
  last_success: string | null;
  last_attempt: string | null;
  last_error: string | null;
  last_error_at: string | null;
  error_count: number;
  consecutive_errors: number;
  quote_count: number;
  latency_ms: number | null;
}

export interface Snapshot {
  ts: string;
  prices: { usdt: Record<string, QuoteView | null>; rows: PriceRow[] };
  opportunities: Opportunity[];
  portfolio: Portfolio;
  health: {
    exchanges: ExchangeHealth[];
    last_tick_at: string | null;
    last_tick_ms: number | null;
    ticks: number;
    sse_clients: number;
  };
}
