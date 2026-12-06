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
PY=""
for c in python3.12 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then PY="$c"; break; fi
done
[ -n "$PY" ] || die "Python 3.12+ is required"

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
if [ ! -x backend/.venv/bin/python ]; then
  say "Creating backend/.venv"
  "$PY" -m venv backend/.venv
fi
say "Installing backend requirements"
backend/.venv/bin/pip install -q --upgrade pip
backend/.venv/bin/pip install -q -r backend/requirements-dev.txt

# ---- frontend deps
if [ ! -d frontend/node_modules ]; then
  say "Installing frontend packages"
  (cd frontend && npm ci)
fi

# ---- ports must be free (an earlier run may still be alive)
# lsof lives in /usr/sbin, which isn't on every shell's PATH; the /dev/tcp probe needs no tool at all.
LSOF="$(command -v lsof || echo /usr/sbin/lsof)"
port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
for port in "$BACKEND_PORT" "$FRONTEND_PORT"; do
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

# Reload only on app code and config (not .venv/ or tests/ changes).
(cd "$ROOT/backend" && exec .venv/bin/uvicorn app.api:app --reload --reload-dir app \
  --reload-dir . --reload-include config.yaml --reload-include schema.sql --reload-exclude '.venv/*' --reload-exclude 'tests/*' \
  --timeout-graceful-shutdown 2 --host 127.0.0.1 --port "$BACKEND_PORT") &
PIDS+=($!)
(cd "$ROOT/frontend" && exec npm run dev -- --port "$FRONTEND_PORT") &
PIDS+=($!)

sleep 3
cat <<MSG

  Frontend:  http://localhost:${FRONTEND_PORT}
  API docs:  http://localhost:${BACKEND_PORT}/docs
  Login:     ${ADMIN_USERNAME:-admin} / (ADMIN_PASSWORD in .env)

  Press Ctrl+C to stop.

MSG

# Exit (and clean up) as soon as either process dies.
while kill -0 "${PIDS[0]}" 2>/dev/null && kill -0 "${PIDS[1]}" 2>/dev/null; do sleep 1; done
