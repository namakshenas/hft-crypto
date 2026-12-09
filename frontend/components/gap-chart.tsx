"use client";

import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Ex } from "@/components/common";
import { num, pct } from "@/lib/format";
import type { MarketRow } from "@/lib/types";
import { cn } from "@/lib/utils";

/** The track runs from 0 to SCALE (150%) of the gap needed, so a bar can be seen passing the line
 *  at 100% (two thirds along). It is a row of small separate squares with sharp corners that
 *  fills the width it gets: a wider screen gets more (finer) squares, never bigger ones. */
const SCALE = 1.5;
const SQUARE = 10;   // px
const GAP = 3;       // px between squares
const MIN_SQUARES = 15;
const DEFAULT_SQUARES = 30;

/** How many squares fit the width of the element given `ref` (updates on resize). A callback ref,
 *  so a newly mounted element (another market moved to the top row) is observed instead. */
export function useSquareCount() {
  const [count, setCount] = useState(DEFAULT_SQUARES);
  const observer = useRef<ResizeObserver | null>(null);
  const ref = useCallback((el: HTMLDivElement | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (!el) return;
    observer.current = new ResizeObserver(([entry]) => {
      const w = entry.contentRect.width - 5;   // room for the 100% line
      setCount(Math.max(MIN_SQUARES, Math.floor((w + GAP) / (SQUARE + GAP))));
    });
    observer.current.observe(el);
  }, []);
  useEffect(() => () => observer.current?.disconnect(), []);
  return { ref, count };
}

function Squares({ ratio, color, count }: { ratio: number; color: string; count: number }) {
  const lit = Math.round((Math.min(ratio, SCALE) / SCALE) * count);
  const at100 = Math.round(count / SCALE);
  return (
    <div className="flex items-center justify-between gap-[3px] overflow-hidden" title={`${Math.floor(ratio * 100)}% of the gap needed`}>
      {Array.from({ length: count }, (_, i) => (
        <Fragment key={i}>
          {i === at100 && <div className="mx-[1px] h-4 w-px shrink-0 bg-emerald-600/70" title="Fees paid (100%)" />}
          <div className={cn("size-2.5 shrink-0 rounded-none transition-colors duration-500", i < lit ? color : "bg-muted")} />
        </Fragment>
      ))}
    </div>
  );
}

/**
 * Each market on its own: the gap our quotes would capture (one step inside its best bid and ask)
 * divided by the gap it needs (2 maker fees + the edge in effect on its exchange, more where its
 * own round trips lost). At 100% that is paid; a market is quoted when it also passes the other
 * rules (activity, buyers, depth) and is among its exchange's best.
 *
 * Wide screens: name | squares (fill the row) | % | status. Phones: name, % and status on one
 * line, the squares across the full width below.
 */
export function GapChart({ markets, limit = 16 }: { markets: MarketRow[]; limit?: number }) {
  const { ref, count } = useSquareCount();
  const rows = markets
    .filter((m) => m.fresh && m.captured_pct !== null && m.required_pct !== null)
    .map((m) => ({ m, ratio: Math.max(0, Number(m.captured_pct) / Number(m.required_pct)) }))
    .sort((a, b) => b.ratio - a.ratio)
    .slice(0, limit);
  if (!rows.length) return <div className="py-6 text-center text-sm text-muted-foreground">No fresh order books yet.</div>;

  return (
    <div className="space-y-2.5 sm:space-y-1.5">
      {rows.map(({ m, ratio }, idx) => {
        const quoting = !!(m.our_bid || m.our_ask);
        const pays = ratio >= 1;
        const color = quoting ? "bg-emerald-500" : pays ? "bg-emerald-300" : "bg-slate-400";
        return (
          <div key={`${m.exchange}-${m.symbol}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm sm:flex-nowrap">
            <div className="w-32 shrink-0 truncate sm:w-36"><Ex name={m.exchange} /> · <span className="font-semibold">{m.symbol}</span></div>
            {/* the first row's track is measured; every row has the same width */}
            <div ref={idx === 0 ? ref : undefined} className="order-last w-full min-w-0 sm:order-none sm:w-auto sm:flex-1">
              <Squares ratio={ratio} color={color} count={count} />
            </div>
            <div className={cn("w-12 shrink-0 text-right font-mono tabular-nums sm:w-14", pays ? "font-semibold text-emerald-700" : "")}>
              {Math.floor(ratio * 100)}%
            </div>
            <div className="min-w-0 flex-1 truncate text-xs text-muted-foreground sm:w-64 sm:flex-none lg:w-80" title={m.status}>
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
