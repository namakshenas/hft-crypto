// All money formatting happens here (the backend sends raw decimals).
type V = string | number | null | undefined;

const n = (v: V): number | null => {
  if (v === null || v === undefined || v === "") return null;
  const x = typeof v === "number" ? v : Number(v);
  return Number.isFinite(x) ? x : null;
};

/** The currency of the simulation on screen: TMN (Toman) or USDT. The live provider sets it from
 *  the backend's settings before any page shows a number; a page that shows several simulations
 *  (the picker) passes `ccy` itself. */
let current = "TMN";
const USDT_DECIMALS = 3;   // one order is about 17 USDT: a fee is 0.034, a small win 0.017

export function setCurrency(code: string | null | undefined) {
  current = code || "TMN";
}

/** The currency code, for labels like "Equity (USDT)". */
export const ccy = () => current;

/** The currency as written in a sentence: Toman, USDT. */
export const ccyName = (code: string = current) => (code === "TMN" ? "Toman" : code);

function fmt(x: number, decimals: number, sign?: boolean): string {
  const s = Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  const neg = x < 0 && Number(s.replace(/,/g, "")) !== 0;
  return `${neg ? "-" : sign && x > 0 ? "+" : ""}${s}`;
}

/** An amount of money in the simulation's currency. Toman: whole numbers with thousands
 *  separators (small values keep 2 or 4 decimals); USDT: always three decimals. */
export function money(v: V, opts: { decimals?: number; sign?: boolean; ccy?: string } = {}): string {
  const x = n(v);
  if (x === null) return "—";
  const abs = Math.abs(x);
  const toman = (opts.ccy ?? current) === "TMN";
  const decimals = opts.decimals ?? (toman ? (abs >= 100 || abs === 0 ? 0 : abs >= 1 ? 2 : 4) : USDT_DECIMALS);
  return fmt(x, decimals, opts.sign);
}

/** A price: it keeps the decimals the price really has. Toman: up to 2, so a 0.1-Toman step
 *  (Nobitex quotes in Rial) stays visible: 14,894.1 is not shown as 14,894. USDT: 2 to 8
 *  (45,380.50, 0.13456). */
export function price(v: V): string {
  const x = n(v);
  if (x === null) return "—";
  const frac = String(v).split(".")[1]?.replace(/0+$/, "").length ?? 0;
  if (current !== "TMN") return fmt(x, Math.min(Math.max(frac, 2), 8));
  if (Math.abs(x) < 100) return money(x);
  return money(x, { decimals: Math.min(frac, 2) });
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
