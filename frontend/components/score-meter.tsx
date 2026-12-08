"use client";

import { useSquareCount } from "@/components/gap-chart";
import { num } from "@/lib/format";
import { cn } from "@/lib/utils";

/** The five bands of the 0–100 performance score (backend/app/performance.py: BANDS). 50, the
 *  middle of Flat, is break-even. */
export const BANDS = [
  { name: "Poor", upTo: 20, lit: "bg-red-500", text: "text-red-600" },
  { name: "Weak", upTo: 40, lit: "bg-amber-500", text: "text-amber-600" },
  { name: "Flat", upTo: 60, lit: "bg-slate-400", text: "text-slate-600" },
  { name: "Good", upTo: 80, lit: "bg-emerald-400", text: "text-emerald-600" },
  { name: "Strong", upTo: 101, lit: "bg-emerald-600", text: "text-emerald-700" },
] as const;

export const bandOf = (score: number) => BANDS.find((b) => score < b.upTo) ?? BANDS[BANDS.length - 1];

/** The main indicator: a row of separate sharp-cornered blocks from 0 to 100 that fills the width
 *  it gets (a wider screen gets more blocks, never bigger ones). The blocks up to the score are
 *  lit, each in the colour of the band it stands in; the five band names sit below, the score's
 *  own band in bold. Plain HTML, no chart library. */
export function ScoreMeter({ score }: { score: number | null }) {
  const { ref, count } = useSquareCount();
  const lit = score === null ? 0 : Math.max(1, Math.round((score / 100) * count));
  const current = score === null ? null : bandOf(score);
  return (
    <div className="space-y-1.5">
      <div ref={ref} className="flex items-center justify-between gap-[3px] overflow-hidden" title={score === null ? "No score yet" : `${num(score, 0)} of 100`}>
        {Array.from({ length: count }, (_, i) => (
          <div key={i} className={cn("h-6 w-2.5 shrink-0 rounded-none transition-colors duration-500", i < lit ? bandOf(((i + 0.5) / count) * 100).lit : "bg-muted")} />
        ))}
      </div>
      <div className="grid grid-cols-5 text-center text-xs text-muted-foreground">
        {BANDS.map((b) => (
          <div key={b.name} className={cn("border-l border-border first:border-l-0", current?.name === b.name && cn("font-semibold", b.text))}>{b.name}</div>
        ))}
      </div>
    </div>
  );
}

/** One rating (0–100) as a row of the same small squares as the Gap versus fees chart. */
export function RatingBar({ rating, count }: { rating: number | null; count: number }) {
  const lit = rating === null ? 0 : Math.round((rating / 100) * count);
  const color = rating === null ? "" : bandOf(rating).lit;
  return (
    <div className="flex items-center justify-between gap-[3px] overflow-hidden" title={rating === null ? "Not rated yet" : `${num(rating, 0)} of 100`}>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className={cn("size-2.5 shrink-0 rounded-none transition-colors duration-500", i < lit ? color : "bg-muted")} />
      ))}
    </div>
  );
}
