// Shapes returned by the backend. Money and prices arrive as decimal strings.
export type Dec = string;

export interface Meta {
  local_exchanges: string[];
  international_exchanges: string[];
  coins: string[];
  quote_stablecoin: string;
  fetch_interval_seconds: number;
  stale_threshold_seconds: number;
  usdt_freeze_minutes: number;
  usdt_max_hold_hours: number;
  min_net_spread_pct: Dec;
  fee_type: string;
  fees: Record<string, { maker: Dec; taker: Dec }>;
  fee_report: { exchange: string; round_trip_fee_pct: Dec; gross_needed_pct: Dec }[];
  symbol_fallbacks: Record<string, string[]>;
  exchanges: Record<string, {
    margin_long: "*" | string[];
    margin_short: "*" | string[];
    symbol_map: Record<string, string>;
    max_requests_per_minute: number;
    max_hold_minutes: number;       // timeout in effect on this exchange
    own_max_hold: boolean;          // set for this exchange (else the strategy default)
  }>;
  paper: {
    starting_capital_tmn: Dec;
    capital_split: Record<string, Dec>;
    leverage: Dec;
    margin_per_trade_tmn: Dec;
    maintenance_margin_rate: Dec;
  };
  strategy: {
    entry_min_net_pct: Dec;
    lead_min_move_pct: Dec;
    lead_lookback_seconds: number;
    baseline_window_minutes: number;
    entry_confirm_ticks: number;
    max_open_positions: number;
    cooldown_minutes: number;
    stop_loss_pct_of_margin: Dec;
    max_hold_minutes: number;
    max_book_spread_pct: Dec;
    one_position_per_coin: boolean;
    baseline_min_samples: number;
    depth_levels: number;
    enforce_margin_support: boolean;
    leader_reversal_exit_pct: Dec;  // 0 = off
  };
}

/** A local exchange's USDT/TMN rate: live, or halted (the pair stops trading nightly) and held. */
export interface UsdtStatus {
  state: "live" | "halted" | "none";
  reason: string | null;        // "price unchanged" | "market suspended" | "no reply" | "no USDT rate"
  since: string | null;
  rate_ts: string | null;       // when the rate in use was fetched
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

/** Follower signal for one coin on one local exchange (see backend/app/opportunities.py). */
export interface Opportunity {
  symbol: string;
  exchange: string;
  side: "long" | "short" | null;
  bid: Dec;
  ask: Dec;
  fair: Dec | null;            // leader price in TMN at this exchange's USDT rate
  premium_pct: Dec | null;
  baseline_pct: Dec | null;    // usual premium (rolling mean)
  deviation_pct: Dec | null;   // premium - baseline: < 0 lagging below, > 0 lagging above
  lead_move_pct: Dec | null;   // international move over the lookback
  fee_pct: Dec;                // open + close on this exchange
  expected_gross_pct: Dec | null;  // at the average fill for the trade size (entry_price)
  expected_net_pct: Dec | null;
  entry_price: Dec | null;     // average fill to open the trade size; null = the book can't fill it
  entry_qty: Dec | null;
  flagged: boolean;
  samples: number;
  confirm_ticks: number;
  blocked: string | null;
}

/** Paper position: one leg on one local exchange. */
export interface Position {
  id: number;
  symbol: string;
  exchange: string;
  side: "long" | "short";
  leverage: Dec;
  margin_tmn: Dec;
  notional_tmn: Dec;
  qty: Dec;
  entry_price: Dec;
  entry_fair: Dec | null;
  entry_deviation_pct: Dec | null;
  entry_lead_move_pct: Dec | null;
  entry_expected_net_pct: Dec;
  entry_leader_price?: Dec | null;
  open_fee: Dec;
  liq_price: Dec;
  opened_at: string;
  status: "open" | "closed";
  mark_price?: Dec | null;
  current_deviation_pct?: Dec | null;
  stale?: boolean;
  unrealized?: Dec | null;
  unrealized_pct_margin?: Dec | null;
  liq_distance_pct?: Dec | null;
  exit_price?: Dec | null;
  exit_deviation_pct?: Dec | null;
  close_fee?: Dec | null;
  fees_tmn?: Dec | null;
  pnl_tmn?: Dec | null;
  close_reason?: "take_profit" | "stop_loss" | "leader_reversal" | "timeout" | "liquidated" | null;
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
  prices: { usdt: Record<string, (QuoteView & UsdtStatus) | null>; rows: PriceRow[] };
  opportunities: Opportunity[];
  portfolio: Portfolio;
  health: {
    exchanges: ExchangeHealth[];
    usdt: Record<string, UsdtStatus>;
    last_tick_at: string | null;
    last_tick_ms: number | null;
    ticks: number;
    sse_clients: number;
  };
}
