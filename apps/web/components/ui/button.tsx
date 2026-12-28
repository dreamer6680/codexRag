import * as React from "react";
import { cn } from "@/lib/utils";

export const Button = React.forwardRef<
  HTMLButtonElement,
  React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "default" | "outline" | "ghost" }
>(({ className, variant = "default", ...props }, ref) => {
  const variants = {
    default: "bg-[#187a6e] text-white hover:bg-[#13665c]",
    outline: "border border-[#d7e5e0] bg-white text-[#162422] hover:bg-[#f2f7f5]",
    ghost: "text-[#5b6e6a] hover:bg-[#e8f2ef] hover:text-[#162422]",
  };
  return (
    <button
      ref={ref}
      className={cn(
        "inline-flex h-9 items-center justify-center rounded-lg px-3.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/25 disabled:pointer-events-none disabled:opacity-50",
        variants[variant],
        className,
      )}
      {...props}
    />
  );
});
Button.displayName = "Button";
