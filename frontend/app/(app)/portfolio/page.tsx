"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Signed, StaleBadge, Stat, Waiting } from "@/components/common";
import { Button } from "@/components/ui/button";
import { apiFetch, useLive, useNow } from "@/components/live-provider";
import { dateTime, duration, num, pct, signClass, toman } from "@/lib/format";
import type { Position } from "@/lib/types";
import { cn } from "@/lib/utils";

const REASON_STYLE: Record<string, string> = {
  take_profit: "border-emerald-300 bg-emerald-50 text-emerald-700",
  stop_loss: "border-red-300 bg-red-50 text-red-700",
  leader_reversal: "border-amber-300 bg-amber-50 text-amber-800",
  timeout: "border-slate-300 bg-slate-50 text-slate-700",
  liquidated: "border-red-500 bg-red-600 text-white",
};

function PnlCell({ tmn, pctMargin }: { tmn?: string | null; pctMargin?: string | null }) {
  return (
    <div className={cn("num leading-tight", signClass(tmn))}>
      <div>{toman(tmn, { sign: true })}</div>
      <div className="text-[11px] opacity-80">{pct(pctMargin)}</div>
    </div>
  );
}

function LiqDistance({ value }: { value?: string | null }) {
  if (value === null || value === undefined) return <span className="num text-muted-foreground">—</span>;
  const x = Number(value);
  const cls = x < 2 ? "text-red-600 font-semibold" : x < 5 ? "text-amber-600" : "text-muted-foreground";
  return <span className={cn("num", cls)}>{pct(value, 2, false)}</span>;
}

function SideBadge({ side }: { side: Position["side"] }) {
  return (
    <Badge variant="outline" className={side === "long" ? "border-emerald-300 text-emerald-700" : "border-red-300 text-red-700"}>
      {side}
    </Badge>
  );
}

function OpenTable({ rows, now }: { rows: Position[]; now: number }) {
  if (!rows.length) return <div className="py-6 text-center text-sm text-muted-foreground">No open positions.</div>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>#</TableHead>
          <TableHead>Coin</TableHead>
          <TableHead>Exchange</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right" title="Entry fill → the price you would close at now (long: bid, short: ask)">Entry → now</TableHead>
          <TableHead className="text-right" title="Leader move that triggered the entry">Leader</TableHead>
          <TableHead className="text-right" title="Lag versus the usual premium: entry → now (0 = caught up)">Lag entry → now</TableHead>
          <TableHead className="text-right">Unrealized</TableHead>
          <TableHead className="text-right">To liquidation</TableHead>
          <TableHead className="text-right">Age</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((p) => (
          <TableRow key={p.id}>
            <TableCell className="num text-muted-foreground">{p.id}</TableCell>
            <TableCell className="font-semibold">
              {p.symbol} {p.stale ? <StaleBadge /> : null}
            </TableCell>
            <TableCell><Ex name={p.exchange} /></TableCell>
            <TableCell><SideBadge side={p.side} /></TableCell>
            <TableCell className="num leading-tight">
              <div>{toman(p.entry_price)}</div>
              <div className="text-muted-foreground">{toman(p.mark_price)}</div>
            </TableCell>
            <TableCell className={cn("num", signClass(p.entry_lead_move_pct))}>{pct(p.entry_lead_move_pct)}</TableCell>
            <TableCell className="num leading-tight">
              <div>{pct(p.entry_deviation_pct)}</div>
              <div className="text-muted-foreground">{pct(p.current_deviation_pct)}</div>
            </TableCell>
            <TableCell className="font-semibold"><PnlCell tmn={p.unrealized} pctMargin={p.unrealized_pct_margin} /></TableCell>
            <TableCell className="text-right"><LiqDistance value={p.liq_distance_pct} /></TableCell>
            <TableCell className="num">{duration((now - new Date(p.opened_at).getTime()) / 1000)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function ClosedTable({ rows }: { rows: Position[] }) {
  if (!rows.length) return <div className="py-6 text-center text-sm text-muted-foreground">No closed positions yet.</div>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>#</TableHead>
          <TableHead>Coin</TableHead>
          <TableHead>Exchange</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right">Entry → exit</TableHead>
          <TableHead className="text-right">Lag entry → exit</TableHead>
          <TableHead>Opened</TableHead>
          <TableHead className="text-right">Held</TableHead>
          <TableHead>Reason</TableHead>
          <TableHead className="text-right">Fees</TableHead>
          <TableHead className="text-right">Realized PnL</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((p) => {
          const held = p.closed_at ? (new Date(p.closed_at).getTime() - new Date(p.opened_at).getTime()) / 1000 : null;
          const pctMargin = p.pnl_tmn ? (Number(p.pnl_tmn) / Number(p.margin_tmn)) * 100 : null;
          return (
            <TableRow key={p.id}>
              <TableCell className="num text-muted-foreground">{p.id}</TableCell>
              <TableCell className="font-semibold">{p.symbol}</TableCell>
              <TableCell><Ex name={p.exchange} /></TableCell>
              <TableCell><SideBadge side={p.side} /></TableCell>
              <TableCell className="num leading-tight">
                <div>{toman(p.entry_price)}</div>
                <div className="text-muted-foreground">{toman(p.exit_price)}</div>
              </TableCell>
              <TableCell className="num leading-tight">
                <div>{pct(p.entry_deviation_pct)}</div>
                <div className="text-muted-foreground">{pct(p.exit_deviation_pct)}</div>
              </TableCell>
              <TableCell className="font-mono text-xs tabular-nums">{dateTime(p.opened_at)}</TableCell>
              <TableCell className="num">{duration(held)}</TableCell>
              <TableCell>
                <Badge variant="outline" className={REASON_STYLE[p.close_reason ?? ""]}>{(p.close_reason ?? "").replace(/_/g, " ")}</Badge>
              </TableCell>
              <TableCell className="num text-muted-foreground">{toman(p.fees_tmn)}</TableCell>
              <TableCell className="font-semibold"><PnlCell tmn={p.pnl_tmn} pctMargin={pctMargin?.toString()} /></TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

/** Two-step full reset: first click arms it for 5 s, second click deletes all paper positions. */
function ResetButton() {
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 5000);
    return () => clearTimeout(t);
  }, [armed]);

  async function reset() {
    setBusy(true);
    try {
      await apiFetch("/api/paper/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: "RESET" }),
      });
      toast.success("Simulation reset", { description: "All paper positions deleted. Back to starting capital." });
    } catch (e) {
      toast.error("Reset failed", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
      setArmed(false);
    }
  }

  if (!armed) {
    return (
      <Button variant="outline" size="sm" onClick={() => setArmed(true)} disabled={busy}>
        Reset simulation
      </Button>
    );
  }
  return (
    <div className="flex items-center gap-2">
      <span className="text-xs text-muted-foreground">Delete all positions and history?</span>
      <Button variant="destructive" size="sm" onClick={reset} disabled={busy}>
        {busy ? "Resetting…" : "Confirm reset"}
      </Button>
      <Button variant="ghost" size="sm" onClick={() => setArmed(false)} disabled={busy}>
        Cancel
      </Button>
    </div>
  );
}

export default function PortfolioPage() {
  const { meta, snapshot } = useLive();
  const now = useNow();
  if (!meta || !snapshot) return <Waiting what="portfolio" />;
  const { totals: t, exchanges, open, closed } = snapshot.portfolio;
  const st = meta.strategy;
  const holds = meta.local_exchanges.map((ex) => meta.exchanges[ex]?.max_hold_minutes ?? st.max_hold_minutes);
  const holdText = holds.length && Math.min(...holds) !== Math.max(...holds)
    ? `${Math.min(...holds)}–${Math.max(...holds)} min by exchange`
    : `${holds[0] ?? st.max_hold_minutes} min`;
  const ret = ((Number(t.equity) - Number(t.starting_capital)) / Number(t.starting_capital)) * 100;

  return (
    <>
      <PageTitle title="Paper portfolio">
        <span className="text-xs text-muted-foreground">
          Paper money only. One exchange per position, {num(meta.paper.leverage, 0)}x, {toman(meta.paper.margin_per_trade_tmn)} TMN margin per trade.
          Open: leader ≥ {pct(st.lead_min_move_pct, 2, false)} in {st.lead_lookback_seconds} s, expected net ≥ {pct(st.entry_min_net_pct, 2, false)}, {st.entry_confirm_ticks} tick{st.entry_confirm_ticks === 1 ? "" : "s"}.
          Close: caught up and in profit, stop loss {num(st.stop_loss_pct_of_margin, 0)}% of margin,
          {Number(st.leader_reversal_exit_pct) > 0 ? ` leader gives back ${num(st.leader_reversal_exit_pct, 0)}% of its move,` : ""}
          {" "}max hold {holdText}, or liquidation.
        </span>
        <ResetButton />
      </PageTitle>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
        <Stat label="Equity (TMN)" value={toman(t.equity)} sub={pct(ret)} valueClass={signClass(ret)} />
        <Stat label="Realized PnL" value={<Signed value={t.realized_pnl}>{toman(t.realized_pnl, { sign: true })}</Signed>} sub="after all fees" />
        <Stat label="Unrealized PnL" value={<Signed value={t.unrealized_pnl}>{toman(t.unrealized_pnl, { sign: true })}</Signed>} sub="after close fees" />
        <Stat label="Fees paid" value={toman(t.fees_paid)} />
        <Stat label="Used margin" value={toman(t.used_margin)} sub={`${t.open_positions}/${st.max_open_positions} open`} />
        <Stat label="Free margin" value={toman(t.free_margin)} />
        <Stat label="Win rate" value={t.win_rate_pct === null ? "—" : pct(t.win_rate_pct, 1, false)} sub={`${t.closed_positions} closed`} />
        <Stat label="Trades / day" value={t.trades_per_day === null ? "—" : num(t.trades_per_day, 1)} />
      </div>

      <Section title="Open positions" description="Marked at the price you would close at now (long at the bid, short at the ask, walking the book), after the estimated close fee. Updates every tick.">
        <OpenTable rows={open} now={now} />
      </Section>

      <Section title="Balances per exchange" description="Allocation + realized PnL of positions on that exchange − open fees already paid.">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Exchange</TableHead>
              <TableHead className="text-right">Allocation</TableHead>
              <TableHead className="text-right">Balance</TableHead>
              <TableHead className="text-right">Unrealized</TableHead>
              <TableHead className="text-right">Equity</TableHead>
              <TableHead className="text-right">Used margin</TableHead>
              <TableHead className="text-right">Free margin</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {Object.entries(exchanges).map(([ex, b]) => (
              <TableRow key={ex}>
                <TableCell><Ex name={ex} /></TableCell>
                <TableCell className="num text-muted-foreground">{toman(b.allocation)}</TableCell>
                <TableCell className="num">{toman(b.balance)}</TableCell>
                <TableCell className={cn("num", signClass(b.unrealized))}>{toman(b.unrealized, { sign: true })}</TableCell>
                <TableCell className="num font-medium">{toman(b.equity)}</TableCell>
                <TableCell className="num">{toman(b.used_margin)}</TableCell>
                <TableCell className="num">{toman(b.free_margin)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>

      <Section title="Closed positions" description="Realized PnL after the open and the close fee (last 100).">
        <ClosedTable rows={closed} />
      </Section>
    </>
  );
}
