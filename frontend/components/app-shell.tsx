"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Dialog } from "radix-ui";
import {
  Activity, ArrowLeftRight, ChartColumn, Gauge, LogOut, Menu, PanelLeftClose, PanelLeftOpen, Rows3, Settings, Wallet, X,
  type LucideIcon,
} from "lucide-react";
import { useLive, useNow } from "@/components/live-provider";
import { ago } from "@/lib/format";
import { SIDEBAR_COOKIE, forgetSimulation } from "@/lib/sim";
import { cn } from "@/lib/utils";

const NAV: { href: string; label: string; icon: LucideIcon }[] = [
  { href: "/", label: "Live prices", icon: Rows3 },
  { href: "/markets", label: "Markets", icon: ChartColumn },
  { href: "/portfolio", label: "Paper portfolio", icon: Wallet },
  { href: "/performance", label: "Performance", icon: Gauge },
  { href: "/health", label: "Health", icon: Activity },
  { href: "/settings", label: "Settings", icon: Settings },
];

async function logout() {
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  forgetSimulation();   // the next login chooses again
  // Full reload on purpose: drops the SSE connection and all live state.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");
}

/** One row of the sidebar: an icon and its label; the icon alone (label as tooltip) when collapsed. */
const ROW = "flex h-9 w-full items-center gap-3 rounded-md px-2.5 text-sm text-muted-foreground outline-none transition-colors hover:bg-zinc-200/70 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring";

/** Everything the sidebar holds, top to bottom. `collapsed`: icons only. `onNavigate`: called when
 *  a link is followed (the phone drawer closes itself). `toggle`: the collapse button, desktop only. */
function SidebarBody({ collapsed, onNavigate, toggle }: { collapsed: boolean; onNavigate?: () => void; toggle?: () => void }) {
  const pathname = usePathname();
  const { conn, snapshot, meta } = useLive();
  const now = useNow();
  const sim = meta?.simulation;
  const current = NAV.find((n) => n.href !== "/" && pathname.startsWith(n.href))?.href ?? "/";
  const lastTick = snapshot?.health.last_tick_at ?? null;
  const live = conn === "live";
  const tip = (text: string) => (collapsed ? text : undefined);

  return (
    <>
      <div className={cn("flex h-12 shrink-0 items-center px-3", collapsed && "justify-center px-0")}>
        <Link href="/" onClick={onNavigate} title={tip("depocrypt")} className="flex items-center gap-2.5 font-semibold tracking-tight outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <span className="grid size-7 shrink-0 place-items-center bg-zinc-950 font-mono text-sm text-white" aria-hidden="true">d</span>
          {collapsed ? <span className="sr-only">depocrypt</span> : <span>depocrypt</span>}
        </Link>
      </div>

      {/* The simulation on screen, and the way to the other one. A plain link (full page load):
          the picker starts from nothing, with no live stream of this simulation left open. */}
      <div className="shrink-0 px-2 pb-2">
        {sim ? (
          <a
            href="/select"
            title={`${sim.name}. Switch simulation`}
            className={cn(
              "flex h-9 items-center gap-2 rounded-md border bg-background px-2.5 text-sm font-medium outline-none transition-colors hover:bg-zinc-100 focus-visible:ring-2 focus-visible:ring-ring",
              collapsed && "justify-center px-0",
            )}
          >
            {collapsed ? (
              <span className="font-mono text-[10px] font-semibold">{sim.quote_ccy}</span>
            ) : (
              <>
                <span className="truncate">{sim.name}</span>
                <ArrowLeftRight className="ml-auto size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              </>
            )}
          </a>
        ) : (
          <div className="h-9" />
        )}
      </div>

      <nav aria-label="Pages" className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto px-2 py-1">
        {NAV.map((n) => {
          const active = n.href === current;
          return (
            <Link
              key={n.href}
              href={n.href}
              onClick={onNavigate}
              title={tip(n.label)}
              aria-current={active ? "page" : undefined}
              className={cn(
                ROW,
                collapsed && "justify-center px-0",
                active && "bg-sidebar-primary font-medium text-sidebar-primary-foreground hover:bg-sidebar-primary hover:text-sidebar-primary-foreground",
              )}
            >
              <n.icon className="size-4 shrink-0" aria-hidden="true" />
              {collapsed ? <span className="sr-only">{n.label}</span> : <span className="truncate">{n.label}</span>}
            </Link>
          );
        })}
      </nav>

      <div className="flex shrink-0 flex-col gap-1 border-t px-2 py-2">
        <div
          className={cn("flex h-8 items-center gap-3 px-2.5 text-xs text-muted-foreground", collapsed && "justify-center px-0")}
          title={tip(`${conn}, last tick ${ago(lastTick, now)}`)}
        >
          {/* the icon column is 16 px wide: the status square sits in its middle */}
          <span className="grid size-4 shrink-0 place-items-center">
            <span className={cn("size-2", live ? "bg-emerald-500" : "bg-amber-500")} aria-hidden="true" />
          </span>
          {collapsed ? (
            <span className="sr-only">{conn}</span>
          ) : (
            <>
              <span className={cn("font-medium", live ? "text-emerald-700" : "text-amber-700")}>{conn}</span>
              <span className="ml-auto truncate font-mono tabular-nums">tick {ago(lastTick, now)}</span>
            </>
          )}
        </div>
        <button type="button" onClick={logout} title={tip("Log out")} className={cn(ROW, collapsed && "justify-center px-0")}>
          <LogOut className="size-4 shrink-0" aria-hidden="true" />
          {collapsed ? <span className="sr-only">Log out</span> : <span>Log out</span>}
        </button>
        {toggle ? (
          <button
            type="button"
            onClick={toggle}
            aria-expanded={!collapsed}
            title={tip("Expand the sidebar")}
            className={cn(ROW, collapsed && "justify-center px-0")}
          >
            {collapsed ? <PanelLeftOpen className="size-4 shrink-0" aria-hidden="true" /> : <PanelLeftClose className="size-4 shrink-0" aria-hidden="true" />}
            {collapsed ? <span className="sr-only">Expand the sidebar</span> : <span>Collapse</span>}
          </button>
        ) : null}
      </div>
    </>
  );
}

/** The frame of every page behind the login: a sidebar on the left and the page beside it, as wide
 *  as the window. From 768 px up the sidebar is always there and collapses to its icons; on phones
 *  it is a drawer opened from a slim top bar. */
export function AppShell({ collapsed: initial, children }: { collapsed: boolean; children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState(initial);
  const [drawer, setDrawer] = useState(false);
  const { conn, meta } = useLive();
  const sim = meta?.simulation;

  function toggle() {
    const next = !collapsed;
    setCollapsed(next);
    document.cookie = `${SIDEBAR_COOKIE}=${next ? "collapsed" : "open"}; path=/; max-age=31536000; samesite=lax`;
  }

  return (
    <div className="flex min-h-svh">
      <aside
        className={cn(
          "sticky top-0 hidden h-svh shrink-0 flex-col border-r bg-sidebar transition-[width] duration-200 md:flex",
          collapsed ? "w-14" : "w-56",
        )}
      >
        <SidebarBody collapsed={collapsed} toggle={toggle} />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-12 shrink-0 items-center gap-2 border-b bg-background/95 px-2 backdrop-blur md:hidden">
          <Dialog.Root open={drawer} onOpenChange={setDrawer}>
            <Dialog.Trigger asChild>
              <button type="button" aria-label="Open the menu" className="grid size-9 place-items-center rounded-md outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">
                <Menu className="size-5" aria-hidden="true" />
              </button>
            </Dialog.Trigger>
            <Dialog.Portal>
              <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0 md:hidden" />
              <Dialog.Content
                aria-describedby={undefined}
                className="fixed inset-y-0 left-0 z-50 flex w-64 max-w-[85vw] flex-col border-r bg-sidebar shadow-xl outline-none data-[state=closed]:animate-out data-[state=closed]:slide-out-to-left data-[state=open]:animate-in data-[state=open]:slide-in-from-left md:hidden"
              >
                <Dialog.Title className="sr-only">Menu</Dialog.Title>
                <Dialog.Close asChild>
                  <button type="button" aria-label="Close the menu" className="absolute top-1.5 right-2 grid size-9 place-items-center rounded-md text-muted-foreground outline-none hover:bg-zinc-200/70 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
                    <X className="size-4" aria-hidden="true" />
                  </button>
                </Dialog.Close>
                <SidebarBody collapsed={false} onNavigate={() => setDrawer(false)} />
              </Dialog.Content>
            </Dialog.Portal>
          </Dialog.Root>
          <Link href="/" className="font-semibold tracking-tight">depocrypt</Link>
          {sim ? (
            <a
              href="/select"
              title={`${sim.name}. Switch simulation`}
              className="inline-flex h-6 items-center gap-1 rounded-md border px-1.5 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              {sim.quote_ccy}
              <ArrowLeftRight className="size-3" aria-hidden="true" />
            </a>
          ) : null}
          <span className={cn("mr-2 ml-auto flex items-center gap-1.5 text-xs font-medium", conn === "live" ? "text-emerald-700" : "text-amber-700")}>
            <span className={cn("size-2", conn === "live" ? "bg-emerald-500" : "bg-amber-500")} aria-hidden="true" />
            {conn}
          </span>
        </header>
        <main className="flex flex-col gap-4 p-4">{children}</main>
      </div>
    </div>
  );
}
