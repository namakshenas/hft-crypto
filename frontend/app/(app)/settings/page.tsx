"use client";

import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Waiting } from "@/components/common";
import { useLive } from "@/components/live-provider";
import { ccy, ccyName, num, pct, money } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { Meta } from "@/lib/types";

/** One setting: its value, the key it comes from and what it does. */
type Row = { label: string; value: React.ReactNode; key?: string; help: React.ReactNode };

/** Tablet and up: a table. Phones: one stacked item per setting (name and value, then its key and
 *  what it does), since three columns of long text don't fit a phone. */
function SettingsTable({ rows }: { rows: Row[] }) {
  return (
    <>
      <div className="hidden sm:block">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-56">Setting</TableHead>
              <TableHead className="w-44 text-right">Value</TableHead>
              <TableHead>What it does</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((r) => (
              <TableRow key={r.label} className="align-top">
                <TableCell>
                  <div className="font-medium">{r.label}</div>
                  {r.key ? <div className="font-mono text-[11px] text-muted-foreground">{r.key}</div> : null}
                </TableCell>
                <TableCell className="num font-semibold">{r.value}</TableCell>
                <TableCell className="whitespace-normal text-sm text-muted-foreground">{r.help}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <div className="divide-y sm:hidden">
        {rows.map((r) => (
          <div key={r.label} className="space-y-1 py-3 first:pt-0 last:pb-0">
            <div className="flex items-baseline justify-between gap-3">
              <div className="font-medium">{r.label}</div>
              <div className="num shrink-0 text-right font-semibold">{r.value}</div>
            </div>
            {r.key ? <div className="font-mono text-[11px] text-muted-foreground">{r.key}</div> : null}
            <div className="text-sm text-muted-foreground">{r.help}</div>
          </div>
        ))}
      </div>
    </>
  );
}

const list = (xs: string[]) => <span className="whitespace-normal font-sans font-medium">{xs.join(", ")}</span>;
const feePct = (fraction: string) => pct(Number(fraction) * 100, 2, false);

function sections(m: Meta) {
  const mm = m.mm, p = m.paper;
  // Some explanations quote results measured on the Toman pairs. They are shown only there: the
  // other simulation is on its own and has no such history yet.
  const measured = m.simulation.quote_ccy === "TMN";
  // what a buy by our bid and a sale at market cost in fees (maker + taker, % of the order), on
  // the cheapest and the dearest exchange of this simulation
  const exitFees = m.local_exchanges.map((ex) => m.exchanges[ex]).filter(Boolean)
    .map((c) => (Number(c.maker_fee) + Number(c.taker_fee)) * 100);
  const feesLow = exitFees.length ? Math.min(...exitFees) : 0, feesHigh = exitFees.length ? Math.max(...exitFees) : 0;
  const span = (a: number, b: number, digits: number) =>
    num(a, digits) === num(b, digits) ? num(a, digits) : `${num(a, digits)} to ${num(b, digits)}`;
  // a sale at market, as a share of the order: those fees plus about 0.35% for the price under
  // cost and crossing the gap (measured with 0.45% of fees: such exits lost about 0.8%)
  const exitPct = (feesLow + feesHigh) / 2 + 0.35;
  const stopFees = `Fees count: the buy fee and a market sale's taker fee are ${span(feesLow, feesHigh, 2)}% here (see the exchange table below), so ${num(mm.stop_loss_pct, 1)}% is reached after a price drop of about ${span(Number(mm.stop_loss_pct) - feesHigh, Number(mm.stop_loss_pct) - feesLow, 1)}%.`;
  const perExchange = Object.values(p.capital_split);
  const equalSplit = perExchange.length > 0 && perExchange.every((v) => v === perExchange[0]);

  const adaptiveOn = Number(mm.adaptive_edge_max_pct) > Number(mm.min_edge_pct);
  const quoting: Row[] = [
    { label: "Where quotes sit", value: "1 step inside",
      help: "Our bid = best bid + one price step, our ask = best ask − one price step (the step is the smallest increment seen in that book). Nothing ahead of us in the queue, so the market's next sellers / buyers meet our quotes first. Inside the hold limit the ask never rests below break-even (cost + buy fee + sell fee); losing exits are left to the hold limits and the stop loss." },
    { label: "Minimum edge", key: "mm.min_edge_pct", value: pct(mm.min_edge_pct, 2, false),
      help: <>A market is quoted only when the gap our quotes capture (our ask − our bid) is at least 2 maker fees (buy + sell) + the edge. This is the lowest edge{adaptiveOn ? "; after forced exits an exchange's edge rises above it (Adaptive edge below)" : ""}. With the fees below that is the &quot;gap needed&quot; per exchange.</> },
    { label: "Widest book", key: "mm.max_spread_pct", value: pct(mm.max_spread_pct, 1, false),
      help: "A book whose own gap is wider than this is treated as a dead market and not quoted." },
    { label: "Minimum activity", key: "mm.min_trades_per_minute", value: `${num(mm.min_trades_per_minute, 1)} / min`,
      help: <>Fills need trades. A market is quoted only when it has at least this many of its own trades per minute, counted over {mm.activity_window_minutes} min (<span className="font-mono">mm.activity_window_minutes</span>) from the exchange&apos;s recent-trades list.</> },
    { label: "Minimum buyer share", key: "mm.min_buyer_share_pct", value: Number(mm.min_buyer_share_pct) > 0 ? pct(mm.min_buyer_share_pct, 0, false) : "off",
      help: Number(mm.min_buyer_share_pct) > 0
        ? "Our ask is filled by buyers. Each of a market's own recent trades is read as started by a buyer (its price is above the trade before it) or by a seller (below it). While buyers started less than this share, the market gets no bid: sellers dominate, so the bid would fill and the ask would not. Needs at least 4 trades with a known side."
        : "Off: a market is bid whoever started its recent trades. Above 0, a market gets no bid while buyers started less than this share of its own recent trades (the Buyers column on Markets). Switched off after replaying the stored order books and trades: the run did better without it." },
    { label: "Lively market check", key: "mm.min_price_move_pct", value: Number(mm.min_price_move_pct) > 0 ? `${pct(mm.min_price_move_pct, 2, false)} / min` : "off",
      help: Number(mm.min_price_move_pct) > 0
        ? <>A market gets a new bid only while its own price has been moving: the typical change from one minute to the next (the root mean square of the % changes between its 1-minute closing prices) over the last {mm.price_move_window_minutes} min must be at least this. A price that jumps back and forth means trades on both sides, so after our bid fills our ask fills too; a still price means the bid fills and then nothing happens until the timeout. Status &quot;still price: …&quot;, and the Price move column on Markets. Coin held is still sold. The numbers come from each exchange&apos;s own 1-minute price history of that market (the table below shows the calls per minute); an exchange without one is not held back.{measured && " On the 691 round trips of 8–11 Dec, buys under 0.25% made −1.86M Toman and the others +2.25M: a replay, not a live result."}</>
        : "Off: a market is bid whatever its price did before. Above 0, a market gets a new bid only while the typical change of its own price from one minute to the next is at least this." },
    { label: "Price move window", key: "mm.price_move_window_minutes", value: `${mm.price_move_window_minutes} min`,
      help: "How far back the lively market check looks. Each market is measured again about every 2 minutes; a measure older than 10 minutes is forgotten (then: no new bid until it is measured again)." },
    { label: "Steady bid check", key: "mm.max_bid_drop_pct", value: Number(mm.max_bid_drop_pct) > 0 ? pct(mm.max_bid_drop_pct, 1, false) : "off",
      help: Number(mm.max_bid_drop_pct) > 0
        ? <>A market whose best bid suddenly falls more than this under its own level of the minute before (the median of its last 6 best bids) gets no new bid for {Number(mm.bid_drop_block_hours)} h (<span className="font-mono">mm.bid_drop_block_hours</span>). In some books a bid vanishes for a few seconds and the next one is far below; coin held then looks like a large loss and the hard stop sells it at that price. Only new bids are held back, never a sale. Status on Markets: &quot;bid collapsed&quot;.</>
        : "Off: a market is bid whatever its best bid did before. Above 0, a market whose best bid suddenly falls more than this under its own level of the minute before gets no new bid for a while." },
    { label: "Steady bid block", key: "mm.bid_drop_block_hours", value: Number(mm.max_bid_drop_pct) > 0 ? `${Number(mm.bid_drop_block_hours)} h` : "off",
      help: "How long a market gets no new bid after its best bid collapsed. Every new collapse starts the time again. Rebuilt from the stored order books at a restart." },
    { label: "Depth check", key: "mm.max_exit_drop_pct", value: Number(mm.max_exit_drop_pct) > 0 ? pct(mm.max_exit_drop_pct, 2, false) : "off",
      help: "No bid where the bid side is too thin: when selling one order straight back into the current bids (walking them, as the mark and the stop loss do) would bring an average price more than this below our bid. Such a buy would start out as a loss and could be stopped out at once. Normal books drop 0.00–0.25% for one order. Coin already held is still sold." },
    { label: "Markets quoted per exchange", key: "mm.max_quoted_markets", value: mm.max_quoted_markets,
      help: "Default for each exchange (an exchange can set its own, see the table below). The eligible markets with the best (captured gap − fees + memory) × trades per minute get a bid. Each needs a recent-trades call every tick." },
    { label: "Imbalance pull", key: "mm.imbalance_pull", value: Number(mm.imbalance_pull) > 0 ? `−${num(mm.imbalance_pull, 2)}` : "off",
      help: Number(mm.imbalance_pull) > 0
        ? <>Book imbalance = (bid qty − ask qty) ÷ (bid qty + ask qty) over the top {mm.imbalance_levels} levels per side (<span className="font-mono">mm.imbalance_levels</span>). At −{num(mm.imbalance_pull, 2)} or below (sellers heavy, the price tends to fall next) there is no bid. The ask is never pulled: coin held is always for sale.</>
        : <>Off: a market is bid however its book leans. Book imbalance = (bid qty − ask qty) ÷ (bid qty + ask qty) over the top {mm.imbalance_levels} levels per side (<span className="font-mono">mm.imbalance_levels</span>); with a value above 0 there is no bid at minus that value or below (sellers heavy). Switched off after replaying the stored order books and trades: the run did better without it. The imbalance is still shown on Order books and Markets.</> },
  ];

  const fills: Row[] = [
    { label: "Bid filled", value: "trades ≤ bid",
      help: "A resting bid is filled by the market's NEW trades (ones not seen before the bid was placed) at or below its price, up to the traded quantity, but only when that is worth at least the smallest buy (below); in full if the book shows an ask at or below it (the market traded through it)." },
    { label: "Ask filled", value: "trades ≥ ask",
      help: "Mirror of the bid: new trades at or above the ask price, or a book bid at or above it. An ask only sells coin we hold (spot, no short)." },
    { label: "Fill price and fee", value: "maker",
      help: "Our own quote price, with that exchange's maker fee. Trades are told apart by identity, not timestamps (exchange clocks differ from ours by seconds)." },
    { label: "Renewed", value: `every ${m.fetch_interval_seconds} s`,
      help: "Every quote is cancelled and placed again each tick from the current book. A quote is only placed on a market whose trades were fetched that tick." },
  ];

  const softPhase = Number(mm.hard_stop_loss_pct) > Number(mm.stop_loss_pct);
  const risk: Row[] = [
    { label: "Coin per market", key: "mm.max_inventory_tmn", value: money(mm.max_inventory_tmn),
      help: "At most this much coin (at cost) per market. Once less than half an order fits under it, there is no new bid. Equal to the quote size: a market that holds its order is not bought again until it is sold." },
    { label: "Hold limit", key: "mm.inventory_max_hold_minutes", value: `${mm.inventory_max_hold_minutes} min`,
      help: "Coin held this long (since the market went from nothing to holding) is sold out: no new bid, and its ask follows the best ask even below break-even. Still a maker sale, so it saves crossing the gap and the taker fee." },
    { label: "Hard limit", key: "mm.inventory_hard_exit_minutes", value: `${mm.inventory_hard_exit_minutes} min`,
      help: "Coin still held this long is sold at market: walking the bids, taker fee. Equal to the hold limit = straight to the market sale." },
    { label: softPhase ? "Soft stop" : "Stop loss", key: "mm.stop_loss_pct", value: pct(mm.stop_loss_pct, 1, false),
      help: softPhase
        ? `When selling the coin held at market now would lose this share of its cost, nothing is sold at market. While the loss is that large the market gets no new bid and its ask follows the best ask even below break-even: a maker sale (shown as "stop loss · maker"), which saves crossing the gap and the taker fee. When the loss shrinks again the ask goes back to break-even. ${stopFees}${measured ? " Why not sell at market here: on 8–10 Dec such sales went through 1.65% under the buy price while the last trade was 1.11% under it, and an hour later the price was above the sale price in 18 of 20." : ""}`
        : `When selling the coin held at market now would lose this share of its cost, it is sold at market. ${stopFees} (No soft phase: the hard stop is set to the same value.)` },
    { label: "Hard stop", key: "mm.hard_stop_loss_pct", value: softPhase ? pct(mm.hard_stop_loss_pct, 1, false) : "same",
      help: softPhase
        ? "At this loss the coin is sold at market: walking the bids, taker fee. It is the protection against a real crash, which the soft stop alone would ride down until the hard limit. Never less than the soft stop; equal = no soft phase (a market sale at the soft stop's level)."
        : "Equal to the stop loss, so there is no soft phase: the coin is sold at market at that loss. Set it higher to sell by our ask first and at market only at this deeper loss." },
    { label: "Stop confirmation", key: "mm.stop_loss_confirm_ticks",
      value: mm.stop_loss_confirm_ticks > 1 ? `${mm.stop_loss_confirm_ticks} ticks` : "off",
      help: mm.stop_loss_confirm_ticks > 1
        ? `Both stops act only when the loss is still there on ${mm.stop_loss_confirm_ticks} ticks in a row (${(mm.stop_loss_confirm_ticks - 1) * m.fetch_interval_seconds} s after it was first seen). A large seller can empty the bids for a moment: our bid fills first and the coin is then valued against what is left, 2–3% lower, until the bids refill. While it waits the market gets no new bid and its ask stays out. The hard limit never waits.`
        : "Off: a stop acts on the first tick the loss is seen. From 2 up, only when the loss is still there on that many ticks in a row, so a book swept for a moment by a large seller doesn't count." },
    { label: "Re-entry cooldown", key: "mm.reentry_cooldown_minutes", value: mm.reentry_cooldown_minutes ? `${mm.reentry_cooldown_minutes} min` : "off",
      help: "After a forced exit (a sale below break-even after the hold limit or at the soft stop, the hard limit or the hard stop) that market gets no new bid for this long, so a falling market is not bought straight back. Kept across restarts." },
  ];

  const on = Number(mm.learning_weight) > 0;
  const halfLife = Number(mm.learning_half_life_hours);
  const provenOn = Number(mm.proven_min_trips) > 0;
  const memory: Row[] = [
    { label: "Memory weight", key: "mm.learning_weight", value: on ? num(mm.learning_weight, 2) : "off",
      help: <>Every market remembers the average result of its own finished round trips, in % of the {ccyName()} bought (a win at the minimum gap is about +{num(mm.min_edge_pct, 1)}%, a sale at market about −{num(exitPct, 1)}%). This share of that average is added to the market&apos;s edge. A market that lost needs a gap that much wider before it gets a new bid; one that earned ranks higher. A good memory never lowers the gap needed: the gap must still pay the fees. 0 = off.</> },
    { label: "Memory half-life", key: "mm.learning_half_life_hours", value: halfLife > 0 ? `${num(mm.learning_half_life_hours, 0)} h` : "never forgets",
      help: "The balance of the memory: a round trip counts half as much after this long, a quarter after twice as long. Short = follows the last few trips (and their luck); long = slow to notice that a market changed. A market pushed out by its losses is tried again as they fade." },
    { label: "Proven markets", key: "mm.proven_min_trips", value: provenOn ? `${num(mm.proven_min_trips, 0)} trips` : "off",
      help: provenOn
        ? <>A market is judged on its own record once it has this many round trips in its memory: it gets a new bid only while its memory is above the level in the next row. Otherwise it is switched off (status &quot;switched off: …&quot;, &quot;off&quot; in the Memory column on Markets); coin it holds is still sold. Trips fade with the memory half-life, so the count is not a plain count: three trips from an hour ago count as 2.9, a trip from {halfLife > 0 ? `${num(mm.learning_half_life_hours, 0)} h` : "any time"} ago as {halfLife > 0 ? "half" : "one"}. {halfLife > 0 ? "That fading is also the second chance: a switched-off market drops under this number again and is tried once more." : "With a memory that never forgets, a switched-off market stays off."}{measured && " Replayed on the 645 round trips of 8–11 Dec, this turned +0.41M Toman into +0.94M."}</>
        : "Off: a market is never switched off by its own record. From 1 up, a market with that many round trips in its memory gets a new bid only while its memory is above the level in the next row." },
    { label: "Memory needed", key: "mm.proven_min_memory_pct", value: provenOn ? `above ${pct(mm.proven_min_memory_pct, 2, false)}` : "—",
      help: "The level a judged market's memory must stay above to keep getting bids. 0 = its remembered round trips must have earned more than they lost. The memory is the same number as the Memory column on Markets." },
    { label: "Prior round trips", key: "mm.learning_prior_trips", value: num(mm.learning_prior_trips, 0),
      help: "This many imaginary round trips with a result of 0 are mixed into every market's average, so one or two trips cannot swing it: a market with little history stays near neutral." },
  ];

  const edgeHalfLife = Number(mm.adaptive_edge_half_life_hours);
  const order = Number(mm.order_size_tmn);
  const priorTmn = Number(mm.adaptive_edge_prior_orders) * order;
  // typical forced exits, as a share of one order: a sale at market (above), a stop loss about 2.5%
  const exitLoss = (order * exitPct) / 100, stopLoss = order * 0.025;
  const adaptive: Row[] = [
    { label: "Highest edge", key: "mm.adaptive_edge_max_pct", value: adaptiveOn ? pct(mm.adaptive_edge_max_pct, 2, false) : "off",
      help: <>The edge is not fixed. On each exchange it rises to what would have paid for that exchange&apos;s own recent forced exits: their losses ÷ the {ccyName()} its ordinary ask sales brought in. It never goes below the minimum edge ({pct(mm.min_edge_pct, 2, false)}) and never above this. A higher edge means only wider gaps get a bid there: fewer trades, and each win covers more of a loss. At or below the minimum edge = off (the edge stays fixed).</> },
    { label: "Edge half-life", key: "mm.adaptive_edge_half_life_hours", value: edgeHalfLife > 0 ? `${num(mm.adaptive_edge_half_life_hours, 0)} h` : "never fades",
      help: "How fast it reacts and forgets: the losses and the sales both count half as much after this long. With no new forced exits the edge falls back to the minimum." },
    { label: "Prior orders", key: "mm.adaptive_edge_prior_orders", value: num(mm.adaptive_edge_prior_orders, 0),
      help: <>This many orders of ordinary sales ({money(priorTmn)} {ccy()}) are always assumed on top, so one small exit changes nothing.{priorTmn > 0 ? <> With {num(mm.adaptive_edge_prior_orders, 0)} and no sales yet: one sale at market (about −{money(exitLoss)}) gives {pct((exitLoss * 100) / priorTmn, 2, false)}, three give {pct((exitLoss * 300) / priorTmn, 2, false)}, one stop loss (about −{money(stopLoss)}) gives {pct((stopLoss * 100) / priorTmn, 2, false)}.</> : null}</> },
  ];

  const capital: Row[] = [
    { label: equalSplit ? "Capital per exchange" : "Starting capital", key: equalSplit ? "paper.capital_per_exchange_tmn" : "paper.starting_capital_tmn",
      value: money(equalSplit ? perExchange[0] : p.starting_capital_tmn),
      help: <>Paper {ccyName()} each local exchange starts with. Total: {money(p.starting_capital_tmn)} {ccy()}.</> },
    { label: "Quote size", key: "mm.order_size_tmn", value: money(mm.order_size_tmn),
      help: `${ccyName()} per bid. An ask sells up to this much (all of it when what is held is at most 1.5× this).` },
    { label: "Smallest buy", key: "mm.min_buy_tmn", value: Number(mm.min_buy_tmn) > 0 ? money(mm.min_buy_tmn) : "off",
      help: "No buy smaller than this. No bid is placed for less (a top-up of a partly filled order included), and a resting bid is filled by the market's new trades only when they add up to at least this much at or below its price; smaller trades buy nothing. A book that trades through the bid still fills it in full. Selling is never held back by it." },
    { label: "Smallest sell", key: "mm.min_sell_tmn", value: Number(mm.min_sell_tmn) > 0 ? money(mm.min_sell_tmn) : "the exchange's own",
      help: Number(mm.min_sell_tmn) > 0
        ? `No sell order smaller than this, on every exchange (where an exchange's own smallest order is larger, that one). Coin held that is worth less at the best bid gets no ask and is not sold at market; the hold limits and the stops leave it alone, it does not stop a new bid, and it is sold together with that market's next buy. It is about the order placed, not about each fill: an ask for a whole order can still be filled in small pieces.`
        : "No minimum of our own: only each exchange's own smallest order applies (Smallest order, below). A value above 0 would be the smallest sell order on every exchange." },
    { label: "Quantity step", key: "from each exchange", value: "the exchange's own",
      help: "Every buy is a whole number of the exchange's own quantity steps for that coin, rounded down (0.01 GRAM on one exchange: 23.74, never 23.743017). The steps are read from each exchange's public market rules at the start and about once an hour. A market whose rule is not known yet gets no bid." },
    { label: "Smallest order", key: "from each exchange", value: "the exchange's own",
      help: "No order, buy or sell, under the exchange's own smallest order (the table below shows it per exchange). A leftover worth less than that is not sold on its own: it gets no ask, no sale at market, and the hold limits and stops leave it alone. It is sold together with that market's next buy, and the hold limits then count from that buy." },
  ];

  const sim = m.simulation;
  const others = m.simulations.filter((x) => x.id !== sim.id).map((x) => x.name);
  const markets: Row[] = [
    { label: "Simulation", key: "SIMULATION (environment)", value: sim.name,
      help: <>The simulation these pages show: every market here is a coin against {ccyName()}. Each simulation is a program of its own with its own paper money, fills and database{others.length ? <> (the other: {others.join(", ")})</> : null}; nothing is shared or converted between them. Switch with the button beside the title. Defined under <span className="font-mono">simulations</span> in config.yaml, where a simulation can override any value on this page for itself.</> },
    { label: "Quote currency", key: `simulations.${sim.id}.quote`, value: sim.quote_ccy,
      help: `Prices, balances, fees and PnL of this simulation are all in ${ccyName()}. The settings whose names end in _tmn are amounts in this currency.` },
    { label: "Tick offset", key: "tick_offset_seconds", value: m.tick_offset_seconds ? `${m.tick_offset_seconds} s` : "none",
      help: "Ticks sit on the clock, one every fetch interval, this long after the round time. So this simulation's requests to an exchange always fall between the other simulation's instead of on top of them (both call from the same address)." },
    { label: "Local exchanges", key: "LOCAL_EXCHANGES (.env)", value: list(m.local_exchanges),
      help: `Iranian exchanges, quoted in ${ccyName()}. Each one is run separately; nothing is compared between them.` },
    { label: "Coins", key: "COINS (.env)", value: list(m.coins),
      help: "Coins watched on every exchange. A coin missing on an exchange is simply skipped there." },
    { label: "Fetch interval", key: "fetch_interval_seconds", value: `${m.fetch_interval_seconds} s`,
      help: "How often order books (and the recent trades of the markets being quoted) are fetched. Fills, exits and PnL update on this tick." },
    { label: "Stale after", key: "stale_threshold_seconds", value: `${m.stale_threshold_seconds} s`,
      help: "A book older than this is not quoted on; coin held keeps its last mark, flagged stale." },
    { label: "Order-book levels", key: "mm.depth_levels", value: mm.depth_levels,
      help: "Levels kept from each book: the imbalance and the price of a market sell (walking the bids). No extra requests." },
    { label: "Symbol fallbacks", key: "symbol_fallbacks", value: Object.entries(m.symbol_fallbacks).map(([c, xs]) => `${c} → ${xs.join(", ")}`).join("; ") || "none",
      help: "Other names to try when an exchange lists a coin under an old ticker (e.g. GRAM is the former TON)." },
  ];

  return { quoting, fills, risk, adaptive, memory, capital, markets };
}

export default function SettingsPage() {
  const { meta, snapshot } = useLive();
  if (!meta) return <Waiting what="settings" />;
  const s = sections(meta);
  const feeRow = new Map(meta.fee_report.map((r) => [r.exchange, r]));

  return (
    <>
      <PageTitle
        title="Settings"
        info={<>
          Read-only. To change a value, edit <span className="font-mono">backend/config.yaml</span> (exchange and coin lists:{" "}
          <span className="font-mono">.env</span>) and restart; on the server, <span className="font-mono">git pull &amp;&amp; sudo bash deploy.sh</span>.
        </>}
      />

      <Section title="Quoting" description="Paper market making, spot. Every market is one coin on one exchange, quoted from its own order book only.">
        <SettingsTable rows={s.quoting} />
      </Section>

      <Section title="Fills" description="How a paper quote gets filled, from the market's own trades and book.">
        <SettingsTable rows={s.fills} />
      </Section>

      <Section title="Inventory risk" description="Coin bought by a bid is sold by an ask, or at market when one of these hits first.">
        <SettingsTable rows={s.risk} />
      </Section>

      <Section title="Adaptive edge" description="The strategy adjusting one of its own rules. Each exchange's edge follows its own forced exits only; nothing is compared between exchanges. The edge in effect now is in the Local exchanges table below. Rebuilt from the stored fills at every start, cleared by a simulation reset.">
        <SettingsTable rows={s.adaptive} />
      </Section>

      <Section title="Memory" description="Learning from results. Each market learns only from its own finished round trips; nothing is shared between markets or exchanges. Rebuilt from the stored fills at every start, cleared by a simulation reset.">
        <SettingsTable rows={s.memory} />
      </Section>

      <Section title="Capital and quote size">
        <SettingsTable rows={s.capital} />
      </Section>

      <Section title="Markets and data">
        <SettingsTable rows={s.markets} />
      </Section>

      <Section
        title="Local exchanges"
        description="Fees are each exchange's own for a basic user (level 1, no volume discount), for the pairs of this simulation. Round trip = 2 maker fills; gap needed = round trip + the edge in effect now (live: it rises after forced exits). Request budgets keep each exchange's rate limit; the simulations call from the same address and share it, so each has its own budgets."
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Exchange</TableHead>
              <TableHead className="text-right">Capital</TableHead>
              <TableHead className="text-right">Maker</TableHead>
              <TableHead className="text-right">Taker</TableHead>
              <TableHead className="text-right">Round trip</TableHead>
              <TableHead className="text-right" title="The edge in effect on this exchange right now (mm.min_edge_pct up to mm.adaptive_edge_max_pct)">Edge now</TableHead>
              <TableHead className="text-right">Gap needed</TableHead>
              <TableHead className="text-right" title="The exchange's own smallest order, buy or sell, read from its public market rules">Smallest order</TableHead>
              <TableHead className="text-right" title="exchanges.<name>.max_quoted_markets, else mm.max_quoted_markets">Markets quoted</TableHead>
              <TableHead className="text-right" title="exchanges.<name>.trade_requests_per_minute">Trades calls / min</TableHead>
              <TableHead className="text-right" title="exchanges.<name>.history_requests_per_minute: 1-minute price-history calls for the lively market check">Price history / min</TableHead>
              <TableHead className="text-right" title="exchanges.<name>.max_requests_per_minute (books + trades + price history)">All requests / min</TableHead>
              <TableHead>Symbol names</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {meta.local_exchanges.map((ex) => {
              const cfg = meta.exchanges[ex];
              const fr = feeRow.get(ex);
              const map = cfg ? Object.entries(cfg.symbol_map) : [];
              const edge = snapshot?.portfolio.exchanges[ex]?.edge_pct ?? meta.mm.min_edge_pct;
              const raised = Number(edge) > Number(meta.mm.min_edge_pct);
              const bal = snapshot?.portfolio.exchanges[ex];
              return (
                <TableRow key={ex}>
                  <TableCell><Ex name={ex} /></TableCell>
                  <TableCell className="num">{money(meta.paper.capital_split[ex])}</TableCell>
                  <TableCell className="num">{cfg ? feePct(cfg.maker_fee) : "—"}</TableCell>
                  <TableCell className="num">{cfg ? feePct(cfg.taker_fee) : "—"}</TableCell>
                  <TableCell className="num">{fr ? pct(fr.round_trip_fee_pct, 2, false) : "—"}</TableCell>
                  <TableCell className={cn("num", raised && "font-semibold text-amber-600")}>{pct(edge, 2, false)}</TableCell>
                  <TableCell className="num font-semibold">{fr ? pct(Number(fr.round_trip_fee_pct) + Number(edge), 2, false) : "—"}</TableCell>
                  <TableCell className="num">
                    {!bal ? "—"
                      : !bal.order_rules ? <span className="text-muted-foreground">not read</span>
                      : bal.rules_known === 0 ? <span className="font-semibold text-amber-600">not loaded</span>
                      : bal.min_order_varies ? "per market"
                      : bal.min_order != null ? money(bal.min_order) : "none"}
                  </TableCell>
                  <TableCell className="num">
                    {cfg ? cfg.max_quoted_markets : "—"}
                    {cfg && !cfg.own_max_quoted && <span className="ml-1 text-muted-foreground">(default)</span>}
                  </TableCell>
                  <TableCell className="num">{cfg ? cfg.trade_requests_per_minute : "—"}</TableCell>
                  <TableCell className="num">{cfg?.history_requests_per_minute ? cfg.history_requests_per_minute : <span className="text-muted-foreground">none</span>}</TableCell>
                  <TableCell className="num">{cfg?.max_requests_per_minute ? cfg.max_requests_per_minute : "not capped"}</TableCell>
                  <TableCell className="text-xs">
                    {map.length ? map.map(([c, n]) => <span key={c} className="mr-2 font-mono">{c} → {n}</span>) : <span className="text-muted-foreground">same as coin</span>}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </Section>
    </>
  );
}
