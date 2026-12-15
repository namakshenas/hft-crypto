"use client";

import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

// "bot-trading" is kept on one line, so the headline never breaks at its hyphen
const TAGLINE = <>the real high frequency trading crypto <span className="whitespace-nowrap">bot-trading</span></>;

const FACTS = [
  { value: "10 s", label: "every book and trade list fetched again" },
  { value: "1 × 1", label: "one coin on one exchange: every market on its own" },
  { value: "0", label: "real orders: paper money only" },
];

// A still picture of the Markets page bar chart: captured gap ÷ gap needed, best first.
const COLUMNS = 20;
const BARS = [19, 16, 14, 11, 8, 5];
const LINE = Math.round((COLUMNS * 2) / 3); // 100%: the gap pays the fees

function Bars() {
  return (
    <div className="flex flex-col gap-1.5" aria-hidden="true">
      {BARS.map((lit, row) => (
        <div key={row} className="flex gap-[3px] sm:gap-1">
          {Array.from({ length: COLUMNS }, (_, col) => (
            <span
              key={col}
              className={cn(
                "size-2.5",
                col === LINE && "ml-1.5",
                col >= lit ? "bg-white/10" : row === 0 ? "bg-emerald-500" : lit > LINE ? "bg-emerald-300/80" : "bg-white/35",
              )}
            />
          ))}
        </div>
      ))}
    </div>
  );
}

function LoginForm() {
  const params = useSearchParams();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      if (res.ok) {
        const next = params.get("next");
        // Always through the simulation picker; it goes on to `next` (only same-site paths).
        const ok = next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/select");
        window.location.assign(ok ? `/select?next=${encodeURIComponent(next)}` : "/select");
        return;
      }
      if (res.status === 429) setError("Too many attempts. Wait a minute and try again.");
      else if (res.status === 401) setError("Wrong username or password.");
      else setError(`Login failed (${res.status}).`);
    } catch {
      setError("Cannot reach the server.");
    }
    setBusy(false);
  }

  return (
    <form onSubmit={submit} className="flex w-full max-w-xs flex-col gap-4">
      <div className="flex flex-col gap-2">
        <Label htmlFor="username">Username</Label>
        <Input id="username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus />
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="password">Password</Label>
        <Input id="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </div>
      {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
      <Button type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
    </form>
  );
}

/** A small landing page: the login on the left, what depocrypt is on the right (below it under 768 px). */
export default function LoginPage() {
  return (
    <main className="grid min-h-screen md:grid-cols-2">
      <section className="flex min-h-[85svh] flex-col p-6 sm:p-10 md:min-h-0">
        <div className="text-lg font-semibold tracking-tight">depocrypt</div>
        <div className="flex flex-1 items-center justify-center py-10">
          <Suspense>
            <LoginForm />
          </Suspense>
        </div>
        <div className="text-xs text-muted-foreground">Paper money only. No real orders are placed.</div>
      </section>

      <section className="flex flex-col justify-center gap-10 bg-zinc-950 p-6 text-zinc-50 sm:p-10 xl:p-16">
        <div className="max-w-md space-y-4">
          <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">{TAGLINE}</h1>
          <p className="text-sm leading-relaxed text-zinc-400">
            Paper market making on local exchanges. A bid and an ask rest one price step inside each market&apos;s own best
            bid and ask; when both fill, the gap is the profit.
          </p>
        </div>
        <Bars />
        <dl className="grid max-w-md gap-5 sm:grid-cols-3">
          {FACTS.map((f) => (
            <div key={f.value} className="space-y-1">
              <dt className="font-mono text-2xl font-semibold tabular-nums">{f.value}</dt>
              <dd className="text-xs leading-snug text-zinc-400">{f.label}</dd>
            </div>
          ))}
        </dl>
      </section>
    </main>
  );
}
