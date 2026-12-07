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

-- Legacy (hedged two-exchange strategy): no longer written, kept for its history.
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
SELECT add_retention_policy('opportunities', INTERVAL '30 days', if_not_exists => TRUE);

-- Follower signals that passed min_net_spread_pct with a leader move in their direction.
CREATE TABLE IF NOT EXISTS signals (
    ts               TIMESTAMPTZ NOT NULL,
    symbol           TEXT        NOT NULL,
    exchange         TEXT        NOT NULL,
    side             TEXT        NOT NULL CHECK (side IN ('long', 'short')),
    price            NUMERIC     NOT NULL,
    fair             NUMERIC     NOT NULL,
    deviation_pct    NUMERIC     NOT NULL,
    lead_move_pct    NUMERIC     NOT NULL,
    expected_net_pct NUMERIC     NOT NULL
);
SELECT create_hypertable('signals', 'ts', chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS signals_symbol_ts ON signals (symbol, ts DESC);
SELECT add_retention_policy('signals', INTERVAL '30 days', if_not_exists => TRUE);

-- One-time move of the old hedged positions table (long_exchange/short_exchange) out of the way,
-- so the single-exchange table below can take the name. Its rows are kept as positions_hedged.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'positions' AND column_name = 'long_exchange')
       AND to_regclass('positions_hedged') IS NULL THEN
        ALTER TABLE positions RENAME TO positions_hedged;
        ALTER INDEX IF EXISTS positions_pkey RENAME TO positions_hedged_pkey;
        ALTER INDEX IF EXISTS positions_status RENAME TO positions_hedged_status;
        ALTER INDEX IF EXISTS positions_closed_at RENAME TO positions_hedged_closed_at;
        ALTER SEQUENCE IF EXISTS positions_id_seq RENAME TO positions_hedged_id_seq;
    END IF;
END $$;

-- Paper positions: one leg on one local exchange (long or short).
CREATE TABLE IF NOT EXISTS positions (
    id                     BIGSERIAL PRIMARY KEY,
    symbol                 TEXT        NOT NULL,
    exchange               TEXT        NOT NULL,
    side                   TEXT        NOT NULL CHECK (side IN ('long', 'short')),
    leverage               NUMERIC     NOT NULL,
    margin_tmn             NUMERIC     NOT NULL,
    notional_tmn           NUMERIC     NOT NULL,
    qty                    NUMERIC     NOT NULL,
    entry_price            NUMERIC     NOT NULL,
    entry_fair             NUMERIC,
    entry_deviation_pct    NUMERIC,
    entry_lead_move_pct    NUMERIC,
    entry_expected_net_pct NUMERIC     NOT NULL,
    open_fee               NUMERIC     NOT NULL,
    liq_price              NUMERIC     NOT NULL,
    exit_price             NUMERIC,
    exit_deviation_pct     NUMERIC,
    close_fee              NUMERIC,
    fees_tmn               NUMERIC,
    pnl_tmn                NUMERIC,
    status                 TEXT        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    close_reason           TEXT CONSTRAINT positions_close_reason_check
                           CHECK (close_reason IN ('take_profit', 'stop_loss', 'leader_reversal', 'timeout', 'liquidated')),
    opened_at              TIMESTAMPTZ NOT NULL,
    closed_at              TIMESTAMPTZ,
    entry_leader_price     NUMERIC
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

-- Leader-reversal exit: the leader's price at entry, and the new close reason.
ALTER TABLE positions ADD COLUMN IF NOT EXISTS entry_leader_price NUMERIC;
-- The old CHECK may be auto-named positions_close_reason_check1 (the renamed positions_hedged kept
-- the plain name), so every close_reason check on positions is found by its definition.
DO $$
DECLARE c record;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'positions'::regclass AND contype = 'c'
                     AND pg_get_constraintdef(oid) LIKE '%leader_reversal%') THEN
        FOR c IN SELECT conname FROM pg_constraint
                 WHERE conrelid = 'positions'::regclass AND contype = 'c'
                   AND pg_get_constraintdef(oid) LIKE '%close_reason%' LOOP
            EXECUTE format('ALTER TABLE positions DROP CONSTRAINT %I', c.conname);
        END LOOP;
        ALTER TABLE positions ADD CONSTRAINT positions_close_reason_check CHECK
            (close_reason IN ('take_profit', 'stop_loss', 'leader_reversal', 'timeout', 'liquidated'));
    END IF;
END $$;
