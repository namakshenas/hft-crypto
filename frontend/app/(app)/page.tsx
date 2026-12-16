"use client";

import { TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, GridTable, PageTitle, Section, StaleBadge, Waiting } from "@/components/common";
import { useLive } from "@/components/live-provider";
import { ccyName, num, pct, price } from "@/lib/format";
import type { BookCell } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Book imbalance -1..+1: green when buyers are heavier, red when sellers are. */
function Imbalance({ v }: { v: string | null }) {
  if (v === null) return <span className="text-muted-foreground">—</span>;
  const x = Number(v);
  return <span className={cn(x >= 0.6 ? "text-emerald-600" : x <= -0.6 ? "text-red-600" : "text-muted-foreground")}>{x > 0 ? "+" : ""}{num(x, 2)}</span>;
}

/** One exchange's three columns for a coin. `first`: the first exchange (the Coin column's right
 *  line already separates it, so no left line). */
function Cell({ c, need, first }: { c: BookCell | null; need: number | null; first: boolean }) {
  const edge = !first && "border-l";
  if (!c) return <TableCell className={cn(edge, "text-center text-muted-foreground")} colSpan={3}>not listed</TableCell>;
  const wide = need !== null && Number(c.spread_pct) >= need;
  return (
    <>
      <TableCell className={cn("num leading-tight", edge, c.stale && "opacity-50")}>
        <div>{price(c.bid)}</div>
        <div className="text-muted-foreground">{price(c.ask)}</div>
      </TableCell>
      <TableCell className={cn("num", wide ? "font-semibold text-emerald-700" : "text-muted-foreground", c.stale && "opacity-50")}>
        {pct(c.spread_pct, 2, false)}
      </TableCell>
      <TableCell className="num">{c.stale ? <StaleBadge /> : <Imbalance v={c.imbalance} />}</TableCell>
    </>
  );
}

export default function LivePricesPage() {
  const { meta, snapshot } = useLive();
  if (!meta || !snapshot) return <Waiting what="prices" />;
  // 2 maker fees + the edge in effect on that exchange right now (it rises after forced exits)
  const need = new Map(meta.fee_report.map((r) => {
    const edge = snapshot.portfolio.exchanges[r.exchange]?.edge_pct;
    return [r.exchange, edge == null ? Number(r.gap_needed_pct) : Number(r.round_trip_fee_pct) + Number(edge)];
  }));

  return (
    <>
      <PageTitle
        title="Live prices"
        info={<>{ccyName()} pairs. Each coin on each exchange is its own market; nothing is compared across exchanges. Updates every {meta.fetch_interval_seconds} s.</>}
      />
      <Section
        bare
        title="Order books"
        description={<>Best bid (top) and ask (bottom), the book&apos;s own gap (green when it is at least the gap a quote needs on that exchange: 2 maker fees + the edge in effect there now), and its imbalance over the top {meta.mm.imbalance_levels} levels (+1 all buyers, −1 all sellers).</>}
      >
        <GridTable>
          <TableHeader className="bg-muted/30 [&_th]:h-8">
            <TableRow className="hover:bg-transparent">
              <TableHead rowSpan={2} className="sticky left-0 z-10 border-r bg-card align-bottom">Coin</TableHead>
              {meta.local_exchanges.map((ex, i) => (
                <TableHead key={ex} colSpan={3} className={cn("text-center", i > 0 && "border-l")}><Ex name={ex} /></TableHead>
              ))}
            </TableRow>
            <TableRow className="hover:bg-transparent [&_th]:text-[11px] [&_th]:font-normal [&_th]:uppercase [&_th]:tracking-wide [&_th]:text-muted-foreground">
              {meta.local_exchanges.map((ex, i) => [
                <TableHead key={`${ex}-p`} className={cn("text-right", i > 0 && "border-l")}>Bid / ask</TableHead>,
                <TableHead key={`${ex}-g`} className="text-right">Gap</TableHead>,
                <TableHead key={`${ex}-i`} className="text-right">Imbal.</TableHead>,
              ])}
            </TableRow>
          </TableHeader>
          <TableBody>
            {snapshot.prices.rows.map((r) => (
              <TableRow key={r.coin} className="group">
                <TableCell className="sticky left-0 z-10 border-r bg-card font-semibold group-hover:bg-muted">{r.coin}</TableCell>
                {meta.local_exchanges.map((ex, i) => (
                  <Cell key={ex} c={r.exchanges[ex] ?? null} need={need.get(ex) ?? null} first={i === 0} />
                ))}
              </TableRow>
            ))}
          </TableBody>
        </GridTable>
      </Section>
    </>
  );
}
