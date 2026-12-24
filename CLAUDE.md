# CLAUDE.md

## Project
**depocrypt**: a paper **market-making** web app on Iranian (local) crypto exchanges. Every market is **one coin against USDT on one local exchange** (`<coin>/USDT`), run on its own: the app rests a paper bid and ask one price step inside that market's best bid and ask, and earns the gap when both sides fill. It uses **only that market's own data**: its order book, its recent trades and its 1-minute price history, all from that one exchange.

**No arbitrage, no lead-lag, no comparison of any kind between exchanges.** No international exchanges, no currency conversion, no fair value, no premium. Never add logic that reads one exchange's data to decide on another.

- **Paper money only.** Never add real order placement or API keys for trading. Spot only: no leverage, no short.
- **USDT pairs only** (since 24 Dec 2026). The app first ran Toman pairs, and from 15 Dec 2026 a second, separate simulation on USDT pairs. The Toman simulation was removed on 24 Dec 2026 (the user: "it has no justifiable PnL"), together with the simulation picker and everything that existed to run two simulations. **Do not bring back Toman markets, Rial prices or a second simulation unless asked.** What is left of it is two names: the `_tmn` suffix and the database name (see USDT only, below).
- Currency: **USDT**, formatted only in the frontend (`lib/format.ts`); the backend keeps raw `Decimal` values. `money()` writes an amount with three decimals and thousands separators (`1,400.000`; one order is 20 USDT, a fee 0.020). `price()` keeps the decimals a price really has, 2 to 8 (`45,380.50`, `0.13456`). On a page, write the currency with `ccyName()` / `ccy()`, not as fixed text.
- Fetch interval: **10 seconds**.
- Test capital: **300 USDT per local exchange** (600 with the 2 locals; the user's choice).
- Keep it simple. No time-series charts and no charting library unless explicitly asked: the UI is live tables, plus one live bar chart on Markets and the score meter on Performance, both plain HTML squares.
- UI language: **English only, left-to-right (LTR)**. Gregorian dates. No RTL, no Persian text.

## Exchanges and coins (defined in `.env`)
Exchange and coin lists are **never hard-coded**. They are read from `.env`:
```
LOCAL_EXCHANGES=nobitex,wallex
COINS=BTC,ETH,XRP,BNB,SOL,TRX,HYPE,DOGE,ADA,LINK,LTC,GRAM
```
- Every market is `<COIN>USDT` on both exchanges; the adapter builds the name (`BaseAdapter.suffix`).
- Each exchange name maps to an adapter through a registry (`adapters/__init__.py`). A name in `.env` with no adapter → log a warning and skip it.
- Adding or removing a coin, or an exchange that already has an adapter, must need only a `.env` change and a restart.
- The frontend gets the lists from the backend (`GET /api/meta`), never from its own constants.
- GRAM is the former TON (Toncoin). Some exchanges may still list it as `TON`: `symbol_fallbacks` and per-exchange `symbol_map` in `config.yaml`.
- Not every coin is listed on every exchange. Skip missing pairs; never crash on them.
- `INTERNATIONAL_EXCHANGES`, `QUOTE_STABLECOIN` and `SIMULATION` from older `.env` files or environments are ignored.
- **Two exchanges have an adapter: Nobitex and Wallex.** Tabdeal and Bitpin were removed on 16 Dec 2026 (the user's choice), with their adapters, config sections and tests: Tabdeal's fees need a gap its books almost never have, and Bitpin never quoted. An `.env` that still names one of them needs no change: the name is skipped with a warning.
- **Removing an exchange needs no reset.** Its stored fills stay and still count in the realized PnL and the round trips (Performance lists it under By exchange); its starting capital no longer counts, and Performance reads the equity history as the profit of then on the capital of now, so the capital taken out is not seen as a loss (`performance()`, `load_pnl`). Coin still held on a removed exchange stays in the portfolio at cost and is never sold; a reset clears it.
- Checked and rejected as replacements: **Saraf** (saraf.app) is a broker with one house price per asset, no public order book and no trade list, so it can't be market-made. **Ramzinex** has public endpoints (`publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs`, `orderbooks/{pair_id}/buys_sells`, `orderbooks/{pair_id}/trades`) but answers only Iranian IPs, so it couldn't be tested from outside; not added.
- **More coins were refused**: the user does not want WOO, PROM, ZIL, STRK or NOT (21 Dec 2026; they were the livelier Nobitex USDT markets). Before measuring any other coin, ask which ones would be acceptable.

## Fees
Each exchange's own fee table of its USDT pairs for a **basic user** (level 1, no VIP, no volume discount; the user's choice, 15 Dec 2026), as fractions in `config.yaml` under `exchanges.<name>.fees`. A buy and a sell cost the same; maker or taker is what differs.

| Exchange | Maker | Taker | Gap needed (2 maker fees + 0.1% edge) |
|---|---|---|---|
| Nobitex | 0.10% | 0.13% | 0.30% |
| Wallex | 0.10% | 0.13% | 0.30% |

- Sources: screenshots of Nobitex's and Wallex's fee tables sent by the user (their sites did not answer from outside Iran that day).
- The fee does not change with the simulated volume.
- **Changing a fee needs no reset.** Every stored fill keeps the fee it was charged (`mm_fills.fee_tmn`); a new fee applies to the fills after the restart, and to coin held then (its break-even ask and its mark).
- The **replay** uses the fees in `config.yaml` as they are now.
- The explanations on Settings that mention a fee (stop loss, memory, prior orders) are computed from the fees in effect, never written as fixed numbers.

## USDT only (what is left of the two simulations)
- **The database is `<POSTGRES_DB>_usdt`** (`arb_usdt`), always, also when `DATABASE_URL` is set (`app_database_url`, `DATABASE_SUFFIX` in `config.py`; `memory://` is left as it is). It is the database the USDT simulation always had, so removing the Toman simulation needed no reset. The backend creates it at its first start (`Database.create_database`). **Never change that name**: the stored fills are in it.
- `POSTGRES_DB` itself (`arb`) is the home database of the Postgres container (the healthcheck connects to it). On the server it still holds the former Toman simulation's data; **nothing reads or writes it**. Its books and trades age out (7 and 30 days); deleting the rest is the user's call, never done by a deploy.
- **Names ending in `_tmn` are amounts in USDT**: config keys (`order_size_tmn`, `capital_per_exchange_tmn`, `min_buy_tmn`, …), API fields, and the columns of `mm_fills` and `equity_snapshots`. They are from the Toman days; renaming them means a database change and was not done. Don't add new ones.
- There is no `simulations:` block, no `SIMULATION` variable, no picker, no `sim` cookie and no second backend. One backend process, one database, one currency.
- Sizes (`config.yaml`): capital **300** per exchange (the user's choice), order and inventory cap **20** (12 coins × 20 = 240 fits in the 300 even with one order held in every market), minimum buy **10** (the user's choice: half an order), minimum sell **5** (the user's choice, 16 Dec 2026; see Order rules). **Every amount is chosen in USDT on its own**, never converted from another currency (the user, 15 Dec 2026).
- An amount "too small to count" in the engine is `Settings.money_unit`: a five-millionth of one order (`TINY_SHARE` in `config.py`). Write any new absolute amount that way, never as a bare number.
- **What the USDT books are like** (15 Dec 2026, all 12 coins, 4 book snapshots, trade lists, price history): deep (selling one order straight back costs 0.00–0.20%) but narrow and quiet. Market-snapshots whose gap paid the 0.30% needed: Nobitex 5 of 48, Wallex 29 of 48. Markets with ≥ 0.5 trades a minute: Nobitex 8 of 12, Wallex 1 of 12. The wide Wallex markets (ADA, LINK, LTC, GRAM) traded 0.0–0.4 times a minute. So the app trades little: about 20 round trips a day (see Known weak points).

## Stack
- Backend: Python 3.12, asyncio, `httpx`, FastAPI. Packages managed with **uv** (never pip): dependencies in `backend/pyproject.toml`, exact versions in `backend/uv.lock` (commit it). Add a package with `cd backend && uv add <pkg>` (`uv add --dev` for test tools).
- Exchanges: one small adapter per local exchange (public REST endpoints: order book + recent trades + 1-minute price history + the exchange's order rules; no API keys). Each returns the same normalized `Quote` (book) and `Trade` objects.
- DB: PostgreSQL + TimescaleDB, accessed with `asyncpg` and plain SQL (no ORM).
- Live updates: Server-Sent Events (SSE) from FastAPI.
- Frontend: Next.js (App Router) + TypeScript + Tailwind + shadcn/ui.
- Run: Docker Compose (`db`, `backend`, `frontend`). Dev via `run.sh`, production via `deploy.sh` on Ubuntu 22.04.

## Market data rules (important)
1. **Always use bid/ask and the book levels, never last price**, for every price we quote, fill, mark or sell at. Selling at market walks the bids. Trade prices are read only as signals (who started a trade; how much the price moves: rules 5 and 6).
2. **Prices are in USDT as the exchange gives them**: nothing is converted or divided. Verify the units of any new exchange in its adapter.
3. Order books: **one request per market**, only for the markets we trade: Nobitex `/v3/orderbook/{SYM}USDT` (`bids` / `asks` as `[price, qty]`, 24 levels), Wallex `/v1/depth?symbol={SYM}USDT` (`result.bid` / `result.ask` as `{price, quantity}`, 50 levels). **Never an exchange's all-markets answer** (see Traffic, below). Kept: `mm.depth_levels` (default **20**) levels per side. Which name a coin trades under (GRAM or TON) comes from the exchange's market list, read every 5 minutes: Nobitex `/market/stats` (its `…-usdt` markets), Wallex `/v1/markets` (`quoteAsset` USDT).
4. Drop any book older than `stale_threshold_seconds` (15) or from a closed market.
5. Recent trades (per market, public endpoints):
   - Nobitex `/v2/trades/{SYM}USDT` (last 20), Wallex `/v1/trades?symbol={SYM}USDT`.
   - A trade is identified by its **key** (exchange trade id, or time+price+qty with a `#n` suffix for identical twins), never by timestamp: exchange clocks differ from ours.
6. 1-minute price history (per market, public chart endpoints; `fetch_closes` in the adapters; only the closes are used, and only their % changes):
   - Nobitex `/market/udf/history?symbol={SYM}USDT&resolution=1&from&to` and Wallex `/v1/udf/history?symbol={SYM}USDT&resolution=1&from&to` (TradingView UDF: `{"s": "ok", "t": [...], "c": [...]}`, `"no_data"` = empty). An adapter without one (`has_history = False`) gets no lively-market check.
   - Used only by the lively-market check (below). Nothing is stored.
7. Use `Decimal` in Python and `NUMERIC` in Postgres. Never floats for money.

## Rate limits (don't get the IP banned)
- Requests a minute, from one IP and one process: **Nobitex** books 72 of the 300 its docs allow for order books, trades **12** of 60 (it quotes **1** market), price history 6 of 60. **Wallex** (600/min allowed): books 72, trades 36, price history 6 = 114. These are the budgets the USDT simulation had while the Toman one ran beside it; the room that freed is not used (the user, 21 Dec 2026: "leave it as it is"). Ticks sit on the clock (`Collector.until_next_tick`): at :00, :10, …, whenever the process started. When changing a budget or adding a coin (6 more book requests a minute per exchange), add it up against the exchange's limit.
- Every request sends `User-Agent: TraderBot/paper-market-maker-1.0 (read-only public market data)`.
- Per exchange: `request_interval_seconds` (spacing), `max_requests_per_minute` (overall cap), `trade_requests_per_minute` (recent-trades calls), `history_requests_per_minute` (1-minute price-history calls, default **6** = one market per tick; Nobitex documents 60/min for it, Wallex states no number; 0 = no calls, and the lively-market check is then not applied on that exchange).
- Budgets are counted over a rolling 55 s (a minute minus half a tick, so the tick a minute ago has left it) and capped per tick at `rpm × fetch_interval / 60`; the trades budget is also capped by what is left of the overall cap. Worst case 7 ticks fall in one wall-clock minute = 7/6 of the setting. Keep each setting at most ~85% of the exchange's limit.
- Books: one request per market per tick (`BaseAdapter.fetch` → the adapter's `fetch_book`), at most 6 in flight at once. A market whose request fails or is late (the wait ends a little before half a tick) is left out of that tick, the others are kept; only when every book fails is it an error of the exchange. Under an overall cap (`max_requests_per_minute`; none is set now): markets that are quoted or hold coin first, then the books fetched longest ago, and `reserve` requests left for the trades and price-history calls.
- HTTP 429: honour `Retry-After` (or Nobitex's JSON `backOff`). Retry once only if the wait is ≤ 3 s; otherwise raise `RateLimited` and send **nothing** to that exchange until the back-off has passed.
- Trades calls per tick, per exchange, most needed first: markets with quotes out or coin held, then the best new candidates (up to the free quoting slots), then **one** market whose activity is unknown or oldest (so every market gets measured in turn). Only markets whose book gap is already wide enough are measured, so an exchange whose books are all too narrow makes no trades calls at all. Markets in their re-entry cooldown, switched off by their own record, with a still price or with a collapsed bid are neither candidates nor scanned.
- Price-history calls per tick, per exchange: the markets whose book alone would allow a bid (gap, memory, proven markets) and that are not in their cooldown, never measured first, then the measure made longest ago; a market is measured again after 60 s at the earliest (12 such markets = each about every 2 minutes).
- Order rules: one request an hour per exchange (Nobitex `/v2/options`, Wallex `/v1/markets`), counted in the overall cap like any request. The market lists (5 minutes) are one more each.
- One exchange failing must not stop the others (wrap each fetch, log, continue).

### Traffic (the server's is limited)
- **16 Dec 2026: the server reached its 100 GB traffic limit after about 200 hours and stopped answering.** Almost all of it was one request: Wallex's all-markets order book (`/v2/depth/all`), **1.0 MB each time** (every market Wallex lists, sent uncompressed), downloaded every 10 s = about 360 MB an hour; Nobitex's (`/v3/orderbook/all`, 185 KB compressed) added about 67 MB an hour. About 0.45 GB an hour for each of the two simulations the app ran then.
- **So: never download an exchange's all-markets answer on a tick.** One market's book is 5 KB on Wallex and 0.5 KB on Nobitex; 12 of them each tick is about 22 MB and 2 MB an hour. Measured on 16 Dec with per-market books: Wallex about 30 MB an hour, trades and price history included (a Wallex trades answer is 9 KB, so up to 60 a minute is the larger part).
- Before adding any request that runs every tick, measure its answer (`curl -w '%{size_download}'`, with `Accept-Encoding: gzip`): size × 360 = bytes an hour.
- **Health shows it**: a **Download** column per exchange (MB an hour at the pace of the last minute, and MB since the backend started) and a "Download" stat with what that pace makes in 30 days (`BaseAdapter._count_bytes`: the body as it came over the wire plus the response headers; request headers and TLS are not counted).
- The less frequent large answers: Wallex `/v1/markets` 54 KB and Nobitex `/market/stats` 41 KB every 5 minutes, Nobitex `/v2/options` 59 KB every hour: about 1 MB an hour together.

## Market making (`mm.py`)
Evaluated every tick, per market. All numbers are the values in `config.yaml` (`mm:` section).

**Quote prices.** `step` = the book's smallest price increment (10^lowest decimal exponent among its prices). Our bid = best bid + step, our ask = best ask − step, so no queue sits ahead of us. `captured_pct = (our ask − our bid) / mid × 100`.

**A market is eligible** (may get a bid) when ALL are true:
1. Its book is fresh and there is room inside it (our bid < our ask).
2. `captured_pct ≥ 2 × maker fee × 100 + edge`, where the edge is `min_edge_pct` (**0.1%**; with the fees in effect: ≥ 0.3% on both exchanges; see Fees) or more on an exchange after forced exits (**adaptive edge**, below).
3. Its own gap `spread_pct ≤ max_spread_pct` (**3%**; wider = dead market).
4. Its activity ≥ `min_trades_per_minute` (**0.5**), measured from its own recent trades over `activity_window_minutes` (**10**; when the list has ≥ 20 trades and doesn't reach back that far, over the span it covers).
5. **Off** (`min_buyer_share_pct: 0`; see Known weak points). With a value above 0: buyers started ≥ `min_buyer_share_pct` of those trades. Each trade's side comes from the market's own prices (the **tick rule**, `buyer_seller_counts`): above the previous trade's price = a buyer lifted an ask, below it = a seller hit a bid, same price = same side as before; trades before the first price change are judged by the market's own mid (at the mid, or without a book: not counted). Fewer than 4 trades with a known side say nothing: the rule doesn't block then.
6. With a bad **memory** (below): `captured_pct ≥` the gap above `+ learning_weight × its average loss`.
7. **Depth check**: its bid side is not too thin. Selling one order (`order_size_tmn`) straight back into the current bids, walking them as the mark and the stop loss do, must bring an average price at most `max_exit_drop_pct` (**0.5%**; 0 = off) below our bid (`exit_drop_pct` in `Eval` and the markets view; status `bid side too thin: …`). Normal books drop 0.00–0.20% for one order (15 Dec 2026), so it only stops genuinely thin books; it frees the quoting slot and never stops the ask.
8. **Proven markets** (below, under Memory): its own record has not switched it off.
9. **Lively markets**: its own price has been moving. `price_move_pct` = the root mean square of the % changes between the closes of its finished 1-minute candles over the last `price_move_window_minutes` (**60**; a minute without a candle counts as no change), from the exchange's own price history of that market. It must be at least `min_price_move_pct` (**0.20**; 0 = off).
   - Why it works: a price that jumps back and forth means trades on both sides, so after our bid fills our ask fills too; a still price with a wide gap means the bid fills and then nothing happens until the timeout.
   - Status `still price: it moved 0.12% a minute over the last 60 min (needs 0.20%)`; **Price move** column on Markets (red under the minimum). It frees the quoting slot, spends no trades call on the market, and never stops the ask.
   - Kept on `Market` (`move_pct`, `move_at`, `move_error`), not stored: after a restart every market is measured again within a couple of minutes. A measure older than 10 minutes is forgotten. **Not measured = no bid** (status `price movement not measured yet`, with the last error): if an exchange's history endpoint stops answering, that exchange stops buying, and Health shows the errors.
   - Applied only on exchanges whose adapter has the price history and a budget for it (`engine.history_exchanges`); elsewhere the rule is skipped.
   - It is the rule that matters most in the replay (Known weak points): without it −1.01 USDT instead of +1.78 over 16–20 Dec 2026.
10. **Steady bids** (since 21 Dec 2026; `_note_bid`, `Market.bids` / `drop_pct` / `drop_until`): its best bid has not just collapsed. When a market's best bid falls more than `max_bid_drop_pct` (**4**; 0 = off, which is also what a config without the key gives) under its own level of the minute before, it gets no new bid for `bid_drop_block_hours` (**6**, at most 24); every new collapse starts the time again.
   - The level is the median of the market's last 6 best bids, counting only those of the last 90 s and at least 3 of them (so a gap in the data, or a restart, judges nothing). A slow fall is not a collapse: 0.5% a tick never triggers it.
   - Why: in some books one maker's bid vanishes for a few seconds and the next bid is far below. Coin held then looks like a large loss and the hard stop (confirmed on 2 ticks) sells it at that price; the hard limit's market sale does not wait at all. 20 Dec 2026, Wallex LTC: 43.77 → 36.01 for 20 seconds, −2.36 USDT on a 12.8 USDT position. Over 15–21 Dec that bid fell more than 4% 90 times, Wallex ADA 262 times, BNB, DOGE, LINK and HYPE on Wallex a few times, no Nobitex market ever.
   - Status `bid collapsed: its best bid fell 18.3% under its level of the minute before (limit 4%); no new bid until 21 Dec 00:47 UTC` (on the tick of the collapse itself the status is usually `gap wider than 3% (dead market)`). It frees the quoting slot, spends no trades or price-history call on the market, and **never stops the ask or a sale**: it only keeps coin out of such books (the user rejected a guard that would hold a market sale back, 21 Dec 2026).
   - Kept on `Market`, and **rebuilt at startup from the stored books** (`Store.load_bids`: the best bids of the last `bid_drop_block_hours` from `quotes`, 52,000 rows and 50 ms for 6 hours), so a deploy does not forget it. A reset does forget it (until the next collapse). With `DATABASE_URL=memory://` and in the replay it starts empty.
   - It is a replay result with one event behind it, see Known weak points.

**Ranking:** `score = (captured_pct − 2 × maker% + learning_weight × memory) × trades per minute`. Per exchange, the best `max_quoted_markets` **among the markets that can quote this tick** (trades fetched, not in cooldown) get a bid, so a market that missed its trades call doesn't hold a slot empty (`exchanges.<name>.max_quoted_markets`: Nobitex **1**, Wallex **4**; else the `mm.max_quoted_markets` default **3**). Each quoted market needs a trades call every tick, so this is capped by the trades budget.

**The bid.** `order_size_tmn` (**20** USDT) of coin, capped by `max_inventory_tmn` (**20** = **one order per market**: a market that holds its order is not bought again until it is sold; a small partial fill is topped up to one order; no bid when less than half an order fits) and by the exchange's free USDT. **No buy smaller than `min_buy_tmn`** (**10**; at most the order size; 0 = off): no bid for less (a top-up included, so only a holding of 10 USDT or less is topped up), and a bid fills from trades only when they add up to at least that much (see Fills); selling is never held back by it. Every bid placed **reserves** its USDT (plus maker fee) from the exchange's cash for that tick, so bids filling together can never overdraw it. No bid when:
- (**off**: `imbalance_pull: 0`; see Known weak points) the book is sellers heavy: `imbalance = (bid qty − ask qty) / (bid qty + ask qty)` over the top `imbalance_levels` (**5**) is ≤ −`imbalance_pull`;
- the market is past its hold limit or in its re-entry cooldown (both below);
- the exchange's order rules for the market are not known yet, or the bid would be under the exchange's smallest order (Order rules, below).

The bid's quantity is **rounded down to the exchange's own quantity step** for that coin (Order rules), so it spends slightly less than the order size, never more.

**The ask.** Any market holding coin gets an ask for everything held (one order size when holding more than 1.5 orders), eligible or not: at our ask, or joining the best ask when there's no room inside. **It is never pulled**, also not when buyers are heavy: coin held is the risk, and every sale at or above break-even ends it. Inside the hold limit and above the soft stop it is **never below break-even**: `(cost + buy fees) / (qty × (1 − maker fee))`, rounded up to the step.

**Fills (each tick, before re-quoting):**
- A quote is placed only on a market whose trades were fetched this tick (`synced`); the next fetch then tells which trades came after it. The first fetch of a market is only a baseline (never fills).
- A resting bid at P fills from **new** trades (keys not seen before) at price ≤ P, up to their total quantity, but only when that is worth at least `min_buy_tmn` (smaller trades buy nothing; the median Wallex GRAM trade was 1.9 USDT on 15 Dec 2026); it fills in full if the book now shows an ask ≤ P (traded through). Asks mirror this (≥ P, or a bid ≥ P), never more than held.
- Maker fee at the quote's own price. Then every quote is cancelled and placed again from the current book.

**Order rules** (the exchange's own, since 15 Dec 2026; `OrderRule` in `adapters/base.py`, `rules` / `rule_exchanges` / `leftover()` in `mm.py`). Each exchange publishes, per market, a **quantity step** and a **smallest order** (the same for a buy and a sell). They are read from its public market rules, for its USDT markets: Nobitex `/v2/options` (`amountPrecisions`, `minOrders.usdt`), Wallex `/v1/markets` (`stepSize` = decimals, `minNotional`). Read on 15 Dec 2026: smallest order **1 USDT** on Wallex, **0.5 USDT** on Nobitex; steps such as 0.01 GRAM on Wallex, 0.001 on Nobitex, 0.1 DOGE. Never hard-coded.
- **Read** at startup (before the fills are replayed) and about once an hour (`RULES_REFRESH_SECONDS`), by the collector **beside the ticks, never inside a book fetch** (a slow answer must not cost a tick). A failed read keeps the rules already known and is tried again in a minute; Health shows `order rules · …`. An adapter that reads none (`has_rules = False`) rounds nothing.
- **Buys**: the bid's quantity is a whole number of steps, rounded down (23.74 GRAM, never 23.743017). **A market whose rule is not known gets no bid** (status `no bid: the exchange's order rules for this market are not known yet`), so if an exchange's rules endpoint stops answering at a restart, that exchange stops buying until it answers. Coin bought before this rule keeps its quantity and is sold as it is.
- **Sells (the "minimum sell")**: no ask and no sale at market for coin worth less than the smallest sell at the best bid. Such a **leftover** (what a partly filled ask leaves) is not a position: the hold limits and the stops leave it alone, and it does not stop a new bid. It is sold together with that market's next buy, and the hold limits then count from that buy (`_book`, the same when the fills are replayed at startup). A leftover in a market that gets no new bid (switched off, gap too narrow) stays until it does.
- **Our own minimum sell** (`mm.min_sell_tmn`: **5 USDT**, the user's choice, 16 Dec 2026; 0 = off, only the exchange's smallest order then). It replaces the exchange's smallest order for sells wherever it is the larger (`MarketMaker.min_sell`): a leftover is coin worth less than 5 USDT at the best bid (status `leftover under the smallest sell (5 USDT): sold with this market's next buy`). Buys are not touched by it. Capped at half an order, so a new bid (at least half an order) always fits beside a leftover. What it costs: a leftover can be a quarter of an order instead of under 1 USDT, with no stop and no hold limit (worst case 24 markets × 5 = 120 of the 600 USDT). **It is about the order placed, not about each fill**: an ask for a whole order can still be filled 2 USDT at a time; holding sells back until trades add up to a minimum was advised against (coin held is the risk) and not built.
- Why: an exchange refuses an order under its smallest order, and a quantity that is not a whole number of its steps.
- Shown on Settings (rows Smallest sell, Quantity step and Smallest order; the exchange table's **Smallest order** column, amber "not loaded" while unknown), in `/api/markets` (`qty_step`, `min_order`) and in `portfolio.exchanges.<name>` (`order_rules`, `rules_known`, `min_order`).
- **Not in the replay**: the stored data has no rules, so a replay rounds nothing; our own minimum sell does apply there.
- Rejected: whole coins only (asked 15 Dec 2026). One order buys no whole BTC, ETH, BNB, HYPE, SOL or LTC, so half the coins would never trade; no exchange asks for it.

**Inventory risk**, in three steps (times counted from when the market went from nothing to holding):
1. Held ≥ `inventory_max_hold_minutes` (**30**, the **hold limit**): no new bid, and the ask follows the best ask − step **even below break-even**. A fill of such an ask is a **maker** fill with reason `timeout`: it saves crossing the gap and the taker fee. An ask that still pays stays an ordinary `quote`.
2. Held ≥ `inventory_hard_exit_minutes` (**60**, the **hard limit**; never less than the hold limit, equal = no maker phase): sell all at market, **taker** fee, reason `timeout`.
3. Any time, by the unrealized loss in % of the coin's cost (it counts the buy fee and a market exit's taker fee, 0.23% together, so 2% is reached after a price drop of about 1.8%):
   - **Soft stop**, loss ≥ `stop_loss_pct` (**2%**): **nothing is sold at market**. While the loss is that large the market gets no new bid and its ask follows the best ask − step **even below break-even**; a fill of such an ask is a **maker** fill with reason `stop_loss`. An ask that still pays stays an ordinary `quote`, and when the loss shrinks under the soft stop the ask goes back to break-even.
   - **Hard stop**, loss ≥ `hard_stop_loss_pct` (**4%**; never less than the soft stop, equal = no soft phase: a market sale at `stop_loss_pct`): sell all at market, **taker** fee, reason `stop_loss`. It is the protection against a real crash.
   - **Both are confirmed**: the loss must be there on `stop_loss_confirm_ticks` (**2**; 1 = at once) ticks in a row with a fresh book (`Market.stop_ticks` / `hard_ticks`; a tick above the level resets its count, a stale book neither counts nor resets). From the first tick at the soft stop there is no new bid (status `at the soft stop, tick 1 of 2`, then `soft stop: ask below break-even …`). The hard limit never waits. The counts are not stored: after a restart they start at 0.
   - Why soft: a market sale at the first 2% crosses the gap and pays the taker fee, often when the bids have only emptied for a moment. Replayed over 16–20 Dec 2026: a market sale at 2% +1.21 USDT, a soft stop at 1% +0.73, as it is +1.78.

A market sale walks the bids. No decision on a stale book.

**Adaptive edge** (the strategy adjusting one of its own rules; `edge_pct(exchange)`). The edge is not fixed: **per exchange** it rises to what would have paid for that exchange's own recent forced exits, `edge = losses of its forced exits ÷ (USDT brought in by its ordinary ask sales + adaptive_edge_prior_orders × order_size_tmn) × 100`, never below `min_edge_pct` and never above `adaptive_edge_max_pct` (**0.3%**; at or below `min_edge_pct` = off).
- A forced exit = a sell whose reason is not `quote`; only a loss counts (`−realized`). An ordinary sale = a sell with reason `quote` (its notional).
- Losses and sales both halve every `adaptive_edge_half_life_hours` (**2**; 0 = never) while the prior orders (**10** = 200 USDT) stay, so with no new forced exits the edge falls back to `min_edge_pct`. With no sales: one forced exit that lost 0.8% of an order → 0.08% (no change), three → 0.24%, one that lost 2.5% of an order → 0.25%.
- A higher edge holds back **every** market of that exchange whose gap is under `2 fees + edge` (status `… (edge here is 0.24% after recent forced exits)`); other exchanges are untouched (nothing is compared between them). It adds to a market's bad memory: `required_pct = 2 fees + edge + learning_weight × its average loss`.
- State per exchange (`edge_loss`, `edge_sold`, `edge_at`), faded at the start of every tick (`_fade_all`, also before the tick's trades calls, so a restart after hours starts right), rebuilt by replaying `mm_fills`, cleared by a reset. The edge in effect is in the snapshot (`portfolio.exchanges.<name>.edge_pct`).

**Memory (learning).** Every market learns from **its own** finished round trips only (nothing is shared between markets or exchanges). Its memory is their average result in % of the USDT bought (a win at the minimum gap ≈ +0.1, a timeout about −1, a soft stop about −2):
- **Balanced by two numbers.** A round trip's weight halves every `learning_half_life_hours` (**24**; 0 = never forgets), so old results fade and a market pushed out by its losses is tried again. `learning_prior_trips` (**5**) imaginary round trips at 0 are mixed in, so a market with little history stays near neutral: `memory = faded sum of results ÷ (faded number of trips + prior trips)`.
- **Effect.** `learning_weight` (**0.25**; 0 = off) × memory is added to the market's edge: a negative memory raises the gap that market needs (`required_pct`, so the Markets bars and "captured / needed" show it; status `memory: …`), a positive one only lifts its ranking. **A good memory never lowers the gap needed**: the gap must still pay the fees. The quoting slots are rarely full, so the ranking alone would change almost nothing; the raised gap is what acts. One round trip at −0.8% raises the gap needed from 0.30% to 0.33%, three in a row to 0.38%.
- **Proven markets** (`switched_off(m)`; `off` in `Eval` and the markets view). Once a market has `proven_min_trips` (**3**; 0 = off) round trips in its memory, it gets a new bid only while its memory is **above** `proven_min_memory_pct` (**0**: its remembered round trips earned more than they lost). Otherwise it is switched off: status `switched off: its round trips averaged −0.07% …`, "off" beside its Memory value on Markets, no trades calls spent on it; coin it holds is still sold.
  - The count is the **faded** one (`mem_trips`), not a plain count: three trips from an hour ago count as 2.9, so in practice a market is judged from its fourth recent trip. That fading is also the second chance: a switched-off market makes no new trips, its count drops under `proven_min_trips` and it is tried again (24 h half-life: 6 remembered trips → a day, 21 → almost three days; never, with a half-life of 0).
- Kept on `Market` (`mem_sum`, `mem_trips`, `mem_at`, and `trip_bought` / `trip_realized` for the open trip), faded every tick, rebuilt by replaying `mm_fills` at startup, cleared by a reset.
- It learns slowly (a market finishes a few round trips a day) and it learns the paper model, not the real market.

**Re-entry cooldown:** after a forced exit (any fill whose reason is not `quote`) that market gets no new bid for `reentry_cooldown_minutes` (**10**; 0 = off), so a falling market isn't bought straight back. Rebuilt from the stored fills at startup.

Each fill is recorded in `mm_fills` with its `liquidity` (maker / taker) and `reason`: `quote`; `timeout` + maker = sold by our ask below break-even; `timeout` + taker = sold at market at the hard limit; `stop_loss` + maker = sold by our ask below break-even at the soft stop; `stop_loss` + taker = sold at market at the hard stop.

**Limits of the paper model** (results are an estimate, not a promise):
- No queue and no competition: we assume nobody else sits at our price or steps in front of it. Where our ask joins a level that already holds orders (no room inside, or held at break-even on an existing level), those would really be filled first.
- Trades printed between our trades call and the moment the quote is placed (≤ ~1–2 s of the 10 s) can fill it: a slightly optimistic bias. Exchange clocks are too far off ours to filter by timestamp.
- Our quotes don't change the market (the real seller might have stopped at our size).
- A market exit beyond the known book levels is priced at the deepest level seen (optimistic for very thin books).
- Buyer / seller sides are an estimate (the tick rule reads prices, not the exchange's own side flag).
- Coin left in a market whose coin or exchange was removed from `.env` is restored but never quoted or sold until it is added back.
- Fees are charged in USDT. An exchange that takes a buy's fee from the coin received would leave slightly less coin than the paper model holds.

**Where the money is made and lost.** A round trip closed by our ask inside the hold limit and above the soft stop never loses (break-even floor); the losses are the forced exits (a sale below break-even after the hold limit or at the soft stop, and the market sales). At the minimum gap a winning round trip earns `min_edge_pct` of one order (0.02 USDT) while a forced exit cost 0.14–0.42 USDT on 20 Dec 2026, so the strategy only pays where the ask really fills. The risk is adverse selection (a falling market fills the bid and leaves us holding); fees are the biggest lever.

**The run so far** (on the server since 15 Dec 2026, 600 USDT): realized +5.02 USDT on 20 Dec 15:52, +1.89 on 21 Dec 12:07 (432 fills, about 20 round trips a day). The fall between them: a market dip of about 1.5% on 20 Dec 17:30 (two soft stops −0.36 and −0.42, two timeouts −0.32 and −0.14) and the Wallex LTC bid collapse at 22:17 (−2.36; steady bids was built after it). Judge any rule change on the Performance page after at least a full day.

**Known weak points** (not rules; decide with data before adding one):
- **The semi-safe path** (the user, 21 Dec 2026: "the bot should take a semi-safe path"). Do not loosen the hold limits, the stops, the activity minimum or the minimum buy on a replay result alone, and do not propose a rule that delays or skips a protective sale. State what a change can cost before what it can earn.
- **Most rules were chosen on other data.** The levels of the rules (lively 0.20, buyer share and imbalance off, proven markets at 3 trips, the soft stop, the stop confirmation, the cooldown) were chosen on the former Toman pairs (8–12 Dec 2026, three exchanges, placeholder fees). Those numbers are no longer in this file (git history: `CLAUDE.md` at `efa51fd`). Only steady bids and the sizes were chosen on USDT data. Also rejected there, without a USDT test: a falling-price guard (winners are bought on a dip too).
- **What each rule is worth on the USDT pairs, replayed** (16–20 Dec 2026, clean start, the settings in effect: +1.78 USDT, 90 round trips). Result without the rule, or with another level:
  - lively markets off −1.01 (139 trips); level 0.15 +0.29, 0.25 +1.31 (52 trips), 0.30 +0.56; window 30 min +1.50, 120 min +1.46;
  - no soft stop (market sale at 2%) +1.21; soft 1% / hard 4% +0.73; soft 3% / hard 6% +1.58; hard stop 8% +1.53; confirmed on 1 tick +1.95;
  - buyer share on (40%) +0.95; imbalance on (0.6) +1.76; proven markets off +1.56; cooldown off +1.72, 30 min +1.49; memory off and adaptive edge off: no difference at all;
  - order 10 USDT +1.96, 40 USDT −0.07; minimum sell off +1.66; Nobitex 2 or 4 markets +1.63 / +1.62;
  - looser, and so not to be acted on alone (see the semi-safe path): activity minimum off +2.10, minimum buy off +2.23, a fixed edge of 0.30% +2.31 (48 trips), hold limits 60 / 120 +3.34.
  - It is one period of four days, about 90 round trips: differences under about 0.5 USDT mean nothing. Only the lively-market check and the soft stop stand out.
- **Tried and reversed (20–21 Dec 2026): hold limits 60 / 120 min, activity minimum 0.25, minimum buy 5 USDT.** They came from the replay above (activity 0.25 with minimum buy 5: 109 round trips against 89 at the same result) and ran from 20 Dec 15:52. In the 20 hours after, the realized profit fell from 5.02 to 1.89 USDT, and the user reversed both. The same hours replayed: −2.90 with them, −2.49 without, so they were not the cause, but the choice stands.
- **Steady bids rests on one event** (20 Dec 2026, 22:17, above). Replayed over 16 Dec 15:15 – 21 Dec 11:41 (116 h, restored state): off −0.71 USDT (109 round trips, 23% forced), **4% / 6 h +1.57** (111 trips, 23% forced), 4% / 24 h +1.29, 4% / 1 h −0.51 (LTC was still bought), 8% / 6 h +1.51, 2% / 6 h +0.65 (it blocks too much: 448 drops on Wallex ADA alone); the 15 hours before (15 Dec 15:50 – 16 Dec 06:55): +1.19 against +1.07. The whole gain is the one avoided sale (day 5: −0.36 instead of −2.49); the other four days are the same, so the replay shows only that the rule costs nothing elsewhere. In practice it keeps Wallex LTC and ADA without a bid almost all the time (4.6% of all market-minutes). With `stop_loss_confirm_ticks: 3` the same last day replayed to −0.68 instead of −2.90, but collapses of 3 ticks exist (ADA up to 6). A guard on the sale itself (no market sale while the book's own gap is wider than `max_spread_pct`) was proposed and **rejected by the user**: it would hold a sale back in a real crash. To switch the rule off: `max_bid_drop_pct: 0`.
- **Tested and rejected: a cap on new positions** (no new bid on an exchange after N new positions in W minutes; asked after six bids filled within a minute in the dip of 20 Dec 17:30). Same 116 h: 2 in 10 min −0.88, 1 in 10 min −1.00, 3 in 10 min −0.66, 2 in 30 min −1.39, 1 in 30 min −2.65, 2 in 60 min −1.69, against −0.71 without; fewer trades at every setting and no better in the dip.
- **It trades little.** About 20 round trips a day: Nobitex's gaps are too narrow to pay the fees 85–95% of the time on 10 of its 12 coins, and the wide Wallex markets stand still. The one reliable lever found, livelier coins on Nobitex, was refused by the user, who then said "leave it as it is" (21 Dec 2026).
- **The strategy follows the market.** It only ever holds coin, so it earns in flat or rising markets and gives it back in falling ones; in a fall even proven markets lose, and proven markets can switch off most markets at once.
- A market that holds coin but is no longer eligible doesn't use a quoting slot, so an exchange can end up holding one order in every market (12 × 20 = 240 of its 300 USDT) when all of them fall together.

### Accounting and real-time PnL
Recalculated on every tick and pushed over SSE (a snapshot, plus a `fill` event per fill).
- Cash per exchange starts at `capital_per_exchange_tmn` (**300** USDT; 0 falls back to `starting_capital_tmn` + `capital_split`).
- Buy: cash −= notional + fee; inventory qty, cost (without fees) and buy fees grow.
- Sell: `realized = notional − cost share − sell fee − buy-fee share`; cash += notional − fee.
- **Unrealized** per market = mark value − cost − buy fees, where mark value = average price walking the bids for the qty held × qty × (1 − taker fee).
- **Equity** = cash + mark values (at cost when never marked).
- If a market's book is stale, keep its last mark price and mark it "stale" in the UI; a fill in the meantime revalues the quantity now held at that price.
- State (cash, inventory, totals) is rebuilt at startup by replaying `mm_fills` in order. Quotes are not persisted: after a restart each market starts with a baseline trades fetch.
- Fee check at startup: log each exchange's round-trip maker fee and the gap needed.

## Config (`backend/config.yaml`)
Everything except the exchange and coin lists: fetch interval, stale threshold, HTTP timeout, market-status refresh, `symbol_fallbacks`; `paper:` (capital); `mm:` (the numbers above); `exchanges.<name>:` fees `maker` / `taker` (see Fees), `symbol_map`, the request budgets (`trade_requests_per_minute`, `history_requests_per_minute`, `max_requests_per_minute`), optional `max_quoted_markets`. All amounts are USDT (the keys ending in `_tmn` too).

## Database (TimescaleDB)
One database, `<POSTGRES_DB>_usdt` (see USDT only), created by the backend at its first start. Schema in one `backend/schema.sql`, applied at every startup with `CREATE ... IF NOT EXISTS` (idempotent; there is no separate migration step). A later change to an existing table is added there as a safe `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` (a structural replacement uses a guarded one-time `DO` block that keeps the old data). Never `DROP` a table holding history.
- `quotes` (hypertable, compressed after 1 day, kept 7 days): `ts, exchange, symbol, quote_ccy, bid, ask, bid_qty, ask_qty, exchange_ts, imbalance`
- `market_trades` (hypertable, 30-day retention): `ts, received_at, exchange, symbol, price, qty, trade_key` (new trades only)
- `mm_fills`: `id, ts, exchange, symbol, side, price, qty, notional_tmn, fee_tmn, liquidity, reason, realized_tmn, inv_qty_after, inv_cost_after`
- `equity_snapshots` (hypertable): `ts, equity_tmn, realized_tmn, unrealized_tmn, fees_tmn, used_margin_tmn` (= coin held at cost), written every tick.
- Old strategy tables (`opportunities`, `signals`, `positions`, `positions_hedged`) are no longer created. Nothing reads or writes them.

## Frontend (minimal)
All pages sit behind the login. **The app is as wide as the window** (no maximum width), with a **sidebar on the left instead of tabs** (see Sidebar, below). Built with shadcn components (Table, Card, Badge, Tabs, Select, Sonner). The explanation of a page or card sits in a small (i) **info tip** next to its title (`PageTitle info=…`, `Section description=…`; `InfoTip` in `components/info-tip.tsx`, a Radix popover: opens on hover with a mouse, on tap on phones, from the keyboard), never as a paragraph under it:
1. **Live prices** → **Order books**: coin × local exchange grid (a `GridTable`, see Table lines; sticky Coin column; the section has **no card frame** around it, `Section bare`, the user's choice: the table's own frame is the only box): per exchange best bid / ask, the book's own gap (green when it is at least the gap needed there now: 2 maker fees + the edge in effect) and its imbalance.
2. **Markets**, top to bottom:
   - stats (quoting now, eligible, markets whose gap pays the fees, fills);
   - a live **Gap versus fees** bar chart: captured gap ÷ gap needed per market, best first. Each bar is a row of separate 10 px squares with sharp corners (not rounded) that fills the width it gets: the track always spans 0–150%, a wider screen gets more (finer) squares, never bigger ones, spread evenly to end flush. A line two thirds along = 100%, where the gap pays 2 maker fees + edge. Dark green = quoting now, light green = pays, grey = short of it; percent rounded down;
   - **Quoting now** (best bid/ask, our bid/ask with size, captured gap, imbalance, trades/min, coin held, fills, realized, status);
   - **All markets** per exchange, best first (book gap, captured / needed, imbalance, trades/min, **Buyers** = buyers' share of the trades (red under the minimum), **Price move** = the lively-market number (red under the minimum; a market whose bid collapsed says so in its status), **Memory** = the market's learned average round-trip result, with "off" beside it when the market is switched off by it, when measured, eligible, status).
3. **Paper portfolio** (updates live): equity, realized PnL, unrealized PnL, fees (maker share), coin held at cost and at mark, USDT, winning sells, fills per day; a **Coin held** table (qty, avg cost → mark, cost, unrealized in USDT and %, our ask, held time, status), **Balances per exchange** (allocation, USDT, coin held, equity, realized, fees, fills), and **Fills**, newest first (time, market, side, price, qty, USDT, fee, reason and maker/taker, realized, holding after; the page lists the last 100).
   - **Export to Excel** on Fills downloads every stored fill as `.xlsx` (`GET /api/paper/fills.xlsx?tz_offset_minutes=<browser offset>`, built with `openpyxl` in `app/export.py`; file name `fills-<date>-<time>.xlsx`): times at the viewer's UTC offset, numbers kept as numeric cells (amounts with three decimals; prices keep their own decimals, up to eight).
   - A two-step **Reset simulation** button (`POST /api/paper/reset` with `{"confirm": "RESET"}`) deletes all fills and equity snapshots and starts again from the starting capital (market data is kept).
4. **Performance** (`/performance`, `GET /api/performance`, fetched on open and every minute; not part of the SSE snapshot). Everything is measured from the first fill, from all stored fills and the equity history (`equity_snapshots`, last value per 5 minutes: the profit stored with each snapshot on top of the capital in use now, so removing an exchange or changing the capital is not read as a loss or a gain). Logic in `backend/app/performance.py`, pure functions.
   - Top: **Overall performance**, the main indicator: one **score 0–100** with its band (**Poor** < 20 ≤ **Weak** < 40 ≤ **Flat** < 60 ≤ **Good** < 80 ≤ **Strong**; 50 = break-even), drawn as a row of separate sharp-cornered blocks from 0 to 100 that fills the width (`ScoreMeter` in `components/score-meter.tsx`: 10 px wide, 24 px tall, each lit block in the colour of the band it stands in), the five band names below it, then the four ratings as rows of the usual 10 px squares.
   - Score = weighted mean of four ratings, each a straight line from 0 to 100 between two anchors (`RATINGS`): **return per day** (35%; −0.25% → 0, +0.25% → 100 of the capital), **profit factor** of the round trips (35%; 0.5 → 0, 1.5 → 100; no losing round trip = 100), **Sharpe ratio** (20%; −3 → 0, +3 → 100), **max drawdown** (10%; 1% of the capital → 0, 0% → 100; lowest weight because most capital sits in USDT, so a slow loss still shows a small drawdown). A rating without enough data is left out (Sharpe: 12 finished hours; profit factor: 10 round trips; return and drawdown: 1 hour); fewer than two ratings = no score.
   - **Round trip** = one market from buying coin until all of it is sold again. **Sharpe / Sortino**: from the return of each finished clock hour (last equity of the hour against the hour before), × √(24 × 365), risk-free rate 0. **Max drawdown**: largest fall of the equity from an earlier high (the starting capital counts as a high).
   - Three groups of eight stat tiles (`Group` in the page: a plain heading with its info tip; **not** a `Section`, whose scrolling box clips the tiles' frames), four a row, two on phones:
     - **Returns**: net PnL, per day, a year at this pace (per day × 365, not compounded, shown after a full day; a scale for the ratios, not a forecast), fees (share of the PnL before fees), USDT traded (net % of it, times the capital a day), return on coin held (net PnL ÷ the average coin held at cost), winning days (UTC calendar days; best / worst), winning hours (best / worst).
     - **Risk**: max drawdown (and now), time under water (longest stretch below an earlier high, and now; `underwater()`), volatility (standard deviation of the hourly returns, × √(24 × 365)), Sharpe (Sortino), Calmar (yearly pace ÷ max drawdown %), recovery factor (net PnL ÷ max drawdown), value at risk (1 hour, 95%, historical: the loss only the worst 5% of the finished hours went beyond, with the average of those hours = expected shortfall; needs 20 hours), capital in coin (coin held at cost: average and peak share of the capital, from every tick's `equity_snapshots.used_margin_tmn`, `Store.load_exposure`; if that query fails the two tiles that need it stay empty and the page still loads).
     - **Round trips**: count (a day, open), winning round trips (won / lost, longest winning / losing run), profit factor (gross gains and losses), average win / loss, per round trip (and in % of the USDT bought), largest win (largest loss), forced exits (share of the USDT sold), holding time (median, average, longest).
   - **The score uses only the four ratings above.** The other numbers are shown, not rated. New fields of `/api/performance` that are amounts carry no `_tmn` suffix (`var_95_hour`, `avg_exposure`, `largest_win`, …).
   - Tables: **How round trips ended** (ask filled; timeout: sold by our ask below break-even; timeout: sold at market; soft stop: sold by our ask below break-even; stop loss: sold at market), **By exchange**, **By market**: round trips, won, forced, result, average, median time. They report each exchange on its own; the strategy never compares them.
5. **Health**: last tick, tick duration, ticks and errors since start, live SSE clients, download from the exchanges (MB an hour, and what that makes in 30 days); per exchange: status, last update, latency, books fetched, trades calls in the last minute / budget, price-history calls in the last minute / budget, download (MB an hour and since start; see Traffic), errors (order book + recent trades + price history), errors in a row, last error (stale = no update for 2 × fetch interval + 5 s, i.e. a missed tick).
6. **Settings** (read-only): every setting in effect (from `GET /api/meta`), grouped as Quoting, Fills, Inventory risk, Adaptive edge, Memory, Capital and quote size, Markets and data (which starts with the quote currency), plus a per-exchange table (capital, maker, taker, round trip, **edge now** (live, amber when raised), gap needed, markets quoted, trades calls / min, price history / min, all requests / min, symbol names), each with its config key and a short explanation. Values change only by editing `config.yaml` / `.env` and restarting. **Every new setting must be shown here.**

`GET /api/meta` also carries `quote_ccy` (`"USDT"`).

API: `/api/meta`, `/api/snapshot`, `/api/prices`, `/api/markets`, `/api/portfolio`, `/api/performance`, `/api/status`, `/api/paper/reset`, `/api/paper/fills.xlsx`, `/api/stream` (SSE), plus the public `/api/auth/*` and `/api/health`. The frontend proxies `/api/*` to the backend at `BACKEND_URL` (`app/api/[...path]/route.ts`).

### Live stream
- `LiveProvider` (`components/live-provider.tsx`) holds one `EventSource` on `/api/stream` for all pages. Events: `clock` (once per connection: the server's time), `snapshot` (every tick), `fill`, `logout`.
- **It must survive a backend restart** (every deploy restarts it). The browser retries a dropped connection by itself, but after an HTTP error (the proxy answers 502 while the backend is down) it closes the stream for good: then the provider opens a new one every 3 s until one stays up, and loads `/api/meta` again on every open. Never leave a closed stream without a retry: the page would show the last tick for ever with "reconnecting".
- **Ages ("5s ago") use the server's clock, not the browser's**: `useNow()` returns the browser time plus the offset measured from the `clock` event. With the browser's own clock, a browser that runs behind the server shows "0s ago" everywhere for ever (it looks frozen while it is live). Clock times (`dateTime()`) are still shown in the viewer's time zone.

### Login
- The login page (`/login`, `app/login/page.tsx`) is a small, still landing page in two halves: left, the name **depocrypt**, username + password and "Paper money only"; right (dark), the headline **"depocrypt: a high-frequency crypto trading engine"** and a static picture of squares like the Markets bar chart. Nothing else (the paragraph and the three facts were removed on 16 Dec 2026, the user's choice). No animation, no images, no exchange or coin names (the lists come from the backend, which needs a login).
  - **Phones (under 768 px)**: the dark half is a short band on top (headline, four rows of squares) and the login sits right below it; the whole page fits a 320 × 568 screen without scrolling. Fields and the button are 44 px tall with 16 px text (iOS zooms the page on a field with smaller text). The username field is focused at load only where there is a mouse (`pointer: fine`): on a phone it would open the keyboard over the page.
- One user, defined in `.env`:
  ```
  ADMIN_USERNAME=admin
  ADMIN_PASSWORD=change-me
  SESSION_SECRET=<random 32+ chars>
  SESSION_HOURS=24
  ```
- Backend: `POST /api/auth/login` checks credentials (constant-time compare) and sets an **httpOnly, SameSite=Lax** signed session cookie (`Secure` when served over HTTPS). `POST /api/auth/logout` clears it. Limit login attempts (5 per minute per IP).
- **Every** other API route and the SSE stream require a valid session (401 otherwise). Only `/api/auth/*` and `/api/health` are public.
- Frontend: Next.js middleware (`proxy.ts`) redirects unauthenticated users to `/login`; the login page goes on to the page asked for (`next`, same-site paths only), else to Live prices. Log out sits at the bottom of the sidebar. Built with shadcn Input, Label, Button; shows an error on wrong credentials.

### Sidebar
- `AppShell` (`components/app-shell.tsx`, used by `app/(app)/layout.tsx`): the sidebar and the page beside it. Top to bottom: the name, the six pages (icon + label; the current one dark), then the connection (a green square and "live", amber otherwise, with the age of the last tick), Log out and Collapse.
- **From 768 px up** it is always there, 224 px wide, and **collapses to 56 px of icons** (labels become tooltips). The choice is kept in the cookie `sidebar` (`SIDEBAR_COOKIE` in `lib/sidebar.ts`), which the server layout reads, so a page loads at the right width with no jump. The constant must stay in a file without `"use client"`: imported from a client file, the server gets a reference instead of the string and the cookie is never found.
- **Phones**: a 48 px top bar (menu button, name, "live") and the same sidebar as a drawer (Radix Dialog: closes on a link, on a tap outside, on Escape).
- The page area is `min-w-0`, so wide tables scroll inside their card instead of pushing the page wider.

### Table lines
- Grid tables (a coin × exchange matrix such as Order books, or any table with grouped columns) show **every line**: the outer frame including the **top line**, a line under every header and body row, and a vertical line between column groups (each exchange) and after the sticky first column.
- Build them with `GridTable` (`components/common.tsx`): separate borders (`border-separate border-spacing-0`), each cell draws its own bottom / left line, the wrapper draws the frame. Never a plain collapsed `<Table>` for these: there the sticky column loses its lines and row lines go missing.
- Keep this when a page is rewritten; check the lines in the browser after changing such a table.

### Phone view
- Every page works at **320 px** wide and up with no sideways page scroll (check 320, 375 and tablet ~768 after layout changes).
- Phones have no sidebar on screen: a top bar with the menu button, the title and "live"; the pages, Log out and the tick age are in the drawer (see Sidebar).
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
    adapters/        # base.py (Quote, Trade, OrderRule, price history, rate limits), nobitex.py, wallex.py
    collector.py     # 10s loop: books -> trades + price-history calls -> store -> market maker -> SSE
    book.py          # one market's book: freshness, gap, price step, imbalance, walking the book
    mm.py            # paper market maker (one market = one coin on one exchange)
    api.py           # FastAPI REST + SSE
    auth.py          # login, session cookie, attempt limit
    performance.py   # score, drawdown, Sharpe, round trips (from fills + equity history)
    export.py        # Fills → Excel (.xlsx) with openpyxl
    replay.py        # offline: the real engine run over the server's stored books and trades (see Replay)
    db.py            # asyncpg pool, creates the database, applies schema.sql at startup, queries
    config.py        # settings; the quote currency and the database name
  config.yaml
  schema.sql
  replay_export.sh   # copies the server's stored books, trades and fills into replay_data/
  replay_data/       # that data (large, never committed)
  tests/
frontend/
  app/               # (app)/ pages: page.tsx (Live prices), markets, portfolio, performance, health, settings; login; api/[...path] proxy to the backend
  components/        # app-shell.tsx (sidebar + page frame), common.tsx (GridTable, Section, Stat, …), gap-chart.tsx, score-meter.tsx, live-provider.tsx (SSE), ui/ (shadcn)
  lib/               # format.ts (money, price, pct, the currency), sidebar.ts (the sidebar cookie's name), types.ts
docker-compose.yml       # development (run.sh starts only db)
docker-compose.prod.yml  # db, backend, frontend
.env.example
run.sh
deploy.sh
```

## Running
Tests: `cd backend && uv run pytest`. Unit-test book math, fills, fees, PnL and the performance numbers with fixed numbers. The test config (`tests/conftest.py`) uses round numbers of its own (orders of 5,000,000 at prices near 100,000), not the sizes of `config.yaml`; `tests/test_config.py` checks the real `config.yaml`.

**Replay (`backend/app/replay.py`, offline, on a developer's computer).** Runs the real engine (`mm.py`, untouched) over the order books and trades the server stored, with any `mm:` setting changed. It is the way to judge a rule, old or new, and the only way to test LOOSENING one (the fills hold only the buys that happened).
```
cd backend
./replay_export.sh root@<server> /root/apps/hft     # books, trades, fills -> replay_data/ (read-only SELECTs)
uv run python -m app.replay closes                  # the 1-minute candles of that period, from the exchanges
uv run python -m app.replay                         # config.yaml as it is
uv run python -m app.replay --rules                 # ... and every rule switched off in turn
uv run python -m app.replay --also imbalance_pull=0.6 --also min_buyer_share_pct=40,imbalance_pull=0.6    # a rule switched back on
uv run python -m app.replay --from "2026-12-20 15:52" --restore --compare    # beside the real run
uv run python -m app.replay --from "2026-12-20 15:52" --restore --markets    # why each market got no bid in a stretch
```
- It does what the collector does each tick: the stored books, then the trades and price-history calls the engine asks for (within each exchange's per-tick budget), then `on_tick`. A trades call returns the exchange's last trades **by their own time** up to that tick (Nobitex 20, Wallex 50), never a later one. Books stored for an exchange the app no longer has (no adapter, so no fees) are left out. Results are the Performance page's round trips: those bought inside the period and finished by its end. Amounts are printed in USDT with three decimals.
- The export reads the app's database (`<POSTGRES_DB>_usdt`). **Data exported before 24 Dec 2026 into `replay_data/` is the former Toman pairs and can't be replayed any more** (the engine would read its prices as USDT): export again.
- `--markets` lists every market with its two most frequent statuses and its status at the end: the answer to "why is nothing being bought?" without the web login.
- `--restore` starts from the real run's state at `--from` (its fills until then: coin held, memory, edge, cooldowns); `--compare` adds the real run's row and the share of identical buys. Times are read in the computer's own time zone. About 1.3 minutes per replayed day; variants run side by side (`--jobs`).
- **Limits.** (1) Only the best bid and ask were stored, with the imbalance: the depth check never blocks in a replay, and a market sale is priced at the best bid. (2) A trade is in the data only if the real run fetched that market while the trade was on its list; markets the real run was not watching (switched off, still price, gap too narrow, cooldown, collapsed bid) have holes, where a replayed quote fills only when the book trades through it. So **tightening a rule replays reliably, loosening one is undercounted**. (3) It is the same paper model (no queue, no competition): it says what the paper model would have done. (4) No order rules and no steady-bid history from before the period.
- A replay is one path: switching a rule off changes every later buy. Read a difference together with its sign in each day (the `day 1 …` columns) and in a period that was not used to choose it.
- `quotes` is kept 7 days and `market_trades` 30 on the server: export before a period you want to keep falls out.

Both scripts live in the project root and must work on a fresh clone.

**`./run.sh` (development)**
- Copies `.env.example` to `.env` if `.env` is missing.
- Starts only the database in Docker (`docker compose up -d db`) and waits until it's healthy.
- Runs `uv sync` in `backend/` (creates `backend/.venv` from `uv.lock`; uv fetches Python 3.12 if missing).
- Runs the backend with hot reload (`uvicorn ... --reload`, on `BACKEND_PORT` 8000) and the frontend with `npm run dev`, in parallel. Ctrl+C stops both cleanly (`trap`).
- Prints the URLs: frontend `http://localhost:3000`, API `http://localhost:8000/docs`.

**`sudo bash deploy.sh` (production, Ubuntu 22.04).** The whole deployment is one command on the server, and the same script updates it (`git pull && sudo bash deploy.sh`), so it must stay safe to re-run:
```
git clone <repo-url> hft-crypto && cd hft-crypto && sudo bash deploy.sh
```
- Installs Docker Engine + Compose plugin if missing: the official Docker apt repo, or, where Docker refuses the server (403 in blocked regions such as Iran), Ubuntu's own `docker.io` + `docker-compose-v2` + `docker-buildx` (Compose falls back to the GitHub release binary, checked against its sha256). A refused repo is never left in apt's sources.
- Docker Hub images: pulled directly when Docker Hub answers; otherwise through Docker Hub mirrors (`registry-mirrors` in `/etc/docker/daemon.json`, other keys kept; Docker restarted only when it changes). **One mirror being down must not stop a deploy** (11 Dec 2026: `registry.docker.ir` answered 503 and the build stopped): every mirror of `HUB_MIRRORS_DEFAULT` (`registry.docker.ir`, `docker.arvancloud.ir`, `docker.iranserver.com`, `mirror-docker.runflare.com`) that answers a manifest request at that moment is set, those serving it outright (200) before those handing out a token first (401); Docker tries them in order. `REGISTRY_MIRROR` in `.env` forces one or several mirror URLs (commas), or `off`.
- Base images (`python`, `node`, `uv`: every `FROM` / `COPY --from=` of the two Dockerfiles) are pulled once with `docker pull` (3 tries) and kept; an image already on the server is not pulled again. A build looks for them locally first, so later deploys need no registry; without that step BuildKit asks the registry for them on every build. To refresh one, `docker pull` it by hand.
- The build is tried twice (20 s apart). A failed build leaves the running containers untouched.
- Copies `.env.example` to `.env` if missing and generates a random Postgres password, `ADMIN_PASSWORD` and `SESSION_SECRET` (`run.sh` keeps the `.env.example` defaults).
- Builds (`docker compose build`), then starts with `up -d --remove-orphans`. Between the two it removes the former `backend-usdt` container if one is still there (until 24 Dec 2026 the USDT pairs ran in that service; the `backend` service now writes the same database, and two writers would store every fill twice). **The build cache is kept between deploys**, so only what changed is built again (the Dockerfiles copy the lock files and install packages before the sources: an update that doesn't touch `uv.lock` / `package-lock.json` downloads nothing). Cache no deploy has used for a week is dropped after the build; all of it is dropped before a build only when less than 2.5 GB is free. Never put `docker builder prune -af` back around the build: it made every deploy start from nothing.
- Prints the server URL at the end, and a newly generated login once.

**Compose and `.env.example`**
- `docker-compose.prod.yml`: `db`, `backend`, `frontend` (production build, `next start`), all with `restart: unless-stopped` and healthchecks. Only the frontend is exposed, on port 80; it proxies `/api` to the backend (`BACKEND_URL`, set in the compose file, so an existing `.env` needs no change). DB data in a named volume. Container logs are rotated (10 MB × 3 per service).
- `.env.example`: all settings with safe defaults: DB credentials, ports, the API URL, the `LOCAL_EXCHANGES` and `COINS` lists, the four login settings and `REGISTRY_MIRROR`.
