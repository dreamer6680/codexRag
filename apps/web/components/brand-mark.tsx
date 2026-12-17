import { cn } from "@/lib/utils";

type BrandMarkSize = "sm" | "md" | "lg";

const CONTAINER_SIZES: Record<BrandMarkSize, string> = {
  sm: "h-7 w-7 rounded-lg",
  md: "h-9 w-9 rounded-lg",
  lg: "h-12 w-12 rounded-xl",
};

const ICON_SIZES: Record<BrandMarkSize, string> = {
  sm: "h-4 w-4",
  md: "h-5 w-5",
  lg: "h-6 w-6",
};

export function BrandMark({ size = "md", className }: { size?: BrandMarkSize; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center bg-[#e6f4f1] text-[#187a6e]",
        CONTAINER_SIZES[size],
        className,
      )}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className={ICON_SIZES[size]}
      >
        <path d="M12 19.5V8.5" />
        <path d="M12 8.5C10.1 6.4 7.3 5.5 4 5.8v10.9c3.3-.2 6.1.7 8 2.8" />
        <path d="M12 8.5C13.9 6.4 16.7 5.5 20 5.8v10.9c-3.3-.2-6.1.7-8 2.8" />
        <path d="M12 8.5c0-2 1.2-3.6 3.2-4.2" />
      </svg>
    </span>
  );
}
