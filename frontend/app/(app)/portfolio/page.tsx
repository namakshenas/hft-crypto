"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Ex, PageTitle, Section, Signed, StaleBadge, Stat, Waiting } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Download } from "lucide-react";
import { apiFetch, toLogin, useLive } from "@/components/live-provider";
import { ccy, ccyName, dateTime, duration, num, pct, price, qty, signClass, money } from "@/lib/format";
import type { Fill, InventoryRow } from "@/lib/types";
import { cn } from "@/lib/utils";

const REASON_STYLE: Record<string, string> = {
  quote: "border-slate-300 bg-slate-50 text-slate-700",
  timeout: "border-amber-300 bg-amber-50 text-amber-800",
  stop_loss: "border-red-300 bg-red-50 text-red-700",
};

function SideBadge({ side }: { side: Fill["side"] }) {
  return (
    <Badge variant="outline" className={side === "buy" ? "border-emerald-300 text-emerald-700" : "border-red-300 text-red-700"}>
      {side}
    </Badge>
  );
}

function InventoryTable({ rows, maxHold }: { rows: InventoryRow[]; maxHold: number }) {
  if (!rows.length) return <div className="py-6 text-center text-sm text-muted-foreground">No coin held. Only {ccyName()}.</div>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Market</TableHead>
          <TableHead className="text-right">Quantity</TableHead>
          <TableHead className="text-right" title="Average buy price → what selling it all now would bring per coin (walking the bids)">Avg cost → now</TableHead>
          <TableHead className="text-right">Cost</TableHead>
          <TableHead className="text-right" title="Value if sold now at market (taker fee), minus cost and the buy fees">Unrealized</TableHead>
          <TableHead className="text-right">Our ask</TableHead>
          <TableHead className="text-right" title={`Past ${maxHold} min its ask may sell below break-even`}>Held</TableHead>
          <TableHead>Status</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={`${r.exchange}-${r.symbol}`}>
            <TableCell><Ex name={r.exchange} /> · <span className="font-semibold">{r.symbol}</span></TableCell>
            <TableCell className="num">{qty(r.qty)}</TableCell>
            <TableCell className="num leading-tight">
              <div>{price(r.avg_price)}</div>
              <div className="text-muted-foreground">{price(r.mark_price)} {r.stale ? <StaleBadge /> : null}</div>
            </TableCell>
            <TableCell className="num">{money(r.cost)}</TableCell>
            <TableCell className={cn("num leading-tight font-semibold", signClass(r.unrealized))}>
              <div>{money(r.unrealized, { sign: true })}</div>
              <div className="text-[11px] opacity-80">{pct(r.unrealized_pct)}</div>
            </TableCell>
            <TableCell className="num">{price(r.ask)}</TableCell>
            <TableCell className={cn("num", r.held_seconds !== null && r.held_seconds > maxHold * 60 * 0.8 && "text-amber-600")}>{duration(r.held_seconds)}</TableCell>
            <TableCell className="text-xs">{r.status}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function FillsTable({ rows }: { rows: Fill[] }) {
  if (!rows.length) return <div className="py-6 text-center text-sm text-muted-foreground">No fills yet.</div>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>#</TableHead>
          <TableHead>Time</TableHead>
          <TableHead>Market</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right">Price</TableHead>
          <TableHead className="text-right">Quantity</TableHead>
          <TableHead className="text-right">{ccyName()}</TableHead>
          <TableHead className="text-right">Fee</TableHead>
          <TableHead>How</TableHead>
          <TableHead className="text-right" title="Sells: proceeds − cost − this fee − the buy fees of what was sold">Realized PnL</TableHead>
          <TableHead className="text-right">Holding after</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((f, i) => (
          <TableRow key={f.id ?? `m${i}`}>
            <TableCell className="num text-muted-foreground">{f.id ?? "—"}</TableCell>
            <TableCell className="font-mono text-xs tabular-nums">{dateTime(f.ts)}</TableCell>
            <TableCell><Ex name={f.exchange} /> · <span className="font-semibold">{f.symbol}</span></TableCell>
            <TableCell><SideBadge side={f.side} /></TableCell>
            <TableCell className="num">{price(f.price)}</TableCell>
            <TableCell className="num">{qty(f.qty)}</TableCell>
            <TableCell className="num">{money(f.notional_tmn)}</TableCell>
            <TableCell className="num text-muted-foreground">{money(f.fee_tmn)}</TableCell>
            <TableCell>
              <Badge variant="outline" className={REASON_STYLE[f.reason]}>
                {f.reason === "quote" ? "maker" : `${f.reason.replace(/_/g, " ")} · ${f.liquidity}`}
              </Badge>
            </TableCell>
            <TableCell className={cn("num font-semibold", f.side === "sell" ? signClass(f.realized_tmn) : "text-muted-foreground")}>
              {f.side === "sell" ? money(f.realized_tmn, { sign: true }) : "—"}
            </TableCell>
            <TableCell className="num text-muted-foreground">{Number(f.inv_qty_after) > 0 ? money(f.inv_cost_after) : "0"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function ResetButton() {
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 5000);
    return () => clearTimeout(t);
  }, [armed]);

  // Only the simulation on screen is reset (each has its own database); say which one.
  const name = useLive().meta?.simulation.name ?? "this simulation";
  async function reset() {
    setBusy(true);
    try {
      await apiFetch("/api/paper/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: "RESET" }),
      });
      toast.success(`${name} reset`, { description: "All its paper fills deleted. Back to starting capital." });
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
      <span className="text-xs text-muted-foreground">Delete all fills and history of {name}?</span>
      <Button variant="destructive" size="sm" onClick={reset} disabled={busy}>
        {busy ? "Resetting…" : "Confirm reset"}
      </Button>
      <Button variant="ghost" size="sm" onClick={() => setArmed(false)} disabled={busy}>
        Cancel
      </Button>
    </div>
  );
}

/** Downloads every stored fill (not only the 100 shown) as an Excel file. Times are written at
 *  this browser's UTC offset, so they match the table. */
function ExportFillsButton() {
  const [busy, setBusy] = useState(false);
  async function download() {
    setBusy(true);
    try {
      const offset = -new Date().getTimezoneOffset();
      const res = await fetch(`/api/paper/fills.xlsx?tz_offset_minutes=${offset}`, { credentials: "same-origin", cache: "no-store" });
      if (res.status === 401) return toLogin();
      if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
      const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? "fills.xlsx";
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (e) {
      toast.error("Export failed", { description: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <Button variant="outline" size="sm" onClick={download} disabled={busy}>
      <Download /> {busy ? "Exporting…" : "Export to Excel"}
    </Button>
  );
}

export default function PortfolioPage() {
  const { meta, snapshot } = useLive();
  if (!meta || !snapshot) return <Waiting what="portfolio" />;
  const { totals: t, exchanges, inventory, fills } = snapshot.portfolio;
  const mm = meta.mm;
  const ret = ((Number(t.equity) - Number(t.starting_capital)) / Number(t.starting_capital)) * 100;

  return (
    <>
      <PageTitle
        title="Paper portfolio"
        info={<>
          Paper money only. Spot market making, each coin on each exchange on its own: {money(mm.order_size_tmn)} {ccy()} per quote, up to{" "}
          {money(mm.max_inventory_tmn)} {ccy()} of coin per market. Coin held over {mm.inventory_max_hold_minutes} min is sold by its ask even at a loss; so is coin
          at a {num(mm.stop_loss_pct, 1)}% loss{Number(mm.hard_stop_loss_pct) > Number(mm.stop_loss_pct) ? " (the soft stop)" : ""}. It is sold at
          market after {mm.inventory_hard_exit_minutes} min or at a {num(mm.hard_stop_loss_pct, 1)}% loss{mm.stop_loss_confirm_ticks > 1 ? <> (a loss counts once it is seen on {mm.stop_loss_confirm_ticks} ticks in a row)</> : null}
          {mm.reentry_cooldown_minutes ? <>. After a forced exit that market gets no new bid for {mm.reentry_cooldown_minutes} min</> : null}.
        </>}
      >
        <ResetButton />
      </PageTitle>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
        <Stat label={`Equity (${ccy()})`} value={money(t.equity)} sub={pct(ret)} valueClass={signClass(ret)} />
        <Stat label="Realized PnL" value={<Signed value={t.realized_pnl}>{money(t.realized_pnl, { sign: true })}</Signed>} sub="after all fees" />
        <Stat label="Unrealized PnL" value={<Signed value={t.unrealized_pnl}>{money(t.unrealized_pnl, { sign: true })}</Signed>} sub="if sold at market now" />
        <Stat label="Fees paid" value={money(t.fees_paid)} sub={t.maker_share_pct === null ? "—" : `${pct(t.maker_share_pct, 0, false)} maker fills`} />
        <Stat label="Coin held (cost)" value={money(t.inventory_cost)} sub={`worth ${money(t.inventory_value)}`} />
        <Stat label={ccyName()} value={money(t.cash)} sub={`${t.quoting} markets quoting`} />
        <Stat label="Winning sells" value={t.win_rate_pct === null ? "—" : pct(t.win_rate_pct, 1, false)} sub={`${t.sells} sells`} />
        <Stat label="Fills / day" value={t.fills_per_day === null ? "—" : num(t.fills_per_day, 1)} sub={`${t.fills} fills`} />
      </div>

      <Section title="Coin held" description="Bought by our bids and not sold yet. Marked at what selling it all at market now would bring (walking the bids, taker fee). Updates every tick.">
        <InventoryTable rows={inventory} maxHold={mm.inventory_max_hold_minutes} />
      </Section>

      <Section title="Balances per exchange" description={`Each exchange starts with its own ${ccyName()}. Equity = ${ccyName()} + coin held at what it would sell for now.`}>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Exchange</TableHead>
              <TableHead className="text-right">Allocation</TableHead>
              <TableHead className="text-right">{ccyName()}</TableHead>
              <TableHead className="text-right">Coin held (cost)</TableHead>
              <TableHead className="text-right">Equity</TableHead>
              <TableHead className="text-right">Realized</TableHead>
              <TableHead className="text-right">Fees</TableHead>
              <TableHead className="text-right">Fills</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {Object.entries(exchanges).map(([ex, b]) => (
              <TableRow key={ex}>
                <TableCell><Ex name={ex} /></TableCell>
                <TableCell className="num text-muted-foreground">{money(b.allocation)}</TableCell>
                <TableCell className="num">{money(b.cash)}</TableCell>
                <TableCell className="num">{money(b.inventory_cost)}</TableCell>
                <TableCell className="num font-medium">{money(b.equity)}</TableCell>
                <TableCell className={cn("num", signClass(b.realized))}>{money(b.realized, { sign: true })}</TableCell>
                <TableCell className="num text-muted-foreground">{money(b.fees)}</TableCell>
                <TableCell className="num">{b.fills}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Section>

      <Section
        title="Fills"
        description="Every paper fill, newest first (last 100 here; the Excel export has all of them). Maker = one of our resting quotes (timeout · maker = an ask below break-even after the hold limit; stop loss · maker = an ask below break-even at the soft stop); taker = a market sell (hard limit or hard stop)."
        action={<ExportFillsButton />}
      >
        <FillsTable rows={fills} />
      </Section>
    </>
  );
}
