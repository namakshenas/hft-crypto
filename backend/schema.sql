-- Applied by the backend at every startup. Every statement must be idempotent.
-- Later changes to existing tables go at the bottom as ALTER TABLE ... ADD COLUMN IF NOT EXISTS.

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- Top-of-book quotes from every exchange. Local USDT/TMN rates are stored with symbol = 'USDT'.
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

-- Local-vs-local spreads that passed min_net_spread_pct (after fees on all 4 fills).
CREATE TABLE IF NOT EXISTS opportunities (
    ts            TIMESTAMPTZ NOT NULL,
    symbol        TEXT        NOT NULL,
    buy_exchange  TEXT        NOT NULL,
    sell_exchange TEXT        NOT NULL,
    buy_ask       NUMERIC     NOT NULL,
    sell_bid      NUMERIC     NOT NULL,
    gross_pct     NUMERIC     NOT NULL,
    net_pct       NUMERIC     NOT NULL
);
SELECT create_hypertable('opportunities', 'ts', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS opportunities_symbol_ts ON opportunities (symbol, ts DESC);
SELECT add_retention_policy('opportunities', INTERVAL '30 days', if_not_exists => TRUE);

-- Paper positions (hedged pair: long on one local exchange, short on another).
CREATE TABLE IF NOT EXISTS positions (
    id                BIGSERIAL PRIMARY KEY,
    symbol            TEXT        NOT NULL,
    long_exchange     TEXT        NOT NULL,
    short_exchange    TEXT        NOT NULL,
    leverage          NUMERIC     NOT NULL,
    margin_tmn        NUMERIC     NOT NULL,
    long_margin       NUMERIC     NOT NULL,
    short_margin      NUMERIC     NOT NULL,
    long_notional     NUMERIC     NOT NULL,
    short_notional    NUMERIC     NOT NULL,
    long_qty          NUMERIC     NOT NULL,
    short_qty         NUMERIC     NOT NULL,
    entry_long_price  NUMERIC     NOT NULL,
    entry_short_price NUMERIC     NOT NULL,
    entry_spread_pct  NUMERIC     NOT NULL,
    entry_net_pct     NUMERIC     NOT NULL,
    entry_zscore      NUMERIC,
    open_fee_long     NUMERIC     NOT NULL,
    open_fee_short    NUMERIC     NOT NULL,
    long_liq_price    NUMERIC     NOT NULL,
    short_liq_price   NUMERIC     NOT NULL,
    exit_long_price   NUMERIC,
    exit_short_price  NUMERIC,
    exit_spread_pct   NUMERIC,
    close_fee_long    NUMERIC,
    close_fee_short   NUMERIC,
    pnl_long          NUMERIC,
    pnl_short         NUMERIC,
    fees_tmn          NUMERIC,
    pnl_tmn           NUMERIC,
    status            TEXT        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    close_reason      TEXT CHECK (close_reason IN ('take_profit', 'stop_loss', 'timeout', 'liquidated')),
    opened_at         TIMESTAMPTZ NOT NULL,
    closed_at         TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS positions_status ON positions (status);
CREATE INDEX IF NOT EXISTS positions_closed_at ON positions (closed_at DESC);

-- Portfolio totals, written every tick.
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
