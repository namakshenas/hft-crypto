"use client";

import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Stat, Waiting } from "@/components/common";
import { GapChart } from "@/components/gap-chart";
import { useLive, useNow } from "@/components/live-provider";
import { ago, ccy, ccyName, price as fmtPrice, num, pct, qty, signClass, money } from "@/lib/format";
import type { MarketRow } from "@/lib/types";
import { cn } from "@/lib/utils";

function Imb({ v }: { v: string | null }) {
  if (v === null) return <span className="text-muted-foreground">—</span>;
  const x = Number(v);
  return <span className={cn(x >= 0.6 ? "text-emerald-600" : x <= -0.6 ? "text-red-600" : "")}>{x > 0 ? "+" : ""}{num(x, 2)}</span>;
}

function QuoteCell({ price, size }: { price: string | null; size: string | null }) {
  if (!price) return <span className="text-muted-foreground">—</span>;
  return (
    <div className="leading-tight">
      <div>{fmtPrice(price)}</div>
      <div className="text-[11px] text-muted-foreground">{qty(size)}</div>
    </div>
  );
}

function QuotingTable({ rows }: { rows: MarketRow[] }) {
  if (!rows.length) return <div className="py-6 text-center text-sm text-muted-foreground">No quotes out right now.</div>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Market</TableHead>
          <TableHead className="text-right">Best bid / ask</TableHead>
          <TableHead className="text-right" title="Our resting buy: price and quantity">Our bid</TableHead>
          <TableHead className="text-right" title="Our resting sell (only what we hold, never below break-even): price and quantity">Our ask</TableHead>
          <TableHead className="text-right" title="Our ask − our bid, % of mid, vs the gap needed">Captured gap</TableHead>
          <TableHead className="text-right">Imbalance</TableHead>
          <TableHead className="text-right">Trades/min</TableHead>
          <TableHead className="text-right">Holding (cost)</TableHead>
          <TableHead className="text-right">Fills</TableHead>
          <TableHead className="text-right">Realized</TableHead>
          <TableHead>Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((m) => (
          <TableRow key={`${m.exchange}-${m.symbol}`}>
            <TableCell><Ex name={m.exchange} /> · <span className="font-semibold">{m.symbol}</span></TableCell>
            <TableCell className="num leading-tight"><div>{fmtPrice(m.bid)}</div><div className="text-muted-foreground">{fmtPrice(m.ask)}</div></TableCell>
            <TableCell className="num text-emerald-700"><QuoteCell price={m.our_bid} size={m.our_bid_qty} /></TableCell>
            <TableCell className="num text-red-700"><QuoteCell price={m.our_ask} size={m.our_ask_qty} /></TableCell>
            <TableCell className="num leading-tight">
              <div className="font-semibold">{pct(m.captured_pct, 2, false)}</div>
              <div className="text-[11px] text-muted-foreground">need {pct(m.required_pct, 2, false)}</div>
            </TableCell>
            <TableCell className="num"><Imb v={m.imbalance} /></TableCell>
            <TableCell className="num">{m.activity === null ? "—" : num(m.activity, 1)}</TableCell>
            <TableCell className="num">{Number(m.inv_qty) > 0 ? money(m.inv_cost) : "—"}</TableCell>
            <TableCell className="num">{m.fills}</TableCell>
            <TableCell className={cn("num", signClass(m.realized))}>{money(m.realized, { sign: true })}</TableCell>
            <TableCell className="text-xs">{m.status}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function AllMarkets({ rows, now, minBuyers, minMove }: { rows: MarketRow[]; now: number; minBuyers: number; minMove: number }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Market</TableHead>
          <TableHead className="text-right">Book gap</TableHead>
          <TableHead className="text-right">Captured / needed</TableHead>
          <TableHead className="text-right">Imbalance</TableHead>
          <TableHead className="text-right">Trades/min</TableHead>
          <TableHead className="text-right" title="Share of the market's own recent trades started by a buyer (those fill our ask)">Buyers</TableHead>
          <TableHead className="text-right" title="Lively market check: the typical change of the market's own price from one minute to the next over the last hour (red under the minimum: no new bid)">Price move</TableHead>
          <TableHead className="text-right" title={`Memory: the average result of the market's own finished round trips, in % of the ${ccyName()} bought (recent ones count more)`}>Memory</TableHead>
          <TableHead>Measured</TableHead>
          <TableHead>Eligible</TableHead>
          <TableHead>Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((m) => (
          <TableRow key={`${m.exchange}-${m.symbol}`} className={cn(!m.fresh && "opacity-60")}>
            <TableCell><Ex name={m.exchange} /> · <span className="font-semibold">{m.symbol}</span></TableCell>
            <TableCell className="num">{pct(m.spread_pct, 2, false)}</TableCell>
            <TableCell className="num">
              {m.captured_pct === null ? "—" : <>{pct(m.captured_pct, 2, false)} <span className="text-muted-foreground">/ {pct(m.required_pct, 2, false)}</span></>}
            </TableCell>
            <TableCell className="num"><Imb v={m.imbalance} /></TableCell>
            <TableCell className="num">{m.activity === null ? "—" : num(m.activity, 2)}</TableCell>
            <TableCell className={cn("num", m.buyer_share_pct !== null && Number(m.buyer_share_pct) < minBuyers && "text-red-600")}>
              {m.buyer_share_pct === null ? "—" : pct(m.buyer_share_pct, 0, false)}
            </TableCell>
            <TableCell className={cn("num", minMove > 0 && m.move_pct !== null && Number(m.move_pct) < minMove && "text-red-600")}>
              {m.move_pct === null ? "—" : pct(m.move_pct, 2, false)}
            </TableCell>
            <TableCell className={cn("num", signClass(Number(m.learned_pct).toFixed(2)))} title={m.off ? "Switched off by its own record: no new bid until its round trips have faded" : undefined}>
              {Number(m.learned_trips) > 0 ? pct(m.learned_pct, 2) : "—"}
              {m.off ? <span className="ml-1 font-sans text-xs text-muted-foreground">off</span> : null}
            </TableCell>
            <TableCell className="font-mono text-xs tabular-nums text-muted-foreground">{m.activity_at ? ago(m.activity_at, now) : "not yet"}</TableCell>
            <TableCell>{m.eligible ? <Badge variant="outline" className="border-emerald-300 bg-emerald-50 text-emerald-700">yes</Badge> : <span className="text-xs text-muted-foreground">no</span>}</TableCell>
            <TableCell className="text-xs">{m.status}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export default function MarketsPage() {
  const { meta, snapshot } = useLive();
  const now = useNow();
  if (!meta || !snapshot) return <Waiting what="markets" />;
  const markets = snapshot.markets;
  const quoting = markets.filter((m) => m.our_bid || m.our_ask);
  const order = new Map(meta.local_exchanges.map((ex, i) => [ex, i]));
  const all = [...markets].sort((a, b) =>
    (order.get(a.exchange) ?? 0) - (order.get(b.exchange) ?? 0) || Number(b.score ?? -1) - Number(a.score ?? -1) || a.symbol.localeCompare(b.symbol));
  const mm = meta.mm;

  return (
    <>
      <PageTitle
        title="Markets"
        info={<>
          Every market is one coin on one exchange, run on its own (its own book and its own trades). Quotes sit one price step inside
          the best bid and ask, {money(mm.order_size_tmn)} {ccy()} each, and are renewed every {meta.fetch_interval_seconds} s.
        </>}
      />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Quoting now" value={quoting.length} sub={`of ${markets.length} markets`} />
        <Stat label="Eligible" value={markets.filter((m) => m.eligible).length} sub="every quoting rule passes" />
        <Stat label="Fees paid by the gap" value={markets.filter((m) => m.fresh && m.captured_pct !== null && Number(m.captured_pct) >= Number(m.required_pct)).length} sub="markets at ≥ 100%" />
        <Stat label="Fills" value={snapshot.portfolio.totals.fills} sub={`${snapshot.portfolio.totals.sells} sells`} />
      </div>

      <Section
        title="Gap versus fees"
        description={<>Captured gap ÷ gap needed (2 maker fees + {pct(mm.min_edge_pct, 2, false)} edge{Number(mm.adaptive_edge_max_pct) > Number(mm.min_edge_pct) ? ", a higher edge on an exchange after its forced exits" : ""}{Number(mm.learning_weight) > 0 ? ", more where the market's own round trips lost" : ""}), best markets first. Past the line the gap pays the fees; dark green = quoting now. A market also needs ≥ {num(mm.min_trades_per_minute, 1)} of its own trades per minute, buyers starting ≥ {pct(mm.min_buyer_share_pct, 0, false)} of them, a book gap ≤ {pct(mm.max_spread_pct, 1, false)}{Number(mm.max_exit_drop_pct) > 0 ? <>, and bids deep enough to sell one order back within {pct(mm.max_exit_drop_pct, 1, false)}</> : null}.</>}
      >
        <GapChart markets={markets} />
      </Section>

      <Section title="Quoting now" description="Our resting quotes. A bid fills when the market's own new trades print at or below it (or its book trades through it); an ask likewise at or above. Spot only: an ask sells only what we hold.">
        <QuotingTable rows={quoting} />
      </Section>

      <Section title="All markets" description={`Per exchange, best first. Trades per minute and the buyers' share of them come from each exchange's recent-trades list over ${mm.activity_window_minutes} min; markets are measured in turn.${Number(mm.min_price_move_pct) > 0 ? ` Price move = the typical change of the market's own price from one minute to the next over the last ${mm.price_move_window_minutes} min, from the exchange's 1-minute price history; under ${Number(mm.min_price_move_pct)}% the market gets no new bid (still price).` : ""} Memory = the average result of the market's own finished round trips (% of the ${ccyName()} bought, recent ones count more); a loss there raises the gap it needs${Number(mm.proven_min_trips) > 0 ? `, and a market with ${Number(mm.proven_min_trips)} or more remembered round trips whose memory is not above ${Number(mm.proven_min_memory_pct)}% is switched off ("off") until they fade` : ""}.`}>
        <AllMarkets rows={all} now={now} minBuyers={Number(mm.min_buyer_share_pct)} minMove={Number(mm.min_price_move_pct)} />
      </Section>
    </>
  );
}
