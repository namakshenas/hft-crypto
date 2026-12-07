"use client";

import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Stat, UsdtBadge, Waiting } from "@/components/common";
import { useLive, useNow } from "@/components/live-provider";
import { ago, dateTime } from "@/lib/format";
import type { ExchangeHealth } from "@/lib/types";

function StatusBadge({ h, now, staleAfter }: { h: ExchangeHealth; now: number; staleAfter: number }) {
  const age = h.last_success ? (now - new Date(h.last_success).getTime()) / 1000 : Infinity;
  if (h.status === "pending") return <Badge variant="outline">pending</Badge>;
  if (h.status === "error" || age > staleAfter)
    return <Badge variant="outline" className="border-red-300 bg-red-50 text-red-700">{h.status === "error" ? "error" : "stale"}</Badge>;
  return <Badge variant="outline" className="border-emerald-300 bg-emerald-50 text-emerald-700">ok</Badge>;
}

export default function HealthPage() {
  const { meta, snapshot } = useLive();
  const now = useNow();
  if (!meta || !snapshot) return <Waiting what="health data" />;
  const h = snapshot.health;
  const totalErrors = h.exchanges.reduce((s, e) => s + e.error_count, 0);
  // Stale = missed at least one tick. A healthy exchange is up to one interval + one tick old
  // when shown, so the 15 s quote limit would flag it while nothing is wrong.
  const staleAfter = meta.fetch_interval_seconds * 2 + 5;

  return (
    <>
      <PageTitle title="Health" />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Last tick" value={ago(h.last_tick_at, now)} sub={dateTime(h.last_tick_at)} />
        <Stat label="Tick duration" value={h.last_tick_ms === null ? "—" : `${h.last_tick_ms} ms`} sub={`every ${meta.fetch_interval_seconds}s`} />
        <Stat label="Ticks since start" value={h.ticks.toLocaleString("en-US")} />
        <Stat label="Errors since start" value={totalErrors.toLocaleString("en-US")} sub={`${h.sse_clients} live client(s)`} />
      </div>
      <Section title="Exchanges" description={`Fetched every ${meta.fetch_interval_seconds}s. Stale = no update for ${staleAfter}s (a missed tick). Pricing separately drops coin quotes older than ${meta.stale_threshold_seconds}s. USDT rate: halted = the pair isn't trading (nightly by regulation) and its last rate is held.`}>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Exchange</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>USDT rate</TableHead>
              <TableHead>Last update</TableHead>
              <TableHead className="text-right">Latency</TableHead>
              <TableHead className="text-right">Quotes</TableHead>
              <TableHead className="text-right">Errors</TableHead>
              <TableHead className="text-right">In a row</TableHead>
              <TableHead>Last error</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {h.exchanges.map((e) => (
              <TableRow key={e.exchange}>
                <TableCell><Ex name={e.exchange} /></TableCell>
                <TableCell className="text-muted-foreground">{e.kind === "local" ? "local · traded" : "international · reference"}</TableCell>
                <TableCell><StatusBadge h={e} now={now} staleAfter={staleAfter} /></TableCell>
                <TableCell className="text-xs">{e.kind === "local" ? (
                  <span className="flex items-center gap-1.5"><UsdtBadge s={h.usdt?.[e.exchange]} />
                    {h.usdt?.[e.exchange]?.state === "halted" ? <span className="text-muted-foreground">{h.usdt[e.exchange].reason}</span> : null}</span>
                ) : <span className="text-muted-foreground">—</span>}</TableCell>
                <TableCell className="font-mono text-xs tabular-nums">
                  <div>{ago(e.last_success, now)}</div>
                  <div className="text-muted-foreground">{dateTime(e.last_success)}</div>
                </TableCell>
                <TableCell className="num">{e.latency_ms === null ? "—" : `${e.latency_ms} ms`}</TableCell>
                <TableCell className="num">{e.quote_count}</TableCell>
                <TableCell className="num">{e.error_count}</TableCell>
                <TableCell className="num">{e.consecutive_errors}</TableCell>
                <TableCell className="max-w-[420px] text-xs text-muted-foreground">
                  {e.last_error ? <><span className="font-mono tabular-nums">{dateTime(e.last_error_at)}</span> · {e.last_error}</> : "—"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>
    </>
  );
}
