"use client";

import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Waiting } from "@/components/common";
import { useLive } from "@/components/live-provider";
import { num, pct, signClass, titleCase, toman } from "@/lib/format";
import type { Opportunity } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Color by net spread: strong green = meets entry threshold, light green = flagged, grey = below. */
function netClass(net: number, flagMin: number, entryMin: number) {
  if (net >= entryMin) return "bg-emerald-500/90 text-white";
  if (net > flagMin) return "bg-emerald-100 text-emerald-900";
  if (net > -0.5) return "bg-muted/60 text-foreground";
  return "text-muted-foreground";
}

function Hint({ o }: { o: Opportunity }) {
  if (!o.hint) return <span className="text-xs text-muted-foreground">no ref</span>;
  return (
    <Badge variant="outline" className={o.hint.side === "rich" ? "border-amber-300 text-amber-800" : "border-sky-300 text-sky-800"}
      title="The leg furthest from international fair value: expected to move back">
      {titleCase(o.hint.exchange)} {o.hint.side} {pct(o.hint.deviation_pct)}
    </Badge>
  );
}

export default function OpportunitiesPage() {
  const { meta, snapshot } = useLive();
  const [coin, setCoin] = useState<string | null>(null);
  const opps = snapshot?.opportunities;

  const byKey = useMemo(() => {
    const m = new Map<string, Opportunity>();
    for (const o of opps ?? []) m.set(`${o.symbol}|${o.buy_exchange}|${o.sell_exchange}`, o);
    return m;
  }, [opps]);

  if (!meta || !snapshot || !opps) return <Waiting what="spreads" />;

  const selected = coin ?? meta.coins[0];
  const locals = meta.local_exchanges;
  const flagMin = Number(meta.min_net_spread_pct);
  const entryMin = Number(meta.strategy.entry_min_net_spread_pct);
  const flagged = opps.filter((o) => o.flagged);
  const board = (flagged.length ? flagged : opps).slice(0, 20);

  return (
    <>
      <PageTitle title="Opportunities">
        <span className="text-xs text-muted-foreground">
          Net = gross spread − {meta.fee_type} fees on 4 fills (open + close, both legs). Entry needs net ≥ {pct(entryMin, 2, false)} (also measured only to the spread&apos;s rolling mean, where take-profit exits) and z ≥ {num(meta.strategy.entry_min_zscore, 1)} for {meta.strategy.entry_confirm_ticks} tick{meta.strategy.entry_confirm_ticks === 1 ? "" : "s"}.
        </span>
      </PageTitle>

      <Section
        title={`Spread matrix · ${selected}`}
        description="Rows: buy at ask (long). Columns: sell at bid (short). Cell: net spread, gross below."
        action={
          <Select value={selected} onValueChange={setCoin}>
            <SelectTrigger size="sm" className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>
              {meta.coins.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}
            </SelectContent>
          </Select>
        }
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Buy ↓ / Sell →</TableHead>
              {locals.map((b) => <TableHead key={b} className="text-right"><Ex name={b} /></TableHead>)}
            </TableRow>
          </TableHeader>
          <TableBody>
            {locals.map((a) => (
              <TableRow key={a}>
                <TableCell><Ex name={a} /></TableCell>
                {locals.map((b) => {
                  if (a === b) return <TableCell key={b} className="num text-muted-foreground">—</TableCell>;
                  const o = byKey.get(`${selected}|${a}|${b}`);
                  if (!o) return <TableCell key={b} className="num text-muted-foreground">n/a</TableCell>;
                  const net = Number(o.net_pct);
                  return (
                    <TableCell key={b} className="p-1">
                      <div className={cn("num rounded-md px-2 py-1", netClass(net, flagMin, entryMin))}
                        title={`Buy ${a} @ ${toman(o.buy_ask)} · sell ${b} @ ${toman(o.sell_bid)} · fees ${pct(o.fee_pct, 2, false)} · z ${num(o.zscore)}`}>
                        <div className="font-semibold">{pct(o.net_pct)}</div>
                        <div className="text-[11px] opacity-75">{pct(o.gross_pct)} gross</div>
                      </div>
                    </TableCell>
                  );
                })}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>

      <Section
        title="Best current opportunities"
        description={flagged.length ? `${flagged.length} pair(s) above the ${pct(flagMin, 2, false)} net threshold.` : "Nothing above the net threshold right now: showing the closest pairs."}
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Coin</TableHead>
              <TableHead>Buy at</TableHead>
              <TableHead className="text-right">Ask</TableHead>
              <TableHead>Sell at</TableHead>
              <TableHead className="text-right">Bid</TableHead>
              <TableHead className="text-right">Gross</TableHead>
              <TableHead className="text-right">Fees</TableHead>
              <TableHead className="text-right">Net</TableHead>
              <TableHead className="text-right" title="Net if the spread only converges to its rolling mean (where take-profit exits)">Net to mean</TableHead>
              <TableHead className="text-right">Z-score</TableHead>
              <TableHead>Entry status</TableHead>
              <TableHead>Direction hint</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {board.map((o) => {
              const net = Number(o.net_pct);
              return (
                <TableRow key={`${o.symbol}-${o.buy_exchange}-${o.sell_exchange}`}>
                  <TableCell className="font-semibold">{o.symbol}</TableCell>
                  <TableCell><Ex name={o.buy_exchange} /></TableCell>
                  <TableCell className="num">{toman(o.buy_ask)}</TableCell>
                  <TableCell><Ex name={o.sell_exchange} /></TableCell>
                  <TableCell className="num">{toman(o.sell_bid)}</TableCell>
                  <TableCell className="num">{pct(o.gross_pct)}</TableCell>
                  <TableCell className="num text-muted-foreground">{pct(o.fee_pct, 2, false)}</TableCell>
                  <TableCell className="p-1">
                    <div className={cn("num rounded-md px-2 py-1 font-semibold", netClass(net, flagMin, entryMin))}>{pct(o.net_pct)}</div>
                  </TableCell>
                  <TableCell className={cn("num", signClass(o.expected_net_pct))}>{o.expected_net_pct === null ? "—" : pct(o.expected_net_pct)}</TableCell>
                  <TableCell className="num" title={o.samples ? `${o.samples} samples, mean ${pct(o.mean_pct)}` : "warming up"}>
                    {o.zscore === null ? <span className="text-muted-foreground">warming up</span> : num(o.zscore)}
                  </TableCell>
                  <TableCell className="text-xs text-muted-foreground">{o.blocked ?? <span className="font-medium text-emerald-700">entry</span>}</TableCell>
                  <TableCell><Hint o={o} /></TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </Section>
    </>
  );
}
