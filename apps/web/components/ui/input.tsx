import * as React from "react";
import { cn } from "@/lib/utils";

export type InputProps = React.InputHTMLAttributes<HTMLInputElement>;

const Input = React.forwardRef<HTMLInputElement, InputProps>(({ className, ...props }, ref) => {
  return (
    <input
      ref={ref}
      className={cn(
        "flex h-[var(--control-h-md,2.25rem)] w-full rounded-lg border border-[#d7e5e0] bg-white px-3 text-sm text-[#162422] outline-none transition-colors placeholder:text-[#849994] focus-visible:border-[#187a6e] focus-visible:ring-2 focus-visible:ring-[#187a6e]/20 disabled:cursor-not-allowed disabled:bg-[#f2f7f5] disabled:text-[#8a9e9a]",
        className,
      )}
      {...props}
    />
  );
});
Input.displayName = "Input";

export { Input };
