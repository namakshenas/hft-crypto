# CLAUDE.md

## Project
Arbitrage-hunting web app. It compares crypto prices across Iranian (local) and international exchanges, finds arbitrage opportunities **between local exchanges**, and paper-trades them with leveraged positions.

- Currency: **Toman (TMN)**. Display with thousands separators (e.g. `12,345,678`).
- Fetch interval: **10 seconds**.
- Test capital: **100,000,000 Toman** (paper money only, no real trading).
- Keep it simple. No time-series charts. The UI is mainly live tables.
- UI language: **English only, left-to-right (LTR)**. Gregorian dates. No RTL, no Persian text.

## Exchanges and coins (defined in `.env`)
Exchange and coin lists are **never hard-coded**. They are read from `.env`:
```
LOCAL_EXCHANGES=nobitex,wallex,bitpin,tabdeal
INTERNATIONAL_EXCHANGES=binance,okx,bybit
COINS=BTC,ETH,XRP,BNB,SOL,TRX,HYPE,DOGE,ADA,LINK,LTC,GRAM
QUOTE_STABLECOIN=USDT
```
- Local exchanges are quoted in Toman; international exchanges in USDT.
- Each exchange name maps to an adapter through a registry (`adapters/__init__.py`). A name in `.env` with no adapter → log a warning and skip it.
- Adding or removing a coin, or an exchange that already has an adapter, must need only a `.env` change and a restart.
- The frontend gets the lists from the backend (`GET /api/meta`), never from its own constants.
- GRAM is the former TON (Toncoin). Some exchanges may still list it as `TON`, so map symbols in `config.yaml`.
- Not every coin is listed on every exchange. Skip missing pairs; never crash on them.

## Stack
- Backend: Python 3.12, asyncio, `httpx`, FastAPI. Packages managed with **uv** (never pip): dependencies in `backend/pyproject.toml`, exact versions in `backend/uv.lock` (commit it). Add a package with `cd backend && uv add <pkg>` (`uv add --dev` for test tools).
- International exchanges: `ccxt`
- Local exchanges: one small adapter per exchange (public REST endpoints)
- DB: PostgreSQL + TimescaleDB, accessed with `asyncpg` and plain SQL (no ORM). Schema in one `backend/schema.sql`, applied at startup with `CREATE ... IF NOT EXISTS` (idempotent). Any later change to an existing table is added to `schema.sql` as a safe `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`.
- Live updates: Server-Sent Events (SSE) from FastAPI
- Frontend: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui
- Run: Docker Compose (`db`, `backend`, `frontend`). Dev via `run.sh`, production via `deploy.sh` on Ubuntu 22.04

## Pricing rules (important)
1. **Always use bid/ask, never last price.** Buy at the ask, sell at the bid.
2. **Nobitex quotes Toman markets in Rial. Divide by 10.** Verify units for every exchange in its adapter.
3. Local prices are used directly in Toman.
4. International prices are converted with each local exchange's USDT/TMN rate, giving 4 synthetic prices per international exchange:
   - `synthetic_bid = intl_bid_usdt × local_usdt_bid_tmn`
   - `synthetic_ask = intl_ask_usdt × local_usdt_ask_tmn`
   - Example: BTC on Binance → Binance-Nobitex, Binance-Wallex, Binance-Bitpin, Binance-Tabdeal.
   - Synthetic prices are a **reference** (global fair value), never trade targets.
5. Drop any quote older than 15 seconds (stale) or from a closed market.
6. Use `Decimal` in Python and `NUMERIC` in Postgres. Never floats for money.

## Opportunity logic (locals only)
For each coin and each ordered pair of local exchanges (A, B):
- `gross_spread_pct = (bid_B - ask_A) / ask_A × 100`
- `net_spread_pct = gross_spread_pct - open fees (both legs) - close fees (both legs)`
- Flag an opportunity when `net_spread_pct > MIN_NET_SPREAD_PCT` (config).

## Role of each exchange group (important)
- **Local exchanges are the only trading venues.** Every simulated trade (opening and closing positions, both legs) happens on local exchanges, at local bid/ask prices, with local fees.
- **International exchanges are for price reference only.** They are the market leaders: local prices tend to follow them with a delay. Never simulate a trade on an international exchange.
- Use internationals to add context to local opportunities:
  - **Fair value:** median of the synthetic international prices per coin. Each local exchange gets its own reference: internationals converted at **that exchange's own USDT/TMN rate** (median across internationals).
  - **Premium/discount:** each local exchange's deviation from its own reference (so its USDT premium is not counted as a coin premium).
  - **Direction hint:** when a local spread opens, show which leg is out of line with fair value (the one expected to move back). Show it as a label in the UI; don't block trades on it.

## Paper trading
- Strategy: hedged convergence. Long on the cheaper exchange (A), short on the more expensive one (B), both at **10x** leverage (config). Close both legs when the spread converges (or on stop-loss / max holding time).
- Capital: 100M Toman, split across the 4 local exchanges (config, default equal split).
- Apply **open and close fees for local exchanges only**, for both legs.
- Track per position: entry/exit prices, notional, margin, fees, PnL in Toman, estimated liquidation price.
- If a leg's estimated liquidation is hit, close the position as liquidated.

### Strategy (when to open and close)
Evaluate on every price tick (every 10 s). All numbers are defaults in `config.yaml`.

**Open** a position only when ALL are true:
1. `net_spread_pct` (after open + close fees on both legs) ≥ `entry_min_net_spread_pct` (default **0.3%**). With `entry_net_to_mean` (default on), the net measured only down to the spread's rolling mean (`gross − max(mean, exit_spread_pct) − fees`, where take-profit exits) must also clear it, so pairs with a persistent spread aren't entered for a loss.
2. Spread z-score vs its rolling mean ≥ `entry_min_zscore` (default **2.0**, window `zscore_window` default **1 hour**). This skips pairs that are always priced differently.
3. The condition holds for `entry_confirm_ticks` consecutive ticks (default **1** = enter on the first tick that passes; set 2+ to wait for confirmation).
4. All quotes are fresh and order-book depth covers the trade size. Entry prices are the **average fill walking the book levels** for the trade size (not the best price), and the net spread (and net to mean) is re-checked at those fill prices. Each leg's own bid/ask gap must be ≤ `max_book_spread_pct` (default **1%**): wider books are too illiquid to trade or mark.
5. No open position on the same coin on either exchange (legs never stack: one bad quote can't open several positions); open positions < `max_open_positions` (default **5**); the pair is not in cooldown (`cooldown_minutes`, default **5** after its last close).

**Size:** `margin_per_trade_tmn` (default **5,000,000** Toman = 5% of capital) × leverage (default **10x**) = 50M Toman notional (25M per leg at an even split; smaller trades fit thin local order books).

**Close** at the first of:
- **Take profit:** spread is back to its rolling mean (or below `exit_spread_pct`) AND PnL after all fees (open fees already paid + estimated close fees) > 0.
- **Stop loss:** unrealized loss ≥ `stop_loss_pct_of_margin` (default **20%**).
- **Max holding time:** `max_hold_minutes` (default **120**).
- **Liquidation:** either leg hits its estimated liquidation price.

Record the close reason (`take_profit`, `stop_loss`, `timeout`, `liquidated`) on each position.

The rolling spread history is rebuilt from stored quotes at startup, so a restart doesn't wait for `zscore_min_samples` new ticks.

Fee check: each trade has 4 fills (open + close × 2 legs), charged on leveraged notional. Validate at startup that `entry_min_net_spread_pct` is computed after these fees, and show trades per day and win rate on the portfolio page.

### Real-time PnL
Recalculate on every price tick (every 10 s) and push to the frontend over SSE.
- **Unrealized PnL (open positions):** mark to market at the price you would close at right now:
  - long leg: close at the local **bid** (average fill walking the bid levels for the position size)
  - short leg: close at the local **ask** (average fill walking the ask levels)
  - subtract the estimated **close fees** for both legs (open fees are already paid)
  - show per leg and per position, in Toman and as % of margin
- **Realized PnL (closed positions):** final PnL after all open and close fees.
- **Portfolio totals:** equity = 100M starting capital + realized PnL + unrealized PnL; also show total fees paid, used margin, free margin, and per-exchange balances.
- If a leg's price is stale, keep its last value and mark the position as "stale" in the UI.

## Config (`backend/config.yaml`)
Exchange and coin **lists** live in `.env` (see above). Per-exchange details, keyed by the exchange names from `.env`, live here:
- fetch interval, stale threshold, min net spread, leverage, capital split
- per-exchange fees: `maker`, `taker` (placeholder values, **verify on each exchange before relying on them**)
- whether each local exchange supports leverage/shorting per coin
- symbol mapping per exchange (e.g. `GRAM: TON`)

## Database (TimescaleDB)
- `quotes` (hypertable): `ts, exchange, symbol, quote_ccy, bid, ask, bid_qty, ask_qty, exchange_ts`
  - USDT/TMN rates of local exchanges are stored here too (`symbol = 'USDT'`).
- `opportunities`: `ts, symbol, buy_exchange, sell_exchange, buy_ask, sell_bid, gross_pct, net_pct`
- `positions`: `id, symbol, long_exchange, short_exchange, leverage, margin_tmn, entry_*, exit_*, fees_tmn, pnl_tmn, status, close_reason, opened_at, closed_at`
- `equity_snapshots` (hypertable): `ts, equity_tmn, realized_tmn, unrealized_tmn, fees_tmn, used_margin_tmn`, written every tick.
- Synthetic prices are computed in a SQL view or in code. Don't store them.
- Add a retention/compression policy on `quotes`.

## Frontend (minimal)
All pages sit behind the login (see Login below). Pages built with shadcn components (Table, Card, Badge, Tabs, Select, Sonner):
1. **Live prices**: coin × exchange table in Toman (locals + synthetic internationals).
2. **Opportunities**: spread matrix (buy exchange × sell exchange) for a selected coin, plus a board of the best current opportunities, color-coded by net spread.
3. **Paper portfolio** (updates live): equity, realized PnL, unrealized PnL, fees paid, used/free margin; an open-positions table with live unrealized PnL per position (green for profit, red for loss) and distance to liquidation; a closed-positions table with realized PnL. A two-step **Reset simulation** button (`POST /api/paper/reset` with `{"confirm": "RESET"}`) deletes all positions and equity snapshots and starts again from the starting capital (market data and spread history are kept).
4. **Health**: last update time and error count per exchange.

No charting library unless explicitly asked.

### Login
- A simple login page (`/login`) with username + password. One user, defined in `.env`:
  ```
  ADMIN_USERNAME=admin
  ADMIN_PASSWORD=change-me
  SESSION_SECRET=<random 32+ chars>
  SESSION_HOURS=24
  ```
- Backend: `POST /api/auth/login` checks credentials (constant-time compare) and sets an **httpOnly, SameSite=Lax** signed session cookie (`Secure` when served over HTTPS). `POST /api/auth/logout` clears it. Limit login attempts (5 per minute per IP).
- **Every** other API route and the SSE stream require a valid session (401 otherwise). Only `/api/auth/*` and a `/api/health` check are public.
- Frontend: Next.js middleware redirects unauthenticated users to `/login`; a logout button sits in the header. Built with shadcn Card, Input, Label, Button; shows an error on wrong credentials.
- `deploy.sh` generates a random `ADMIN_PASSWORD` and `SESSION_SECRET` when creating `.env`, and prints the login once at the end. `run.sh` uses the `.env.example` defaults.

### Fonts
- **Geist Sans** for all text and **Geist Mono** for prices, spreads and PnL. Load both with the `geist` package (`geist/font/sans`, `geist/font/mono`) and wire them into Tailwind as `font-sans` and `font-mono`.
- Every number cell uses `font-mono tabular-nums` and is right-aligned, so digits line up and don't shift on live updates.

## Project structure
```
backend/
  app/
    adapters/        # nobitex.py, wallex.py, bitpin.py, tabdeal.py, international.py (ccxt)
    collector.py     # 10s fetch loop, normalizes quotes, writes to DB
    pricing.py       # unit conversion, synthetic prices
    opportunities.py # spread + fee calculation
    paper.py         # paper-trading engine
    api.py           # FastAPI REST + SSE
    db.py            # asyncpg pool, applies schema.sql at startup, queries
    config.py
  config.yaml
  schema.sql
  tests/
frontend/
  app/
  components/
docker-compose.yml
docker-compose.prod.yml
.env.example
run.sh
deploy.sh
```

## Commands
- Development: `./run.sh`
- Production (Ubuntu 22.04 server): `sudo bash deploy.sh`
- Backend tests: `cd backend && uv run pytest`

## Run scripts (required deliverables)
Both live in the project root and must work on a fresh clone.

### `run.sh` (development)
- Copies `.env.example` to `.env` if `.env` is missing.
- Starts only the database in Docker (`docker compose up -d db`) and waits until it's healthy.
- Runs `uv sync` in `backend/` (creates `backend/.venv` from `uv.lock`; uv fetches Python 3.12 if missing). The backend applies `schema.sql` itself on startup.
- Runs the backend with hot reload (`uvicorn ... --reload`) and the frontend with `npm run dev`, in parallel.
- Ctrl+C stops both processes cleanly (use `trap`).
- Prints the URLs: frontend `http://localhost:3000`, API `http://localhost:8000/docs`.

### `deploy.sh` (production, one-liner)
The whole deployment is a single command on the server:
```
git clone <repo-url> arbitrage && cd arbitrage && sudo bash deploy.sh
```
`deploy.sh` must:
- Install Docker Engine + Compose plugin if missing (official Docker apt repo, Ubuntu 22.04).
- Copy `.env.example` to `.env` if missing and generate a random Postgres password.
- Run `docker compose -f docker-compose.prod.yml up -d --build`.
- No separate migration step: the backend applies `schema.sql` on startup.
- Be safe to re-run (idempotent) for updates: `git pull && sudo bash deploy.sh`.
- Print the server URL at the end.

### Compose files
- `docker-compose.yml`: development (db only is enough for `run.sh`).
- `docker-compose.prod.yml`: `db`, `backend`, `frontend` (production build, `next start`), all with `restart: unless-stopped` and healthchecks. Expose only the frontend on port 80; the frontend proxies `/api` to the backend. DB data in a named volume. Container logs are rotated (10 MB × 3 per service).
- `.env.example`: all settings with safe defaults: DB credentials, ports, API URL, the `LOCAL_EXCHANGES`, `INTERNATIONAL_EXCHANGES`, `COINS`, `QUOTE_STABLECOIN` lists, and `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `SESSION_SECRET`, `SESSION_HOURS`.

## Coding rules
- Each adapter returns the same normalized quote object. One exchange failing must not stop the others (wrap each fetch, log, continue).
- Respect rate limits. Fetch all tickers in one call where the exchange allows it.
- Unit-test pricing, fees and PnL math with fixed numbers.
- Format Toman only in the frontend. The backend keeps raw `Decimal` values.
- Paper money only. Never add real order placement or API keys for trading.
