"use client";

import * as React from "react";
import { Popover as PopoverPrimitive } from "radix-ui";
import { Info } from "lucide-react";
import { cn } from "@/lib/utils";

/** A small (i) next to a title that shows its explanation. A popover rather than a tooltip, so it
 *  works on phones: it opens on hover with a mouse, on tap or click, and on Enter / Space from the
 *  keyboard; a tap or click outside, or Escape, closes it. */
export function InfoTip({ children, label = "More information", className }: { children: React.ReactNode; label?: string; className?: string }) {
  const [open, setOpen] = React.useState(false);
  const closeTimer = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const hoverOpened = React.useRef(false);

  const cancelClose = () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
    closeTimer.current = null;
  };
  const enter = (e: React.PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    cancelClose();
    if (!open) hoverOpened.current = true;
    setOpen(true);
  };
  const leave = (e: React.PointerEvent) => {
    if (e.pointerType !== "mouse" || !hoverOpened.current) return;
    cancelClose();
    // a short delay, so the pointer can move from the icon into the text
    closeTimer.current = setTimeout(() => setOpen(false), 150);
  };
  React.useEffect(() => cancelClose, []);

  return (
    <PopoverPrimitive.Root
      open={open}
      onOpenChange={(o) => {
        cancelClose();
        hoverOpened.current = false;
        setOpen(o);
      }}
    >
      <PopoverPrimitive.Trigger
        type="button"
        aria-label={label}
        onPointerEnter={enter}
        onPointerLeave={leave}
        onClick={(e) => {
          // a click on an icon that hovering opened keeps it open (and pins it) instead of closing it
          if (hoverOpened.current) {
            e.preventDefault();
            hoverOpened.current = false;
          }
        }}
        className={cn(
          "inline-flex size-4 shrink-0 cursor-help items-center justify-center rounded-full text-muted-foreground/70 align-middle",
          "hover:text-foreground focus-visible:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 data-[state=open]:text-foreground",
          className,
        )}
      >
        <Info className="size-3.5" aria-hidden="true" />
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          side="bottom"
          align="start"
          sideOffset={6}
          collisionPadding={8}
          onPointerEnter={enter}
          onPointerLeave={leave}
          onOpenAutoFocus={(e) => e.preventDefault()}
          className={cn(
            "z-50 w-max max-w-[min(22rem,calc(100vw-1rem))] rounded-md border bg-popover px-3 py-2 text-xs leading-relaxed font-normal text-popover-foreground shadow-md",
            "data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=closed]:animate-out data-[state=closed]:fade-out-0",
          )}
        >
          {children}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  );
}
