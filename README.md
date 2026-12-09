# depocrypt

Paper market making on Iranian exchanges (Nobitex, Wallex, Tabdeal by default; Bitpin optional). Every market is one
coin on one exchange, run on its own: the app rests a paper bid and ask one price step inside that
market's best bid and ask, fills them from the market's own recent trades, and earns the gap after
maker fees. Only that market's own order book and trades are used: no arbitrage, no comparison
between exchanges, no international prices. Paper money only, public market data only.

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

### Blocked regions

Where Docker refuses the server (download.docker.com and Docker Hub answer 403, e.g. in Iran),
`deploy.sh` installs Docker from Ubuntu's own packages and pulls the images through the
`https://registry.docker.ir` mirror. Nothing to set: it checks Docker Hub first and uses the mirror
only when Docker Hub is blocked. Set `REGISTRY_MIRROR` in `.env` to force another mirror (or `off`).

### Server size

10 GB of disk is enough. Steady state is about 7 GB: Ubuntu ~4 GB, Docker images ~2.3 GB
(TimescaleDB 1.8 GB, backend 0.3 GB, frontend 0.2 GB), database under 1 GB (quotes kept 7 days,
compressed after 1). A build needs ~2.5 GB of headroom on top; `deploy.sh` checks for it, prunes the
build cache afterwards, rotates container logs and caps the system journal at 200 MB.
2 GB RAM is recommended: the frontend build on the server is the memory peak.

## Configuration

- `.env`: exchange and coin lists, DB, login. Change a list and restart. Nothing else is needed.
- `backend/config.yaml`: fees, symbol mapping, request budgets per exchange, market-making thresholds (`mm:`).
  **Fees are placeholders: check your maker/taker fee on each exchange before trusting the numbers.**
  A market needs a gap of at least 2 maker fees + the edge to be quoted: `min_edge_pct`, rising per
  exchange up to `adaptive_edge_max_pct` after its own forced exits. Every value in effect is
  listed, with what it does, on the app's Settings page.

## Layout

```
backend/app/adapters/    one adapter per local exchange: order book + recent trades, rate limits
backend/app/collector.py  10 s loop: books → trades calls → store → market maker → SSE
backend/app/book.py       one market's book: gap, price step, imbalance, walking the book
backend/app/mm.py         paper market maker: eligibility, quotes, fills, inventory risk, PnL
backend/app/api.py        FastAPI REST + SSE + login
backend/app/performance.py  score, drawdown, Sharpe, round trips (Performance page)
backend/app/export.py     Fills → Excel
backend/schema.sql        applied at every start (idempotent)
frontend/                 Next.js + shadcn/ui; app/api/[...path] proxies /api to the backend
```
