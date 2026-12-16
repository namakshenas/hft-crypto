"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

// "a high-frequency" is kept on one line: the headline never breaks at the hyphen or leaves the "a" behind
const TAGLINE = (
  <>
    <span className="text-zinc-50">depocrypt:</span> <span className="whitespace-nowrap">a high-frequency</span> crypto trading engine
  </>
);

// A still picture of the Markets page bar chart: captured gap ÷ gap needed, best first.
const COLUMNS = 20;
const BARS = [19, 16, 14, 11, 8, 5];
const LINE = Math.round((COLUMNS * 2) / 3); // 100%: the gap pays the fees

function Bars() {
  return (
    <div className="flex flex-col gap-1.5" aria-hidden="true">
      {BARS.map((lit, row) => (
        // phones show the first four rows: the dark band stays short and the login stays on screen
        <div key={row} className={cn("gap-[3px] sm:gap-1", row < 4 ? "flex" : "hidden md:flex")}>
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

const FIELD = "h-11 text-base md:h-8 md:text-sm";

function LoginForm() {
  const params = useSearchParams();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const first = useRef<HTMLInputElement>(null);

  // The cursor starts in the username field only where there is a mouse: on a phone, focusing a
  // field opens the keyboard over half the page before the visitor has seen it.
  useEffect(() => {
    if (window.matchMedia("(pointer: fine)").matches) first.current?.focus();
  }, []);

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
    // Fields and button are 44 px tall with 16 px text on phones: easy to hit, and iOS does not
    // zoom the page when a field with text that large is focused.
    <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-5 md:max-w-xs md:gap-4">
      <div className="flex flex-col gap-2">
        <Label htmlFor="username">Username</Label>
        <Input ref={first} id="username" autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} className={FIELD} value={username} onChange={(e) => setUsername(e.target.value)} required />
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="password">Password</Label>
        <Input id="password" type="password" autoComplete="current-password" className={FIELD} value={password} onChange={(e) => setPassword(e.target.value)} required />
      </div>
      {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
      <Button type="submit" disabled={busy} className={FIELD}>{busy ? "Signing in…" : "Sign in"}</Button>
    </form>
  );
}

/** A small landing page in two halves: the login on the left, the name and what it is on the right.
 *  Under 768 px the dark half is a short band on top and the login sits right below it, so the
 *  whole page fits a phone screen without scrolling. */
export default function LoginPage() {
  return (
    <main className="flex min-h-svh flex-col md:grid md:grid-cols-2">
      <section className="flex flex-col justify-center gap-6 bg-zinc-950 px-6 py-8 sm:px-10 md:order-last md:gap-10 md:py-10 xl:p-16">
        <h1 className="max-w-md text-2xl leading-tight text-balance font-semibold tracking-tight text-zinc-400 sm:text-3xl md:text-4xl md:leading-tight">{TAGLINE}</h1>
        <Bars />
      </section>

      <section className="flex flex-1 flex-col px-6 py-8 sm:p-10">
        <div className="hidden text-lg font-semibold tracking-tight md:block">depocrypt</div>
        <div className="flex flex-1 items-start justify-center md:items-center md:py-10">
          <Suspense>
            <LoginForm />
          </Suspense>
        </div>
        <div className="pt-8 text-center text-xs text-muted-foreground md:text-left">Paper money only. No real orders are placed.</div>
      </section>
    </main>
  );
}
