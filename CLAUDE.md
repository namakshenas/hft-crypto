# CLAUDE.md

## Project
Lead-lag ("follower") trading web app. It compares crypto prices across Iranian (local) and international exchanges. The internationals lead and the locals follow with a delay: when the international price moves and **one local exchange hasn't followed yet**, the app paper-trades that exchange alone (long or short, leveraged) and closes once it has caught up. **One exchange per position, never two-sided.**

- Currency: **Toman (TMN)**. Display with thousands separators (e.g. `12,345,678`).
- Fetch interval: **10 seconds**.
- Test capital: **100,000,000 Toman per local exchange** (400M with 4 locals; paper money only, no real trading).
- Keep it simple. No time-series charts. The UI is mainly live tables (plus one live bar chart on Opportunities).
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
- DB: PostgreSQL + TimescaleDB, accessed with `asyncpg` and plain SQL (no ORM). Schema in one `backend/schema.sql`, applied at startup with `CREATE ... IF NOT EXISTS` (idempotent). Any later change to an existing table is added to `schema.sql` as a safe `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` (a structural replacement uses a guarded one-time `DO` block that keeps the old data, as for `positions_hedged`).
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
   - Synthetic prices are a **reference** (global fair value) that drives the signal; trades always happen at local bid/ask, never at synthetic prices.
5. Drop any quote older than 15 seconds (stale) or from a closed market. **Exception: each local exchange's USDT/TMN rate.** By regulation the pair stops trading every night (about 22:00–11:00 Tehran time), so the reference price must always be computed: the USDT book is fetched even when the exchange's market list calls it closed, and the last rate is **held** (`usdt.py`) and tagged **halted** when its price hasn't changed for `usdt_freeze_minutes` (default 5), the market is suspended / not listed, or the exchange doesn't return it. A held rate older than `usdt_max_hold_hours` (default 16) is not used. USDT is never traded, only used for conversion.
6. Use `Decimal` in Python and `NUMERIC` in Postgres. Never floats for money.

## Role of each exchange group (important)
- **Local exchanges are the only trading venues.** Every simulated trade (open and close) happens on one local exchange, at its bid/ask, with its fees.
- **International exchanges are the leaders, used for price reference only.** Never simulate a trade on an international exchange.
- **Fair value per local exchange:** internationals converted at **that exchange's own USDT/TMN rate**, median across internationals (so its USDT premium is not counted as a coin premium).
- **Premium:** `premium_pct = (local mid − fair) / fair × 100`. **Baseline** = its rolling mean (the exchange's usual premium for that coin, `baseline_window_minutes`, default **20**).
- **Lag:** `deviation_pct = premium_pct − baseline_pct` (< 0: below its usual level, has to catch up upwards; > 0: above).
- **Leader move:** % change of the median international mid (in USDT) over `lead_lookback_seconds` (default **60**).

## Signal logic (`opportunities.py`)
For each coin and each local exchange, every tick:
- `side = long` if `deviation_pct < 0`, else `short` (the direction catching up implies).
- Expected exit once caught up: `target_mid = fair × (1 + baseline_pct/100)`; a long exits at `target_mid × bid/mid`, a short at `target_mid × ask/mid` (the exchange keeps its own bid/ask gap).
- `expected_gross_pct` = long `(exit − entry)/entry × 100`, short `(entry − exit)/entry × 100`, where entry is the **average fill for the trade size** (margin × leverage) walking the book (asks for a long, bids for a short) and exit is walked for the same quantity, so a tiny best level can't make a signal look better than the trade. If the book can't fill the size, `entry_price` is null, best prices are shown for reference and the signal is never flagged.
- `expected_net_pct = expected_gross_pct − round-trip fee` (2 fills on that exchange: open + close).
- Flag a signal (stored in `signals`) when `expected_net_pct > min_net_spread_pct` and the leader moved ≥ `lead_min_move_pct` in the signal's direction.

Measured on stored data (Dec 2026): Tabdeal and Bitpin follow within ~10–20 s, Nobitex within ~1–3 min, Wallex barely follows. Small leader moves (~0.3%) don't pay the ~0.5% fees + bid/ask gap; roughly a ≥ 0.7–1% leader move is needed to break even.

## Paper trading
- Strategy: **follower, one exchange per position.** Leader up + local lagging below → long there; leader down + local lagging above → short there. **10x** leverage (config). Never a second leg, never a hedge.
- Capital: `capital_per_exchange_tmn` (default **100M Toman**) on each local exchange, so the total follows `LOCAL_EXCHANGES` (setting it to 0 falls back to `starting_capital_tmn` + `capital_split`). A position uses the capital of its own exchange.
- Apply **open and close fees of that local exchange** (2 fills per trade).
- Track per position: exchange, side, entry/exit price, qty, notional, margin, fees, PnL in Toman, estimated liquidation price, plus the leader move, the leader's price, lag and expected net at entry.
- If the estimated liquidation price is hit, close the position as liquidated (it loses its whole margin).

### Strategy (when to open and close)
Evaluate on every price tick (every 10 s). All numbers are defaults in `config.yaml`.

**Open** a position only when ALL are true:
1. The baseline is warm (≥ `baseline_min_samples`, default **30** ticks) and the international price is fresh.
2. The leader moved ≥ `lead_min_move_pct` (default **0.4%**; 0.2% moves mostly timed out at a loss) within `lead_lookback_seconds` (default **60**), in the direction this exchange has to catch up.
3. `expected_net_pct` ≥ `entry_min_net_pct` (default **0.1%**), after open + close fees.

   These defaults are loosened for more trades in paper testing; the measured break-even leader move is ~0.7–1%, so expect many small losses.
4. The condition holds for `entry_confirm_ticks` consecutive ticks on the same side (default **1** = enter on the first tick that passes).
5. The quote is fresh and the book covers the trade size. The entry price is the **average fill walking the book levels** (not the best price), and the expected net is re-checked at that fill (exit also walked for the same quantity). The exchange's own bid/ask gap must be ≤ `max_book_spread_pct` (default **1%**).
6. The exchange allows a leveraged long / a short for that coin (`margin_long` / `margin_short`, enforced by `enforce_margin_support`).
7. Never two positions on the same coin and exchange. With `one_position_per_coin: true` also only **one position per coin** across all exchanges (one leader move → one bet; signals are evaluated best expected net first, so the best exchange gets it); the default is **false** (the same coin may be open on several exchanges at once); open positions < `max_open_positions` (default **10**); that coin on that exchange is not in cooldown (`cooldown_minutes`, default **5** after its last close); enough free margin on that exchange.

**Size:** `margin_per_trade_tmn` (default **5,000,000** Toman = 5% of one exchange's capital) × leverage (default **10x**) = 50M Toman notional, all on one exchange.

**Close** at the first of:
- **Take profit:** the exchange has caught up (lag back to ≥ 0 for a long, ≤ 0 for a short) AND PnL after all fees (open fee already paid + estimated close fee) > 0.
- **Stop loss:** unrealized loss ≥ `stop_loss_pct_of_margin` (default **20%**, i.e. a 2% adverse move at 10x).
- **Leader reversal:** the leader (median international mid, USDT) has given back `leader_reversal_exit_pct` (default **50**) % of the move that opened the position, measured from its price at entry (`entry_leader_price`): a long opened on a +0.6% leader move closes once the leader is 0.3% below its entry price (a short mirrors it). 0 = off. No decision without a fresh international price, and none for positions stored before this column existed.
- **Max holding time:** `max_hold_minutes` per local exchange (`exchanges.<name>.max_hold_minutes`: Bitpin and Tabdeal **1**, Nobitex **3**, they follow within ~10–20 s / ~1–3 min), else the `strategy.max_hold_minutes` default (**5**, e.g. Wallex).
- **Liquidation:** the estimated liquidation price is hit.

Record the close reason (`take_profit`, `stop_loss`, `leader_reversal`, `timeout`, `liquidated`) on each position.

The premium baselines (and leader history) are rebuilt from stored quotes (locals + internationals) at startup, so a restart doesn't wait for `baseline_min_samples` new ticks.

Fee check: each trade has 2 fills (open + close on one exchange), charged on leveraged notional. Validate at startup that `entry_min_net_pct` is computed after these fees, and show trades per day and win rate on the portfolio page.

**Risk:** the position is unhedged. If the leader reverses before the local follows, it loses; leverage magnifies it. This is a directional bet on the lag, not arbitrage.

### Real-time PnL
Recalculate on every price tick (every 10 s) and push to the frontend over SSE.
- **Unrealized PnL (open positions):** mark to market at the price you would close at right now:
  - long: close at the local **bid** (average fill walking the bid levels for the position size)
  - short: close at the local **ask** (average fill walking the ask levels)
  - subtract the estimated **close fee** (the open fee is already paid)
  - show per position, in Toman and as % of margin
- **Realized PnL (closed positions):** final PnL after the open and the close fee.
- **Portfolio totals:** equity = starting capital (100M × local exchanges) + realized PnL + unrealized PnL; also show total fees paid, used margin, free margin, and per-exchange balances.
- If a position's price is stale, keep its last value and mark it "stale" in the UI.

## Config (`backend/config.yaml`)
Exchange and coin **lists** live in `.env` (see above). Per-exchange details, keyed by the exchange names from `.env`, live here:
- fetch interval, stale threshold, board threshold (`min_net_spread_pct`), leverage, capital per exchange (or capital split), margin per trade
- the strategy numbers above (`strategy:` section)
- per-exchange fees: `maker`, `taker` (placeholder values, **verify on each exchange before relying on them**)
- whether each local exchange supports leverage/shorting per coin
- symbol mapping per exchange (e.g. `GRAM: TON`)
- optional `max_hold_minutes` per local exchange (its own timeout)

## Database (TimescaleDB)
- `quotes` (hypertable): `ts, exchange, symbol, quote_ccy, bid, ask, bid_qty, ask_qty, exchange_ts`
  - USDT/TMN rates of local exchanges are stored here too (`symbol = 'USDT'`).
- `signals` (hypertable, 30-day retention): `ts, symbol, exchange, side, price, fair, deviation_pct, lead_move_pct, expected_net_pct` (flagged signals only)
- `positions`: `id, symbol, exchange, side, leverage, margin_tmn, notional_tmn, qty, entry_price, entry_fair, entry_deviation_pct, entry_lead_move_pct, entry_expected_net_pct, open_fee, liq_price, exit_price, exit_deviation_pct, close_fee, fees_tmn, pnl_tmn, status, close_reason, opened_at, closed_at, entry_leader_price`
- Legacy, no longer written: `opportunities` (old local-pair spreads) and `positions_hedged` (the old two-leg positions table, renamed once by `schema.sql`; its rows are kept).
- `equity_snapshots` (hypertable): `ts, equity_tmn, realized_tmn, unrealized_tmn, fees_tmn, used_margin_tmn`, written every tick.
- Synthetic prices are computed in a SQL view or in code. Don't store them.
- Add a retention/compression policy on `quotes`.

## Frontend (minimal)
All pages sit behind the login (see Login below). Pages built with shadcn components (Table, Card, Badge, Tabs, Select, Sonner):
1. **Live prices**: coin × exchange table in Toman (locals + synthetic internationals).
2. **Opportunities**, top to bottom: a live **Closest to entry** bar chart (one bar per coin at its best exchange: the weaker of leader move ÷ `lead_min_move_pct` and expected gross at the fill price ÷ (round-trip fee + `entry_min_net_pct`), 0 when the book can't fill the trade size; a position opens when it crosses 100%, plain HTML bars, no library), then a board of the best current signals (exchange, side, entry price, fair, leader move, usual premium, lag, expected gross/net, fees, entry status), color-coded by expected net, then a lag matrix (coin × local exchange: lag vs its usual premium, expected net, and the leader's recent move per coin).
3. **Paper portfolio** (updates live): equity, realized PnL, unrealized PnL, fees paid, used/free margin; an open-positions table (exchange, side, entry → now, leader move, lag entry → now) with live unrealized PnL per position (green for profit, red for loss) and distance to liquidation; a closed-positions table with realized PnL. A two-step **Reset simulation** button (`POST /api/paper/reset` with `{"confirm": "RESET"}`) deletes all positions and equity snapshots and starts again from the starting capital (market data and premium baselines are kept).
4. **Health**: last update time and error count per exchange (stale = no update for 2 × fetch interval + 5 s, i.e. a missed tick), plus each local exchange's USDT rate tag (live / halted · held / no rate). The Live prices page shows the same tag on its USDT cards.
5. **Settings** (read-only): every setting in effect (from `GET /api/meta`), grouped as entry rules, exit rules, risk limits, capital and trade size, order book, markets, plus a per-exchange table (capital, fees, round trip, gross needed, margin support, symbol names, max hold, request budget), each with its config key and a short explanation. Values change only by editing `config.yaml` / `.env` and restarting.

No charting library unless explicitly asked (the bar chart is plain HTML/CSS).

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
    usdt.py          # each local's USDT/TMN rate: live, or halted (nightly) and held
    pricing.py       # unit conversion, synthetic prices
    opportunities.py # follower signals: premium baselines, leader move, expected net after fees
    paper.py         # paper-trading engine (one exchange per position)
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
