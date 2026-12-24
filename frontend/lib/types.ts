// Shapes returned by the backend. Money and prices arrive as decimal strings.
export type Dec = string;

export interface Meta {
  quote_ccy: string;               // the currency every market is quoted in: USDT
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
    history_requests_per_minute: number;   // 1-minute price-history calls (0 = none: the lively-market check is not applied)
    max_quoted_markets: number;
    own_max_quoted: boolean;
  }>;
  paper: { starting_capital_tmn: Dec; capital_split: Record<string, Dec> };
  mm: {
    order_size_tmn: Dec;
    max_inventory_tmn: Dec;
    min_buy_tmn: Dec;                // smallest buy: no bid and no bid fill for less (0 = off)
    min_sell_tmn: Dec;               // smallest sell order of our own (0 = only the exchange's own)
    max_exit_drop_pct: Dec;          // depth check: no bid when selling one order back drops more (0 = off)
    min_edge_pct: Dec;
    max_spread_pct: Dec;
    min_trades_per_minute: Dec;
    min_buyer_share_pct: Dec;
    activity_window_minutes: number;
    imbalance_levels: number;
    imbalance_pull: Dec;
    max_quoted_markets: number;
    inventory_max_hold_minutes: number;
    inventory_hard_exit_minutes: number;
    stop_loss_pct: Dec;              // soft stop: at this loss the ask may go below break-even (no market sale)
    hard_stop_loss_pct: Dec;         // hard stop: sold at market (equal to the soft stop = no soft phase)
    stop_loss_confirm_ticks: number; // both stops act once the loss was seen on this many ticks in a row (1 = at once)
    reentry_cooldown_minutes: number;
    depth_levels: number;
    adaptive_edge_max_pct: Dec;         // highest edge an exchange can rise to (<= min_edge_pct = off)
    adaptive_edge_half_life_hours: Dec; // its losses and sales halve this often (0 = never)
    adaptive_edge_prior_orders: Dec;    // orders of ordinary sales assumed on top
    learning_weight: Dec;            // memory: how much of a market's remembered result counts (0 = off)
    learning_half_life_hours: Dec;   // a round trip's weight halves this often (0 = never)
    learning_prior_trips: Dec;       // imaginary round trips at 0 mixed in
    proven_min_trips: Dec;           // proven markets: judged from this many remembered round trips (0 = off)
    proven_min_memory_pct: Dec;      // ... and bid only while the memory is above this
    min_price_move_pct: Dec;         // lively markets: no bid when its price moved less a minute (0 = off)
    price_move_window_minutes: number;
    max_bid_drop_pct: Dec;           // steady bids: no bid after its best bid fell this far in a minute (0 = off)
    bid_drop_block_hours: Dec;       // ... for this long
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
  required_pct: Dec | null;     // 2 maker fees + the exchange's edge now, + what a bad memory adds
  imbalance: Dec | null;
  activity: Dec | null;         // its own trades per minute
  activity_at: string | null;
  buyer_share_pct: Dec | null;  // % of its own trades started by a buyer (null: too few to tell)
  move_pct: Dec | null;         // its price's typical change from one minute to the next, % (null: not measured)
  move_at: string | null;
  learned_pct: Dec;             // memory: average result of its own round trips, % of the money bought
  learned_trips: Dec;           // round trips in that memory (older ones count less)
  exit_drop_pct: Dec | null;    // selling one order into the bids now: % below our bid (depth check)
  qty_step: Dec | null;         // the exchange's quantity step in this market (a buy is a multiple of it)
  min_order: Dec | null;        // the exchange's smallest order here, buy or sell
  off: boolean;                 // proven markets: switched off by its own record (no new bid)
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
  edge_pct: Dec;        // the edge its markets need over 2 maker fees right now (adaptive)
  order_rules: boolean;       // the exchange's own order rules are read (quantity step, smallest order)
  rules_known: number;        // markets whose rule is known now
  min_order: Dec | null;      // its smallest order, buy or sell, when every market has the same
  min_order_varies: boolean;  // ... false when they differ per market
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
  history_calls: number;
  history_errors: number;
  last_history_error: string | null;
  rules_error?: string | null;   // the exchange's order rules did not load (the last ones known are kept)
  history_requests_last_minute: number;
  download_bytes?: number;               // downloaded from this exchange since the backend started
  download_bytes_last_minute?: number;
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

/** Round-trip statistics (a round trip = one market from buying coin until all of it is sold). */
export interface TripStats {
  count: number;
  wins: number;
  losses: number;
  win_rate_pct: Dec | null;
  result: Dec;
  gross_win: Dec;
  gross_loss: Dec;
  avg_win: Dec | null;
  avg_loss: Dec | null;
  payoff_ratio: Dec | null;
  expectancy: Dec | null;
  median_minutes: Dec | null;
  avg_minutes: Dec | null;
  max_minutes: Dec | null;
  largest_win: Dec | null;
  largest_loss: Dec | null;
  bought: Dec;
  return_pct: Dec | null;
  forced: number;
}

export interface Rating {
  key: "return_per_day_pct" | "profit_factor" | "sharpe" | "max_drawdown_pct";
  label: string;
  weight_pct: Dec;
  value: Dec | null;
  rating: Dec | null;      // 0-100, null = not enough data yet
  poor_at: Dec;
  strong_at: Dec;
}

/** GET /api/performance (backend/app/performance.py). */
export interface Performance {
  as_of: string;
  started_at: string | null;
  hours: Dec;
  score: Dec | null;
  band: "Poor" | "Weak" | "Flat" | "Good" | "Strong" | null;
  ratings: Rating[];
  starting_capital: Dec;
  equity: Dec;
  net_pnl: Dec;
  return_pct: Dec | null;
  return_per_day_pct: Dec | null;
  pnl_per_day: Dec | null;
  realized_pnl: Dec;
  unrealized_pnl: Dec;
  fees_paid: Dec;
  pnl_before_fees: Dec;
  fees_share_pct: Dec | null;
  max_drawdown_tmn: Dec;
  max_drawdown_pct: Dec;
  max_drawdown_from: string | null;
  max_drawdown_at: string | null;
  peak_equity: Dec;
  current_drawdown_tmn: Dec;
  current_drawdown_pct: Dec;
  longest_drawdown_hours: Dec;
  current_drawdown_hours: Dec;
  return_per_year_pct: Dec | null;
  calmar: Dec | null;
  recovery_factor: Dec | null;
  volatility_hour_pct: Dec | null;
  volatility_year_pct: Dec | null;
  var_95_hour_pct: Dec | null;
  var_95_hour: Dec | null;
  shortfall_95_hour_pct: Dec | null;
  shortfall_95_hour: Dec | null;
  daily_returns: number;
  best_day_pct: Dec | null;
  worst_day_pct: Dec | null;
  positive_days_pct: Dec | null;
  avg_exposure: Dec | null;
  max_exposure: Dec | null;
  avg_exposure_pct: Dec | null;
  max_exposure_pct: Dec | null;
  return_on_exposure_pct: Dec | null;
  sharpe: Dec | null;
  sortino: Dec | null;
  hourly_returns: number;
  best_hour_pct: Dec | null;
  worst_hour_pct: Dec | null;
  positive_hours_pct: Dec | null;
  profit_factor: Dec | null;
  no_losing_round_trips: boolean;
  round_trips: TripStats;
  open_round_trips: number;
  round_trips_per_day: Dec | null;
  max_win_streak: number;
  max_loss_streak: number;
  turnover_per_day_x: Dec | null;
  fills: number;
  bought_tmn: Dec;
  sold_tmn: Dec;
  turnover_tmn: Dec;
  pnl_per_turnover_bps: Dec | null;
  forced_sold_pct: Dec | null;
  by_ending: (TripStats & { ending: string })[];
  by_exchange: (TripStats & { exchange: string })[];
  by_market: (TripStats & { exchange: string; symbol: string })[];
  needs: { hourly_returns: number; round_trips: number; var_hours: number; year_hours: Dec };
}
