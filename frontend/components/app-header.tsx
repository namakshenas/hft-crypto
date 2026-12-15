"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ArrowLeftRight, LogOut } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useLive, useNow } from "@/components/live-provider";
import { ago } from "@/lib/format";
import { forgetSimulation } from "@/lib/sim";

/** `short`: the label on phones, so the tabs fit one row (it scrolls sideways when they don't). */
const NAV = [
  { href: "/", label: "Live prices", short: "Prices" },
  { href: "/markets", label: "Markets", short: "Markets" },
  { href: "/portfolio", label: "Paper portfolio", short: "Portfolio" },
  { href: "/performance", label: "Performance", short: "Perf" },
  { href: "/health", label: "Health", short: "Health" },
  { href: "/settings", label: "Settings", short: "Settings" },
];

async function logout() {
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  forgetSimulation();   // the next login chooses again
  // Full reload on purpose: drops the SSE connection and all live state.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");
}

export function AppHeader() {
  const pathname = usePathname();
  const { conn, snapshot, meta } = useLive();
  const sim = meta?.simulation;
  const now = useNow();
  const current = NAV.find((n) => n.href !== "/" && pathname.startsWith(n.href))?.href ?? "/";
  const lastTick = snapshot?.health.last_tick_at ?? null;

  return (
    <header className="sticky top-0 z-20 border-b bg-background/95 backdrop-blur">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2 sm:gap-x-6">
        <div className="flex items-center gap-2">
          <Link href="/" className="font-semibold tracking-tight">depocrypt</Link>
          {/* The simulation on screen, and the way to the other one. A plain link (full page load):
              the picker starts from nothing, with no live stream of this simulation left open. */}
          {sim ? (
            <a
              href="/select"
              title={`${sim.name}. Switch simulation`}
              className="inline-flex h-6 items-center gap-1 rounded-md border px-1.5 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <span className="sm:hidden">{sim.quote_ccy}</span>
              <span className="hidden sm:inline">{sim.name}</span>
              <ArrowLeftRight className="size-3" aria-hidden="true" />
            </a>
          ) : null}
        </div>
        {/* Phones: the tabs take a full row of their own below the title (order-last), and scroll
            sideways if a screen is too narrow even for the short labels. */}
        <div className="order-last -mx-4 w-[calc(100%+2rem)] overflow-x-auto px-4 [scrollbar-width:none] sm:order-none sm:mx-0 sm:w-auto sm:overflow-visible sm:px-0 [&::-webkit-scrollbar]:hidden">
          <Tabs value={current}>
            <TabsList>
              {NAV.map((n) => (
                <TabsTrigger key={n.href} value={n.href} asChild>
                  <Link href={n.href}>
                    <span className="sm:hidden">{n.short}</span>
                    <span className="hidden sm:inline">{n.label}</span>
                  </Link>
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </div>
        <div className="ml-auto flex items-center gap-1 text-xs text-muted-foreground sm:gap-3">
          <span className="hidden font-mono tabular-nums sm:inline">tick {ago(lastTick, now)}</span>
          {conn === "live" ? (
            <Badge variant="outline" className="border-emerald-300 bg-emerald-50 text-emerald-700">live</Badge>
          ) : (
            <Badge variant="outline" className="border-amber-300 bg-amber-50 text-amber-700">{conn}</Badge>
          )}
          <Button variant="ghost" size="sm" onClick={logout}>
            <LogOut /> Log out
          </Button>
        </div>
      </div>
    </header>
  );
}
