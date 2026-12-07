-- Applied by the backend at every startup. Every statement must be idempotent.
-- Later changes to existing tables go at the bottom as ALTER TABLE ... ADD COLUMN IF NOT EXISTS.

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- Top of the order book of every market (coin on a local exchange), every tick. Rows with
-- symbol = 'USDT' or from international exchanges are from the old strategy (no longer written).
CREATE TABLE IF NOT EXISTS quotes (
    ts          TIMESTAMPTZ NOT NULL,
    exchange    TEXT        NOT NULL,
    symbol      TEXT        NOT NULL,
    quote_ccy   TEXT        NOT NULL,
    bid         NUMERIC     NOT NULL,
    ask         NUMERIC     NOT NULL,
    bid_qty     NUMERIC,
    ask_qty     NUMERIC,
    exchange_ts TIMESTAMPTZ
);
SELECT create_hypertable('quotes', 'ts', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS quotes_exchange_symbol_ts ON quotes (exchange, symbol, ts DESC);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM timescaledb_information.hypertables
        WHERE hypertable_name = 'quotes' AND compression_enabled
    ) THEN
        ALTER TABLE quotes SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'exchange, symbol',
            timescaledb.compress_orderby = 'ts DESC'
        );
    END IF;
END $$;
SELECT add_compression_policy('quotes', INTERVAL '1 day', if_not_exists => TRUE);
SELECT add_retention_policy('quotes', INTERVAL '7 days', if_not_exists => TRUE);

-- Tables of the old arbitrage / follower strategies (opportunities, signals, positions,
-- positions_hedged) are no longer created. On a database upgraded from those versions they are
-- left as they are (never dropped here), with their history; nothing reads or writes them.

-- Paper portfolio totals, written every tick. used_margin_tmn = coin held, at cost.
CREATE TABLE IF NOT EXISTS equity_snapshots (
    ts              TIMESTAMPTZ NOT NULL,
    equity_tmn      NUMERIC     NOT NULL,
    realized_tmn    NUMERIC     NOT NULL,
    unrealized_tmn  NUMERIC     NOT NULL,
    fees_tmn        NUMERIC     NOT NULL,
    used_margin_tmn NUMERIC     NOT NULL
);
SELECT create_hypertable('equity_snapshots', 'ts', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE);

-- ---- Migrations (append below; keep them idempotent) ----

-- ---- Market making (paper) ----
-- Order-book imbalance of each quote: (bid qty - ask qty) / (bid qty + ask qty), top levels.
ALTER TABLE quotes ADD COLUMN IF NOT EXISTS imbalance NUMERIC;

-- Every paper fill. Cash, inventory and totals are rebuilt from these at startup.
CREATE TABLE IF NOT EXISTS mm_fills (
    id             BIGSERIAL PRIMARY KEY,
    ts             TIMESTAMPTZ NOT NULL,
    exchange       TEXT        NOT NULL,
    symbol         TEXT        NOT NULL,
    side           TEXT        NOT NULL CHECK (side IN ('buy', 'sell')),
    price          NUMERIC     NOT NULL,
    qty            NUMERIC     NOT NULL,
    notional_tmn   NUMERIC     NOT NULL,
    fee_tmn        NUMERIC     NOT NULL,
    liquidity      TEXT        NOT NULL CHECK (liquidity IN ('maker', 'taker')),
    reason         TEXT        NOT NULL CHECK (reason IN ('quote', 'timeout', 'stop_loss')),
    realized_tmn   NUMERIC     NOT NULL,
    inv_qty_after  NUMERIC     NOT NULL,
    inv_cost_after NUMERIC     NOT NULL
);
CREATE INDEX IF NOT EXISTS mm_fills_ts ON mm_fills (ts DESC);

-- New trades of the markets we watch (from each exchange's recent-trades list), for study.
CREATE TABLE IF NOT EXISTS market_trades (
    ts          TIMESTAMPTZ NOT NULL,   -- exchange time (our time when it has none)
    received_at TIMESTAMPTZ NOT NULL,
    exchange    TEXT        NOT NULL,
    symbol      TEXT        NOT NULL,
    price       NUMERIC     NOT NULL,
    qty         NUMERIC     NOT NULL,
    trade_key   TEXT        NOT NULL
);
SELECT create_hypertable('market_trades', 'ts', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS market_trades_exchange_symbol_ts ON market_trades (exchange, symbol, ts DESC);
SELECT add_retention_policy('market_trades', INTERVAL '30 days', if_not_exists => TRUE);
