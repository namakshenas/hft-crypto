# CLAUDE.md

## Project
**depocrypt**: a paper **market-making** web app on Iranian (local) crypto exchanges. Every market is **one coin on one local exchange**, run on its own: the app rests a paper bid and ask one price step inside that market's best bid and ask, and earns the gap when both sides fill. It uses **only that market's own data**: its order book, its recent trades and its 1-minute price history, all from that one exchange.

**No arbitrage, no lead-lag, no comparison of any kind between exchanges.** No international exchanges, no USDT/TMN conversion, no fair value, no premium. Never add logic that reads one exchange's data to decide on another.

- **Paper money only.** Never add real order placement or API keys for trading. Spot only: no leverage, no short.
- **Two simulations** (since 15 Dec 2026), each on the pairs of ONE quote currency: **Toman pairs** (`tmn`, the first: `<coin>/Toman`) and **USDT pairs** (`usdt`: `<coin>/USDT` on the same exchanges). Same code and rules, but they share nothing: each is a backend process of its own with its own database, its own paper money and its own fills, in its own currency. **Nothing is read across them and nothing is converted** between Toman and USDT. After the login the user chooses which one to look at. See Simulations below.
- Currency: **Toman (TMN)** in the first simulation, **USDT** in the second, formatted only in the frontend (`lib/format.ts`); the backend keeps raw `Decimal` values. `money()` writes an amount in the currency of the simulation on screen: Toman as whole numbers with thousands separators (`12,345,678`), USDT with three decimals (`1,400.000`; one order is about 17 USDT, a fee 0.034). `price()` keeps the decimals a price really has: Toman up to 2 (Nobitex moves in 0.1-Toman steps, so `14,893.9` is not rounded to `14,894`), USDT 2 to 8 (`45,380.50`, `0.13456`). Never write "Toman" or "TMN" as fixed text on a page: use `ccyName()` / `ccy()`.
- Fetch interval: **10 seconds**.
- Test capital: **100,000,000 Toman per local exchange** (300M with the 3 default locals); the USDT simulation **300 USDT per exchange** (900 with the 3 default locals; the user's choice).
- Keep it simple. No time-series charts and no charting library unless explicitly asked: the UI is live tables, plus one live bar chart on Markets and the score meter on Performance, both plain HTML squares.
- UI language: **English only, left-to-right (LTR)**. Gregorian dates. No RTL, no Persian text.

## Exchanges and coins (defined in `.env`)
Exchange and coin lists are **never hard-coded**. They are read from `.env`:
```
LOCAL_EXCHANGES=nobitex,wallex,tabdeal
COINS=BTC,ETH,XRP,BNB,SOL,TRX,HYPE,DOGE,ADA,LINK,LTC,GRAM
```
- In the Toman simulation all markets are Toman markets (`<COIN>IRT`, Wallex `<COIN>TMN`); in the USDT simulation `<COIN>USDT` (Tabdeal's price history `<COIN>_USDT`, Bitpin `<COIN>_USDT`). The adapter builds the name from the simulation's quote currency (`BaseAdapter.suffix`); both simulations use the same two lists.
- Each exchange name maps to an adapter through a registry (`adapters/__init__.py`). A name in `.env` with no adapter → log a warning and skip it.
- Adding or removing a coin, or an exchange that already has an adapter, must need only a `.env` change and a restart.
- The frontend gets the lists from the backend (`GET /api/meta`), never from its own constants.
- GRAM is the former TON (Toncoin). Some exchanges may still list it as `TON`: `symbol_fallbacks` and per-exchange `symbol_map` in `config.yaml`.
- Not every coin is listed on every exchange. Skip missing pairs; never crash on them.
- `INTERNATIONAL_EXCHANGES` and `QUOTE_STABLECOIN` from older `.env` files are ignored.
- **Bitpin** keeps its adapter and `config.yaml` section but is not in the default list (Dec 2026): its books were almost always narrower than the gap needed, so it never quoted and its 100M only diluted the return. Add `bitpin` to `LOCAL_EXCHANGES` to use it.
- Checked and rejected as replacements: **Saraf** (saraf.app) is a broker with one house price per asset, no public order book and no trade list, so it can't be market-made. **Ramzinex** has public endpoints (`publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs`, `orderbooks/{pair_id}/buys_sells`, `orderbooks/{pair_id}/trades`; prices in Rial) but answers only Iranian IPs, so it couldn't be tested from outside; not added.

## Fees
Each exchange's own fee table for a **basic user** (level 1, no VIP, no volume discount; the user's choice, 15 Dec 2026), as fractions in `config.yaml`: the Toman pairs under `exchanges.<name>.fees`, the USDT pairs under `simulations.usdt.exchanges.<name>.fees` where they differ. A buy and a sell cost the same; maker or taker is what differs.

| Exchange | Pairs | Maker | Taker | Gap needed (2 maker fees + 0.1% edge) |
|---|---|---|---|---|
| Nobitex | Toman | 0.25% | 0.25% | 0.60% |
| Nobitex | USDT | 0.10% | 0.13% | 0.30% |
| Wallex | Toman | 0.25% | 0.30% | 0.60% |
| Wallex | USDT | 0.10% | 0.13% | 0.30% |
| Tabdeal | both | 0.33% | 0.35% | 0.76% |

- Sources: Nobitex and Wallex from screenshots of their fee tables sent by the user (their sites did not answer from outside Iran that day); Tabdeal from `tabdeal.org/commissions`, which also says its fees are the same on Toman and USDT pairs and that its levels count both together (30-day volume in USDT).
- They are the careful end: a real account trading as much as the Toman simulation (about 50,000 USDT a month on each exchange) would move to cheaper levels within weeks (Tabdeal: 0.26% maker above 4,000 USDT, 0.20% above 32,000). The fee does not change with the simulated volume.
- **Bitpin's** (0.20% / 0.25%) are still a placeholder: not in the default list, never verified.
- **Changing a fee needs no reset.** Every stored fill keeps the fee it was charged (`mm_fills.fee_tmn`); a new fee applies to the fills after the restart, and to coin held then (its break-even ask and its mark). Fills before 15 Dec 2026 on the server were charged 0.20% / 0.25%.
- The **replay** uses the fees in `config.yaml` as they are now, so replaying a period from before 15 Dec no longer matches the real run of then (the "checked against the real run" numbers under Replay were made with the fees of then).
- The explanations on Settings that mention a fee (stop loss, memory, prior orders) are computed from the fees in effect, never written as fixed numbers.

## Simulations
- Defined under `simulations:` in `config.yaml` (id → `name`, `quote`); the first one is the default. A simulation's block may **override any key of `config.yaml` for itself** (`paper`, `mm`, `exchanges.<name>`, `tick_offset_seconds`): that is how the USDT one gets its sizes and its request budgets. The keys ending in `_tmn` (`order_size_tmn`, `capital_per_exchange_tmn`, `min_buy_tmn`, …) are amounts **in the simulation's own currency**; the names are from when there was one simulation, and the same goes for the `_tmn` columns of `mm_fills` and `equity_snapshots`.
- **One backend process per simulation**: `SIMULATION=<id>` in its environment (`Settings.simulation`, `quote_ccy`, `currency`). Unknown id = the process refuses to start. Without the variable: the first simulation, so tests, the replay and an old `.env` behave as before.
- **Its own database**: the first uses `POSTGRES_DB` as always; any other uses `POSTGRES_DB_<id>` (`arb_usdt`), created by that backend at its first start (`Database.create_database`), with the same `schema.sql`. **A deploy, a restart or a reset of one simulation never touches the other's data.** Reset simulation (Portfolio) resets only the one on screen, and says which.
- USDT sizes (`simulations.usdt`): capital **300** per exchange (the user's choice), order and inventory cap **17** (the Toman order size at about 291,000 Toman a USDT), minimum buy **10** (the user's choice, 15 Dec 2026; the Toman one would be 1.7). With 10 of 17, a bid fills only when the new trades at or under it add up to 10 USDT in one tick (the median Wallex GRAM/USDT trade was 1.9 USDT that day), and only a holding under 7 USDT is topped up. It also has its own fees for Nobitex and Wallex, which charge less on USDT pairs (see Fees). Everything not overridden (rules, levels) is the same.
- Amounts that were written "under one Toman" in the engine use `Settings.money_unit` (order size ÷ 5,000,000: exactly 1 in the Toman simulation), so they also work for a 17-USDT order. Write any new absolute amount that way, never as a bare number.
- Frontend: the cookie `sim` (not a secret, it only routes) names the simulation the browser looks at. The `/api` proxy (`app/api/[...path]/route.ts`, `lib/sim.ts`) sends every call to that simulation's backend: `BACKEND_URL` for the first, `BACKEND_URL_<ID>` for the others; `/api/auth/*` always goes to the first, and its session cookie is valid on all of them (same `SESSION_SECRET`, which must therefore be set). The request header `x-simulation` picks one for a single call (the picker reads both). A cookie naming a simulation this server does not run gets 409 and the browser goes back to the picker.
- **`/select`** (`app/select/page.tsx`), shown **after every login** and from the switch beside the title in the header (`Toman pairs ⇄`; on phones the currency code): one card per simulation with its live equity, realized PnL, coin held, fills and markets quoting, and "Open …". A simulation whose backend does not answer is shown as "Not running" and can't be opened; the other one is not affected. Choosing sets the cookie and loads the app from the start (a full page load, so no state of the other simulation survives). Logging out forgets the choice.
- Adding a third simulation: a block in `config.yaml`, a backend service with `SIMULATION=<id>` in `docker-compose.prod.yml` (and in `run.sh`), `BACKEND_URL_<ID>` for the frontend, and request budgets that fit beside the others.
- **Checked before building it** (15 Dec 2026, 14:50–14:56 local, all 12 coins on the three exchanges, 4 book snapshots, trade lists, price history): USDT books are deep (selling one 17-USDT order straight back costs 0.00–0.20%) but **narrower and quieter than the Toman ones**. Market-snapshots whose gap pays the 0.5% needed: Nobitex 0 of 48 (Toman 0), Wallex 10 of 48 (Toman 16), Tabdeal 0 of 48 (Toman 15); markets with ≥ 0.5 trades a minute: 8 / 1 / 1 of 12 (Toman 10 / 4 / 7); lively markets: 1 / 1 / 0 (Toman 4 / 2 / 6). The only USDT markets with a wide enough gap (Wallex ADA, LINK, LTC, GRAM) traded 0.0–0.4 times a minute. So expect the USDT simulation to trade little under these rules; it is there to measure that over days instead of five minutes. **That count used the placeholder fees (0.5% needed everywhere).** The same snapshots at the real gap needed (see Fees): USDT pairs Nobitex 5 of 48 (0.30%), Wallex 29 of 48 (0.30%), Tabdeal 0 of 48 (0.76%); Toman pairs Nobitex 0 of 48 (0.60%), Wallex 12 of 48 (0.60%), Tabdeal 0 of 48 (0.76%). So with the real fees the USDT books pay more often than the Toman ones, but the wide Wallex USDT markets were still the quiet ones (1 of 12 with ≥ 0.5 trades a minute), and Tabdeal, the best earner under the placeholder fees, rarely has a gap of 0.76%.

## Stack
- Backend: Python 3.12, asyncio, `httpx`, FastAPI. Packages managed with **uv** (never pip): dependencies in `backend/pyproject.toml`, exact versions in `backend/uv.lock` (commit it). Add a package with `cd backend && uv add <pkg>` (`uv add --dev` for test tools).
- Exchanges: one small adapter per local exchange (public REST endpoints: order book + recent trades + 1-minute price history; no API keys). Each returns the same normalized `Quote` (book) and `Trade` objects.
- DB: PostgreSQL + TimescaleDB, accessed with `asyncpg` and plain SQL (no ORM).
- Live updates: Server-Sent Events (SSE) from FastAPI.
- Frontend: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui.
- Run: Docker Compose (`db`, `backend`, `frontend`). Dev via `run.sh`, production via `deploy.sh` on Ubuntu 22.04.

## Market data rules (important)
1. **Always use bid/ask and the book levels, never last price**, for every price we quote, fill, mark or sell at. Selling at market walks the bids. Trade prices are read only as signals (who started a trade; how much the price moves: rules 5 and 6).
2. **Nobitex quotes Toman markets in Rial. Divide by 10** (books and trades). Its USDT markets are in USDT: nothing is divided (`NobitexAdapter.divisor`). Verify units for every exchange in its adapter.
3. Book depth: `mm.depth_levels` (default **20**) levels per side.
4. Drop any book older than `stale_threshold_seconds` (15) or from a closed market.
5. Recent trades (per market, public endpoints):
   - Nobitex `/v2/trades/{SYM}IRT` (last 20, Rial), Wallex `/v1/trades?symbol={SYM}TMN`, Bitpin `/api/v1/mth/matches/{SYM}_IRT/`, Tabdeal `/r/api/v1/trades?symbol={SYM}IRT&limit=100`.
   - A trade is identified by its **key** (exchange trade id, or time+price+qty with a `#n` suffix for identical twins), never by timestamp: exchange clocks differ from ours.
6. 1-minute price history (per market, public chart endpoints; `fetch_closes` in the adapters; only the closes are used, and only their % changes, so Nobitex's Rial needs no dividing):
   - Nobitex `/market/udf/history?symbol={SYM}IRT&resolution=1&from&to` and Wallex `/v1/udf/history?symbol={SYM}TMN&resolution=1&from&to` (TradingView UDF: `{"s": "ok", "t": [...], "c": [...]}`, `"no_data"` = empty), Tabdeal `/r/plots/history/?symbol={SYM}_IRT&resolution=1&from&to` (`{"data": [{"time", "close", …}]}`; its chart's own data, not in its API docs). Bitpin's adapter has none (`has_history = False`).
   - Used only by the lively-market check (below). Nothing is stored.
7. Use `Decimal` in Python and `NUMERIC` in Postgres. Never floats for money.

## Rate limits (don't get the IP banned)
- **Both simulations call the exchanges from the same IP**, as two processes that don't know each other's count, so an exchange's limit is split between them in `config.yaml`: the Toman simulation keeps the budgets it had, the USDT one gets what is left (`simulations.usdt.exchanges`). Nobitex trades: 36 + **12** of 60 (80%; the USDT simulation quotes **1** Nobitex market). Wallex (600/min allowed): about 72 + 48. Tabdeal (no limit stated): about 114 + at most **72**, because there the USDT simulation has an overall cap (`max_requests_per_minute: 72`) for books, trades and price history together: each tick the quoted / held markets' books first, then the books fetched longest ago, with room kept for the trades and price-history calls (`TabdealAdapter.fetch`, as Bitpin does; without a cap, as in the Toman simulation, every book every tick). Bitpin (not in the default list) has no room for two: its USDT budget is 6/min, which means not quoted. The USDT simulation's ticks start **5 s** after the Toman one's (`tick_offset_seconds`), so their calls don't land together. When changing a budget, add up both simulations.
- Every request sends `User-Agent: TraderBot/paper-market-maker-1.0 (read-only public market data)`.
- Per exchange: `request_interval_seconds` (spacing), `max_requests_per_minute` (overall cap), `trade_requests_per_minute` (recent-trades calls; Nobitex allows 60/min on trades, we use 36), `history_requests_per_minute` (1-minute price-history calls, default **6** = one market per tick; Nobitex documents 60/min for it, Wallex and Tabdeal state no number; 0 = no calls, and the lively-market check is then not applied on that exchange).
- Budgets are counted over a rolling 55 s (a minute minus half a tick, so the tick a minute ago has left it) and capped per tick at `rpm × fetch_interval / 60`; the trades budget is also capped by what is left of the overall cap. Worst case 7 ticks fall in one wall-clock minute = 7/6 of the setting: Nobitex trades 42 of 60 allowed (Bitpin, when enabled, 56 of ~60). Keep each setting at most ~85% of the exchange's limit.
- Fetch all books in one call where the exchange allows it. Bitpin has no all-tickers call: books are fetched per coin, stalest first, within its budget; markets that are quoted or hold coin go first, and `reserve` requests are left for their trades calls.
- HTTP 429: honour `Retry-After` (or Nobitex's JSON `backOff`). Retry once only if the wait is ≤ 3 s; otherwise raise `RateLimited` and send **nothing** to that exchange until the back-off has passed.
- Trades calls per tick, per exchange, most needed first: markets with quotes out or coin held, then the best new candidates (up to the free quoting slots), then **one** market whose activity is unknown or oldest (so every market gets measured in turn). Only markets whose book gap is already wide enough are measured, so an exchange whose books are all too narrow (often Bitpin) makes no trades calls at all. Markets in their re-entry cooldown, switched off by their own record or with a still price are neither candidates nor scanned.
- Price-history calls per tick, per exchange: the markets whose book alone would allow a bid (gap, memory, proven markets) and that are not in their cooldown, never measured first, then the measure made longest ago; a market is measured again after 60 s at the earliest (12 such markets = each about every 2 minutes).
- One exchange failing must not stop the others (wrap each fetch, log, continue).

## Market making (`mm.py`)
Evaluated every tick, per market. All numbers are defaults in `config.yaml` (`mm:` section).

**Quote prices.** `step` = the book's smallest price increment (10^lowest decimal exponent among its prices). Our bid = best bid + step, our ask = best ask − step, so no queue sits ahead of us. `captured_pct = (our ask − our bid) / mid × 100`.

**A market is eligible** (may get a bid) when ALL are true:
1. Its book is fresh and there is room inside it (our bid < our ask).
2. `captured_pct ≥ 2 × maker fee × 100 + edge`, where the edge is `min_edge_pct` (default **0.1%**; with the fees in effect: ≥ 0.6% on Nobitex and Wallex Toman pairs, 0.3% on their USDT pairs, 0.76% on Tabdeal; see Fees) or more on an exchange after forced exits (**adaptive edge**, below).
3. Its own gap `spread_pct ≤ max_spread_pct` (default **3%**; wider = dead market).
4. Its activity ≥ `min_trades_per_minute` (default **0.5**), measured from its own recent trades over `activity_window_minutes` (default **10**; when the list has ≥ 20 trades and doesn't reach back that far, over the span it covers).
5. **Off since 12 Dec 2026** (`min_buyer_share_pct: 0`; it was 40%; the replay did better without it, see Known weak points). With a value above 0: buyers started ≥ `min_buyer_share_pct` of those trades. Our ask is filled by buyers: where sellers dominate, the bid fills and the ask doesn't. Each trade's side comes from the market's own prices (the **tick rule**, `buyer_seller_counts`): above the previous trade's price = a buyer lifted an ask, below it = a seller hit a bid, same price = same side as before; trades before the first price change are judged by the market's own mid (at the mid, or without a book: not counted). Fewer than 4 trades with a known side say nothing: the rule doesn't block then.

6. With a bad **memory** (below): `captured_pct ≥` the gap above `+ learning_weight × its average loss`.
7. **Depth check**: its bid side is not too thin. Selling one order (`order_size_tmn`) straight back into the current bids, walking them as the mark and the stop loss do, must bring an average price at most `max_exit_drop_pct` (default **0.5%**; 0 = off) below our bid (`exit_drop_pct` in `Eval` and the markets view; status `bid side too thin: …`). Normal books drop 0.00–0.25% for one order (measured live on all 36 markets, 9 Dec 2026), so it only stops genuinely thin books; it frees the quoting slot and never stops the ask.
8. **Proven markets** (below, under Memory): its own record has not switched it off.
9. **Lively markets**: its own price has been moving. `price_move_pct` = the root mean square of the % changes between the closes of its finished 1-minute candles over the last `price_move_window_minutes` (default **60**; a minute without a candle counts as no change), from the exchange's own price history of that market. It must be at least `min_price_move_pct` (**0.20** since 12 Dec 2026, the user's choice to trade more in quiet hours; it was 0.25, which the replay rated a little higher, see Known weak points; 0 = off).
   - Why it works: a price that jumps back and forth means trades on both sides, so after our bid fills our ask fills too; a still price with a wide gap means the bid fills and then nothing happens until the timeout.
   - Status `still price: it moved 0.12% a minute over the last 60 min (needs 0.20%)`; **Price move** column on Markets (red under the minimum). It frees the quoting slot, spends no trades call on the market, and never stops the ask.
   - Kept on `Market` (`move_pct`, `move_at`, `move_error`), not stored: after a restart every market is measured again within a couple of minutes. A measure older than 10 minutes is forgotten. **Not measured = no bid** (status `price movement not measured yet`, with the last error): if an exchange's history endpoint stops answering, that exchange stops buying, and Health shows the errors.
   - Applied only on exchanges whose adapter has the price history and a budget for it (`engine.history_exchanges`); elsewhere (Bitpin) the rule is skipped.
   - Why: on the 691 round trips of 8–11 Dec, split in four by this number at the buy: quietest quarter −1.34M (36% forced, average win 0.19%), then −0.41M, +0.44M, liveliest +1.70M (17% forced, average win 0.48%); the quietest lost and the liveliest won in each of the four periods, and inside a market its livelier half did better in 19 of 23 markets. Buying only at ≥ 0.25: +2.25M instead of +0.39M (363 of 691 trips; chosen on the first two periods, the last two gave +0.14M instead of −0.83M). All 691 buys had already passed the activity and buyer-share rules, so it is not the same thing: among busy markets the still ones made +0.05M and the lively ones +1.11M.

**Ranking:** `score = (captured_pct − 2 × maker% + learning_weight × memory) × trades per minute`. Per exchange, the best `max_quoted_markets` **among the markets that can quote this tick** (trades fetched, not in cooldown) get a bid, so a market that missed its trades call doesn't hold a slot empty (`exchanges.<name>.max_quoted_markets`: Nobitex, Wallex, Tabdeal **4**, Bitpin **2**; else the `mm.max_quoted_markets` default **3**). Each quoted market needs a trades call every tick, so this is capped by the trades budget.

**The bid.** `order_size_tmn` (default **5,000,000**) Toman of coin, capped by `max_inventory_tmn` (default **5,000,000** = **one order per market**: a market that holds its order is not bought again until it is sold; a small partial fill is topped up to one order; no bid when less than half an order fits) and by the exchange's free Toman. **No buy smaller than `min_buy_tmn`** (default **500,000**; at most the order size; 0 = off): no bid for less (a top-up included), and a bid fills from trades only when they add up to at least that much (see Fills); selling is never held back by it. Every bid placed **reserves** its Toman (plus maker fee) from the exchange's cash for that tick, so bids filling together can never overdraw it. No bid when:
- (**off since 12 Dec 2026**: `imbalance_pull: 0` = off; it was 0.6; see Known weak points) the book is sellers heavy: `imbalance = (bid qty − ask qty) / (bid qty + ask qty)` over the top `imbalance_levels` (default **5**) is ≤ −`imbalance_pull`;
- the market is past its hold limit or in its re-entry cooldown (both below).

**The ask.** Any market holding coin gets an ask for everything held (one order size when holding more than 1.5 orders), eligible or not: at our ask, or joining the best ask when there's no room inside. **It is never pulled**, also not when buyers are heavy: coin held is the risk, and every sale at or above break-even ends it. Inside the hold limit and above the soft stop it is **never below break-even**: `(cost + buy fees) / (qty × (1 − maker fee))`, rounded up to the step.

**Fills (each tick, before re-quoting):**
- A quote is placed only on a market whose trades were fetched this tick (`synced`); the next fetch then tells which trades came after it. The first fetch of a market is only a baseline (never fills).
- A resting bid at P fills from **new** trades (keys not seen before) at price ≤ P, up to their total quantity, but only when that is worth at least `min_buy_tmn` (smaller trades buy nothing); it fills in full if the book now shows an ask ≤ P (traded through). Asks mirror this (≥ P, or a bid ≥ P), never more than held.
- Maker fee at the quote's own price. Then every quote is cancelled and placed again from the current book.

**Inventory risk**, in three steps (times counted from when the market went from nothing to holding):
1. Held ≥ `inventory_max_hold_minutes` (default **30**, the **hold limit**): no new bid, and the ask follows the best ask − step **even below break-even**. A fill of such an ask is a **maker** fill with reason `timeout`: it saves crossing the gap and the taker fee. An ask that still pays stays an ordinary `quote`.
2. Held ≥ `inventory_hard_exit_minutes` (default **60**, the **hard limit**; never less than the hold limit, equal = no maker phase): sell all at market, **taker** fee, reason `timeout`.
3. Any time, by the unrealized loss in % of the coin's cost (it counts the buy fee and a market exit's taker fee: 0.50–0.68% on Toman pairs, 0.23% on Nobitex and Wallex USDT pairs, so 2% is reached after a price drop of ~1.3–1.8%):
   - **Soft stop**, loss ≥ `stop_loss_pct` (default **2%**): **nothing is sold at market**. While the loss is that large the market gets no new bid and its ask follows the best ask − step **even below break-even**; a fill of such an ask is a **maker** fill with reason `stop_loss`. An ask that still pays stays an ordinary `quote`, and when the loss shrinks under the soft stop the ask goes back to break-even.
   - **Hard stop**, loss ≥ `hard_stop_loss_pct` (default **4%**; never less than the soft stop, equal = no soft phase: a market sale at `stop_loss_pct`, as before 10 Dec): sell all at market, **taker** fee, reason `stop_loss`. It is the protection against a real crash.
   - **Both are confirmed**: the loss must be there on `stop_loss_confirm_ticks` (default **2**; 1 = at once) ticks in a row with a fresh book (`Market.stop_ticks` / `hard_ticks`; a tick above the level resets its count, a stale book neither counts nor resets). From the first tick at the soft stop there is no new bid (status `at the soft stop, tick 1 of 2`, then `soft stop: ask below break-even …`). The hard limit never waits. The counts are not stored: after a restart they start at 0.
   - Why soft: the 20 full-size market sales at the 2% stop on 8–10 Dec went through 1.65% under our buy price (median) while the last trade was 1.11% under it (in 5 the last trade was still at or above our buy price: the bids had emptied, the price had not fallen); an hour later the price was above our sale price in 18 of 20, and it had reached break-even before the hard limit in 11. Measured on 1-minute last-trade prices from the exchanges' public history, not on order books.

A market sale walks the bids. No decision on a stale book.

**Adaptive edge** (the strategy adjusting one of its own rules; `edge_pct(exchange)`). The edge is not fixed: **per exchange** it rises to what would have paid for that exchange's own recent forced exits, `edge = losses of its forced exits ÷ (Toman brought in by its ordinary ask sales + adaptive_edge_prior_orders × order_size_tmn) × 100`, never below `min_edge_pct` and never above `adaptive_edge_max_pct` (default **0.3%**; at or below `min_edge_pct` = off).
- A forced exit = a sell whose reason is not `quote`; only a loss counts (`−realized`). An ordinary sale = a sell with reason `quote` (its notional).
- Losses and sales both halve every `adaptive_edge_half_life_hours` (default **2**; 0 = never) while the prior orders (default **10** = 50M Toman) stay, so with no new forced exits the edge falls back to `min_edge_pct`. With defaults and no sales: one market exit (≈ −40,000) → 0.08% (no change), three → 0.24%, one stop loss (≈ −125,000) → 0.25%.
- A higher edge holds back **every** market of that exchange whose gap is under `2 fees + edge` (status `… (edge here is 0.24% after recent forced exits)`); other exchanges are untouched (nothing is compared between them). It adds to a market's bad memory: `required_pct = 2 fees + edge + learning_weight × its average loss`.
- State per exchange (`edge_loss`, `edge_sold`, `edge_at`), faded at the start of every tick (`_fade_all`, also before the tick's trades calls, so a restart after hours starts right), rebuilt by replaying `mm_fills`, cleared by a reset. The edge in effect is in the snapshot (`portfolio.exchanges.<name>.edge_pct`).

**Memory (learning).** Every market learns from **its own** finished round trips only (nothing is shared between markets or exchanges). Its memory is their average result in % of the Toman bought (a win at the minimum gap ≈ +0.1, a market exit ≈ −0.8):
- **Balanced by two numbers.** A round trip's weight halves every `learning_half_life_hours` (default **24**; 0 = never forgets), so old results fade and a market pushed out by its losses is tried again. `learning_prior_trips` (default **5**) imaginary round trips at 0 are mixed in, so a market with little history stays near neutral: `memory = faded sum of results ÷ (faded number of trips + prior trips)`.
- **Effect.** `learning_weight` (default **0.25**; 0 = off) × memory is added to the market's edge: a negative memory raises the gap that market needs (`required_pct`, so the Markets bars and "captured / needed" show it; status `memory: …`), a positive one only lifts its ranking. **A good memory never lowers the gap needed**: the gap must still pay the fees. The quoting slots are rarely full, so the ranking alone would change almost nothing; the raised gap is what acts.
- **Proven markets** (`switched_off(m)`; `off` in `Eval` and the markets view). Once a market has `proven_min_trips` (default **3**; 0 = off) round trips in its memory, it gets a new bid only while its memory is **above** `proven_min_memory_pct` (default **0**: its remembered round trips earned more than they lost). Otherwise it is switched off: status `switched off: its round trips averaged −0.07% …`, "off" beside its Memory value on Markets, no trades calls spent on it; coin it holds is still sold.
  - The count is the **faded** one (`mem_trips`), not a plain count: three trips from an hour ago count as 2.9, so in practice a market is judged from its fourth recent trip. That fading is also the second chance: a switched-off market makes no new trips, its count drops under `proven_min_trips` and it is tried again (24 h half-life: 6 remembered trips → a day, 21 → almost three days; never, with a half-life of 0).
  - Why: on the 645 round trips of 8–11 Dec, buys in markets with ≥ 3 remembered trips and a clearly positive memory made +1.36M (15% forced), all other buys −0.95M. Replaying the rule (skipped trips add nothing to the memory) turned +0.41M into +0.94M (period A +0.85M instead of +1.12M, B +0.57M instead of +0.11M, C −0.47M instead of −0.81M); every variant tried (2 / 3 / 5 trips, above −0.05 / 0 / 0.02 / 0.05) beat the run as it was. With the stored fills of 11 Dec 11:47 it switches off 12 of the 34 traded markets (6 of them on Wallex) and keeps 10 proven ones.
- Kept on `Market` (`mem_sum`, `mem_trips`, `mem_at`, and `trip_bought` / `trip_realized` for the open trip), faded every tick, rebuilt by replaying `mm_fills` at startup, cleared by a reset. With defaults: one forced exit → gap needed ≈ 0.53% instead of 0.50%, three in a row ≈ 0.58%.
- It learns slowly (a market finishes a few round trips a day) and it learns the paper model, not the real market.

**Re-entry cooldown:** after a forced exit (any fill whose reason is not `quote`) that market gets no new bid for `reentry_cooldown_minutes` (default **10**; 0 = off), so a falling market isn't bought straight back. Rebuilt from the stored fills at startup.

Each fill is recorded in `mm_fills` with its `liquidity` (maker / taker) and `reason`: `quote`; `timeout` + maker = sold by our ask below break-even; `timeout` + taker = sold at market at the hard limit; `stop_loss` + maker = sold by our ask below break-even at the soft stop; `stop_loss` + taker = sold at market at the hard stop.

**Limits of the paper model** (results are an estimate, not a promise):
- No queue and no competition: we assume nobody else sits at our price or steps in front of it. Where our ask joins a level that already holds orders (no room inside, or held at break-even on an existing level), those would really be filled first.
- Trades printed between our trades call and the moment the quote is placed (≤ ~1–2 s of the 10 s) can fill it: a slightly optimistic bias. Exchange clocks are too far off ours to filter by timestamp.
- Our quotes don't change the market (the real seller might have stopped at our size).
- A market exit beyond the known book levels is priced at the deepest level seen (optimistic for very thin books).
- Buyer / seller sides are an estimate (the tick rule reads prices, not the exchange's own side flag).
- Coin left in a market whose coin or exchange was removed from `.env` is restored but never quoted or sold until it is added back.

**Where the money is made and lost.** A round trip closed by our ask inside the hold limit and above the soft stop never loses (break-even floor); the losses are the forced exits (a sale below break-even after the hold limit or at the soft stop, and the market sales). At the minimum gap a winning round trip earns `min_edge_pct` of one order (~5,000 Toman) while a market exit costs ~40,000, so the strategy only pays where the ask really fills. The risk is adverse selection (a falling market fills the bid and leaves us holding); fees are the biggest lever.

First night on the server (7–8 Dec 2026, 12 h, 619 fills, under the rules before one order per market / the maker exit / the buyer share): −1.05M Toman on 400M (4 exchanges then, Bitpin included). 107 round trips closed by our ask: +1.42M. 53 forced exits: −2.48M (50 timeouts at −39,500 each: the price was only 0.17% under cost at the median, the rest was crossing the gap + taker fee). Round trips with two or more buys lost 934k, with one buy 125k. Wallex lost 1.15M with 55% of the bought Toman force-sold; Tabdeal earned 0.31M (18% forced). About 3–6 of the 48 markets are eligible at a time (Bitpin's books are mostly narrower than the gap needed). Judge any rule change on the Performance page after at least a full day.

Third stretch (9 Dec 20:24 – 10 Dec 12:17 local, 16 h, same run; depth check and stop-loss confirmation deployed during it): only **+0.11M**. 125 trips closed by our ask +1.53M, 20 timeouts −0.28M, 11 stop losses −1.14M (avg −104,048), 8 of them between 22:32 and 23:52 on 9 Dec on all three exchanges and seven coins: a market-wide fall of ~2%. A win earns ~0.25% of an order and a stop loss cost ~2.1%: one stop loss = nine wins. Whole run to then (47.5 h): +1.22M, 505 round trips, profit factor 1.34.

Second run (8 Dec 12:52 – 9 Dec 20:24 local, 31.5 h, 1,073 fills, 300M on 3 exchanges; one order per market, maker exit and buyer share live from the start, memory from ~3 h in, minimum buy for the last ~6 h): **+1.13M Toman** realized (≈ +0.29% of the capital a day), 350 round trips, 81% won, profit factor 1.53, fees 5.21M (82% of the PnL before fees). 279 trips closed by our ask: +3.17M (avg +11,354). Timeouts sold by our ask: 49, −0.80M (avg −16,387, against −39,500 for the first night's market exits); timeouts at market: 10, −0.20M; stop losses: 12, −1.04M (avg −86,581; 10 on Wallex). Nobitex +0.84M (14% forced), Tabdeal +0.47M (16%), Wallex −0.18M (32%). The three GRAM markets made +0.74M of it; 19 of 32 traded markets were profitable. 16:00–20:00 local was the busiest and the only clearly losing window.

**Known weak points** (not rules; decide with data before adding one):
- **The lively-market check is a replay result, fitted in hindsight.** The first level, 0.25 (now 0.20), came from 3.5 days (every level from 0.15 to 0.35 beat the run, 60 min better than 30 or 120). It halves the number of buys (markets are lively 12% of the time on Nobitex, 19% on Wallex, 45% on Tabdeal), so proven markets judges each market more slowly. It does not stop stop losses (10 of 30 were in the liveliest quarter). Part of it may be the same as asking for a wider gap (lively markets also had bigger wins); the fills don't hold the gap at the buy, so that could not be separated. Compare the forced-exit share on Performance after a full day.
- **Rules are added, never removed: now they can be tested.** Most rules are guesses at one question: after the bid fills, will the ask fill too? The replay (see Running) switches each one off over the stored books and trades. First result, 72 h (8 Dec 12:13 – 11 Dec 12:37), today's rules from a clean start: +1.69M (281 round trips, 22% forced). What each rule was worth there (result with all rules minus result without it): soft stop +0.77M, lively markets +0.59M, adaptive edge +0.35M (it was thought the first candidate to go: wrong), re-entry cooldown +0.26M, minimum buy +0.20M, stop confirmation +0.11M, activity minimum −0.09M, memory −0.15M, proven markets −0.29M, **imbalance −0.58M, buyer share −0.60M**. Only the gap rule and nothing else: −5.43M.
  - **Buyer share and imbalance cost money in the replay, so both were switched off on 12 Dec 2026** (`min_buyer_share_pct: 0`, `imbalance_pull: 0`; the numbers above are from before, with both on). Both off together: +3.21M (469 trips, 20% forced, 0.158% on the Toman bought against 0.140%), better in each of the three days (+1.41M / +1.52M / +0.26M against +0.66M / +1.05M / −0.02M), and in the 21 hours after them, which chose nothing (11 Dec 12:40 – 12 Dec 10:08, restored state): +0.27M against +0.08M. Both rules stop the bid when sellers dominate, which is when a bid fills: the paper model then sells the coin on at our ask. Caution: a sellers-heavy book is also where a real ask would have the most competition, and the paper model has none; and the buys rise by two thirds (2,027M Toman bought in 72 h against 1,207M), so a falling market costs more. Judge it live: the forced-exit share on Performance should stay near 20%; to go back, set 40 and 0.6.
  - **With both off (the settings since 12 Dec), the same 72 h again**: +3.21M, and what each remaining rule is worth: soft stop +1.46M, lively markets +0.51M, stop confirmation +0.50M, activity minimum +0.28M, proven markets +0.27M, re-entry cooldown +0.10M, adaptive edge +0.07M, memory −0.01M, minimum buy −0.22M. A rule's worth depends on the others: proven markets was −0.29M before and is +0.27M now, the adaptive edge fell from +0.35M to +0.07M. Only the soft stop and lively markets were clearly worth keeping both times; memory does nothing measurable either way.
  - **The lively level, replayed** (same 72 h, buyer share and imbalance off): 0.30 → +2.21M (300 trips), **0.25 → +3.21M** (469), 0.225 → +2.81M, **0.20 → +2.87M** (559 trips, 21% forced, 0.119% on the Toman bought against 0.158%), 0.175 → +2.74M, 0.15 → +2.98M. And 11 Dec 12:40–22:00 (restored state): 0.25 → +0.21M (33 trips, 18% forced), 0.20 → +0.18M (46 trips, 28% forced). So 0.25 is the best level in both, but it stands alone between lower neighbours: it was chosen on these days, and anything from 0.15 to 0.25 gives 2.7–3.2M. A lower level buys more (0.20: +19% Toman) at a lower return on each Toman. **Set to 0.20 on 12 Dec 2026** after the longest stretch without a buy (2.3 h, 13:40–16:00: narrow books and still prices): more activity for a slightly lower replayed result. Compare the forced-exit share on Performance after a full day; 0.25 is the way back.
  - Not replayable: the depth check (one book level stored).
- **Proven markets is a replay result, not a live one.** The replay assumes the trips it keeps would have gone the same way. In a falling market even proven markets lose (period C: 48 such trips, −0.18M), so it cuts losses there but does not stop them; and it can switch off most markets at once, leaving little to trade until they fade back.
- **The strategy follows the market.** Median price change of the markets and result: 8–9 Dec +0.95% → +849k a day; 9–10 Dec −1.90% → +159k a day; 10–11 Dec −3.17% → −825k a day (asks filled 3.8 times an hour instead of 8–9, timeouts cost −27,700 instead of −16,000). It only ever holds coin, so it earns in flat or rising markets and gives it back in falling ones. Tested without finding a signal: the market's own price change over the 2–24 h before a buy, and the exchange's forced exits in the 2 h before it (the premise of the adaptive edge). 16:00–20:00 local lost on all three days (−0.46M): too few days to act on.
- **Wallex lost in every period** (−0.19M, −0.20M, −0.41M; 34% forced against 18–20%), but not as a whole: Wallex SOL +0.46M and TRX +0.15M, its other nine markets −1.41M. Left to the proven-markets rule.
- **The soft stop is unproven.** First day (10–11 Dec): 5 soft-stop sales averaged −86,258 (old market sales −104,048), one position fell through to the hard stop (−234,261): about even. It rests on 20 stop losses and on last-trade prices (above). In a real fall it loses more than the old 2% market sale did: up to the hard stop (4% ≈ −200,000 on one order). Compare "soft stop: sold by our ask" and "stop loss: sold at market" on the Performance page with the old stop losses (23 of them, average −94,935) after a full day. Setting `hard_stop_loss_pct` equal to `stop_loss_pct` brings the old behaviour back.
- **Tested and rejected: a falling-price guard** (no bid while the market's own price has fallen X% over the last N minutes). On the 505 round trips of 8–10 Dec, losing buys did not look different beforehand (median fall in the 15 min before the buy: 0.27% for stop-loss trips, 0.34% for winners): a bid fills when the price comes down to it, so winners are bought on a dip too. Of 50 settings (5–60 min, 0.3–1.5%), every "fall from the window's high" one lost (−0.1M to −1.2M); 15 min / 0.5% blocked 8 of 23 stop losses (+0.77M) and 156 of 402 winners (−2.08M).
- Topped-up orders earn nothing: 8–9 Dec, round trips with one buy made +1.13M, the 59 with two or more buys +697 in total (37% forced).
- A market that holds coin but is no longer eligible doesn't use a quoting slot, so an exchange can end up holding one order in every market (12 × 5M = 60M of its 100M) when all of them fall together. First-night peak: 5 markets at once on Wallex.
- **Every result in this file dated before 15 Dec 2026 was made with placeholder fees** (0.20% maker, 0.25% taker everywhere), lower than a basic account really pays on Toman pairs (see Fees). The same 72 h (8 Dec 12:13 – 11 Dec 12:37, today's rules, clean start) replayed with the real fees: **+0.66M** (243 round trips, 27% forced, profit factor 1.25, 0.061% on the Toman bought; days +0.52M / +0.51M / −0.36M) against +2.87M (559 trips, 21% forced) with the placeholders. Fewer buys (74% of the market-minutes had a gap too narrow, Tabdeal needs 0.76%), and every forced exit costs more. The numbers that weigh the rules against each other (what each rule was worth, the lively level) were not replayed again with the real fees.

### Accounting and real-time PnL
Recalculated on every tick and pushed over SSE (a snapshot, plus a `fill` event per fill).
- Cash per exchange starts at `capital_per_exchange_tmn` (default **100M**; 0 falls back to `starting_capital_tmn` + `capital_split`).
- Buy: cash −= notional + fee; inventory qty, cost (without fees) and buy fees grow.
- Sell: `realized = notional − cost share − sell fee − buy-fee share`; cash += notional − fee.
- **Unrealized** per market = mark value − cost − buy fees, where mark value = average price walking the bids for the qty held × qty × (1 − taker fee).
- **Equity** = cash + mark values (at cost when never marked).
- If a market's book is stale, keep its last mark price and mark it "stale" in the UI; a fill in the meantime revalues the quantity now held at that price.
- State (cash, inventory, totals) is rebuilt at startup by replaying `mm_fills` in order. Quotes are not persisted: after a restart each market starts with a baseline trades fetch.
- Fee check at startup: log each exchange's round-trip maker fee and the gap needed.

## Config (`backend/config.yaml`)
Everything except the exchange and coin lists: `simulations:` (see Simulations; a block there overrides the rest of the file for that simulation); fetch interval, stale threshold, HTTP timeout, market-status refresh, `symbol_fallbacks`; `paper:` (capital); `mm:` (the numbers above); `exchanges.<name>:` fees `maker` / `taker` (see Fees), `symbol_map`, the request budgets (`trade_requests_per_minute`, `history_requests_per_minute`, `max_requests_per_minute`), optional `max_quoted_markets`.

## Database (TimescaleDB)
One database per simulation (the first: `POSTGRES_DB`; the USDT one: `POSTGRES_DB_usdt`, created by its backend at its first start), each with the same tables. Schema in one `backend/schema.sql`, applied by each backend to its own database at every startup with `CREATE ... IF NOT EXISTS` (idempotent; there is no separate migration step). A later change to an existing table is added there as a safe `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` (a structural replacement uses a guarded one-time `DO` block that keeps the old data). Never `DROP` a table holding history.
- `quotes` (hypertable, compressed after 1 day, kept 7 days): `ts, exchange, symbol, quote_ccy, bid, ask, bid_qty, ask_qty, exchange_ts, imbalance`
- `market_trades` (hypertable, 30-day retention): `ts, received_at, exchange, symbol, price, qty, trade_key` (new trades only)
- `mm_fills`: `id, ts, exchange, symbol, side, price, qty, notional_tmn, fee_tmn, liquidity, reason, realized_tmn, inv_qty_after, inv_cost_after`
- `equity_snapshots` (hypertable): `ts, equity_tmn, realized_tmn, unrealized_tmn, fees_tmn, used_margin_tmn` (= coin held at cost), written every tick.
- Old strategy tables (`opportunities`, `signals`, `positions`, `positions_hedged`) are no longer created; a database upgraded from the arbitrage / follower versions keeps them untouched. Nothing reads or writes them.

## Frontend (minimal)
All pages sit behind the login and the simulation picker (`/select`, see Simulations), and show the simulation the user chose, in its own currency. Built with shadcn components (Table, Card, Badge, Tabs, Select, Sonner). The explanation of a page or card sits in a small (i) **info tip** next to its title (`PageTitle info=…`, `Section description=…`; `InfoTip` in `components/info-tip.tsx`, a Radix popover: opens on hover with a mouse, on tap on phones, from the keyboard), never as a paragraph under it:
1. **Live prices** → **Order books**: coin × local exchange grid (a `GridTable`, see Table lines; sticky Coin column): per exchange best bid / ask, the book's own gap (green when it is at least the gap needed there now: 2 maker fees + the edge in effect) and its imbalance.
2. **Markets**, top to bottom:
   - stats (quoting now, eligible, markets whose gap pays the fees, fills);
   - a live **Gap versus fees** bar chart: captured gap ÷ gap needed per market, best first. Each bar is a row of separate 10 px squares with sharp corners (not rounded) that fills the width it gets: the track always spans 0–150%, a wider screen gets more (finer) squares, never bigger ones, spread evenly to end flush. A line two thirds along = 100%, where the gap pays 2 maker fees + edge. Dark green = quoting now, light green = pays, grey = short of it; percent rounded down;
   - **Quoting now** (best bid/ask, our bid/ask with size, captured gap, imbalance, trades/min, coin held, fills, realized, status);
   - **All markets** per exchange, best first (book gap, captured / needed, imbalance, trades/min, **Buyers** = buyers' share of the trades (red under the minimum), **Price move** = the lively-market number (red under the minimum), **Memory** = the market's learned average round-trip result, with "off" beside it when the market is switched off by it, when measured, eligible, status).
3. **Paper portfolio** (updates live): equity, realized PnL, unrealized PnL, fees (maker share), coin held at cost and at mark, Toman, winning sells, fills per day; a **Coin held** table (qty, avg cost → mark, cost, unrealized in Toman and %, our ask, held time, status), **Balances per exchange** (allocation, Toman, coin held, equity, realized, fees, fills), and **Fills**, newest first (time, market, side, price, qty, Toman, fee, reason and maker/taker, realized, holding after; the page lists the last 100).
   - **Export to Excel** on Fills downloads every stored fill as `.xlsx` (`GET /api/paper/fills.xlsx?tz_offset_minutes=<browser offset>`, built with `openpyxl` in `app/export.py`): times at the viewer's UTC offset, numbers kept as numeric cells (thousands-separator formats; prices keep their own decimals).
   - A two-step **Reset simulation** button (`POST /api/paper/reset` with `{"confirm": "RESET"}`) deletes all fills and equity snapshots **of the simulation on screen** and starts it again from its starting capital (market data is kept; the other simulation is a different database and is not touched). The confirmation names the simulation.
4. **Performance** (`/performance`, `GET /api/performance`, fetched on open and every minute; not part of the SSE snapshot). Everything is measured from the first fill, from all stored fills and the equity history (`equity_snapshots`, last value per 5 minutes). Logic in `backend/app/performance.py`, pure functions.
   - Top: **Overall performance**, the main indicator: one **score 0–100** with its band (**Poor** < 20 ≤ **Weak** < 40 ≤ **Flat** < 60 ≤ **Good** < 80 ≤ **Strong**; 50 = break-even), drawn as a row of separate sharp-cornered blocks from 0 to 100 that fills the width (`ScoreMeter` in `components/score-meter.tsx`: 10 px wide, 24 px tall, each lit block in the colour of the band it stands in), the five band names below it, then the four ratings as rows of the usual 10 px squares.
   - Score = weighted mean of four ratings, each a straight line from 0 to 100 between two anchors (`RATINGS`): **return per day** (35%; −0.25% → 0, +0.25% → 100 of the capital), **profit factor** of the round trips (35%; 0.5 → 0, 1.5 → 100; no losing round trip = 100), **Sharpe ratio** (20%; −3 → 0, +3 → 100), **max drawdown** (10%; 1% of the capital → 0, 0% → 100; lowest weight because most capital sits in Toman, so a slow loss still shows a small drawdown). A rating without enough data is left out (Sharpe: 12 finished hours; profit factor: 10 round trips; return and drawdown: 1 hour); fewer than two ratings = no score.
   - **Round trip** = one market from buying coin until all of it is sold again. **Sharpe / Sortino**: from the return of each finished clock hour (last equity of the hour against the hour before), × √(24 × 365), risk-free rate 0. **Max drawdown**: largest fall of the equity from an earlier high (the starting capital counts as a high).
   - Stats: net PnL, per day, max drawdown (and now), Sharpe (Sortino), profit factor, winning round trips, average win / loss, per round trip (median time), fees (share of the PnL before fees), forced exits (share of the Toman sold), Toman traded (net % of it), winning hours (best / worst).
   - Tables: **How round trips ended** (ask filled; timeout: sold by our ask below break-even; timeout: sold at market; soft stop: sold by our ask below break-even; stop loss: sold at market), **By exchange**, **By market**: round trips, won, forced, result, average, median time. They report each exchange on its own; the strategy never compares them.
5. **Health**: last tick, tick duration, ticks and errors since start, live SSE clients; per exchange: status, last update, latency, books fetched, trades calls in the last minute / budget, price-history calls in the last minute / budget, errors (order book + recent trades + price history), errors in a row, last error (stale = no update for 2 × fetch interval + 5 s, i.e. a missed tick).
6. **Settings** (read-only): every setting in effect (from `GET /api/meta`), grouped as Quoting, Fills, Inventory risk, Adaptive edge, Memory, Capital and quote size, Markets and data (which starts with the simulation, its quote currency and its first-tick delay), plus a per-exchange table (capital, maker, taker, round trip, **edge now** (live, amber when raised), gap needed, markets quoted, trades calls / min, price history / min, all requests / min, symbol names), each with its config key and a short explanation. Values change only by editing `config.yaml` / `.env` and restarting.

`GET /api/meta` also carries `simulation` (`id`, `name`, `quote_ccy`, `currency`) and `simulations` (all of them); the live provider sets the page currency from it (`setCurrency`) before any page formats an amount. The Excel export of the USDT simulation is named `fills-usdt-…` and keeps three decimals.

API (per simulation, routed by the frontend proxy): `/api/meta`, `/api/snapshot`, `/api/prices`, `/api/markets`, `/api/portfolio`, `/api/performance`, `/api/status`, `/api/paper/reset`, `/api/paper/fills.xlsx`, `/api/stream` (SSE), plus the public `/api/auth/*` and `/api/health`.

### Live stream
- `LiveProvider` (`components/live-provider.tsx`) holds one `EventSource` on `/api/stream` for all pages. Events: `clock` (once per connection: the server's time), `snapshot` (every tick), `fill`, `logout`.
- **It must survive a backend restart** (every deploy restarts it). The browser retries a dropped connection by itself, but after an HTTP error (the proxy answers 502 while the backend is down) it closes the stream for good: then the provider opens a new one every 3 s until one stays up, and loads `/api/meta` again on every open. Never leave a closed stream without a retry: the page would show the last tick for ever with "reconnecting".
- **Ages ("5s ago") use the server's clock, not the browser's**: `useNow()` returns the browser time plus the offset measured from the `clock` event. With the browser's own clock, a browser that runs behind the server shows "0s ago" everywhere for ever (it looks frozen while it is live). Clock times (`dateTime()`) are still shown in the viewer's time zone.

### Login
- The login page (`/login`, `app/login/page.tsx`) is a small, still landing page in two halves (stacked under 768 px): left, the name **depocrypt**, username + password and "Paper money only"; right (dark), the tagline "the real high frequency trading crypto bot-trading" as the headline, one line on what the app does, a static picture of squares like the Markets bar chart, and three short facts. No animation, no images, no exchange or coin names (the lists come from the backend, which needs a login). One user, defined in `.env`:
  ```
  ADMIN_USERNAME=admin
  ADMIN_PASSWORD=change-me
  SESSION_SECRET=<random 32+ chars>
  SESSION_HOURS=24
  ```
- Backend: `POST /api/auth/login` checks credentials (constant-time compare) and sets an **httpOnly, SameSite=Lax** signed session cookie (`Secure` when served over HTTPS). `POST /api/auth/logout` clears it. Limit login attempts (5 per minute per IP).
- **Every** other API route and the SSE stream require a valid session (401 otherwise). Only `/api/auth/*` and `/api/health` are public.
- Frontend: Next.js middleware (`proxy.ts`) redirects unauthenticated users to `/login`, and signed-in users without a chosen simulation to `/select`; the login page always goes on to `/select`. A logout button sits in the header. Built with shadcn Input, Label, Button; shows an error on wrong credentials.

### Table lines
- Grid tables (a coin × exchange matrix such as Order books, or any table with grouped columns) show **every line**: the outer frame including the **top line**, a line under every header and body row, and a vertical line between column groups (each exchange) and after the sticky first column.
- Build them with `GridTable` (`components/common.tsx`): separate borders (`border-separate border-spacing-0`), each cell draws its own bottom / left line, the wrapper draws the frame. Never a plain collapsed `<Table>` for these: there the sticky column loses its lines and row lines go missing.
- Keep this when a page is rewritten; check the lines in the browser after changing such a table.

### Phone view
- Every page works at **320 px** wide and up with no sideways page scroll (check 320, 375 and tablet ~768 after layout changes).
- Header on phones: title, the simulation switch (the currency code), "live" and Log out on the first row, the six tabs on their own full-width row with short labels (Prices, Markets, Portfolio, Perf, Health, Settings); the tab row scrolls sideways when they don't all fit. From `sm` (640 px) up: full labels, one row.
- Wide tables (Order books, Quoting now, All markets, Health, the Settings exchange table) scroll sideways **inside their card**; the Order books Coin column stays pinned.
- Settings rules on phones are stacked items (name and value, then the config key, then what it does) instead of a three-column table.
- Gap versus fees and the Performance ratings on phones: name, value and status on one line, the squares across the full width below (for a rating, its value and anchors on a third line, free to wrap).

### Fonts
- **Geist Sans** for all text and **Geist Mono** for prices, spreads and PnL. Load both with the `geist` package (`geist/font/sans`, `geist/font/mono`) and wire them into Tailwind as `font-sans` and `font-mono`.
- Every number cell uses `font-mono tabular-nums` and is right-aligned, so digits line up and don't shift on live updates.

## Project structure
```
backend/
  app/
    adapters/        # base.py (Quote, Trade, price history, rate limits), nobitex.py, wallex.py, bitpin.py, tabdeal.py
    collector.py     # 10s loop: books -> trades + price-history calls -> store -> market maker -> SSE
    book.py          # one market's book: freshness, gap, price step, imbalance, walking the book
    mm.py            # paper market maker (one market = one coin on one exchange)
    api.py           # FastAPI REST + SSE
    auth.py          # login, session cookie, attempt limit
    performance.py   # score, drawdown, Sharpe, round trips (from fills + equity history)
    export.py        # Fills → Excel (.xlsx) with openpyxl
    replay.py        # offline: the real engine run over the server's stored books and trades (see Replay)
    db.py            # asyncpg pool, applies schema.sql at startup, queries
    config.py        # settings; which simulation this process runs (SIMULATION) and its overrides
  config.yaml
  schema.sql
  replay_export.sh   # copies the server's stored books, trades and fills into replay_data/
  replay_data/       # that data (large, never committed)
  tests/
frontend/
  app/               # (app)/ pages: page.tsx (Live prices), markets, portfolio, performance, health, settings; login; select (simulation picker); api/[...path] proxy (to the chosen simulation's backend)
  components/        # common.tsx (GridTable, Section, Stat, …), gap-chart.tsx, score-meter.tsx, live-provider.tsx (SSE), ui/ (shadcn)
  lib/               # format.ts (money, price, pct, the page currency), sim.ts (simulation cookie and backends), types.ts
docker-compose.yml       # development (run.sh starts only db)
docker-compose.prod.yml  # db, backend (Toman pairs), backend-usdt (USDT pairs), frontend
.env.example
run.sh
deploy.sh
```

## Running
Tests: `cd backend && uv run pytest`. Unit-test book math, fills, fees, PnL and the performance numbers with fixed numbers.

**Replay (`backend/app/replay.py`, offline, on a developer's computer; the Toman simulation only: the export reads `POSTGRES_DB`).** Runs the real engine (`mm.py`, untouched) over the order books and trades the server stored, with any `mm:` setting changed. It is the way to judge a rule, old or new, and the only way to test LOOSENING one (the fills hold only the buys that happened).
```
cd backend
./replay_export.sh root@<server> /root/apps/hft     # books, trades, fills -> replay_data/ (read-only SELECTs)
uv run python -m app.replay closes                  # the 1-minute candles of that period, from the exchanges
uv run python -m app.replay                         # config.yaml as it is
uv run python -m app.replay --rules                 # ... and every rule switched off in turn
uv run python -m app.replay --also imbalance_pull=0.6 --also min_buyer_share_pct=40,imbalance_pull=0.6    # a rule switched back on
uv run python -m app.replay --from "2026-12-11 22:06" --restore --compare    # beside the real run
uv run python -m app.replay --from "2026-12-12 13:41" --restore --markets    # why each market got no bid in a stretch
```
- It does what the collector does each tick: the stored books, then the trades and price-history calls the engine asks for (within each exchange's per-tick budget), then `on_tick`. A trades call returns the exchange's last trades **by their own time** up to that tick (Nobitex 20, Wallex 50, Tabdeal 100), never a later one. Results are the Performance page's round trips: those bought inside the period and finished by its end.
- `--markets` lists every market with its two most frequent statuses and its status at the end: the answer to "why is nothing being bought?" without the web login. (12 Dec 13:40–15:40, the longest stretch without a buy so far, 2.3 h: 63% of the market-minutes had a gap too narrow, 19% were switched-off markets, 12% a still price; the replay bought nothing either.)
- `--restore` starts from the real run's state at `--from` (its fills until then: coin held, memory, edge, cooldowns); `--compare` adds the real run's row and the share of identical buys. Times are read in the computer's own time zone. About 1.3 minutes per replayed day; variants run side by side (`--jobs`).
- **Checked against the real run** (same rules, restored state): 11 Dec 22:06 – 12 Dec 10:08: 36 round trips +16,948 against 38 and +20,602, 95% of the real buys repeated and every replayed buy a real one; 10 Dec 13:26 – 11 Dec 12:37 (lively and proven markets off, as then): 126 trips −535,107 against 138 and −569,161, profit factor 0.67 both, the same mix of endings.
- **Limits.** (1) Only the best bid and ask were stored, with the imbalance: the depth check never blocks in a replay, and a market sale is priced at the best bid. (2) A trade is in the data only if the real run fetched that market while the trade was on its list; markets the real run was not watching (switched off, still price, gap too narrow, cooldown) have holes, where a replayed quote fills only when the book trades through it. So loosening proven markets is replayable only before 11 Dec 12:38 and lively markets before 11 Dec 22:05; tightening is always replayable. (3) It is the same paper model (no queue, no competition): it says what the paper model would have done.
- A replay is one path: switching a rule off changes every later buy. Read a difference together with its sign in each day (the `day 1 …` columns) and in a period that was not used to choose it.
- `quotes` is kept 7 days and `market_trades` 30 on the server: export before a period you want to keep falls out.

Both scripts live in the project root and must work on a fresh clone.

**`./run.sh` (development)**
- Copies `.env.example` to `.env` if `.env` is missing.
- Starts only the database in Docker (`docker compose up -d db`) and waits until it's healthy.
- Runs `uv sync` in `backend/` (creates `backend/.venv` from `uv.lock`; uv fetches Python 3.12 if missing).
- Runs one backend per simulation with hot reload (`uvicorn ... --reload`: Toman pairs on `BACKEND_PORT` 8000, USDT pairs on `BACKEND_USDT_PORT` 8001) and the frontend with `npm run dev`, in parallel. Ctrl+C stops all three cleanly (`trap`).
- Prints the URLs: frontend `http://localhost:3000`, API `http://localhost:8000/docs` and `http://localhost:8001/docs`.

**`sudo bash deploy.sh` (production, Ubuntu 22.04).** The whole deployment is one command on the server, and the same script updates it (`git pull && sudo bash deploy.sh`), so it must stay safe to re-run:
```
git clone <repo-url> hft-crypto && cd hft-crypto && sudo bash deploy.sh
```
- Installs Docker Engine + Compose plugin if missing: the official Docker apt repo, or, where Docker refuses the server (403 in blocked regions such as Iran), Ubuntu's own `docker.io` + `docker-compose-v2` + `docker-buildx` (Compose falls back to the GitHub release binary, checked against its sha256). A refused repo is never left in apt's sources.
- Docker Hub images: pulled directly when Docker Hub answers; otherwise through Docker Hub mirrors (`registry-mirrors` in `/etc/docker/daemon.json`, other keys kept; Docker restarted only when it changes). **One mirror being down must not stop a deploy** (11 Dec 2026: `registry.docker.ir` answered 503 and the build stopped): every mirror of `HUB_MIRRORS_DEFAULT` (`registry.docker.ir`, `docker.arvancloud.ir`, `docker.iranserver.com`, `mirror-docker.runflare.com`) that answers a manifest request at that moment is set, those serving it outright (200) before those handing out a token first (401); Docker tries them in order. `REGISTRY_MIRROR` in `.env` forces one or several mirror URLs (commas), or `off`.
- Base images (`python`, `node`, `uv`: every `FROM` / `COPY --from=` of the two Dockerfiles) are pulled once with `docker pull` (3 tries) and kept; an image already on the server is not pulled again. A build looks for them locally first, so later deploys need no registry; without that step BuildKit asks the registry for them on every build. To refresh one, `docker pull` it by hand.
- The build is tried twice (20 s apart). A failed build leaves the running containers untouched.
- Copies `.env.example` to `.env` if missing and generates a random Postgres password, `ADMIN_PASSWORD` and `SESSION_SECRET` (`run.sh` keeps the `.env.example` defaults).
- Runs `docker compose -f docker-compose.prod.yml up -d --build`. **The build cache is kept between deploys**, so only what changed is built again (the Dockerfiles copy the lock files and install packages before the sources: an update that doesn't touch `uv.lock` / `package-lock.json` downloads nothing). Cache no deploy has used for a week is dropped after the build; all of it is dropped before a build only when less than 2.5 GB is free. Never put `docker builder prune -af` back around the build: it made every deploy start from nothing.
- Prints the server URL at the end, and a newly generated login once.

**Compose and `.env.example`**
- `docker-compose.prod.yml`: `db`, `backend` (Toman pairs), `backend-usdt` (USDT pairs: the same image settings with `SIMULATION: usdt`), `frontend` (production build, `next start`), all with `restart: unless-stopped` and healthchecks. Only the frontend is exposed, on port 80; it proxies `/api` to the backend of the chosen simulation (`BACKEND_URL`, `BACKEND_URL_USDT`, set in the compose file, so an existing `.env` needs no change). The frontend waits only for `backend`: a USDT backend that fails to start never keeps the app or the Toman simulation down. DB data in a named volume. Container logs are rotated (10 MB × 3 per service).
- `.env.example`: all settings with safe defaults: DB credentials, ports, the API URL of each simulation, the `LOCAL_EXCHANGES` and `COINS` lists, the four login settings and `REGISTRY_MIRROR`.
