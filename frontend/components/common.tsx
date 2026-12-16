import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table } from "@/components/ui/table";
import { InfoTip } from "@/components/info-tip";
import { cn } from "@/lib/utils";
import { signClass, titleCase } from "@/lib/format";

export function Ex({ name, className }: { name: string; className?: string }) {
  return <span className={cn("font-medium", className)}>{titleCase(name)}</span>;
}

export function Signed({ value, children, className }: { value: string | number | null | undefined; children: React.ReactNode; className?: string }) {
  return <span className={cn("font-mono tabular-nums", signClass(value), className)}>{children}</span>;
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

/** `bare`: no frame and no padding of its own, for a section whose table already draws a frame
 *  (a box inside a box otherwise). */
export function Section({ title, description, action, bare, children }: { title: string; description?: React.ReactNode; action?: React.ReactNode; bare?: boolean; children: React.ReactNode }) {
  return (
    <Card className={bare ? "overflow-visible rounded-none bg-transparent py-0 ring-0 [--card-spacing:--spacing(0)] [&>[data-slot=card-header]]:pb-3" : undefined}>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <CardTitle className="flex items-center gap-1.5">
          {title}
          {description ? <InfoTip label={`About ${title}`}>{description}</InfoTip> : null}
        </CardTitle>
        {action}
      </CardHeader>
      <CardContent className="overflow-x-auto">{children}</CardContent>
    </Card>
  );
}

export function Waiting({ what = "data" }: { what?: string }) {
  return <div className="py-10 text-center text-sm text-muted-foreground">Waiting for {what}…</div>;
}

/** The page heading; `info` goes into the (i) next to it, `children` (status, buttons) beside it. */
export function PageTitle({ title, info, children }: { title: string; info?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="flex items-center gap-2 text-xl font-semibold tracking-tight">
        {title}
        {info ? <InfoTip label={`About ${title}`}>{info}</InfoTip> : null}
      </h1>
      {children}
    </div>
  );
}

/** A grid table (e.g. coin × exchange) with every line drawn: an outer frame, a line under every
 *  header and body row, and the column-group lines the caller adds with border-l / border-r.
 *  Borders are separate, not collapsed: in a collapsed table a sticky first column loses its lines
 *  while scrolling and row borders can vanish, so each cell draws its own bottom line and the
 *  wrapper draws the frame. The last body row has no bottom line (the frame is there). */
export function GridTable({ className, children }: { className?: string; children: React.ReactNode }) {
  return (
    <div className="overflow-hidden rounded-md border">
      <Table
        className={cn(
          "border-separate border-spacing-0 [&_td]:border-border [&_th]:border-border [&_th]:border-b [&_td]:border-b",
          "[&_tbody_tr:last-child_td]:border-b-0",
          className,
        )}
      >
        {children}
      </Table>
    </div>
  );
}
