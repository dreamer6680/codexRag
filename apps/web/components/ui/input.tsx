import { InputHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "flex h-9 w-full rounded-lg border border-[#d7e5e0] bg-white px-3 text-sm text-[#162422] outline-none placeholder:text-[#849994] focus-visible:border-[#187a6e] focus-visible:ring-2 focus-visible:ring-[#187a6e]/20",
        className,
      )}
      {...props}
    />
  );
}
