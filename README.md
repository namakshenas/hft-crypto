# Arbitrage Monitor

Compares crypto prices on Iranian exchanges (Nobitex, Wallex, Bitpin, Tabdeal) with
international ones (Binance, OKX, Bybit). The internationals lead and the locals follow with a
delay: when the international price moves and one local exchange hasn't followed yet, the app
paper-trades **that one exchange** (long or short, leveraged) until it catches up. Paper money only.

The full spec is in [CLAUDE.md](CLAUDE.md).

## Run

```bash
./run.sh                 # dev: db in Docker, backend + frontend with hot reload
sudo bash deploy.sh      # production on Ubuntu 22.04 (installs Docker if needed)
cd backend && uv run pytest     # tests
```

- Frontend: http://localhost:3000 (login `admin` / `change-me` in dev)
- API docs: http://localhost:8000/docs

### First deploy and `.env`

You don't need to create `.env`: on the first run `deploy.sh` copies `.env.example` and fills in a
random database password, admin password and session secret, then prints the login once.
To change settings first (coins, exchanges, `HTTP_PORT`, `ADMIN_USERNAME`), clone, then
`cp .env.example .env`, edit it, and run `sudo bash deploy.sh`; any default password or secret
left in it is still replaced. After that, edit `.env` and re-run `deploy.sh` to apply changes.

### Server size

10 GB of disk is enough. Steady state is about 7 GB: Ubuntu ~4 GB, Docker images ~2.3 GB
(TimescaleDB 1.8 GB, backend 0.3 GB, frontend 0.2 GB), database under 1 GB (quotes kept 7 days,
compressed after 1). A build needs ~2.5 GB of headroom on top; `deploy.sh` checks for it, prunes the
build cache afterwards, rotates container logs and caps the system journal at 200 MB.
2 GB RAM is recommended: the frontend build on the server is the memory peak.

## Configuration

- `.env`: exchange and coin lists, DB, login. Change a list and restart. Nothing else is needed.
- `backend/config.yaml`: fees, margin/short support per coin, symbol mapping, strategy thresholds.
  **Fees and margin support are placeholders: check them on each exchange before trusting the numbers.**

## Layout

```
backend/app/adapters/   one adapter per local exchange + ccxt for internationals
backend/app/collector.py 10 s loop: fetch → store → signals → paper engine → SSE
backend/app/pricing.py   staleness, synthetic prices, fair value, premiums
backend/app/opportunities.py  follower signals: usual premium, lag, leader move, expected net
backend/app/paper.py     paper-trading engine (one exchange per position)
backend/app/api.py       FastAPI REST + SSE + login
backend/schema.sql       applied at every start (idempotent)
frontend/                Next.js + shadcn/ui; app/api/[...path] proxies /api to the backend
```
