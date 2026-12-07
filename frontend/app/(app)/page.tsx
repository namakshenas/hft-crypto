"use client";

import { Fragment } from "react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, StaleBadge, Stat, Waiting, UsdtBadge } from "@/components/common";
import { useLive } from "@/components/live-provider";
import { pct, titleCase, toman } from "@/lib/format";
import type { PriceRow } from "@/lib/types";
import { cn } from "@/lib/utils";

function BidAsk({ bid, ask, stale, muted, title }: { bid?: string; ask?: string; stale?: boolean; muted?: boolean; title?: string }) {
  if (!bid || !ask) return <div className="num text-muted-foreground">—</div>;
  return (
    <div className={cn("num text-xs leading-5", stale && "opacity-35")} title={title}>
      <div className={muted ? "text-emerald-700/70" : "text-emerald-700"}>{toman(bid)}</div>
      <div className={muted ? "text-red-700/70" : "text-red-700"}>{toman(ask)}</div>
    </div>
  );
}

function Premium({ value }: { value?: string | null }) {
  if (value === null || value === undefined) return <div className="num text-xs text-muted-foreground">—</div>;
  const x = Number(value);
  const cls = Math.abs(x) < 0.25 ? "text-muted-foreground" : x > 0 ? "text-amber-700" : "text-sky-700";
  return <div className={cn("num text-xs", cls)}>{pct(value)}</div>;
}

/** Tooltip: each international exchange converted at this local exchange's USDT/TMN rate. */
function breakdown(row: PriceRow, local: string, intls: string[]): string {
  return intls
    .map((iex) => {
      const s = row.synthetic[iex]?.[local];
      return `${titleCase(iex)}: ${s ? `${toman(s.bid)} / ${toman(s.ask)}` : "—"}`;
    })
    .join("\n");
}

export default function PricesPage() {
  const { meta, snapshot } = useLive();
  if (!meta || !snapshot) return <Waiting what="prices" />;

  const locals = meta.local_exchanges;
  const intls = meta.international_exchanges;
  const usdt = snapshot.prices.usdt;
  const stable = meta.quote_stablecoin;

  return (
    <>
      <PageTitle title="Live prices">
        <span className="text-xs text-muted-foreground">All prices in Toman.</span>
      </PageTitle>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {locals.map((ex) => {
          const q = usdt[ex] ?? null;
          return (
            <Stat
              key={ex}
              label={`${titleCase(ex)} · ${stable}/TMN`}
              value={q ? toman(q.bid) : "—"}
              sub={q ? <>ask {toman(q.ask)} {q.state ? <UsdtBadge s={q} /> : q.stale ? <StaleBadge /> : null}</> : "no quote"}
              valueClass={!q || q.state === "none" || (!q.state && q.stale) ? "opacity-40" : undefined}
            />
          );
        })}
      </div>

      <Section
        title="Coin × exchange"
        description={<>Local bid/ask next to <b className="font-medium">Ref</b>: the international median ({intls.map(titleCase).join(", ")}) converted at that exchange&apos;s own {stable}/TMN rate. Hover a Ref cell for each exchange. Internationals are reference only, never traded.</>}
        action={
          <div className="flex shrink-0 flex-col items-end gap-0.5 text-[11px] text-muted-foreground">
            <span><span className="text-emerald-700">■</span> bid · <span className="text-red-700">■</span> ask</span>
            <span><span className="text-amber-700">+</span> premium · <span className="text-sky-700">−</span> discount</span>
          </div>
        }
      >
        {/* Separate borders (not collapsed) so the sticky Coin column keeps its lines while scrolling;
            every cell draws its own bottom/left line and the wrapper draws the outer frame. */}
        <div className="overflow-hidden rounded-md border">
        <Table className="border-separate border-spacing-0 [&_td]:border-border [&_th]:border-border">
          <TableHeader className="bg-muted/30 [&_th]:h-8 [&_th]:border-b">
            <TableRow className="hover:bg-transparent">
              <TableHead rowSpan={2} className="sticky left-0 z-10 border-r bg-card align-bottom">Coin</TableHead>
              {locals.map((ex, i) => (
                <TableHead key={ex} colSpan={3} className={cn("text-center", i > 0 && "border-l")}><Ex name={ex} /></TableHead>
              ))}
            </TableRow>
            <TableRow className="hover:bg-transparent [&_th]:text-[11px] [&_th]:font-normal [&_th]:uppercase [&_th]:tracking-wide [&_th]:text-muted-foreground">
              {locals.map((ex, i) => (
                <Fragment key={ex}>
                  <TableHead className={cn("text-right", i > 0 && "border-l")}>Local</TableHead>
                  <TableHead className="text-right" title="Local mid vs Ref mid">Prem.</TableHead>
                  <TableHead className="bg-muted/40 text-right">Ref</TableHead>
                </Fragment>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody className="[&_td]:border-b [&_tr:last-child_td]:border-b-0">
            {snapshot.prices.rows.map((row) => (
              <TableRow key={row.coin} className="group">
                <TableCell className="sticky left-0 z-10 border-r bg-card group-hover:bg-muted">
                  <div className="font-semibold">{row.coin}</div>
                  <div className="font-mono text-[11px] tabular-nums text-muted-foreground" title="Fair value: median of all international prices converted at every local USDT/TMN rate">
                    {row.fair ? toman(row.fair) : "—"}
                  </div>
                </TableCell>
                {locals.map((ex, i) => {
                  const q = row.locals[ex];
                  const ref = row.reference?.[ex];
                  return (
                    <Fragment key={ex}>
                      <TableCell className={cn(i > 0 && "border-l")}>
                        <BidAsk bid={q?.bid} ask={q?.ask} stale={q?.stale} title={q?.stale ? "stale: older than the freshness limit" : undefined} />
                      </TableCell>
                      <TableCell className="align-middle">
                        {q && !q.stale ? <Premium value={q.premium_pct} /> : <div className="num text-xs text-muted-foreground">—</div>}
                      </TableCell>
                      <TableCell className="bg-muted/40">
                        <BidAsk bid={ref?.bid} ask={ref?.ask} muted title={ref ? breakdown(row, ex, intls) : undefined} />
                      </TableCell>
                    </Fragment>
                  );
                })}
              </TableRow>
            ))}
          </TableBody>
        </Table>
        </div>
      </Section>
    </>
  );
}
