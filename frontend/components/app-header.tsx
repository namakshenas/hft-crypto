"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LogOut } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useLive, useNow } from "@/components/live-provider";
import { ago } from "@/lib/format";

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
  // Full reload on purpose: drops the SSE connection and all live state.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");
}

export function AppHeader() {
  const pathname = usePathname();
  const { conn, snapshot } = useLive();
  const now = useNow();
  const current = NAV.find((n) => n.href !== "/" && pathname.startsWith(n.href))?.href ?? "/";
  const lastTick = snapshot?.health.last_tick_at ?? null;

  return (
    <header className="sticky top-0 z-20 border-b bg-background/95 backdrop-blur">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-x-6 gap-y-2 px-4 py-2">
        <Link href="/" className="font-semibold tracking-tight">Market Maker · paper</Link>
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
        <div className="ml-auto flex items-center gap-3 text-xs text-muted-foreground">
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
