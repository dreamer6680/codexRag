import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/25 disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "bg-[#187a6e] text-white hover:bg-[#13665c] shadow-[0_1px_2px_rgba(22,36,34,0.06)]",
        outline:
          "border border-[#d7e5e0] bg-white text-[#162422] hover:bg-[#f2f7f5] hover:border-[#c3d8d1]",
        ghost: "text-[#5b6e6a] hover:bg-[#e8f2ef] hover:text-[#162422]",
        secondary: "bg-[#e6f4f1] text-[#124d46] hover:bg-[#d7ede8]",
        destructive:
          "bg-[#c4363c] text-white hover:bg-[#a92c31] shadow-[0_1px_2px_rgba(22,36,34,0.06)]",
      },
      size: {
        default: "h-[var(--control-h-md,2.25rem)] px-3.5 text-sm",
        sm: "h-[var(--control-h-sm,2rem)] px-2.5 text-xs",
        lg: "h-10 px-4 text-sm",
        icon: "h-[var(--control-h-md,2.25rem)] w-[var(--control-h-md,2.25rem)] p-0",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => {
    return (
      <button
        ref={ref}
        className={cn(buttonVariants({ variant, size }), className)}
        {...props}
      />
    );
  },
);
Button.displayName = "Button";

export { Button, buttonVariants };
