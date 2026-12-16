// The simulations (Toman pairs, USDT pairs, ...). Each one is a backend of its own; the cookie
// says which one this browser is looking at, and the /api proxy sends its calls there.
export const SIM_COOKIE = "sim";
/** A request header that picks a simulation for one call, whatever the cookie says (the picker
 *  page reads every simulation). "default" = the first one. */
export const SIM_HEADER = "x-simulation";
const SIM_ID = /^[a-z0-9]{1,16}$/;

/** Server only. The backend of simulation `id`: BACKEND_URL_<ID>, and BACKEND_URL for the first
 *  simulation (PRIMARY_SIMULATION, default "tmn"). null = no such simulation here. */
export function backendFor(id: string | undefined | null): string | null {
  const primary = (process.env.PRIMARY_SIMULATION ?? "tmn").toLowerCase();
  const first = process.env.BACKEND_URL ?? "http://localhost:8000";
  if (!id || id === "default") return first;
  if (!SIM_ID.test(id)) return null;
  return process.env[`BACKEND_URL_${id.toUpperCase()}`] || (id === primary ? first : null);
}

/** Browser only: remember the chosen simulation for a year (not a secret: it only routes). */
export function chooseSimulation(id: string) {
  document.cookie = `${SIM_COOKIE}=${encodeURIComponent(id)}; path=/; max-age=31536000; samesite=lax`;
}

export function forgetSimulation() {
  document.cookie = `${SIM_COOKIE}=; path=/; max-age=0; samesite=lax`;
}

/** The cookie that remembers a collapsed sidebar ("collapsed" / "open"). A cookie and not
 *  localStorage, so the server already renders the page at the right width (no jump when the page
 *  loads). Not a secret. It lives here, in a file without "use client": the server layout reads it. */
export const SIDEBAR_COOKIE = "sidebar";
