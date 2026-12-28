import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors",
  {
    variants: {
      variant: {
        default: "border-[#dfeae6] bg-[#f2f7f5] text-[#4a5f5b]",
        secondary: "border-transparent bg-[#e4f0ec] text-[#162422]",
        accent: "border-[#cbe5de] bg-[#e6f4f1] text-[#124d46]",
        success: "border-[#c7e6d6] bg-[#ebf7f1] text-[#16794f]",
        warning: "border-[#efd9b5] bg-[#fdf5e6] text-[#9a5b13]",
        destructive: "border-[#f2cdd0] bg-[#fdeef0] text-[#c4363c]",
        outline: "border-[#d7e5e0] bg-white text-[#162422]",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}

export { Badge, badgeVariants };
