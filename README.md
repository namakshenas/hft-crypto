# Arbitrage Monitor

Compares crypto prices on Iranian exchanges (Nobitex, Wallex, Bitpin, Tabdeal) with
international ones (Binance, OKX, Bybit, as a price reference), finds spreads **between local
exchanges**, and paper-trades them as hedged, leveraged pairs. Paper money only.

The full spec is in [CLAUDE.md](CLAUDE.md).

## Run

```bash
./run.sh                 # dev: db in Docker, backend + frontend with hot reload
sudo bash deploy.sh      # production on Ubuntu 22.04 (installs Docker if needed)
cd backend && .venv/bin/pytest   # tests
```

- Frontend: http://localhost:3000 (login `admin` / `change-me` in dev)
- API docs: http://localhost:8000/docs

## Configuration

- `.env`: exchange and coin lists, DB, login. Change a list and restart. Nothing else is needed.
- `backend/config.yaml`: fees, margin/short support per coin, symbol mapping, strategy thresholds.
  **Fees and margin support are placeholders: check them on each exchange before trusting the numbers.**

## Layout

```
backend/app/adapters/   one adapter per local exchange + ccxt for internationals
backend/app/collector.py 10 s loop: fetch → store → spreads → paper engine → SSE
backend/app/pricing.py   staleness, synthetic prices, fair value, premiums
backend/app/opportunities.py  spreads, 4-fill fees, z-scores, direction hints
backend/app/paper.py     paper-trading engine
backend/app/api.py       FastAPI REST + SSE + login
backend/schema.sql       applied at every start (idempotent)
frontend/                Next.js + shadcn/ui; app/api/[...path] proxies /api to the backend
```
