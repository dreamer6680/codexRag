export type UiDensity = "comfortable" | "compact";
export type DocMdMode = "reader" | "split" | "raw";
export type DocPdfLayout = "split" | "pdf" | "parsed";
export type DocInspectorTab = "chunks" | "toc";

export const UI_CONFIG_STORAGE_KEY = "zhijian.ui.config.v1";

export interface UiDocDetailConfig {
  mdMode: DocMdMode;
  pdfLayout: DocPdfLayout;
  inspectorOpen: boolean;
  inspectorTab: DocInspectorTab;
  splitRatio: number;
}

export interface UiConfigDefaults {
  density: UiDensity;
  tooltipDelayMs: number;
  loadingDelayMs: number;
  select: {
    maxHeightPx: number;
    collisionPadding: number;
    searchThreshold: number;
  };
  popover: {
    collisionPadding: number;
    maxWidthPx: number;
  };
  sidebar: {
    widthPx: number;
    maxVisibleDepartments: number;
  };
  docDetail: UiDocDetailConfig;
}

export const UI_CONFIG: UiConfigDefaults = {
  density: "comfortable",
  tooltipDelayMs: 180,
  loadingDelayMs: 150,
  select: {
    maxHeightPx: 288,
    collisionPadding: 12,
    searchThreshold: 6,
  },
  popover: {
    collisionPadding: 12,
    maxWidthPx: 320,
  },
  sidebar: {
    widthPx: 236,
    maxVisibleDepartments: 3,
  },
  docDetail: {
    mdMode: "reader",
    pdfLayout: "split",
    inspectorOpen: true,
    inspectorTab: "chunks",
    splitRatio: 68,
  },
};

export const UI_CLASSES = {
  focusRing:
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/40 focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--surface)]",
  popoverSurface:
    "rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[var(--text)] shadow-md shadow-black/5",
  border: "border border-[var(--border)]",
  subtleHover: "transition-colors hover:bg-[var(--raised)]",
  activeSurface: "bg-[var(--active)] text-[var(--text)]",
  menuItem:
    "relative flex cursor-default select-none items-center gap-2 rounded-md px-2.5 py-1.5 text-sm outline-none transition-colors focus:bg-[var(--raised)] data-[disabled]:pointer-events-none data-[disabled]:opacity-50",
  controlHeightMd: "h-[var(--control-h-md,2.25rem)]",
  controlHeightSm: "h-[var(--control-h-sm,2rem)]",
} as const;
