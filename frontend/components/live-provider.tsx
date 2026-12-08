"use client";

import { createContext, useContext, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import type { Fill, Meta, Snapshot } from "@/lib/types";
import { price, titleCase, toman } from "@/lib/format";

type Conn = "connecting" | "live" | "reconnecting";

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
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

function fillToast(f: Fill) {
  const what = `${f.side === "buy" ? "Bought" : "Sold"} ${f.symbol} on ${titleCase(f.exchange)}`;
  const how = f.reason === "quote" ? "maker" : `${f.reason.replace(/_/g, " ")}, ${f.liquidity === "maker" ? "by our ask" : "at market"}`;
  const description = `${toman(f.notional_tmn)} TMN at ${price(f.price)} (${how})` +
    (f.side === "sell" ? ` · PnL ${toman(f.realized_tmn, { sign: true })} TMN` : "");
  if (f.side === "buy") toast.info(what, { description });
  else if (Number(f.realized_tmn) >= 0) toast.success(what, { description });
  else toast.error(what, { description });
}

export function LiveProvider({ children }: { children: React.ReactNode }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [conn, setConn] = useState<Conn>("connecting");
  const [lastMessageAt, setLastMessageAt] = useState<number | null>(null);
  const esRef = useRef<EventSource | null>(null);

  useEffect(() => {
    apiFetch<Meta>("/api/meta").then(setMeta).catch(() => {});
  }, []);

  useEffect(() => {
    let closed = false;
    const es = new EventSource("/api/stream");
    esRef.current = es;
    es.addEventListener("open", () => setConn("live"));
    es.addEventListener("snapshot", (e) => {
      setSnapshot(JSON.parse((e as MessageEvent).data));
      setLastMessageAt(Date.now());
      setConn("live");
    });
    es.addEventListener("fill", (e) => fillToast(JSON.parse((e as MessageEvent).data)));
    es.addEventListener("logout", () => toLogin());
    es.addEventListener("error", () => {
      if (closed) return;
      setConn("reconnecting");
      // EventSource can't see status codes: ask the backend whether the session is still valid.
      fetch("/api/auth/me", { cache: "no-store" }).then((r) => {
        if (r.status === 401) toLogin();
      }).catch(() => {});
    });
    return () => {
      closed = true;
      es.close();
    };
  }, []);

  return <LiveContext.Provider value={{ meta, snapshot, conn, lastMessageAt }}>{children}</LiveContext.Provider>;
}

/** Re-renders every `ms` so "x seconds ago" labels stay current. */
export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(id);
  }, [ms]);
  return now;
}
