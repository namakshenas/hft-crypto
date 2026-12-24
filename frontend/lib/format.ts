// All money formatting happens here (the backend sends raw decimals).
type V = string | number | null | undefined;

const n = (v: V): number | null => {
  if (v === null || v === undefined || v === "") return null;
  const x = typeof v === "number" ? v : Number(v);
  return Number.isFinite(x) ? x : null;
};

/** Every market is a coin against USDT: all prices, balances, fees and PnL are in it. */
const CURRENCY = "USDT";
const MONEY_DECIMALS = 3;   // one order is 20 USDT: a fee is 0.020, a small win 0.020

/** The currency code, for labels like "Equity (USDT)". */
export const ccy = () => CURRENCY;

/** The currency as written in a sentence. */
export const ccyName = () => CURRENCY;

function fmt(x: number, decimals: number, sign?: boolean): string {
  const s = Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  const neg = x < 0 && Number(s.replace(/,/g, "")) !== 0;
  return `${neg ? "-" : sign && x > 0 ? "+" : ""}${s}`;
}

/** An amount of money, in USDT: three decimals with thousands separators (1,400.000). */
export function money(v: V, opts: { decimals?: number; sign?: boolean } = {}): string {
  const x = n(v);
  if (x === null) return "—";
  return fmt(x, opts.decimals ?? MONEY_DECIMALS, opts.sign);
}

/** A price: it keeps the decimals the price really has, 2 to 8 (45,380.50, 0.13456). */
export function price(v: V): string {
  const x = n(v);
  if (x === null) return "—";
  const frac = String(v).split(".")[1]?.replace(/0+$/, "").length ?? 0;
  return fmt(x, Math.min(Math.max(frac, 2), 8));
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
