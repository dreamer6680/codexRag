"use client";

import * as React from "react";
import { GripVertical } from "lucide-react";
import {
  Panel,
  PanelGroup,
  PanelResizeHandle,
  type PanelGroupProps,
  type PanelProps,
  type PanelResizeHandleProps,
} from "react-resizable-panels";
import { cn } from "@/lib/utils";

function toPercent(value: number | string | undefined): number | undefined {
  if (value === undefined) return undefined;
  if (typeof value === "number") return value;
  const parsed = Number.parseFloat(value.replace("%", "").trim());
  return Number.isFinite(parsed) ? parsed : undefined;
}

export interface ResizablePanelGroupProps extends Omit<PanelGroupProps, "direction"> {
  orientation?: "horizontal" | "vertical";
  direction?: "horizontal" | "vertical";
}

function ResizablePanelGroup({
  className,
  orientation = "horizontal",
  direction,
  ...props
}: ResizablePanelGroupProps) {
  const resolvedDirection = direction ?? orientation;
  return (
    <PanelGroup
      direction={resolvedDirection}
      className={cn(
        "flex h-full w-full",
        resolvedDirection === "vertical" && "flex-col",
        className,
      )}
      {...props}
    />
  );
}

export interface ResizablePanelProps
  extends Omit<PanelProps, "defaultSize" | "minSize" | "maxSize"> {
  defaultSize?: number | string;
  minSize?: number | string;
  maxSize?: number | string;
}

function ResizablePanel({
  className,
  defaultSize,
  minSize,
  maxSize,
  ...props
}: ResizablePanelProps) {
  return (
    <Panel
      defaultSize={toPercent(defaultSize)}
      minSize={toPercent(minSize)}
      maxSize={toPercent(maxSize)}
      className={cn("min-w-0 min-h-0", className)}
      {...props}
    />
  );
}

export interface ResizableHandleProps extends PanelResizeHandleProps {
  withHandle?: boolean;
}

function ResizableHandle({ withHandle = false, className, ...props }: ResizableHandleProps) {
  return (
    <PanelResizeHandle
      className={cn(
        "group relative flex w-px shrink-0 items-center justify-center bg-[#dfeae6] transition-colors outline-none hover:bg-[#187a6e]/40 focus-visible:ring-2 focus-visible:ring-[#187a6e]/30 data-[resize-handle-state=hover]:bg-[#187a6e]/40 data-[resize-handle-state=drag]:bg-[#187a6e]/60 data-[panel-group-direction=vertical]:h-px data-[panel-group-direction=vertical]:w-full",
        className,
      )}
      {...props}
    >
      {withHandle ? (
        <div className="z-10 flex h-7 w-3.5 items-center justify-center rounded-full border border-[#d7e5e0] bg-white text-[#6e827d] shadow-[0_1px_2px_rgba(22,36,34,0.06)] transition-colors group-hover:border-[#187a6e]/40 group-hover:text-[#187a6e] group-data-[resize-handle-state=drag]:border-[#187a6e]/60 group-data-[resize-handle-state=drag]:text-[#187a6e]">
          <GripVertical className="h-3 w-3" />
        </div>
      ) : null}
    </PanelResizeHandle>
  );
}

export { ResizablePanelGroup, ResizablePanel, ResizableHandle };
