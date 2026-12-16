"use client";

import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Stat, Waiting } from "@/components/common";
import { useLive, useNow } from "@/components/live-provider";
import { ago, dateTime } from "@/lib/format";
import type { ExchangeHealth } from "@/lib/types";

const mb = (bytes: number) => (bytes / 1e6).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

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
  const totalErrors = h.exchanges.reduce((s, e) => s + e.error_count + e.trade_errors, 0);
  // Stale = missed at least one tick. A healthy exchange is up to one interval + one tick old
  // when shown, so the 15 s quote limit would flag it while nothing is wrong.
  const staleAfter = meta.fetch_interval_seconds * 2 + 5;
  // Traffic at the pace of the last minute. The server's traffic is limited, and both
  // simulations download: this is the share of the one on screen.
  const perHour = h.exchanges.reduce((s, e) => s + (e.download_bytes_last_minute ?? 0), 0) * 60;

  return (
    <>
      <PageTitle title="Health" />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Last tick" value={ago(h.last_tick_at, now)} sub={dateTime(h.last_tick_at)} />
        <Stat label="Tick duration" value={h.last_tick_ms === null ? "—" : `${h.last_tick_ms} ms`} sub={`every ${meta.fetch_interval_seconds}s`} />
        <Stat label="Ticks since start" value={h.ticks.toLocaleString("en-US")} />
        <Stat label="Errors since start" value={totalErrors.toLocaleString("en-US")} sub={`${h.sse_clients} live client(s)`} />
        <Stat label="Download" value={`${mb(perHour)} MB/h`} sub={`from the exchanges · ${mb(perHour * 24 * 30 / 1000)} GB in 30 days`} />
      </div>
      <Section title="Exchanges" description={`Order books every ${meta.fetch_interval_seconds}s; recent trades only for the markets being quoted or held, within each exchange's per-minute budget (Settings). Stale = no update for ${staleAfter}s (a missed tick). Quotes older than ${meta.stale_threshold_seconds}s are not quoted on.`}>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Exchange</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Last update</TableHead>
              <TableHead className="text-right">Latency</TableHead>
              <TableHead className="text-right">Books</TableHead>
              <TableHead className="text-right" title="Recent-trades calls in the last minute / budget per minute">Trades calls</TableHead>
              <TableHead className="text-right" title="1-minute price-history calls in the last minute / budget per minute (the lively market check)">Price history</TableHead>
              <TableHead className="text-right" title="Downloaded from this exchange by this simulation: at the pace of the last minute, and since the backend started">Download</TableHead>
              <TableHead className="text-right">Errors</TableHead>
              <TableHead className="text-right">In a row</TableHead>
              <TableHead>Last error</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {h.exchanges.map((e) => (
              <TableRow key={e.exchange}>
                <TableCell><Ex name={e.exchange} /></TableCell>
                <TableCell><StatusBadge h={e} now={now} staleAfter={staleAfter} /></TableCell>
                <TableCell className="font-mono text-xs tabular-nums">
                  <div>{ago(e.last_success, now)}</div>
                  <div className="text-muted-foreground">{dateTime(e.last_success)}</div>
                </TableCell>
                <TableCell className="num">{e.latency_ms === null ? "—" : `${e.latency_ms} ms`}</TableCell>
                <TableCell className="num">{e.quote_count}</TableCell>
                <TableCell className="num">{e.trade_requests_last_minute} / {meta.exchanges[e.exchange]?.trade_requests_per_minute ?? "—"}</TableCell>
                <TableCell className="num">{meta.exchanges[e.exchange]?.history_requests_per_minute ? `${e.history_requests_last_minute} / ${meta.exchanges[e.exchange].history_requests_per_minute}` : "—"}</TableCell>
                <TableCell className="num">
                  <div>{mb((e.download_bytes_last_minute ?? 0) * 60)} MB/h</div>
                  <div className="text-muted-foreground">{mb(e.download_bytes ?? 0)} MB</div>
                </TableCell>
                <TableCell className="num" title="order-book errors + recent-trades errors + price-history errors">{e.error_count} + {e.trade_errors} + {e.history_errors}</TableCell>
                <TableCell className="num">{e.consecutive_errors}</TableCell>
                <TableCell className="max-w-[420px] text-xs text-muted-foreground">
                  {e.last_error ? <div><span className="font-mono tabular-nums">{dateTime(e.last_error_at)}</span> · {e.last_error}</div> : null}
                  {e.last_trade_error ? <div>trades · {e.last_trade_error}</div> : null}
                  {e.last_history_error ? <div>price history · {e.last_history_error}</div> : null}
                  {e.rules_error ? <div>order rules · {e.rules_error}</div> : null}
                  {!e.last_error && !e.last_trade_error && !e.last_history_error && !e.rules_error ? "—" : null}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>
    </>
  );
}
