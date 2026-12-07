import { Ex } from "@/components/common";
import { num, pct } from "@/lib/format";
import type { MarketRow } from "@/lib/types";
import { cn } from "@/lib/utils";

/** The track runs to 150% so bars can be seen passing the line at 100%. */
const SCALE = 1.5;

/**
 * Each market on its own: the gap our quotes would capture (one step inside its best bid and ask)
 * divided by the gap it needs (2 maker fees + min edge). At 100% the fees are paid; a market is
 * quoted when it also trades often enough and is among its exchange's best.
 */
export function GapChart({ markets, limit = 16 }: { markets: MarketRow[]; limit?: number }) {
  const rows = markets
    .filter((m) => m.fresh && m.captured_pct !== null && m.required_pct !== null)
    .map((m) => ({ m, ratio: Math.max(0, Number(m.captured_pct) / Number(m.required_pct)) }))
    .sort((a, b) => b.ratio - a.ratio)
    .slice(0, limit);
  if (!rows.length) return <div className="py-6 text-center text-sm text-muted-foreground">No fresh order books yet.</div>;

  return (
    <div className="space-y-1.5">
      {rows.map(({ m, ratio }) => {
        const quoting = !!(m.our_bid || m.our_ask);
        const pays = ratio >= 1;
        return (
          <div key={`${m.exchange}-${m.symbol}`} className="flex items-center gap-3 text-sm">
            <div className="w-36 truncate"><Ex name={m.exchange} /> · <span className="font-semibold">{m.symbol}</span></div>
            <div className="relative h-3 flex-1 rounded-full bg-muted">
              <div
                className={cn("h-full rounded-full transition-[width] duration-700",
                  quoting ? "bg-emerald-500" : pays ? "bg-emerald-300" : "bg-slate-400")}
                style={{ width: `${(Math.min(ratio, SCALE) / SCALE) * 100}%` }}
              />
              <div className="absolute inset-y-[-3px] border-l-2 border-dashed border-emerald-600/70" style={{ left: `${100 / SCALE}%` }} title="Fees paid" />
            </div>
            <div className={cn("w-14 text-right font-mono tabular-nums", pays ? "font-semibold text-emerald-700" : "")}>
              {Math.round(ratio * 100)}%
            </div>
            <div className="w-72 truncate text-xs text-muted-foreground" title={m.status}>
              {pct(m.captured_pct, 2, false)} of {pct(m.required_pct, 2, false)} ·{" "}
              {m.activity === null ? "activity ?" : `${num(m.activity, 1)} trades/min`} ·{" "}
              <span className={quoting ? "font-medium text-emerald-700" : ""}>{m.status}</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}
