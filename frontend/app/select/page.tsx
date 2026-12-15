"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { LogOut } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { InfoTip } from "@/components/info-tip";
import { ccyName, money, pct, signClass, titleCase } from "@/lib/format";
import { SIM_HEADER, chooseSimulation, forgetSimulation } from "@/lib/sim";
import type { Meta, Portfolio } from "@/lib/types";
import { cn } from "@/lib/utils";

/** One simulation as the picker shows it. `meta` null = its backend did not answer. */
interface Entry {
  id: string;
  name: string;
  quote: string;
  meta: Meta | null;
  portfolio: Portfolio | null;
}

/** A call to one simulation's backend, whatever simulation the cookie names. */
async function ask<T>(path: string, sim: string): Promise<T | null> {
  try {
    const res = await fetch(path, { headers: { [SIM_HEADER]: sim }, credentials: "same-origin", cache: "no-store" });
    if (res.status === 401) {
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/login");
      return null;
    }
    return res.ok ? ((await res.json()) as T) : null;
  } catch {
    return null;
  }
}

async function load(): Promise<Entry[] | null> {
  const first = await ask<Meta>("/api/meta", "default");
  if (!first) return null;
  return Promise.all(first.simulations.map(async (s) => {
    const [meta, portfolio] = await Promise.all([
      s.id === first.simulation.id ? first : ask<Meta>("/api/meta", s.id),
      ask<Portfolio>("/api/portfolio", s.id),
    ]);
    return { id: s.id, name: s.name, quote: s.quote, meta, portfolio };
  }));
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b py-1.5 text-sm last:border-b-0">
      <span className="text-muted-foreground">{label}</span>
      <span className="text-right font-mono tabular-nums">{children}</span>
    </div>
  );
}

function SimulationCard({ entry, onOpen }: { entry: Entry; onOpen: () => void }) {
  const { meta, portfolio, quote } = entry;
  const t = portfolio?.totals;
  const up = meta !== null && t !== undefined;
  const ret = t ? ((Number(t.equity) - Number(t.starting_capital)) / Number(t.starting_capital)) * 100 : null;
  const m = (v: string | number, sign = false) => money(v, { ccy: quote, sign });

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">{entry.name}</CardTitle>
        <CardDescription>
          {meta
            ? <>{meta.coins.length} coins against {ccyName(quote)} on {meta.local_exchanges.map(titleCase).join(", ")}</>
            : <>Coins against {ccyName(quote)}</>}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {up && t ? (
          <div>
            <Row label={`Equity (${quote})`}>
              {m(t.equity)} <span className={cn("ml-1 text-xs", signClass(ret))}>{pct(ret)}</span>
            </Row>
            <Row label="Realized PnL"><span className={signClass(t.realized_pnl)}>{m(t.realized_pnl, true)}</span></Row>
            <Row label="Coin held (cost)">{m(t.inventory_cost)}</Row>
            <Row label="Fills">{t.fills.toLocaleString("en-US")}</Row>
            <Row label="Quoting now">{t.quoting} markets</Row>
          </div>
        ) : (
          <p className="py-6 text-center text-sm text-muted-foreground">
            Not running: this simulation did not answer. The other one is not affected.
          </p>
        )}
        <Button onClick={onOpen} disabled={!up}>Open {entry.name}</Button>
      </CardContent>
    </Card>
  );
}

function Picker() {
  const params = useSearchParams();
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let stop = false;
    const run = () => load().then((e) => {
      if (stop) return;
      if (e) setEntries(e);
      setFailed(e === null);
    });
    run();
    const id = setInterval(run, 10000);
    return () => {
      stop = true;
      clearInterval(id);
    };
  }, []);

  function open(id: string) {
    chooseSimulation(id);
    const next = params.get("next");
    // Full reload on purpose: every page starts from the chosen simulation's data. Same-site paths only.
    window.location.assign(next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/select") ? next : "/");
  }

  if (!entries) {
    return <p className="py-10 text-center text-sm text-muted-foreground">{failed ? "Cannot reach the server. Trying again…" : "Loading the simulations…"}</p>;
  }
  return (
    <div className="grid gap-4 md:grid-cols-2">
      {entries.map((e) => <SimulationCard key={e.id} entry={e} onOpen={() => open(e.id)} />)}
    </div>
  );
}

async function logout() {
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  forgetSimulation();
  // Full reload on purpose: drops all state.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");
}

/** Shown after every login, and from the switch in the header: which simulation to look at. */
export default function SelectPage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col gap-6 px-4 py-6 sm:py-10">
      <div className="flex items-center justify-between">
        <div className="text-lg font-semibold tracking-tight">depocrypt</div>
        <Button variant="ghost" size="sm" onClick={logout}><LogOut /> Log out</Button>
      </div>
      <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
        Choose a simulation
        <InfoTip label="About the simulations">
          Both run all the time, on the same rules. Each has its own paper money, its own fills and its own
          history, in its own currency; nothing is shared or converted between them. You can switch at any
          time with the button beside the title of every page.
        </InfoTip>
      </h1>
      <Suspense>
        <Picker />
      </Suspense>
      <p className="text-xs text-muted-foreground">Paper money only. No real orders are placed.</p>
    </main>
  );
}
