"use client";

import * as React from "react";
import { cn } from "@/lib/utils";

function Skeleton({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("rounded-lg bg-[#e6f1ee] animate-pulse motion-reduce:animate-none", className)}
      {...props}
    />
  );
}

export interface TopProgressBarProps {
  active: boolean;
  delayMs?: number;
  className?: string;
}

function TopProgressBar({ active, delayMs = 150, className }: TopProgressBarProps) {
  const [visible, setVisible] = React.useState(false);

  React.useEffect(() => {
    if (!active) {
      setVisible(false);
      return;
    }

    const timer = window.setTimeout(() => {
      setVisible(true);
    }, delayMs);

    return () => {
      window.clearTimeout(timer);
    };
  }, [active, delayMs]);

  if (!visible) {
    return null;
  }

  return (
    <div
      role="progressbar"
      aria-label="正在更新数据"
      aria-busy="true"
      className={cn(
        "pointer-events-none fixed inset-x-0 top-0 z-50 h-[2px] overflow-hidden bg-[#187a6e]/15",
        className,
      )}
    >
      <div className="h-full w-full bg-gradient-to-r from-[#187a6e]/25 via-[#187a6e] to-[#187a6e]/25 animate-pulse motion-reduce:animate-none" />
    </div>
  );
}

export { Skeleton, TopProgressBar };
