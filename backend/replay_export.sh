#!/usr/bin/env bash
# Copy the server's stored order books, trades and fills into backend/replay_data/ for the replay
# tool (app/replay.py). Read-only on the server: three SELECTs in a read-only session, on the
# app's database (POSTGRES_DB + "_usdt").
#
#   ./replay_export.sh root@1.2.3.4                 # project in ~/hft-crypto on the server
#   ./replay_export.sh root@1.2.3.4 /root/apps/hft  # ... or where it is
#
# ssh asks for the password once (the connection is shared by the three downloads). Extra ssh
# options go in SSH_OPTS, another target folder in OUT. Then: uv run python -m app.replay closes
set -euo pipefail

HOST="${1:?usage: $0 user@server [project folder on the server]}"
DIR="${2:-hft-crypto}"
OUT="${OUT:-$(cd "$(dirname "$0")" && pwd)/replay_data}"
SOCKET="${TMPDIR:-/tmp}/replay-export-$$"
SSH=(ssh ${SSH_OPTS:-} -o ControlMaster=auto -o ControlPath="$SOCKET" -o ControlPersist=120 "$HOST")   # your options win
trap 'ssh -o ControlPath="$SOCKET" -O exit "$HOST" 2>/dev/null || true' EXIT
mkdir -p "$OUT"

# The exchanges in use now (only that one line of the server's .env is read).
EXCHANGES="$("${SSH[@]}" "cd '$DIR' && grep -E '^LOCAL_EXCHANGES=' .env | cut -d= -f2 | tr -d ' \"'")"
IN="'$(echo "$EXCHANGES" | sed "s/,/','/g")'"
echo "Exchanges: $EXCHANGES"

export_table() {    # file, SELECT
    echo "  $1 ..."
    echo "\\copy ($2) to stdout with csv header" | "${SSH[@]}" "cd '$DIR' && docker compose -f docker-compose.prod.yml exec -T db sh -c 'PGOPTIONS=\"-c default_transaction_read_only=on\" psql -U \"\$POSTGRES_USER\" -d \"\${POSTGRES_DB}_usdt\" -q -v ON_ERROR_STOP=1' | gzip -c" > "$OUT/$1.tmp"
    gzip -t "$OUT/$1.tmp"
    mv "$OUT/$1.tmp" "$OUT/$1"
    echo "    $(gzip -dc "$OUT/$1" | wc -l | tr -d ' ') lines"
}

EPOCH="round(extract(epoch from ts)::numeric, 3)"
export_table quotes.csv.gz "select $EPOCH ts, exchange, symbol, bid, ask, bid_qty, ask_qty, round(imbalance, 4) imbalance from quotes where exchange in ($IN) order by ts"
export_table trades.csv.gz "select $EPOCH ts, round(extract(epoch from received_at)::numeric, 3) received_at, exchange, symbol, price, qty, trade_key from market_trades where exchange in ($IN) order by ts"
export_table fills.csv.gz "select id, $EPOCH ts, exchange, symbol, side, price, qty, notional_tmn, fee_tmn, liquidity, reason, realized_tmn, inv_qty_after from mm_fills order by id"
echo "Saved to $OUT. Next: uv run python -m app.replay closes"
