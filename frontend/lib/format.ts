// All Toman formatting happens here (the backend sends raw decimals).
type V = string | number | null | undefined;

const n = (v: V): number | null => {
  if (v === null || v === undefined || v === "") return null;
  const x = typeof v === "number" ? v : Number(v);
  return Number.isFinite(x) ? x : null;
};

export function toman(v: V, opts: { decimals?: number; sign?: boolean } = {}): string {
  const x = n(v);
  if (x === null) return "—";
  const abs = Math.abs(x);
  const decimals = opts.decimals ?? (abs >= 100 || abs === 0 ? 0 : abs >= 1 ? 2 : 4);
  const s = abs.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  const neg = x < 0 && Number(s.replace(/,/g, "")) !== 0;
  return `${neg ? "-" : opts.sign && x > 0 ? "+" : ""}${s}`;
}

/** A price in Toman: like toman(), but it keeps the decimals the price really has (up to 2), so a
 *  0.1-Toman step (Nobitex quotes in Rial) stays visible: 14,894.1 is not shown as 14,894. */
export function price(v: V): string {
  const x = n(v);
  if (x === null) return "—";
  if (Math.abs(x) < 100) return toman(x);
  const frac = String(v).split(".")[1]?.replace(/0+$/, "").length ?? 0;
  return toman(x, { decimals: Math.min(frac, 2) });
}

export function pct(v: V, decimals = 2, sign = true): string {
  const x = n(v);
  if (x === null) return "—";
  const s = Math.abs(x).toFixed(decimals);
  const neg = x < 0 && Number(s) !== 0;
  return `${neg ? "-" : sign && x > 0 ? "+" : ""}${s}%`;
}

export function num(v: V, decimals = 2): string {
  const x = n(v);
  return x === null ? "—" : x.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

export function qty(v: V): string {
  const x = n(v);
  if (x === null) return "—";
  return x.toLocaleString("en-US", { maximumFractionDigits: x >= 100 ? 2 : 6 });
}

export const toNumber = n;

const pad = (x: number) => String(x).padStart(2, "0");

/** Gregorian, 24h, local time: 2026-12-06 11:40:30 */
export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function time(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h) return `${h}h ${pad(m)}m`;
  if (m) return `${m}m ${pad(sec)}s`;
  return `${sec}s`;
}

export function ago(iso: string | null | undefined, now: number): string {
  if (!iso) return "never";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "—";
  return `${duration((now - t) / 1000)} ago`;
}

/** Tailwind text color for a signed value. */
export function signClass(v: V): string {
  const x = n(v);
  if (x === null || x === 0) return "text-muted-foreground";
  return x > 0 ? "text-emerald-600" : "text-red-600";
}

export const titleCase = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
