import { HTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export function Badge({ className, ...props }: HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border border-[#dfeae6] bg-[#f2f7f5] px-2.5 py-0.5 text-xs font-medium text-[#4a5f5b]",
        className,
      )}
      {...props}
    />
  );
}
