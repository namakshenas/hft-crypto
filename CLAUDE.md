# CLAUDE.md

## Project
Paper **market-making** web app on Iranian (local) crypto exchanges. Every market is **one coin on one local exchange**, run on its own: the app rests a paper bid and ask one price step inside that market's best bid and ask, and earns the gap when both sides fill. It uses **only that market's own order book and its own recent trades**.

**No arbitrage, no lead-lag, no comparison of any kind between exchanges.** No international exchanges, no USDT/TMN conversion, no fair value, no premium. Never add logic that reads one exchange's data to decide on another.

- Currency: **Toman (TMN)**. Display with thousands separators (e.g. `12,345,678`). Prices keep the decimals they really have (`price()` in `lib/format.ts`: Nobitex moves in 0.1-Toman steps, so `14,893.9` is not rounded to `14,894`); PnL, fees and balances are whole Toman (`toman()`).
- Fetch interval: **10 seconds**.
- Test capital: **100,000,000 Toman per local exchange** (400M with 4 locals; paper money only, no real trading).
- Keep it simple. No time-series charts. The UI is mainly live tables (plus one live bar chart on Markets).
- UI language: **English only, left-to-right (LTR)**. Gregorian dates. No RTL, no Persian text.

## Exchanges and coins (defined in `.env`)
Exchange and coin lists are **never hard-coded**. They are read from `.env`:
```
LOCAL_EXCHANGES=nobitex,wallex,bitpin,tabdeal
COINS=BTC,ETH,XRP,BNB,SOL,TRX,HYPE,DOGE,ADA,LINK,LTC,GRAM
```
- All markets are Toman markets (`<COIN>IRT` / `<COIN>TMN`).
- Each exchange name maps to an adapter through a registry (`adapters/__init__.py`). A name in `.env` with no adapter → log a warning and skip it.
- Adding or removing a coin, or an exchange that already has an adapter, must need only a `.env` change and a restart.
- The frontend gets the lists from the backend (`GET /api/meta`), never from its own constants.
- GRAM is the former TON (Toncoin). Some exchanges may still list it as `TON`: `symbol_fallbacks` and per-exchange `symbol_map` in `config.yaml`.
- Not every coin is listed on every exchange. Skip missing pairs; never crash on them.
- `INTERNATIONAL_EXCHANGES` and `QUOTE_STABLECOIN` from older `.env` files are ignored.

## Stack
- Backend: Python 3.12, asyncio, `httpx`, FastAPI. Packages managed with **uv** (never pip): dependencies in `backend/pyproject.toml`, exact versions in `backend/uv.lock` (commit it). Add a package with `cd backend && uv add <pkg>` (`uv add --dev` for test tools).
- Exchanges: one small adapter per local exchange (public REST endpoints: order book + recent trades). No API keys.
- DB: PostgreSQL + TimescaleDB, accessed with `asyncpg` and plain SQL (no ORM). Schema in one `backend/schema.sql`, applied at startup with `CREATE ... IF NOT EXISTS` (idempotent). Any later change to an existing table is added to `schema.sql` as a safe `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` (a structural replacement uses a guarded one-time `DO` block that keeps the old data). Never `DROP` a table holding history.
- Live updates: Server-Sent Events (SSE) from FastAPI
- Frontend: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui
- Run: Docker Compose (`db`, `backend`, `frontend`). Dev via `run.sh`, production via `deploy.sh` on Ubuntu 22.04

## Market data rules (important)
1. **Always use bid/ask and the book levels, never last price.** Selling at market walks the bids.
2. **Nobitex quotes Toman markets in Rial. Divide by 10** (books and trades). Verify units for every exchange in its adapter.
3. Book depth: `mm.depth_levels` (default **20**) levels per side.
4. Drop any book older than `stale_threshold_seconds` (15) or from a closed market.
5. Recent trades (per market, public endpoints):
   - Nobitex `/v2/trades/{SYM}IRT` (last 20, Rial), Wallex `/v1/trades?symbol={SYM}TMN`, Bitpin `/api/v1/mth/matches/{SYM}_IRT/`, Tabdeal `/r/api/v1/trades?symbol={SYM}IRT&limit=100`.
   - A trade is identified by its **key** (exchange trade id, or time+price+qty with a `#n` suffix for identical twins), never by timestamp: exchange clocks differ from ours.
6. Use `Decimal` in Python and `NUMERIC` in Postgres. Never floats for money.

## Rate limits (don't get the IP banned)
- Every request sends `User-Agent: TraderBot/paper-market-maker-1.0 (read-only public market data)`.
- Per exchange: `request_interval_seconds` (spacing), `max_requests_per_minute` (overall cap, rolling 60 s), `trade_requests_per_minute` (recent-trades calls; Nobitex allows 60/min on trades, we use 36). Per tick the trades budget is `rpm × fetch_interval / 60`, also capped by what is left of the overall cap.
- Bitpin has no all-tickers call: books are fetched per coin, stalest first, within its budget; markets that are quoted or hold coin go first, and `reserve` requests are left for their trades calls.
- HTTP 429: honour `Retry-After` (or Nobitex's JSON `backOff`). Retry once only if the wait is ≤ 3 s; otherwise raise `RateLimited` and send **nothing** to that exchange until the back-off has passed.
- Trades calls per tick, per exchange, most needed first: markets with quotes out or coin held, then the best new candidates (up to the free quoting slots), then **one** market whose activity is unknown or oldest (so every market gets measured in turn). Only markets whose book gap is already wide enough are measured, so an exchange whose books are all too narrow (often Bitpin) makes no trades calls at all. Markets in their re-entry cooldown are neither candidates nor scanned.
- Budgets are counted over a rolling 55 s (a minute minus half a tick, so the tick a minute ago has left it), capped per tick at `rpm × interval / 60`. Worst case 7 ticks fall in one wall-clock minute = 7/6 of the setting: Nobitex trades 42 of 60 allowed, Bitpin 56 of ~60. Keep each setting at most ~85% of the exchange's limit.

## Market making (`mm.py`)
Spot, paper, per market. Evaluate every tick (10 s). All numbers are defaults in `config.yaml` (`mm:` section).

**Quote prices.** `step` = the book's smallest price increment (10^lowest decimal exponent among its prices). Our bid = best bid + step, our ask = best ask − step, so no queue sits ahead of us. `captured_pct = (our ask − our bid) / mid × 100`.

**A market is eligible** when ALL are true:
1. Its book is fresh and there is room inside it (our bid < our ask).
2. `captured_pct ≥ 2 × maker fee × 100 + min_edge_pct` (default **0.1%**; with 0.20% maker fees: ≥ 0.5%).
3. Its own gap `spread_pct ≤ max_spread_pct` (default **3%**; wider = dead market).
4. Its activity ≥ `min_trades_per_minute` (default **0.5**), measured from its own recent trades over `activity_window_minutes` (default **10**; when the list has ≥ 20 trades and doesn't reach back that far, over the span it covers).

**Ranking:** `score = (captured_pct − 2 × maker%) × trades per minute`. Per exchange, the best `max_quoted_markets` **among the markets that can quote this tick** (trades fetched, not in cooldown) get a bid, so a market that missed its trades call doesn't hold a slot empty (`exchanges.<name>.max_quoted_markets`: Nobitex, Wallex, Tabdeal **4**, Bitpin **2**; else the `mm.max_quoted_markets` default **3**). Each quoted market needs a trades call every tick, so this is capped by the trades budget. Any market holding coin gets an ask to sell it (at our ask, or the best ask when there's no room inside), **never below break-even**: `(cost + buy fees) / (qty × (1 − maker fee))`, rounded up to the step. A resting quote never locks in a loss; losing exits are left to the timeout and stop loss.

**Pull on imbalance:** `imbalance = (bid qty − ask qty) / (bid qty + ask qty)` over the top `imbalance_levels` (default **5**). ≤ −`imbalance_pull` (default **0.6**, sellers heavy) → no bid; ≥ +`imbalance_pull` (buyers heavy) → no ask.

**Size and limits:** bid = `order_size_tmn` (default **5,000,000**) Toman of coin, capped by `max_inventory_tmn` (default **15,000,000**) held per market (no bid when less than half an order fits) and by the exchange's free Toman. Every bid placed **reserves** its Toman (plus maker fee) from the exchange's cash for that tick, so bids filling together can never overdraw it. Ask = everything held (or one order size when holding more than 1.5 orders). Spot only: start with Toman, sell only coin bought.

**Fills (each tick, before re-quoting):**
- A quote is placed only on a market whose trades were fetched this tick (`synced`); the next fetch then tells which trades came after it. The first fetch of a market is only a baseline (never fills).
- A resting bid at P fills from **new** trades (keys not seen before) at price ≤ P, up to their total quantity; it fills in full if the book now shows an ask ≤ P (traded through). Asks mirror this (≥ P, or a bid ≥ P), never more than held.
- Maker fee at the quote's own price. Then every quote is cancelled and placed again from the current book.

**Inventory risk:** held ≥ `inventory_max_hold_minutes` (default **30**, counted from when the market went from nothing to holding) → `timeout`; unrealized ≤ −`stop_loss_pct` (default **2%**) of its cost → `stop_loss`. Unrealized counts the buy fee and the exit's taker fee (~0.45%), so the 2% stop fires after a price drop of ~1.5%. Either sells all at market: walking the bids, **taker** fee. No decision on a stale book.

**Re-entry cooldown:** after a forced exit (timeout or stop loss) that market gets no new bid for `reentry_cooldown_minutes` (default **10**; 0 = off), so a falling market isn't bought straight back. Rebuilt from the stored fills at startup.

Record each fill in `mm_fills` with its `liquidity` (maker / taker) and `reason` (`quote`, `timeout`, `stop_loss`).

**Limits of the paper model** (results are an estimate, not a promise):
- Trades printed between our trades call and the moment the quote is placed (≤ ~1–2 s of the 10 s) can fill it: a slightly optimistic bias. Exchange clocks are too far off ours to filter by timestamp.
- No queue: we assume nobody else sits at our price; someone else who stepped in first would be filled before us.
- Our quotes don't change the market (the real seller might have stopped at our size).
- A market exit beyond the known book levels is priced at the deepest level seen (optimistic for very thin books).
- Coin left in a market whose coin or exchange was removed from `.env` is restored but never quoted or sold until it is added back.

**Risk:** adverse selection. The easiest fills come when the price moves through our quote; a falling market fills the bid and leaves us holding coin. Profit needs both sides to fill before the price moves, and the gap must pay 2 maker fees. Fees are the biggest lever.

Measured live (Dec 2026, 0.20% maker placeholder → 0.5% gap needed): about 3–6 of the 48 markets were eligible at a time, mostly Wallex (TRX, SOL, GRAM, XRP, LTC) plus Nobitex DOGE / HYPE and Tabdeal BNB; Bitpin books were all narrower than 0.5%. Roughly 10 fills an hour, mostly bids; held coin sits ~0.45–0.7% under cost at mark (buy fee + taker exit). Ticks take 4–8 s of the 10 s.

### Accounting and real-time PnL
Recalculate on every tick and push over SSE (a snapshot, plus a `fill` event per fill).
- Cash per exchange starts at `capital_per_exchange_tmn` (default **100M**; 0 falls back to `starting_capital_tmn` + `capital_split`).
- Buy: cash −= notional + fee; inventory qty, cost (without fees) and buy fees grow.
- Sell: `realized = notional − cost share − sell fee − buy-fee share`; cash += notional − fee.
- **Unrealized** per market = mark value − cost − buy fees, where mark value = average price walking the bids for the qty held × qty × (1 − taker fee).
- **Equity** = cash + mark values (at cost when never marked). Also show realized, unrealized, fees, coin held at cost and at mark, fills per day, maker share, win rate of sells, per-exchange balances.
- If a market's book is stale, keep its last mark price and mark it "stale" in the UI; a fill in the meantime revalues the quantity now held at that price.
- State (cash, inventory, totals) is rebuilt at startup by replaying `mm_fills` in order. Quotes are not persisted: after a restart each market starts with a baseline trades fetch.
- Fee check at startup: log each exchange's round-trip maker fee and the gap needed.

## Config (`backend/config.yaml`)
Exchange and coin **lists** live in `.env` (see above). Here:
- fetch interval, stale threshold, HTTP timeout, market-status refresh, `symbol_fallbacks`
- `paper:` capital per exchange (or starting capital + split)
- `mm:` the market-making numbers above
- `exchanges.<name>:` fees `maker`, `taker` (placeholder values, **verify on each exchange before relying on them**), `symbol_map`, `request_interval_seconds`, `max_requests_per_minute`, `trade_requests_per_minute`, optional `max_quoted_markets`

## Database (TimescaleDB)
- `quotes` (hypertable, compressed after 1 day, kept 7 days): `ts, exchange, symbol, quote_ccy, bid, ask, bid_qty, ask_qty, exchange_ts, imbalance`
- `market_trades` (hypertable, 30-day retention): `ts, received_at, exchange, symbol, price, qty, trade_key` (new trades only)
- `mm_fills`: `id, ts, exchange, symbol, side, price, qty, notional_tmn, fee_tmn, liquidity, reason, realized_tmn, inv_qty_after, inv_cost_after`
- `equity_snapshots` (hypertable): `ts, equity_tmn, realized_tmn, unrealized_tmn, fees_tmn, used_margin_tmn` (= coin held at cost), written every tick.
- Old strategy tables (`opportunities`, `signals`, `positions`, `positions_hedged`) are no longer created. A database upgraded from the arbitrage / follower versions keeps them untouched, with their rows; nothing reads or writes them, and `schema.sql` never drops them.

## Frontend (minimal)
All pages sit behind the login (see Login below). Pages built with shadcn components (Table, Card, Badge, Tabs, Select, Sonner):
1. **Live prices** → **Order books**: coin × local exchange grid (a `GridTable` with every line, see Table lines; sticky Coin column): per exchange best bid / ask, the book's own gap (green when it is at least the gap needed there) and its imbalance.
2. **Markets**, top to bottom: stats (quoting now, eligible, markets whose gap pays the fees, fills), a live **Gap versus fees** bar chart (captured gap ÷ gap needed per market, best first; each bar is a row of small separate 10 px squares with sharp corners (not rounded) that fills the width it gets: the track always spans 0–150%, a wider screen gets more (finer) squares, never bigger ones, spread evenly to end flush; a line two thirds along = 100%, where the gap pays 2 maker fees + edge; dark green = quoting now, light green = pays, grey = short of it; percent rounded down; plain HTML, no library), **Quoting now** (best bid/ask, our bid/ask with size, captured gap, imbalance, trades/min, coin held, fills, realized, status), then **All markets** per exchange, best first (book gap, captured / needed, imbalance, trades/min, when measured, eligible, status).
3. **Paper portfolio** (updates live): equity, realized PnL, unrealized PnL, fees (maker share), coin held at cost and at mark, Toman, winning sells, fills per day; a **Coin held** table (qty, avg cost → mark, cost, unrealized in Toman and %, our ask, held time, status), **Balances per exchange** (allocation, Toman, coin held, equity, realized, fees, fills), and **Fills**, newest first (time, market, side, price, qty, Toman, fee, maker/taker and reason, realized, holding after); the page lists the last 100). **Export to Excel** on Fills downloads every stored fill as `.xlsx` (`GET /api/paper/fills.xlsx?tz_offset_minutes=<browser offset>`, built with `openpyxl` in `app/export.py`): times at the viewer's UTC offset, numbers kept as numeric cells (thousands-separator formats; prices keep their own decimals). A two-step **Reset simulation** button (`POST /api/paper/reset` with `{"confirm": "RESET"}`) deletes all fills and equity snapshots and starts again from the starting capital (market data is kept).
4. **Health**: last tick, tick duration, ticks and errors since start, live SSE clients; per exchange: status, last update, latency, books fetched, trades calls in the last minute / budget, errors (order book + recent trades), errors in a row, last error (stale = no update for 2 × fetch interval + 5 s, i.e. a missed tick).
5. **Settings** (read-only): every setting in effect (from `GET /api/meta`), grouped as Quoting, Fills, Inventory risk, Capital and quote size, Markets and data, plus a per-exchange table (capital, maker, taker, round trip, gap needed, markets quoted, trades calls / min, all requests / min, symbol names), each with its config key and a short explanation. Values change only by editing `config.yaml` / `.env` and restarting.

API: `/api/meta`, `/api/snapshot`, `/api/prices`, `/api/markets`, `/api/portfolio`, `/api/status`, `/api/paper/reset`, `/api/paper/fills.xlsx`, `/api/stream` (SSE).

No charting library unless explicitly asked (the bar chart is plain HTML/CSS squares).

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

### Table lines
- Grid tables (a coin × exchange matrix such as Live prices → Order books, or any table with grouped columns) show **every line**: the outer frame including the **top line**, a line under every header and body row, and a vertical line between column groups (each exchange) and after the sticky first column.
- Build them with `GridTable` (`components/common.tsx`): separate borders (`border-separate border-spacing-0`), each cell draws its own bottom / left line, the wrapper draws the frame. Never a plain collapsed `<Table>` for these: there the sticky column loses its lines and row lines go missing.
- Keep this when a page is rewritten; check the lines in the browser after changing such a table.

### Phone view
- Every page works at **320 px** wide and up with no sideways page scroll (check 320, 375 and tablet ~768 after layout changes).
- Header on phones: title with "live" and Log out on the first row, the five tabs on their own full-width row with short labels (Prices, Markets, Portfolio, Health, Settings); the tab row scrolls sideways if a screen is narrower still. From `sm` (640 px) up: full labels, one row.
- Wide tables (Order books, Quoting now, All markets, Health, the Settings exchange table) scroll sideways **inside their card**; the Order books Coin column stays pinned.
- Settings rules on phones are stacked items (name and value, then the config key, then what it does) instead of a three-column table.
- Gap versus fees on phones: name, % and status on one line, the squares across the full width below.

### Fonts
- **Geist Sans** for all text and **Geist Mono** for prices, spreads and PnL. Load both with the `geist` package (`geist/font/sans`, `geist/font/mono`) and wire them into Tailwind as `font-sans` and `font-mono`.
- Every number cell uses `font-mono tabular-nums` and is right-aligned, so digits line up and don't shift on live updates.

## Project structure
```
backend/
  app/
    adapters/        # base.py (Quote, Trade, rate limits), nobitex.py, wallex.py, bitpin.py, tabdeal.py
    collector.py     # 10s loop: books -> trades calls -> store -> market maker -> SSE
    book.py          # one market's book: freshness, gap, price step, imbalance, walking the book
    mm.py            # paper market maker (one market = one coin on one exchange)
    api.py           # FastAPI REST + SSE
    export.py        # Fills → Excel (.xlsx) with openpyxl
    db.py            # asyncpg pool, applies schema.sql at startup, queries
    config.py
  config.yaml
  schema.sql
  tests/
frontend/
  app/               # (app)/ pages: page.tsx (Live prices), markets, portfolio, health, settings; login; api/[...path] proxy
  components/        # common.tsx (GridTable, Section, Stat, …), gap-chart.tsx, live-provider.tsx (SSE), ui/ (shadcn)
  lib/               # format.ts (toman, price, pct), types.ts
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
git clone <repo-url> hft-crypto && cd hft-crypto && sudo bash deploy.sh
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
- `.env.example`: all settings with safe defaults: DB credentials, ports, API URL, the `LOCAL_EXCHANGES` and `COINS` lists, and `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `SESSION_SECRET`, `SESSION_HOURS`.

## Coding rules
- Each adapter returns the same normalized `Quote` (book) and `Trade` objects. One exchange failing must not stop the others (wrap each fetch, log, continue).
- Respect rate limits. Fetch all tickers in one call where the exchange allows it.
- Unit-test book math, fills, fees and PnL with fixed numbers.
- Never compare or combine data across exchanges (no arbitrage, no lead-lag).
- Format Toman only in the frontend. The backend keeps raw `Decimal` values.
- Paper money only. Never add real order placement or API keys for trading.
