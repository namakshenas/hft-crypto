"use client";

import { useEffect, useState } from "react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Signed, Stat, Waiting } from "@/components/common";
import { useSquareCount } from "@/components/gap-chart";
import { InfoTip } from "@/components/info-tip";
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
const hours = (v: string | null) => (v === null ? "—" : duration(Number(v) * 3600));
/** A loss given as a positive amount: -1.234, or 0.000 when there was none. */
const lossMoney = (v: string | null) => (v === null ? "—" : Number(v) > 0 ? `-${money(v)}` : money(0));
const needHours = (n: number, p: Performance) => `needs ${n} finished hours (${p.hourly_returns} so far)`;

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

/** A titled group of stat tiles (eight a group: full rows of two or four). Not a `Section`: its
 *  scrolling content box would clip the tiles' frames. */
function Group({ title, info, children }: { title: string; info: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="space-y-3">
      <h2 className="flex items-center gap-1.5 font-heading text-base leading-snug font-medium">
        {title}
        <InfoTip label={`About ${title}`}>{info}</InfoTip>
      </h2>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{children}</div>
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

      <Group title="Returns" info={<>What was earned, after all fees, on the starting capital of {money(p.starting_capital)} {ccyName()}. The yearly figure is only the pace so far multiplied out (not compounded): a scale to read the ratios by, not a forecast. Return on coin held: the net PnL ÷ the coin held at cost on average, since most of the capital stays in {ccyName()}. Winning days and hours: the finished calendar days (UTC) and clock hours that ended with more equity than they began with.</>}>
          <Stat label={`Net PnL (${ccy()})`} value={<Signed value={p.net_pnl}>{money(p.net_pnl, { sign: true })}</Signed>} sub={`${pct(p.return_pct, 2)} of the capital`} />
          <Stat label="Per day" value={<Signed value={p.pnl_per_day}>{money(p.pnl_per_day, { sign: true })}</Signed>} sub={p.return_per_day_pct === null ? "needs 1 hour" : `${pct(p.return_per_day_pct, 2)} a day`} />
          <Stat label="A year at this pace" value={p.return_per_year_pct === null ? "—" : pct(p.return_per_year_pct, 1)} valueClass={signClass(p.return_per_year_pct)}
            sub={p.return_per_year_pct === null ? "needs a full day" : <><div>per day × 365</div><div>not a forecast</div></>} />
          <Stat label="Fees paid" value={money(p.fees_paid)} sub={p.fees_share_pct === null ? "nothing earned before fees" : `${pct(p.fees_share_pct, 0, false)} of the PnL before fees`} />
          <Stat label={`Traded (${ccy()})`} value={money(p.turnover_tmn)}
            sub={<><div>{p.pnl_per_turnover_bps === null ? "—" : `net ${pct(Number(p.pnl_per_turnover_bps) / 100, 3)} of it`}</div>
              <div>{p.turnover_per_day_x === null ? "" : `${num(p.turnover_per_day_x, 2)}× capital a day`}</div></>} />
          <Stat label="Return on coin held" value={p.return_on_exposure_pct === null ? "—" : pct(p.return_on_exposure_pct, 1)} valueClass={signClass(p.return_on_exposure_pct)}
            sub={<><div>net PnL ÷ the</div><div>average coin held</div></>} />
          <Stat label="Winning days" value={p.positive_days_pct === null ? "—" : pct(p.positive_days_pct, 0, false)}
            sub={p.best_day_pct === null ? "no finished day yet" : <><div>best {pct(p.best_day_pct, 2)}</div><div>worst {pct(p.worst_day_pct, 2)} · {p.daily_returns} d</div></>} />
          <Stat label="Winning hours" value={p.positive_hours_pct === null ? "—" : pct(p.positive_hours_pct, 0, false)}
            sub={p.best_hour_pct === null ? "no finished hour yet" : <><div>best {pct(p.best_hour_pct, 3)}</div><div>worst {pct(p.worst_hour_pct, 3)}</div></>} />
      </Group>

      <Group title="Risk" info={<>How much the equity moved and fell on the way. Percentages are of the whole capital, most of which sits in {ccyName()}, so they look small beside the size of one order. Time under water: how long the equity stayed below an earlier high. Volatility, Sharpe and value at risk are measured on the return of each finished clock hour; value at risk is the loss that only the worst 5% of those hours went beyond, and &ldquo;beyond it&rdquo; their average (the expected shortfall). Calmar = the yearly pace ÷ the max drawdown; recovery factor = net PnL ÷ the max drawdown. Capital in coin: the coin held at cost, as a share of the capital, averaged over every tick.</>}>
          <Stat label="Max drawdown" value={Number(p.max_drawdown_tmn) > 0 ? `-${money(p.max_drawdown_tmn)}` : "0"} valueClass={Number(p.max_drawdown_tmn) > 0 ? "text-red-600" : undefined}
            sub={<><div>{pct(p.max_drawdown_pct, 2, false)} from the high</div><div>now {pct(p.current_drawdown_pct, 2, false)} under it</div></>} />
          <Stat label="Time under water" value={hours(p.longest_drawdown_hours)}
            sub={<><div>longest below a high</div><div>{Number(p.current_drawdown_hours) > 0 ? `now ${hours(p.current_drawdown_hours)}` : "at the high now"}</div></>} />
          <Stat label="Volatility (a year)" value={p.volatility_year_pct === null ? "—" : pct(p.volatility_year_pct, 2, false)}
            sub={p.volatility_hour_pct === null ? needHours(p.needs.hourly_returns, p) : `${pct(p.volatility_hour_pct, 3, false)} an hour`} />
          <Stat label="Sharpe ratio" value={ratio(p.sharpe, 1)} valueClass={signClass(p.sharpe)}
            sub={p.sharpe === null ? needHours(p.needs.hourly_returns, p) : `Sortino ${ratio(p.sortino, 1)} · ${p.hourly_returns} h`} />
          <Stat label="Calmar ratio" value={ratio(p.calmar, 1)} valueClass={signClass(p.calmar)}
            sub={p.calmar !== null ? <><div>yearly pace ÷</div><div>max drawdown</div></> : p.return_per_year_pct === null ? "needs a full day" : "no drawdown yet"} />
          <Stat label="Recovery factor" value={ratio(p.recovery_factor)} valueClass={signClass(p.recovery_factor)}
            sub={p.recovery_factor === null ? "no drawdown yet" : <><div>net PnL ÷</div><div>max drawdown</div></>} />
          <Stat label="Value at risk (1 h, 95%)" value={p.var_95_hour === null ? "—" : lossMoney(p.var_95_hour)} valueClass={Number(p.var_95_hour) > 0 ? "text-red-600" : undefined}
            sub={p.var_95_hour === null ? needHours(p.needs.var_hours, p) : <><div>{pct(p.var_95_hour_pct, 3, false)} of the capital</div><div>beyond it {lossMoney(p.shortfall_95_hour)}</div></>} />
          <Stat label="Capital in coin" value={p.avg_exposure_pct === null ? "—" : pct(p.avg_exposure_pct, 1, false)}
            sub={p.avg_exposure === null ? "no history yet" : <><div>{money(p.avg_exposure)} on average</div><div>peak {money(p.max_exposure)} ({pct(p.max_exposure_pct, 1, false)})</div></>} />
      </Group>

      <Group title="Round trips" info="A round trip is one market from buying coin until all of it is sold again. Its result is the realized PnL after all fees. Longest runs: the most round trips won, and lost, one after another.">
          <Stat label="Round trips" value={t.count} sub={<><div>{p.round_trips_per_day === null ? "—" : `${num(p.round_trips_per_day, 1)} a day`}</div><div>{p.open_round_trips} open</div></>} />
          <Stat label="Winning round trips" value={t.win_rate_pct === null ? "—" : pct(t.win_rate_pct, 1, false)} sub={<><div>{t.wins} won · {t.losses} lost</div><div>longest runs {p.max_win_streak} / {p.max_loss_streak}</div></>} />
          <Stat label="Profit factor" value={p.no_losing_round_trips ? "∞" : ratio(p.profit_factor)} valueClass={p.profit_factor === null ? undefined : signClass(Number(p.profit_factor) - 1)}
            sub={p.profit_factor === null && !p.no_losing_round_trips ? `needs ${p.needs.round_trips} round trips` : <><div>gains {money(t.gross_win)}</div><div>losses {money(t.gross_loss)}</div></>} />
          <Stat label="Average win / loss" value={ratio(t.payoff_ratio)} sub={<><div>win {money(t.avg_win, { sign: true })}</div><div>loss {money(t.avg_loss, { sign: true })}</div></>} />
          <Stat label="Per round trip" value={<Signed value={t.expectancy}>{money(t.expectancy, { sign: true })}</Signed>}
            sub={t.return_pct === null ? "—" : <><div>{pct(t.return_pct, 3)} of the</div><div>{ccyName()} bought</div></>} />
          <Stat label="Largest win" value={<Signed value={t.largest_win}>{money(t.largest_win, { sign: true })}</Signed>}
            sub={<>largest loss <span className={signClass(t.largest_loss)}>{money(t.largest_loss, { sign: true })}</span></>} />
          <Stat label="Forced exits" value={p.forced_sold_pct === null ? "—" : pct(p.forced_sold_pct, 1, false)} sub={<><div>of the {ccyName()} sold</div><div>{t.forced} round trips</div></>} />
          <Stat label="Holding time (median)" value={minutes(t.median_minutes)} sub={<><div>average {minutes(t.avg_minutes)}</div><div>longest {minutes(t.max_minutes)}</div></>} />
      </Group>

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
