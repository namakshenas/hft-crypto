#!/usr/bin/env bash
# Development: database in Docker, backend + frontend on the host with hot reload.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# ---- .env
if [ ! -f .env ]; then
  cp .env.example .env
  say "Created .env from .env.example"
fi
set -a; . ./.env; set +a
export POSTGRES_HOST="${POSTGRES_HOST:-localhost}"
export BACKEND_URL="${BACKEND_URL:-http://localhost:${BACKEND_PORT:-8000}}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
# The second simulation (USDT pairs) is a second backend, with its own database.
BACKEND_USDT_PORT="${BACKEND_USDT_PORT:-8001}"
export BACKEND_URL_USDT="${BACKEND_URL_USDT:-http://localhost:${BACKEND_USDT_PORT}}"
FRONTEND_PORT="${FRONTEND_PORT:-3000}"

# ---- prerequisites
# macOS: use Docker Desktop's bundled CLI when `docker` isn't on PATH (or is a dead link).
DESKTOP_BIN="/Applications/Docker.app/Contents/Resources/bin"
if ! command -v docker >/dev/null || ! docker --version >/dev/null 2>&1; then
  [ -x "$DESKTOP_BIN/docker" ] && export PATH="$DESKTOP_BIN:$PATH"
fi
command -v docker >/dev/null && docker --version >/dev/null 2>&1 || die "Docker is required (https://docs.docker.com/get-docker/)"
docker compose version >/dev/null 2>&1 || die "The Docker Compose plugin is required"
if ! docker info >/dev/null 2>&1; then
  if [ "$(uname)" = "Darwin" ] && [ -d /Applications/Docker.app ]; then
    say "Starting Docker Desktop"
    open -a Docker
    printf "    waiting for the Docker engine"
    for _ in $(seq 1 90); do
      docker info >/dev/null 2>&1 && break
      printf "."; sleep 2
    done
    echo
  fi
  docker info >/dev/null 2>&1 || die "The Docker engine is not running. Start Docker Desktop (or your Docker daemon) and re-run."
fi
command -v npm >/dev/null || die "Node.js + npm are required"
# uv manages the backend's Python and packages (it downloads Python 3.12 itself if missing).
[ -x "$HOME/.local/bin/uv" ] && export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null || die "uv is required. Install it with:
       curl -LsSf https://astral.sh/uv/install.sh | sh     (or: brew install uv)"

# ---- database
say "Starting the database"
docker compose up -d db
DB_ID="$(docker compose ps -q db)"
printf "    waiting for it to be healthy"
for _ in $(seq 1 90); do
  status="$(docker inspect --format '{{.State.Health.Status}}' "$DB_ID" 2>/dev/null || echo starting)"
  [ "$status" = "healthy" ] && break
  printf "."; sleep 2
done
echo
[ "$(docker inspect --format '{{.State.Health.Status}}' "$DB_ID")" = "healthy" ] || die "Database did not become healthy (docker compose logs db)"

# ---- backend deps (the backend applies schema.sql itself on startup)
say "Syncing backend packages (uv)"
(cd backend && uv sync --quiet)   # creates backend/.venv from uv.lock, dev tools included

# ---- frontend deps
if [ ! -d frontend/node_modules ]; then
  say "Installing frontend packages"
  (cd frontend && npm ci)
fi

# ---- ports must be free (an earlier run may still be alive)
# lsof lives in /usr/sbin, which isn't on every shell's PATH; the /dev/tcp probe needs no tool at all.
LSOF="$(command -v lsof || echo /usr/sbin/lsof)"
port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
for port in "$BACKEND_PORT" "$BACKEND_USDT_PORT" "$FRONTEND_PORT"; do
  pids=""
  [ -x "$LSOF" ] && pids="$("$LSOF" -nP -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null | tr '\n' ' ' || true)"
  if [ -n "$pids" ]; then
    owner="$(ps -o pgid= -p "${pids%% *}" 2>/dev/null | tr -d ' ' || true)"
    die "Port $port is already in use by PID(s) ${pids}(probably an earlier ./run.sh still running).
       Stop it with Ctrl+C in its terminal, or: kill -TERM -${owner:-${pids%% *}}  (add -9 if it doesn't exit)"
  elif port_busy "$port"; then
    die "Port $port is already in use (probably an earlier ./run.sh still running). Stop it first."
  fi
done

# ---- run both, stop both on Ctrl+C
set -m   # each background job gets its own process group, so we can stop its children too
PIDS=()
cleanup() {
  trap - INT TERM EXIT
  echo
  say "Stopping"
  for pid in "${PIDS[@]:-}"; do
    [ -n "$pid" ] && kill -TERM -- "-$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
  say "Stopped (the database keeps running: docker compose stop db)"
}
trap cleanup INT TERM EXIT

# One backend per simulation. Reload only on app code and config (not .venv/ or tests/ changes).
backend() {   # <simulation> <port>
  (cd "$ROOT/backend" && SIMULATION="$1" exec .venv/bin/uvicorn app.api:app --reload --reload-dir app \
    --reload-dir . --reload-include config.yaml --reload-include schema.sql --reload-exclude '.venv/*' --reload-exclude 'tests/*' \
    --timeout-graceful-shutdown 2 --host 127.0.0.1 --port "$2") &
  PIDS+=($!)
}
backend tmn "$BACKEND_PORT"
backend usdt "$BACKEND_USDT_PORT"
(cd "$ROOT/frontend" && exec npm run dev -- --port "$FRONTEND_PORT") &
PIDS+=($!)

sleep 3
cat <<MSG

  Frontend:  http://localhost:${FRONTEND_PORT}
  API docs:  http://localhost:${BACKEND_PORT}/docs  (Toman pairs)
             http://localhost:${BACKEND_USDT_PORT}/docs  (USDT pairs)
  Login:     ${ADMIN_USERNAME:-admin} / (ADMIN_PASSWORD in .env)

  Press Ctrl+C to stop.

MSG

# Exit (and clean up) as soon as any of the three dies.
while kill -0 "${PIDS[0]}" 2>/dev/null && kill -0 "${PIDS[1]}" 2>/dev/null && kill -0 "${PIDS[2]}" 2>/dev/null; do sleep 1; done
