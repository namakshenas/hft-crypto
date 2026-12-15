"use client";

import { useEffect, useState } from "react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Signed, Stat, Waiting } from "@/components/common";
import { useSquareCount } from "@/components/gap-chart";
import { apiFetch } from "@/components/live-provider";
import { bandOf, RatingBar, ScoreMeter } from "@/components/score-meter";
import { ccy, ccyName, dateTime, duration, num, pct, signClass, time, money } from "@/lib/format";
import type { Performance, Rating, TripStats } from "@/lib/types";
import { cn } from "@/lib/utils";

const REFRESH_MS = 60_000;

function usePerformance() {
  const [data, setData] = useState<Performance | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      apiFetch<Performance>("/api/performance")
        .then((p) => { if (alive) { setData(p); setError(null); } })
        .catch((e) => { if (alive) setError(e instanceof Error ? e.message : String(e)); });
    load();
    const id = setInterval(load, REFRESH_MS);
    return () => { alive = false; clearInterval(id); };
  }, []);
  return { data, error };
}

const minutes = (v: string | null) => (v === null ? "—" : duration(Number(v) * 60));
const ratio = (v: string | null, d = 2) => (v === null ? "—" : num(v, d));

/** A rating's own number, in its own unit. */
function ratingValue(r: Rating, p: Performance): string {
  if (r.key === "profit_factor" && p.no_losing_round_trips) return "no losing round trip";
  if (r.value === null) {
    if (r.key === "sharpe") return `needs ${p.needs.hourly_returns} finished hours (${p.hourly_returns} so far)`;
    if (r.key === "profit_factor") return `needs ${p.needs.round_trips} round trips (${p.round_trips.count} so far)`;
    return "needs 1 hour of trading";
  }
  if (r.key === "return_per_day_pct") return `${pct(r.value, 2)} a day`;
  if (r.key === "max_drawdown_pct") return `${pct(r.value, 2, false)} of the capital`;
  return num(r.value, 2);
}

const anchor = (r: Rating, v: string) =>
  r.key === "return_per_day_pct" ? pct(v, 2) : r.key === "max_drawdown_pct" ? pct(v, 0, false) : num(v, 1);

function Ratings({ p }: { p: Performance }) {
  const { ref, count } = useSquareCount();
  return (
    <div className="space-y-2.5 sm:space-y-1.5">
      {p.ratings.map((r, idx) => {
        const rated = r.rating === null ? null : Number(r.rating);
        return (
          <div key={r.key} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm sm:flex-nowrap">
            <div className="min-w-0 flex-1 truncate font-medium sm:w-36 sm:flex-none">{r.label}</div>
            <div ref={idx === 0 ? ref : undefined} className="order-last w-full min-w-0 sm:order-none sm:w-auto sm:flex-1">
              <RatingBar rating={rated} count={count} />
            </div>
            <div className={cn("w-12 shrink-0 text-right font-mono tabular-nums sm:w-14", rated === null ? "text-muted-foreground" : cn("font-semibold", bandOf(rated).text))}>
              {rated === null ? "—" : num(rated, 0)}
            </div>
            {/* phones: its own line under the squares, free to wrap */}
            <div className="order-last w-full min-w-0 text-xs leading-tight text-muted-foreground sm:order-none sm:w-64 sm:flex-none lg:w-80">
              <div className="font-mono tabular-nums text-foreground sm:truncate" title={ratingValue(r, p)}>{ratingValue(r, p)}</div>
              <div className="sm:truncate">weight {num(r.weight_pct, 0)}% · 0 at {anchor(r, r.poor_at)}, 100 at {anchor(r, r.strong_at)}</div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function TripCells({ s }: { s: TripStats }) {
  return (
    <>
      <TableCell className="num">{s.count}</TableCell>
      <TableCell className="num">{s.win_rate_pct === null ? "—" : pct(s.win_rate_pct, 0, false)}</TableCell>
      <TableCell className="num">{s.forced}</TableCell>
      <TableCell className={cn("num font-semibold", signClass(s.result))}>{money(s.result, { sign: true })}</TableCell>
      <TableCell className={cn("num", signClass(s.expectancy))}>{money(s.expectancy, { sign: true })}</TableCell>
      <TableCell className="num">{minutes(s.median_minutes)}</TableCell>
    </>
  );
}

function TripHead({ first }: { first: string }) {
  return (
    <TableHeader>
      <TableRow>
        <TableHead>{first}</TableHead>
        <TableHead className="text-right">Round trips</TableHead>
        <TableHead className="text-right" title="Round trips that ended with a gain">Won</TableHead>
        <TableHead className="text-right" title="Round trips ended by the hold limit, the hard limit, the soft stop or the hard stop">Forced</TableHead>
        <TableHead className="text-right" title={`Realized PnL after all fees, ${ccyName()}`}>Result</TableHead>
        <TableHead className="text-right" title="Result ÷ round trips">Average</TableHead>
        <TableHead className="text-right" title="Median time from the first buy until all is sold">Time</TableHead>
      </TableRow>
    </TableHeader>
  );
}

export default function PerformancePage() {
  const { data: p, error } = usePerformance();
  if (!p) return error ? <div className="py-10 text-center text-sm text-red-600">Performance not loaded: {error}</div> : <Waiting what="performance" />;
  const score = p.score === null ? null : Number(p.score);
  const band = score === null ? null : bandOf(score);
  const t = p.round_trips;

  return (
    <>
      <PageTitle
        title="Performance"
        info="Measured from the first fill, refreshed every minute. A summary of the past of a paper model, not a forecast."
      >
        <span className="text-xs text-muted-foreground">
          {p.started_at ? <>Since {dateTime(p.started_at)} ({duration(Number(p.hours) * 3600)}), {p.fills} {p.fills === 1 ? "fill" : "fills"} · </> : <>No fills yet · </>}
          as of {time(p.as_of)}
        </span>
      </PageTitle>

      <Section
        title="Overall performance"
        description={<>
          One score from 0 to 100, built from the four numbers below. 50 is break-even: under it the simulation loses money, over it it earns.
          Each number is rated on a straight line from 0 to 100 between the two values shown; the score is their weighted mean. A number
          without enough data is left out until it has it.
        </>}
      >
        <div className="space-y-5">
          <div className="flex flex-wrap items-end gap-x-4 gap-y-1">
            <div className={cn("font-mono text-5xl font-semibold tabular-nums", band ? band.text : "text-muted-foreground")}>{score === null ? "—" : num(score, 0)}</div>
            <div className="pb-1 text-sm text-muted-foreground">of 100</div>
            <div className={cn("pb-0.5 text-2xl font-semibold", band ? band.text : "text-muted-foreground")}>{band ? band.name : "Not enough data yet"}</div>
          </div>
          <ScoreMeter score={score} />
          <Ratings p={p} />
        </div>
      </Section>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Stat label={`Net PnL (${ccy()})`} value={<Signed value={p.net_pnl}>{money(p.net_pnl, { sign: true })}</Signed>} sub={`${pct(p.return_pct, 2)} of the capital`} />
        <Stat label="Per day" value={<Signed value={p.pnl_per_day}>{money(p.pnl_per_day, { sign: true })}</Signed>} sub={p.return_per_day_pct === null ? "needs 1 hour" : `${pct(p.return_per_day_pct, 2)} a day`} />
        <Stat label="Max drawdown" value={Number(p.max_drawdown_tmn) > 0 ? `-${money(p.max_drawdown_tmn)}` : "0"} valueClass={Number(p.max_drawdown_tmn) > 0 ? "text-red-600" : undefined}
          sub={<><div>{pct(p.max_drawdown_pct, 2, false)} from the high</div><div>now {pct(p.current_drawdown_pct, 2, false)} under it</div></>} />
        <Stat label="Sharpe ratio" value={ratio(p.sharpe, 1)} valueClass={signClass(p.sharpe)}
          sub={p.sharpe === null ? `needs ${p.needs.hourly_returns} h (${p.hourly_returns} so far)` : `Sortino ${ratio(p.sortino, 1)} · ${p.hourly_returns} h`} />
        <Stat label="Profit factor" value={p.no_losing_round_trips ? "∞" : ratio(p.profit_factor)} valueClass={p.profit_factor === null ? undefined : signClass(Number(p.profit_factor) - 1)}
          sub={p.profit_factor === null && !p.no_losing_round_trips ? `needs ${p.needs.round_trips} round trips` : "gains ÷ losses"} />
        <Stat label="Winning round trips" value={t.win_rate_pct === null ? "—" : pct(t.win_rate_pct, 1, false)} sub={`${t.wins} of ${t.count} · ${p.open_round_trips} open`} />
        <Stat label="Average win / loss" value={ratio(t.payoff_ratio)} sub={<><div>win {money(t.avg_win, { sign: true })}</div><div>loss {money(t.avg_loss, { sign: true })}</div></>} />
        <Stat label="Per round trip" value={<Signed value={t.expectancy}>{money(t.expectancy, { sign: true })}</Signed>} sub={`median ${minutes(t.median_minutes)}`} />
        <Stat label="Fees paid" value={money(p.fees_paid)} sub={p.fees_share_pct === null ? "nothing earned before fees" : `${pct(p.fees_share_pct, 0, false)} of the PnL before fees`} />
        <Stat label="Forced exits" value={p.forced_sold_pct === null ? "—" : pct(p.forced_sold_pct, 1, false)} sub={`of the ${ccyName()} sold · ${t.forced} round trips`} />
        <Stat label={`Traded (${ccy()})`} value={money(p.turnover_tmn)} sub={p.pnl_per_turnover_bps === null ? "—" : `net ${pct(Number(p.pnl_per_turnover_bps) / 100, 3)} of it`} />
        <Stat label="Winning hours" value={p.positive_hours_pct === null ? "—" : pct(p.positive_hours_pct, 0, false)}
          sub={p.best_hour_pct === null ? "no finished hour yet" : <><div>best {pct(p.best_hour_pct, 3)}</div><div>worst {pct(p.worst_hour_pct, 3)}</div></>} />
      </div>

      <Section title="How round trips ended" description="A round trip is one market from buying coin until all of it is sold again. Result = realized PnL after all fees.">
        {p.by_ending.length ? (
          <Table>
            <TripHead first="Ended by" />
            <TableBody>
              {p.by_ending.map((g) => (
                <TableRow key={g.ending}><TableCell className="font-medium">{g.ending}</TableCell><TripCells s={g} /></TableRow>
              ))}
            </TableBody>
          </Table>
        ) : <div className="py-6 text-center text-sm text-muted-foreground">No finished round trip yet.</div>}
      </Section>

      <Section title="By exchange" description="Finished round trips per exchange, best result first. Each exchange is run on its own; the rows are not compared by the strategy.">
        {p.by_exchange.length ? (
          <Table>
            <TripHead first="Exchange" />
            <TableBody>
              {p.by_exchange.map((g) => (
                <TableRow key={g.exchange}><TableCell><Ex name={g.exchange} /></TableCell><TripCells s={g} /></TableRow>
              ))}
            </TableBody>
          </Table>
        ) : <div className="py-6 text-center text-sm text-muted-foreground">No finished round trip yet.</div>}
      </Section>

      <Section title="By market" description="Finished round trips per market, best result first.">
        {p.by_market.length ? (
          <Table>
            <TripHead first="Market" />
            <TableBody>
              {p.by_market.map((g) => (
                <TableRow key={`${g.exchange}-${g.symbol}`}>
                  <TableCell><Ex name={g.exchange} /> · <span className="font-semibold">{g.symbol}</span></TableCell><TripCells s={g} />
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : <div className="py-6 text-center text-sm text-muted-foreground">No finished round trip yet.</div>}
      </Section>
    </>
  );
}
