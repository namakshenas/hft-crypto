import { Ex } from "@/components/common";
import { pct } from "@/lib/format";
import type { Opportunity } from "@/lib/types";
import { cn } from "@/lib/utils";

/** The track runs to 125% so bars can be seen crossing the entry line at 100%. */
const SCALE = 1.25;

type Row = { coin: string; o: Opportunity | null; score: number; lead: number; lag: number };

/**
 * How close one (coin, exchange) is to an entry, as the weaker of two ratios (both must reach 100%):
 *  - leader: leader move in the side's direction / lead_min_move_pct
 *  - lag:    expected gross if it catches up / (round-trip fee + entry_min_net_pct), at the average
 *            fill for the whole trade size; 0 when the book can't fill that size
 */
function readiness(o: Opportunity, leadMin: number, entryMin: number) {
  if (!o.side || o.lead_move_pct === null || o.expected_gross_pct === null) return null;
  const dir = o.side === "long" ? 1 : -1;
  const lead = Math.max(0, (Number(o.lead_move_pct) * dir) / leadMin);
  const lag = o.entry_price === null ? 0 : Math.max(0, Number(o.expected_gross_pct) / (Number(o.fee_pct) + entryMin));
  return { score: Math.min(lead, lag), lead, lag };
}

/** Tie-break: a book that can fill the trade size first, then the higher expected net. */
function better(o: Opportunity, cur: Opportunity | null) {
  if (!cur) return true;
  if ((o.entry_price === null) !== (cur.entry_price === null)) return cur.entry_price === null;
  return Number(o.expected_net_pct) > Number(cur.expected_net_pct);
}

export function EntryChart({ coins, opps, leadMin, entryMin }: { coins: string[]; opps: Opportunity[]; leadMin: number; entryMin: number }) {
  const rows: Row[] = coins.map((coin) => {
    let best: Row = { coin, o: null, score: -1, lead: 0, lag: 0 };
    for (const o of opps) {
      if (o.symbol !== coin) continue;
      const r = readiness(o, leadMin, entryMin);
      if (r && (r.score > best.score || (r.score === best.score && better(o, best.o)))) best = { coin, o, ...r };
    }
    return best;
  });
  rows.sort((a, b) => b.score - a.score);

  return (
    <div className="space-y-1.5">
      {rows.map(({ coin, o, score, lead, lag }) => {
        const ready = score >= 1;
        const width = o ? (Math.min(score, SCALE) / SCALE) * 100 : 0;
        return (
          <div key={coin} className="flex items-center gap-3 text-sm">
            <div className="w-12 font-semibold">{coin}</div>
            <div className="relative h-3 flex-1 rounded-full bg-muted">
              <div
                className={cn("h-full rounded-full transition-[width] duration-700", ready ? "bg-emerald-500" : "bg-slate-400")}
                style={{ width: `${width}%` }}
              />
              <div className="absolute inset-y-[-3px] border-l-2 border-dashed border-emerald-600/70" style={{ left: `${100 / SCALE}%` }} title="Entry" />
            </div>
            <div className={cn("w-12 text-right font-mono tabular-nums", ready ? "font-semibold text-emerald-700" : "")}>
              {o ? `${Math.round(score * 100)}%` : "—"}
            </div>
            <div className="w-64 truncate text-xs text-muted-foreground">
              {o ? (
                <>
                  <span className={o.side === "long" ? "text-emerald-700" : "text-red-700"}>{o.side}</span> · <Ex name={o.exchange} className="text-foreground" />
                  {" · "}
                  {ready ? (o.blocked ?? <span className="font-medium text-emerald-700">opened</span>)
                    : o.entry_price === null ? <span>book too thin for the trade size</span>
                    : <span title={`Leader ${pct(o.lead_move_pct)} vs ${pct(leadMin, 2, false)} needed; expected gross ${pct(o.expected_gross_pct)} vs ${pct(Number(o.fee_pct) + entryMin, 2, false)} needed`}>
                        leader {Math.round(lead * 100)}% · lag {Math.round(lag * 100)}%
                      </span>}
                </>
              ) : "warming up"}
            </div>
          </div>
        );
      })}
    </div>
  );
}
