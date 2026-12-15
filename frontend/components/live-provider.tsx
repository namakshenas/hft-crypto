"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { toast } from "sonner";
import type { Fill, Meta, Snapshot } from "@/lib/types";
import { ccy, price, setCurrency, titleCase, money } from "@/lib/format";

type Conn = "connecting" | "live" | "reconnecting";

const RECONNECT_MS = 3000;   // between our own attempts to reopen a stream the browser gave up on

/** Server clock minus this browser's clock, in ms (from the stream's `clock` event). Ages like
 *  "5s ago" compare server timestamps with "now": with the browser's own clock, a browser that
 *  runs behind the server would show "0s ago" for ever, and one that runs ahead would add its lead. */
let clockOffset = 0;

interface LiveState {
  meta: Meta | null;
  snapshot: Snapshot | null;
  conn: Conn;
  lastMessageAt: number | null;
}

const LiveContext = createContext<LiveState>({ meta: null, snapshot: null, conn: "connecting", lastMessageAt: null });

export const useLive = () => useContext(LiveContext);

export function toLogin() {
  const next = window.location.pathname + window.location.search;
  window.location.assign(next && next !== "/" ? `/login?next=${encodeURIComponent(next)}` : "/login");
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, credentials: "same-origin", cache: "no-store" });
  if (res.status === 401) {
    toLogin();
    throw new Error("Not authenticated");
  }
  if (res.status === 409) {     // the chosen simulation is not run by this server: choose again
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/select");
    throw new Error("Unknown simulation");
  }
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

function fillToast(f: Fill) {
  const what = `${f.side === "buy" ? "Bought" : "Sold"} ${f.symbol} on ${titleCase(f.exchange)}`;
  const how = f.reason === "quote" ? "maker" : `${f.reason.replace(/_/g, " ")}, ${f.liquidity === "maker" ? "by our ask" : "at market"}`;
  const description = `${money(f.notional_tmn)} ${ccy()} at ${price(f.price)} (${how})` +
    (f.side === "sell" ? ` · PnL ${money(f.realized_tmn, { sign: true })} ${ccy()}` : "");
  if (f.side === "buy") toast.info(what, { description });
  else if (Number(f.realized_tmn) >= 0) toast.success(what, { description });
  else toast.error(what, { description });
}

export function LiveProvider({ children }: { children: React.ReactNode }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [conn, setConn] = useState<Conn>("connecting");
  const [lastMessageAt, setLastMessageAt] = useState<number | null>(null);

  useEffect(() => {
    let closed = false;
    let es: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;

    const connect = () => {
      const source = new EventSource("/api/stream");
      es = source;
      source.addEventListener("open", () => {
        setConn("live");
        // also after a reconnect: a restarted backend may run with other settings
        apiFetch<Meta>("/api/meta").then((m) => {
          setCurrency(m.simulation?.quote_ccy);     // before any page formats an amount
          setMeta(m);
        }).catch(() => {});
      });
      source.addEventListener("clock", (e) => {
        const server = new Date(JSON.parse((e as MessageEvent).data).now).getTime();
        if (Number.isFinite(server)) clockOffset = server - Date.now();
      });
      source.addEventListener("snapshot", (e) => {
        setSnapshot(JSON.parse((e as MessageEvent).data));
        setLastMessageAt(Date.now());
        setConn("live");
      });
      source.addEventListener("fill", (e) => fillToast(JSON.parse((e as MessageEvent).data)));
      source.addEventListener("logout", () => toLogin());
      source.addEventListener("error", () => {
        if (closed) return;
        setConn("reconnecting");
        // EventSource can't see status codes: ask the backend whether the session is still valid.
        fetch("/api/auth/me", { cache: "no-store" }).then((r) => {
          if (r.status === 401) toLogin();
        }).catch(() => {});
        // After a dropped connection the browser retries by itself. After an HTTP error (the proxy
        // answers 502 while the backend restarts, e.g. during a deploy) it gives up for good and
        // closes the stream: then open a new one ourselves, until one stays up.
        if (source.readyState === EventSource.CLOSED && retry === null) {
          retry = setTimeout(() => {
            retry = null;
            if (!closed) connect();
          }, RECONNECT_MS);
        }
      });
    };
    connect();
    return () => {
      closed = true;
      if (retry !== null) clearTimeout(retry);
      es?.close();
    };
  }, []);

  return <LiveContext.Provider value={{ meta, snapshot, conn, lastMessageAt }}>{children}</LiveContext.Provider>;
}

/** The current time on the server's clock (ms); re-renders every `ms` so "x seconds ago" labels
 *  stay current. Only for ages of server timestamps, not for showing a clock time. */
export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now() + clockOffset);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() + clockOffset), ms);
    return () => clearInterval(id);
  }, [ms]);
  return now;
}
