"use client";

import { useMemo } from "react";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Waiting } from "@/components/common";
import { EntryChart } from "@/components/entry-chart";
import { useLive } from "@/components/live-provider";
import { pct, signClass, toman } from "@/lib/format";
import type { Opportunity } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Strong green = a live signal at or above the entry threshold, light green = flagged, grey = below. */
function netClass(o: Opportunity, entryMin: number) {
  const net = Number(o.expected_net_pct);
  if (o.expected_net_pct === null) return "text-muted-foreground";
  if (o.flagged && net >= entryMin) return "bg-emerald-500/90 text-white";
  if (o.flagged) return "bg-emerald-100 text-emerald-900";
  if (net > -0.5) return "bg-muted/60 text-foreground";
  return "text-muted-foreground";
}

function Side({ side }: { side: Opportunity["side"] }) {
  if (!side) return <span className="text-xs text-muted-foreground">—</span>;
  return (
    <Badge variant="outline" className={side === "long" ? "border-emerald-300 text-emerald-700" : "border-red-300 text-red-700"}>
      {side}
    </Badge>
  );
}

export default function OpportunitiesPage() {
  const { meta, snapshot } = useLive();
  const opps = snapshot?.opportunities;

  const byKey = useMemo(() => {
    const m = new Map<string, Opportunity>();
    for (const o of opps ?? []) m.set(`${o.symbol}|${o.exchange}`, o);
    return m;
  }, [opps]);

  const leader = useMemo(() => {
    const m = new Map<string, string | null>();
    for (const o of opps ?? []) if (!m.has(o.symbol) || m.get(o.symbol) === null) m.set(o.symbol, o.lead_move_pct);
    return m;
  }, [opps]);

  if (!meta || !snapshot || !opps) return <Waiting what="signals" />;

  const st = meta.strategy;
  const locals = meta.local_exchanges;
  const entryMin = Number(st.entry_min_net_pct);
  const flagged = opps.filter((o) => o.flagged);
  const board = [...flagged, ...opps.filter((o) => !o.flagged && o.expected_net_pct !== null)].slice(0, 20);

  return (
    <>
      <PageTitle title="Opportunities">
        <span className="max-w-3xl text-xs text-muted-foreground">
          Follower strategy: the internationals lead, the locals follow. A signal needs the leader to move ≥ {pct(st.lead_min_move_pct, 2, false)} in
          {" "}{st.lead_lookback_seconds} s, one local exchange still lagging its usual premium in that direction, and an expected net
          ≥ {pct(entryMin, 2, false)} if it catches up (at its own bid/ask, after {meta.fee_type} fees on 2 fills). Trades only that one exchange.
        </span>
      </PageTitle>

      <Section
        title="Closest to entry"
        description={`Per coin, its best exchange: the weaker of leader move vs ${pct(st.lead_min_move_pct, 2, false)} and expected gross (at the average fill for the whole trade, walking the book) vs fees + ${pct(entryMin, 2, false)}. A position opens when a bar crosses the line, unless a risk limit blocks it (shown next to the bar).`}
      >
        <EntryChart coins={meta.coins} opps={opps} leadMin={Number(st.lead_min_move_pct)} entryMin={entryMin} />
      </Section>

      <Section
        title="Best current signals"
        description={flagged.length
          ? `${flagged.length} signal(s): leader moved ≥ ${pct(st.lead_min_move_pct, 2, false)} and the expected net is above the board threshold.`
          : "No live signal right now: showing the closest ones."}
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Coin</TableHead>
              <TableHead>Exchange</TableHead>
              <TableHead>Side</TableHead>
              <TableHead className="text-right" title="Average fill for the whole trade size, walking the book: buy the asks (long) or sell the bids (short)">Entry price</TableHead>
              <TableHead className="text-right" title="Leader price in Toman at this exchange's own USDT rate">Fair</TableHead>
              <TableHead className="text-right">Leader move</TableHead>
              <TableHead className="text-right" title="This exchange's usual premium over the internationals (rolling mean)">Usual premium</TableHead>
              <TableHead className="text-right" title="Premium now minus the usual premium">Lag</TableHead>
              <TableHead className="text-right" title="If it catches up to its usual premium, at its own bid/ask">Expected gross</TableHead>
              <TableHead className="text-right">Fees</TableHead>
              <TableHead className="text-right">Expected net</TableHead>
              <TableHead>Entry status</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {board.map((o) => (
              <TableRow key={`${o.symbol}-${o.exchange}`}>
                <TableCell className="font-semibold">{o.symbol}</TableCell>
                <TableCell><Ex name={o.exchange} /></TableCell>
                <TableCell><Side side={o.side} /></TableCell>
                <TableCell className="num" title={o.entry_price === null ? "The book can't fill the trade size: best price shown" : undefined}>
                  {o.entry_price === null ? <span className="text-muted-foreground">{toman(o.side === "short" ? o.bid : o.ask)}*</span> : toman(o.entry_price)}
                </TableCell>
                <TableCell className="num text-muted-foreground">{toman(o.fair)}</TableCell>
                <TableCell className={cn("num", signClass(o.lead_move_pct))}>{pct(o.lead_move_pct)}</TableCell>
                <TableCell className="num text-muted-foreground">{pct(o.baseline_pct)}</TableCell>
                <TableCell className="num">{pct(o.deviation_pct)}</TableCell>
                <TableCell className="num">{pct(o.expected_gross_pct)}</TableCell>
                <TableCell className="num text-muted-foreground">{pct(o.fee_pct, 2, false)}</TableCell>
                <TableCell className="p-1">
                  <div className={cn("num rounded-md px-2 py-1 font-semibold", netClass(o, entryMin))}>{pct(o.expected_net_pct)}</div>
                </TableCell>
                <TableCell className="text-xs text-muted-foreground">{o.blocked ?? <span className="font-medium text-emerald-700">opened</span>}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>

      <Section
        title="Lag matrix"
        description="Per coin and exchange: lag versus its usual premium over the internationals (negative = below, has to catch up upwards), expected net below."
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Coin</TableHead>
              <TableHead className="text-right" title={`International move over the last ${st.lead_lookback_seconds} s`}>Leader {st.lead_lookback_seconds}s</TableHead>
              {locals.map((ex) => <TableHead key={ex} className="text-right"><Ex name={ex} /></TableHead>)}
            </TableRow>
          </TableHeader>
          <TableBody>
            {meta.coins.map((coin) => {
              const lead = leader.get(coin) ?? null;
              return (
                <TableRow key={coin}>
                  <TableCell className="font-semibold">{coin}</TableCell>
                  <TableCell className={cn("num", signClass(lead))}>{pct(lead)}</TableCell>
                  {locals.map((ex) => {
                    const o = byKey.get(`${coin}|${ex}`);
                    if (!o) return <TableCell key={ex} className="num text-muted-foreground">n/a</TableCell>;
                    if (o.deviation_pct === null)
                      return <TableCell key={ex} className="num text-xs text-muted-foreground">{o.fair === null ? "no ref" : "warming up"}</TableCell>;
                    return (
                      <TableCell key={ex} className="p-1">
                        <div className={cn("num rounded-md px-2 py-1", netClass(o, entryMin))}
                          title={`${o.side} · premium ${pct(o.premium_pct)} vs usual ${pct(o.baseline_pct)} · fair ${toman(o.fair)} · ${o.blocked ?? "opened"}`}>
                          <div className="font-semibold">{pct(o.deviation_pct)}</div>
                          <div className="text-[11px] opacity-75">{pct(o.expected_net_pct)} net</div>
                        </div>
                      </TableCell>
                    );
                  })}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </Section>
    </>
  );
}
