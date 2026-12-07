import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { signClass, titleCase } from "@/lib/format";

export function Ex({ name, className }: { name: string; className?: string }) {
  return <span className={cn("font-medium", className)}>{titleCase(name)}</span>;
}

export function Signed({ value, children, className }: { value: string | number | null | undefined; children: React.ReactNode; className?: string }) {
  return <span className={cn("font-mono tabular-nums", signClass(value), className)}>{children}</span>;
}

/** Live / halted tag of a local exchange's USDT/TMN rate (the pair halts nightly by regulation). */
export function UsdtBadge({ s }: { s: { state: string; reason: string | null; since: string | null } | null | undefined }) {
  if (!s) return null;
  if (s.state === "live") return <Badge variant="outline" className="border-emerald-300 bg-emerald-50 text-emerald-700">live</Badge>;
  if (s.state === "none") return <Badge variant="outline" className="border-red-300 bg-red-50 text-red-700">no rate</Badge>;
  const since = s.since ? new Date(s.since).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : null;
  return (
    <Badge variant="outline" className="border-amber-300 bg-amber-50 text-amber-700"
      title={`USDT/TMN is not trading (${s.reason}${since ? ` since ${since}` : ""}). Its last rate is held, so fair prices are still computed.`}>
      halted · held
    </Badge>
  );
}

export function StaleBadge() {
  return <Badge variant="outline" className="border-amber-300 bg-amber-50 text-amber-700">stale</Badge>;
}

export function Stat({ label, value, sub, valueClass }: { label: string; value: React.ReactNode; sub?: React.ReactNode; valueClass?: string }) {
  return (
    <Card size="sm" className="gap-1">
      <CardHeader className="pb-0">
        <CardDescription>{label}</CardDescription>
      </CardHeader>
      <CardContent>
        <div className={cn("text-right font-mono text-xl font-semibold tabular-nums", valueClass)}>{value}</div>
        {sub ? <div className="text-right font-mono text-xs tabular-nums text-muted-foreground">{sub}</div> : null}
      </CardContent>
    </Card>
  );
}

export function Section({ title, description, action, children }: { title: string; description?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div className="space-y-1">
          <CardTitle>{title}</CardTitle>
          {description ? <CardDescription>{description}</CardDescription> : null}
        </div>
        {action}
      </CardHeader>
      <CardContent className="overflow-x-auto">{children}</CardContent>
    </Card>
  );
}

export function Waiting({ what = "data" }: { what?: string }) {
  return <div className="py-10 text-center text-sm text-muted-foreground">Waiting for {what}…</div>;
}

export function PageTitle({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
      {children}
    </div>
  );
}
