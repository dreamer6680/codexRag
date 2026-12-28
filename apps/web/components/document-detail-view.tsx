"use client";

import React, { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { ReactReduxContext } from "react-redux";
import {
  ArrowLeft,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  FileText,
  ListTree,
  MessageSquareQuote,
  PanelRightClose,
  PanelRightOpen,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { extractFrontmatter, formatPathEllipsis } from "@/lib/display-format";
import {
  UI_CONFIG,
  type DocInspectorTab,
  type DocMdMode,
  type DocPdfLayout,
} from "@/lib/ui-config";
import type { RootState } from "@/store";
import {
  setDocInspectorOpen,
  setDocInspectorTab,
  setDocMdMode,
  setDocPdfLayout,
} from "@/store/slices/uiConfigSlice";
import { cn } from "@/lib/utils";
import { DocumentMarkdown, extractHeadings, type DocumentHeading } from "./document-markdown";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import { Card } from "./ui/card";
import { Input } from "./ui/input";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "./ui/resizable";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "./ui/sheet";
import { Skeleton } from "./ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";
import { TextTooltip, TooltipProvider } from "./ui/tooltip";

export type DocumentChunk = {
  index: number;
  text: string;
  page?: number | null;
  section?: string | null;
  char_start?: number | null;
  char_end?: number | null;
  confidence?: number | null;
};

export type DocumentDetail = {
  document_id: string;
  document_name: string;
  version: number;
  content_type?: string | null;
  parser: string;
  status: "ready" | "index_failed";
  page_count?: number | null;
  pdf_type?: string | null;
  chunk_count: number;
  created_at?: string | null;
  updated_at?: string | null;
  original_url: string;
  markdown: string;
  chunks: DocumentChunk[];
};

export interface DocumentDetailViewProps {
  detail: DocumentDetail | null;
  loading?: boolean;
  knowledgeBaseName?: string | null;
  onBack: () => void;
  onAskInChat?: (docId: string) => void;
}

type MarkdownMode = "rendered" | "split" | "raw" | "chunk";

const MAX_VISIBLE_KEYWORDS = 6;
const LOW_CONFIDENCE_THRESHOLD = 0.85;

function mdModeFromConfig(mode?: DocMdMode): MarkdownMode {
  if (mode === "split") return "split";
  if (mode === "raw") return "raw";
  return "rendered";
}

function mdModeToConfig(mode: MarkdownMode): DocMdMode | null {
  if (mode === "rendered") return "reader";
  if (mode === "split") return "split";
  if (mode === "raw") return "raw";
  return null;
}

function useIsDesktop(): boolean {
  const [isDesktop, setIsDesktop] = useState(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return true;
    }
    return window.matchMedia("(min-width: 1024px)").matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mq = window.matchMedia("(min-width: 1024px)");
    setIsDesktop(mq.matches);
    const onChange = (event: MediaQueryListEvent) => setIsDesktop(event.matches);
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", onChange);
      return () => mq.removeEventListener("change", onChange);
    }
    return undefined;
  }, []);

  return isDesktop;
}

export function DocumentDetailSkeleton() {
  return (
    <div
      role="status"
      aria-label="正在加载文档详情"
      className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-[#f8fbfa]"
    >
      <div className="sticky top-0 z-10 flex min-h-13 shrink-0 items-center justify-between gap-3 border-b border-[#dfeae6] bg-white px-4 py-2">
        <div className="flex min-w-0 items-center gap-2.5">
          <Skeleton className="h-8 w-16 rounded-lg" />
          <Skeleton className="h-4 w-48" />
          <Skeleton className="h-5 w-14 rounded-full" />
          <Skeleton className="hidden h-4 w-36 md:block" />
        </div>
        <div className="flex items-center gap-2">
          <Skeleton className="h-8 w-44 rounded-lg" />
          <Skeleton className="hidden h-8 w-24 rounded-lg sm:block" />
        </div>
      </div>

      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="min-h-0 flex-1 overflow-y-auto bg-white px-6 py-6">
          <div className="mx-auto max-w-[74ch] space-y-5">
            <div className="rounded-xl border border-[#e4f0ec] bg-[#f6faf8] p-4">
              <div className="flex flex-wrap gap-2">
                <Skeleton className="h-5 w-20 rounded-full" />
                <Skeleton className="h-5 w-28 rounded-full" />
                <Skeleton className="h-5 w-24 rounded-full" />
              </div>
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                <Skeleton className="h-5 w-16 rounded-full" />
                <Skeleton className="h-5 w-20 rounded-full" />
                <Skeleton className="h-5 w-14 rounded-full" />
                <Skeleton className="h-5 w-24 rounded-full" />
              </div>
            </div>

            <Skeleton className="h-7 w-2/3" />
            <div className="space-y-2.5">
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-11/12" />
              <Skeleton className="h-4 w-5/6" />
            </div>
            <Skeleton className="h-6 w-1/2 pt-2" />
            <div className="space-y-2.5">
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-4/5" />
              <Skeleton className="h-4 w-3/4" />
            </div>
          </div>
        </div>

        <aside className="hidden w-[300px] shrink-0 flex-col border-l border-[#dfeae6] bg-[#f6faf8] p-3 lg:flex">
          <Skeleton className="h-9 w-full rounded-xl" />
          <Skeleton className="mt-3 h-8 w-full rounded-lg" />
          <div className="mt-3 space-y-2.5">
            {Array.from({ length: 4 }).map((_, index) => (
              <div key={index} className="rounded-xl border border-[#e4f0ec] bg-white p-3">
                <div className="flex items-center justify-between">
                  <Skeleton className="h-4 w-12" />
                  <Skeleton className="h-4 w-16" />
                </div>
                <Skeleton className="mt-2 h-3.5 w-full" />
                <Skeleton className="mt-1.5 h-3.5 w-4/5" />
              </div>
            ))}
          </div>
        </aside>
      </div>
    </div>
  );
}

export function DocumentDetailView({
  detail,
  loading = false,
  knowledgeBaseName,
  onBack,
  onAskInChat,
}: DocumentDetailViewProps) {
  const reduxCtx = useContext(ReactReduxContext);
  const store = reduxCtx?.store;

  const readStoreDocConfig = useCallback(() => {
    try {
      const state = store?.getState() as RootState | undefined;
      return state?.uiConfig?.docDetail;
    } catch {
      return undefined;
    }
  }, [store]);

  const initialConfig = readStoreDocConfig();

  const [selectedPosition, setSelectedPosition] = useState(0);
  const [mode, setMode] = useState<MarkdownMode>(() => mdModeFromConfig(initialConfig?.mdMode));
  const [pdfLayout, setPdfLayout] = useState<DocPdfLayout>(
    () => initialConfig?.pdfLayout ?? UI_CONFIG.docDetail.pdfLayout,
  );
  const [inspectorOpen, setInspectorOpen] = useState<boolean>(
    () => initialConfig?.inspectorOpen ?? UI_CONFIG.docDetail.inspectorOpen,
  );
  const [inspectorTab, setInspectorTab] = useState<DocInspectorTab>(
    () => initialConfig?.inspectorTab ?? UI_CONFIG.docDetail.inspectorTab,
  );
  const [chunkQuery, setChunkQuery] = useState("");
  const [keywordsExpanded, setKeywordsExpanded] = useState(false);
  const [copied, setCopied] = useState(false);
  const [mobileSheetOpen, setMobileSheetOpen] = useState(false);
  const [activeHeadingId, setActiveHeadingId] = useState<string | null>(null);
  const [scrollTrigger, setScrollTrigger] = useState(0);

  const isDesktop = useIsDesktop();
  const readingContainerRef = useRef<HTMLDivElement | null>(null);
  const prevDocKeyRef = useRef<string | null>(null);

  // Sync with Redux store changes if a store is mounted
  useEffect(() => {
    if (!store) return;
    return store.subscribe(() => {
      const cfg = readStoreDocConfig();
      if (!cfg) return;
      setInspectorOpen(cfg.inspectorOpen);
      setInspectorTab(cfg.inspectorTab);
      setPdfLayout(cfg.pdfLayout);
    });
  }, [store, readStoreDocConfig]);

  // Reset per-document transient state when switching documents/versions
  useEffect(() => {
    const docKey = detail ? `${detail.document_id}:${detail.version}` : null;
    if (prevDocKeyRef.current !== null && prevDocKeyRef.current !== docKey) {
      setSelectedPosition(0);
      setChunkQuery("");
      setKeywordsExpanded(false);
      setActiveHeadingId(null);
      setMode((current) => (current === "chunk" ? "rendered" : current));
    }
    prevDocKeyRef.current = docKey;
  }, [detail]);

  // Scroll highlighted chunk into center view on chunk selection
  useEffect(() => {
    if (scrollTrigger === 0) return;
    const container = readingContainerRef.current;
    const highlighted =
      container?.querySelector<HTMLElement>('[data-highlighted-chunk="true"]') ??
      document.querySelector<HTMLElement>('[data-highlighted-chunk="true"]');
    highlighted?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  }, [scrollTrigger, selectedPosition, mode]);

  const handleModeChange = useCallback(
    (nextMode: MarkdownMode) => {
      setMode(nextMode);
      const mapped = mdModeToConfig(nextMode);
      if (store && mapped) {
        store.dispatch(setDocMdMode(mapped));
      }
    },
    [store],
  );

  const handlePdfLayoutChange = useCallback(
    (nextLayout: DocPdfLayout) => {
      setPdfLayout(nextLayout);
      if (store) {
        store.dispatch(setDocPdfLayout(nextLayout));
      }
    },
    [store],
  );

  const handleToggleInspector = useCallback(() => {
    setInspectorOpen((prev) => {
      const next = !prev;
      if (store) {
        store.dispatch(setDocInspectorOpen(next));
      }
      return next;
    });
  }, [store]);

  const handleInspectorTabChange = useCallback(
    (nextTab: DocInspectorTab) => {
      setInspectorTab(nextTab);
      if (store) {
        store.dispatch(setDocInspectorTab(nextTab));
      }
    },
    [store],
  );

  const handleSelectChunk = useCallback((position: number, closeMobileSheet = false) => {
    setSelectedPosition(position);
    setScrollTrigger((count) => count + 1);
    if (closeMobileSheet) {
      setMobileSheetOpen(false);
    }
  }, []);

  const handleCopyMarkdown = useCallback(async () => {
    if (!detail?.markdown) return;
    try {
      await navigator.clipboard?.writeText(detail.markdown);
    } catch {
      // Clipboard API may be unavailable in non-HTTPS or test environments
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  }, [detail?.markdown]);

  const markdown = detail?.markdown ?? "";
  const frontmatter = useMemo(() => extractFrontmatter(markdown), [markdown]);
  const headings = useMemo(() => extractHeadings(markdown), [markdown]);

  const filteredChunks = useMemo(() => {
    if (!detail) return [];
    const normalizedQuery = chunkQuery.trim().toLowerCase();
    return detail.chunks
      .map((chunk, position) => ({ chunk, position }))
      .filter(({ chunk }) => {
        if (!normalizedQuery) return true;
        const idxLabel = `chunk ${chunk.index + 1} #${String(chunk.index + 1).padStart(2, "0")}`;
        const loc = chunkLocation(chunk).toLowerCase();
        return (
          chunk.text.toLowerCase().includes(normalizedQuery) ||
          idxLabel.includes(normalizedQuery) ||
          loc.includes(normalizedQuery) ||
          (chunk.section?.toLowerCase().includes(normalizedQuery) ?? false)
        );
      });
  }, [detail, chunkQuery]);

  const handleHeadingClick = useCallback(
    (heading: DocumentHeading, closeMobileSheet = false) => {
      setActiveHeadingId(heading.id);
      if (mode === "raw" || mode === "chunk") {
        handleModeChange("rendered");
      }
      if (pdfLayout === "pdf") {
        handlePdfLayoutChange("split");
      }
      if (closeMobileSheet) {
        setMobileSheetOpen(false);
      }
      const scrollNow = () => {
        const target =
          readingContainerRef.current?.querySelector<HTMLElement>(`#${heading.id}`) ??
          document.getElementById(heading.id);
        target?.scrollIntoView?.({ behavior: "smooth", block: "start" });
      };
      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(scrollNow);
      } else {
        scrollNow();
      }
    },
    [mode, pdfLayout, handleModeChange, handlePdfLayoutChange],
  );

  if (loading) {
    return <DocumentDetailSkeleton />;
  }

  if (!detail) {
    return (
      <Card className="p-6">
        <p className="text-sm text-[#5b6e6a]">还没有选择文档。</p>
        <Button variant="outline" className="mt-4" onClick={onBack}>
          返回我的文档
        </Button>
      </Card>
    );
  }

  const safeSelectedPosition =
    detail.chunks.length > 0 ? Math.min(selectedPosition, detail.chunks.length - 1) : 0;
  const selectedChunk = detail.chunks[safeSelectedPosition];
  const isPdf = detail.content_type?.split(";")[0].trim().toLowerCase() === "application/pdf";
  const pageHash = selectedChunk?.page ? `#page=${selectedChunk.page}` : "";
  const sourceUrl = detail.original_url ? `${detail.original_url}${pageHash}` : "";
  const hasPdfViewer = Boolean(isPdf && sourceUrl);
  const effectiveMode: MarkdownMode = hasPdfViewer && mode === "split" ? "rendered" : mode;
  const pathDisplay = formatPathEllipsis(detail.document_name, 36);
  const highlightedChunkLabel = selectedChunk
    ? `Chunk #${String(selectedChunk.index + 1).padStart(2, "0")}`
    : null;

  const showDesktopInspector = isDesktop && inspectorOpen;
  const resizable =
    typeof window === "undefined" || typeof window.ResizeObserver === "function";

  const metaItems: string[] = [
    `v${detail.version}`,
    detail.parser,
    `${detail.chunk_count} 分块`,
  ];
  if (detail.page_count) {
    metaItems.push(`${detail.page_count} 页`);
  }

  const parsedMarkdownPanel = (
    <div
      ref={readingContainerRef}
      className="h-full min-h-0 flex-1 overflow-y-auto bg-white"
      aria-label="Markdown 解析内容"
    >
      <div
        className={cn(
          "mx-auto px-5 py-5 sm:px-6 sm:py-6",
          effectiveMode === "rendered" ? "max-w-[74ch]" : "max-w-none",
        )}
      >
        {(effectiveMode === "rendered" || effectiveMode === "split") &&
        frontmatter.hasFrontmatter ? (
          <FrontmatterStrip
            metadata={frontmatter.metadata}
            expanded={keywordsExpanded}
            onToggleExpanded={() => setKeywordsExpanded((prev) => !prev)}
          />
        ) : null}

        {(effectiveMode === "rendered" || effectiveMode === "split") && (
          <DocumentMarkdown
            markdown={detail.markdown}
            hideFrontmatter
            highlightText={selectedChunk?.text ?? null}
            highlightedChunkLabel={highlightedChunkLabel}
          />
        )}

        {effectiveMode === "raw" && (
          <pre className="whitespace-pre-wrap break-words rounded-xl border border-[#dfeae6] bg-[#f6faf8] p-4 font-mono text-xs leading-6 text-[#162422]">
            {detail.markdown || "暂无 Markdown 内容。"}
          </pre>
        )}

        {effectiveMode === "chunk" &&
          (selectedChunk ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2 font-mono text-xs text-[#187a6e]">
                <span className="rounded-full border border-[#cbe5de] bg-[#e6f4f1] px-2.5 py-0.5 font-medium text-[#124d46]">
                  Chunk #{String(selectedChunk.index + 1).padStart(2, "0")}
                </span>
                <span className="text-[#5b6e6a]">{chunkLocation(selectedChunk)}</span>
                <span className="text-[#5b6e6a]">· {selectedChunk.text.length} 字</span>
                {selectedChunk.confidence != null &&
                selectedChunk.confidence < LOW_CONFIDENCE_THRESHOLD ? (
                  <Badge variant="warning">
                    OCR {Math.round(selectedChunk.confidence * 100)}%
                  </Badge>
                ) : null}
              </div>
              <div
                data-highlighted-chunk="true"
                className="rounded-r-xl border-l-[3px] border-[#187a6e] bg-[#edf7f4] p-4 text-sm leading-7 text-[#162422] whitespace-pre-wrap"
              >
                {selectedChunk.text || "当前 Chunk 没有文本内容。"}
              </div>
            </div>
          ) : (
            <p className="text-sm text-[#5b6e6a]">该文档暂无可用 Chunk。</p>
          ))}
      </div>
    </div>
  );

  const rawSourcePanel = (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-[#f6faf8]">
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#dfeae6] bg-white/80 px-4">
        <span className="text-xs font-medium text-[#162422]">原文</span>
        <span className="font-mono text-[11px] text-[#5b6e6a]">Markdown 源码</span>
      </div>
      <pre className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words p-5 font-mono text-xs leading-6 text-[#162422]">
        {detail.markdown || "暂无原文内容。"}
      </pre>
    </div>
  );

  const pdfPanel = (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-[#f6faf8]">
      <div className="flex h-9 shrink-0 items-center justify-between border-b border-[#dfeae6] bg-white/80 px-4">
        <span className="text-xs font-medium text-[#162422]">原始 PDF</span>
        <span className="font-mono text-[11px] text-[#5b6e6a]">
          {detail.pdf_type ? pdfTypeLabel(detail.pdf_type) : "PDF"}
          {selectedChunk?.page ? ` · 第 ${selectedChunk.page} 页` : ""}
        </span>
      </div>
      <iframe
        key={sourceUrl}
        title="原始 PDF"
        src={sourceUrl}
        className="min-h-0 w-full flex-1 bg-white"
      />
    </div>
  );

  const renderInspectorContent = (isMobileDrawer: boolean) => (
    <InspectorContent
      chunks={detail.chunks}
      filteredChunks={filteredChunks}
      selectedPosition={safeSelectedPosition}
      chunkQuery={chunkQuery}
      onChunkQueryChange={setChunkQuery}
      onSelectChunk={(pos) => handleSelectChunk(pos, isMobileDrawer)}
      headings={headings}
      activeHeadingId={activeHeadingId}
      onSelectHeading={(heading) => handleHeadingClick(heading, isMobileDrawer)}
      activeTab={inspectorTab}
      onTabChange={handleInspectorTabChange}
    />
  );

  const inspectorAside = (
    <aside
      aria-label="分块与大纲检查栏"
      className="flex h-full min-h-0 flex-col bg-[#f6faf8]"
    >
      {renderInspectorContent(false)}
    </aside>
  );

  const renderWorkbenchBody = () => {
    // 1. PDF Workbench
    if (hasPdfViewer) {
      if (pdfLayout === "split") {
        const panels: WorkbenchPaneSpec[] = [
          {
            id: "pdf-source",
            defaultSize: showDesktopInspector ? "38%" : "50%",
            minSize: "25%",
            content: pdfPanel,
          },
          {
            id: "pdf-parsed",
            defaultSize: showDesktopInspector ? "38%" : "50%",
            minSize: "25%",
            content: parsedMarkdownPanel,
          },
        ];
        if (showDesktopInspector) {
          panels.push({
            id: "inspector",
            defaultSize: "24%",
            minSize: "18%",
            maxSize: "38%",
            content: inspectorAside,
            fallbackClassName: "w-[300px] shrink-0 border-l border-[#dfeae6]",
          });
        }
        return (
          <WorkbenchPanels
            layoutKey={`pdf-split-${showDesktopInspector ? "rail" : "full"}`}
            resizable={resizable}
            panes={panels}
          />
        );
      }

      if (pdfLayout === "pdf") {
        if (!showDesktopInspector) {
          return <div className="flex min-h-0 flex-1 overflow-hidden">{pdfPanel}</div>;
        }
        return (
          <WorkbenchPanels
            layoutKey="pdf-only-rail"
            resizable={resizable}
            panes={[
              { id: "pdf-source", defaultSize: "72%", minSize: "45%", content: pdfPanel },
              {
                id: "inspector",
                defaultSize: "28%",
                minSize: "20%",
                maxSize: "42%",
                content: inspectorAside,
                fallbackClassName: "w-[300px] shrink-0 border-l border-[#dfeae6]",
              },
            ]}
          />
        );
      }

      // pdfLayout === "parsed"
      if (!showDesktopInspector) {
        return <div className="flex min-h-0 flex-1 overflow-hidden">{parsedMarkdownPanel}</div>;
      }
      return (
        <WorkbenchPanels
          layoutKey="pdf-parsed-rail"
          resizable={resizable}
          panes={[
            {
              id: "pdf-parsed",
              defaultSize: "72%",
              minSize: "45%",
              content: parsedMarkdownPanel,
            },
            {
              id: "inspector",
              defaultSize: "28%",
              minSize: "20%",
              maxSize: "42%",
              content: inspectorAside,
              fallbackClassName: "w-[300px] shrink-0 border-l border-[#dfeae6]",
            },
          ]}
        />
      );
    }

    // 2. Non-PDF Markdown / TXT Workbench
    if (effectiveMode === "split") {
      const panels: WorkbenchPaneSpec[] = [
        {
          id: "md-source",
          defaultSize: showDesktopInspector ? "38%" : "50%",
          minSize: "25%",
          content: rawSourcePanel,
        },
        {
          id: "md-rendered",
          defaultSize: showDesktopInspector ? "38%" : "50%",
          minSize: "25%",
          content: parsedMarkdownPanel,
        },
      ];
      if (showDesktopInspector) {
        panels.push({
          id: "inspector",
          defaultSize: "24%",
          minSize: "18%",
          maxSize: "38%",
          content: inspectorAside,
          fallbackClassName: "w-[300px] shrink-0 border-l border-[#dfeae6]",
        });
      }
      return (
        <WorkbenchPanels
          layoutKey={`md-split-${showDesktopInspector ? "rail" : "full"}`}
          resizable={resizable}
          panes={panels}
        />
      );
    }

    if (!showDesktopInspector) {
      return <div className="flex min-h-0 flex-1 overflow-hidden">{parsedMarkdownPanel}</div>;
    }

    return (
      <WorkbenchPanels
        layoutKey={`md-${effectiveMode}-rail`}
        resizable={resizable}
        panes={[
          {
            id: "md-main",
            defaultSize: "72%",
            minSize: "45%",
            content: parsedMarkdownPanel,
          },
          {
            id: "inspector",
            defaultSize: "28%",
            minSize: "20%",
            maxSize: "42%",
            content: inspectorAside,
            fallbackClassName: "w-[300px] shrink-0 border-l border-[#dfeae6]",
          },
        ]}
      />
    );
  };

  const mdModes: ReadonlyArray<readonly [MarkdownMode, string]> = hasPdfViewer
    ? [
        ["rendered", "渲染视图"],
        ["raw", "原始 Markdown"],
        ["chunk", "当前 Chunk"],
      ]
    : [
        ["rendered", "渲染视图"],
        ["split", "源码对照"],
        ["raw", "原始 Markdown"],
        ["chunk", "当前 Chunk"],
      ];

  const pdfLayouts: ReadonlyArray<readonly [DocPdfLayout, string]> = [
    ["split", "双栏对照"],
    ["pdf", "仅原文"],
    ["parsed", "仅解析"],
  ];

  return (
    <TooltipProvider delayDuration={UI_CONFIG.tooltipDelayMs}>
      <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-[#f8fbfa]">
        {/* Compact Single-Row Sticky Header */}
        <header className="sticky top-0 z-10 flex min-h-13 shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[#dfeae6] bg-white/95 px-3 py-2 backdrop-blur sm:px-4">
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              className="h-8 shrink-0 gap-1 px-2 text-xs text-[#5b6e6a] hover:text-[#162422]"
              onClick={onBack}
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>返回</span>
            </Button>

            <span className="h-4 w-px shrink-0 bg-[#dfeae6]" aria-hidden="true" />

            <div className="flex min-w-0 items-center gap-1.5">
              {knowledgeBaseName ? (
                <span className="hidden shrink-0 text-xs text-[#5b6e6a] sm:inline">
                  {knowledgeBaseName} /
                </span>
              ) : null}

              <TextTooltip content={detail.document_name}>
                <h1 className="max-w-[180px] truncate text-sm font-semibold text-[#162422] sm:max-w-[280px]">
                  {pathDisplay.fileName || detail.document_name}
                </h1>
              </TextTooltip>
            </div>

            <Badge
              variant={detail.status === "ready" ? "success" : "destructive"}
              className="shrink-0 text-[11px]"
            >
              {detail.status === "ready" ? "已就绪" : "索引失败"}
            </Badge>

            <span className="hidden shrink-0 font-mono text-[11px] tabular-nums text-[#5b6e6a] xl:inline">
              {metaItems.join(" · ")}
            </span>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {hasPdfViewer ? (
              <div
                className="flex rounded-lg border border-[#dfeae6] bg-[#f2f7f5] p-0.5 text-xs"
                role="group"
                aria-label="PDF 布局模式"
              >
                {pdfLayouts.map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={pdfLayout === id}
                    onClick={() => handlePdfLayoutChange(id)}
                    className={cn(
                      "rounded-md px-2 py-1 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/30",
                      pdfLayout === id
                        ? "bg-white font-medium text-[#124d46] shadow-[0_1px_2px_rgba(22,36,34,0.06)]"
                        : "text-[#5b6e6a] hover:text-[#162422]",
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : null}

            <div
              className="flex rounded-lg border border-[#dfeae6] bg-[#f2f7f5] p-0.5 text-xs"
              role="group"
              aria-label="Markdown 查看模式"
            >
              {mdModes.map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  aria-pressed={effectiveMode === id}
                  onClick={() => handleModeChange(id)}
                  className={cn(
                    "rounded-md px-2 py-1 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/30",
                    effectiveMode === id
                      ? "bg-white font-medium text-[#124d46] shadow-[0_1px_2px_rgba(22,36,34,0.06)]"
                      : "text-[#5b6e6a] hover:text-[#162422]",
                  )}
                >
                  {label}
                </button>
              ))}
            </div>

            <Button
              variant="outline"
              size="sm"
              className="h-8 gap-1.5 px-2.5 text-xs"
              onClick={handleCopyMarkdown}
              aria-label="复制 Markdown"
            >
              {copied ? (
                <>
                  <Check className="h-3.5 w-3.5 text-[#187a6e]" aria-hidden="true" />
                  <span>已复制</span>
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden sm:inline">复制 Markdown</span>
                </>
              )}
            </Button>

            {onAskInChat ? (
              <Button
                variant="secondary"
                size="sm"
                className="h-8 gap-1.5 px-2.5 text-xs"
                onClick={() => onAskInChat(detail.document_id)}
              >
                <MessageSquareQuote className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">去问答引用</span>
              </Button>
            ) : null}

            <Button
              variant="ghost"
              size="sm"
              className={cn(
                "hidden h-8 gap-1.5 px-2.5 text-xs lg:inline-flex",
                inspectorOpen && "bg-[#e6f4f1] text-[#124d46]",
              )}
              aria-pressed={inspectorOpen}
              onClick={handleToggleInspector}
            >
              {inspectorOpen ? (
                <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>分块/大纲</span>
            </Button>
          </div>
        </header>

        {/* Main Adaptive Full-Viewport Workbench */}
        <div className="flex min-h-0 flex-1 overflow-hidden">{renderWorkbenchBody()}</div>

        {/* Mobile Bottom Bar + Sheet Drawer (< lg) */}
        <div className="flex shrink-0 items-center justify-between gap-2 border-t border-[#dfeae6] bg-white px-3 py-2 lg:hidden">
          <div className="flex items-center gap-1">
            <Button
              variant="outline"
              size="sm"
              className="h-8 w-8 p-0"
              aria-label="上一个分块"
              disabled={detail.chunks.length === 0 || safeSelectedPosition <= 0}
              onClick={() => handleSelectChunk(Math.max(0, safeSelectedPosition - 1))}
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </Button>
            <span className="min-w-[84px] text-center font-mono text-xs tabular-nums text-[#435753]">
              {selectedChunk
                ? `#${String(selectedChunk.index + 1).padStart(2, "0")} · ${safeSelectedPosition + 1}/${detail.chunks.length}`
                : "0 / 0"}
            </span>
            <Button
              variant="outline"
              size="sm"
              className="h-8 w-8 p-0"
              aria-label="下一个分块"
              disabled={
                detail.chunks.length === 0 || safeSelectedPosition >= detail.chunks.length - 1
              }
              onClick={() =>
                handleSelectChunk(Math.min(detail.chunks.length - 1, safeSelectedPosition + 1))
              }
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>

          <Sheet open={mobileSheetOpen} onOpenChange={setMobileSheetOpen}>
            <SheetTrigger asChild>
              <Button variant="secondary" size="sm" className="h-8 gap-1.5 text-xs">
                <ListTree className="h-3.5 w-3.5" aria-hidden="true" />
                <span>分块/大纲</span>
              </Button>
            </SheetTrigger>
            <SheetContent
              side="right"
              className="flex h-full w-[88vw] max-w-sm flex-col gap-0 bg-[#f6faf8] p-0"
            >
              <SheetHeader className="border-b border-[#dfeae6] bg-white px-4 py-3">
                <SheetTitle className="text-sm">分块与大纲</SheetTitle>
                <SheetDescription className="text-xs">
                  点击分块定位正文，或通过大纲快速跳转章节
                </SheetDescription>
              </SheetHeader>
              <div className="flex min-h-0 flex-1 flex-col">
                {renderInspectorContent(true)}
              </div>
            </SheetContent>
          </Sheet>
        </div>
      </div>
    </TooltipProvider>
  );
}

interface WorkbenchPaneSpec {
  id: string;
  defaultSize: string;
  minSize: string;
  maxSize?: string;
  content: React.ReactNode;
  fallbackClassName?: string;
}

function WorkbenchPanels({
  layoutKey,
  resizable,
  panes,
}: {
  layoutKey: string;
  resizable: boolean;
  panes: WorkbenchPaneSpec[];
}) {
  if (!resizable) {
    return (
      <div className="flex h-full min-h-0 w-full flex-1 overflow-hidden">
        {panes.map((pane, idx) => (
          <div
            key={pane.id}
            className={cn(
              "flex h-full min-h-0 min-w-0 flex-col overflow-hidden",
              pane.fallbackClassName ?? "flex-1",
              idx > 0 && !pane.fallbackClassName && "border-l border-[#dfeae6]",
            )}
          >
            {pane.content}
          </div>
        ))}
      </div>
    );
  }

  return (
    <ResizablePanelGroup
      key={layoutKey}
      orientation="horizontal"
      className="h-full min-h-0 flex-1"
    >
      {panes.map((pane, idx) => (
        <React.Fragment key={pane.id}>
          {idx > 0 ? <ResizableHandle withHandle /> : null}
          <ResizablePanel
            id={pane.id}
            defaultSize={pane.defaultSize}
            minSize={pane.minSize}
            maxSize={pane.maxSize}
            className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden"
          >
            {pane.content}
          </ResizablePanel>
        </React.Fragment>
      ))}
    </ResizablePanelGroup>
  );
}

function FrontmatterStrip({
  metadata,
  expanded,
  onToggleExpanded,
}: {
  metadata: Record<string, string | string[]>;
  expanded: boolean;
  onToggleExpanded: () => void;
}) {
  const pillKeys = ["group", "updated", "doc_id"] as const;
  const pills: Array<{ key: string; label: string; value: string }> = [];

  const labelMap: Record<string, string> = {
    group: "分组",
    updated: "更新",
    doc_id: "ID",
  };

  for (const key of pillKeys) {
    const raw = metadata[key];
    if (typeof raw === "string" && raw.trim()) {
      pills.push({ key, label: labelMap[key], value: raw.trim() });
    }
  }

  const rawKeywords = metadata.keywords;
  const keywords = Array.isArray(rawKeywords)
    ? rawKeywords.filter((item) => item.trim().length > 0)
    : typeof rawKeywords === "string" && rawKeywords.trim()
      ? rawKeywords
          .split(/[,，]/)
          .map((item) => item.trim())
          .filter(Boolean)
      : [];

  if (pills.length === 0 && keywords.length === 0) {
    return null;
  }

  const hasOverflow = keywords.length > MAX_VISIBLE_KEYWORDS;
  const visibleKeywords =
    hasOverflow && !expanded ? keywords.slice(0, MAX_VISIBLE_KEYWORDS) : keywords;
  const hiddenCount = keywords.length - MAX_VISIBLE_KEYWORDS;

  return (
    <section
      aria-label="文档元信息"
      className="mb-5 rounded-xl border border-[#dfeae6] bg-[#f6faf8] px-4 py-3"
    >
      {pills.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          {pills.map((pill) => (
            <span
              key={pill.key}
              className="inline-flex items-center gap-1.5 rounded-full border border-[#dfeae6] bg-white px-2.5 py-0.5 text-xs text-[#435753]"
            >
              <span className="text-[#6e827d]">{pill.label}</span>
              <span className="font-mono text-[11px] font-medium text-[#162422]">
                {pill.value}
              </span>
            </span>
          ))}
        </div>
      ) : null}

      {keywords.length > 0 ? (
        <div className={cn("flex flex-wrap items-center gap-1.5", pills.length > 0 && "mt-2.5")}>
          {visibleKeywords.map((keyword, index) => (
            <Badge key={`${keyword}-${index}`} variant="accent" className="text-[11px] font-normal">
              {keyword}
            </Badge>
          ))}
          {hasOverflow ? (
            <button
              type="button"
              onClick={onToggleExpanded}
              className="inline-flex items-center rounded-full border border-[#cbe5de] bg-white px-2 py-0.5 font-mono text-[11px] font-medium text-[#187a6e] transition-colors hover:bg-[#e6f4f1] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/30"
            >
              {expanded ? "收起" : `+${hiddenCount}`}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

interface InspectorContentProps {
  chunks: DocumentChunk[];
  filteredChunks: Array<{ chunk: DocumentChunk; position: number }>;
  selectedPosition: number;
  chunkQuery: string;
  onChunkQueryChange: (query: string) => void;
  onSelectChunk: (position: number) => void;
  headings: DocumentHeading[];
  activeHeadingId: string | null;
  onSelectHeading: (heading: DocumentHeading) => void;
  activeTab: DocInspectorTab;
  onTabChange: (tab: DocInspectorTab) => void;
}

function InspectorContent({
  chunks,
  filteredChunks,
  selectedPosition,
  chunkQuery,
  onChunkQueryChange,
  onSelectChunk,
  headings,
  activeHeadingId,
  onSelectHeading,
  activeTab,
  onTabChange,
}: InspectorContentProps) {
  return (
    <Tabs
      value={activeTab}
      onValueChange={(value) => {
        if (value === "chunks" || value === "toc") {
          onTabChange(value);
        }
      }}
      className="flex h-full min-h-0 flex-1 flex-col overflow-hidden"
    >
      <div className="shrink-0 border-b border-[#dfeae6] bg-white px-3 py-2.5">
        <TabsList className="grid w-full grid-cols-2">
          <TabsTrigger
            value="chunks"
            onClick={() => onTabChange("chunks")}
            className="gap-1.5 text-xs"
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            <span>分块 ({chunks.length})</span>
          </TabsTrigger>
          <TabsTrigger
            value="toc"
            onClick={() => onTabChange("toc")}
            className="gap-1.5 text-xs"
          >
            <ListTree className="h-3.5 w-3.5" aria-hidden="true" />
            <span>大纲 ({headings.length})</span>
          </TabsTrigger>
        </TabsList>
      </div>

      <TabsContent
        value="chunks"
        className="mt-0 flex min-h-0 flex-1 flex-col overflow-hidden"
      >
        <div className="shrink-0 border-b border-[#e4f0ec] bg-[#f6faf8] px-3 py-2.5">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#6e827d]"
              aria-hidden="true"
            />
            <Input
              type="text"
              value={chunkQuery}
              onChange={(event) => onChunkQueryChange(event.target.value)}
              placeholder="过滤分块内容…"
              aria-label="过滤分块内容"
              className="h-8 bg-white pl-8 pr-7 text-xs"
            />
            {chunkQuery ? (
              <button
                type="button"
                aria-label="清空分块搜索"
                onClick={() => onChunkQueryChange("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-[#6e827d] hover:bg-[#e4f0ec] hover:text-[#162422]"
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        </div>

        <div
          className="min-h-0 flex-1 space-y-2 overflow-y-auto px-3 py-3"
          aria-label="文档 Chunk 导航"
        >
          {chunks.length === 0 ? (
            <p className="py-6 text-center text-xs text-[#5b6e6a]">该文档暂无可用 Chunk。</p>
          ) : filteredChunks.length === 0 ? (
            <p className="py-6 text-center text-xs text-[#5b6e6a]">没有匹配的分块。</p>
          ) : (
            filteredChunks.map(({ chunk, position }) => {
              const isSelected = selectedPosition === position;
              const lowConfidence =
                chunk.confidence != null && chunk.confidence < LOW_CONFIDENCE_THRESHOLD;

              return (
                <button
                  key={`${chunk.index}-${position}`}
                  type="button"
                  aria-label={`查看 Chunk ${chunk.index + 1}`}
                  aria-pressed={isSelected}
                  onClick={() => onSelectChunk(position)}
                  className={cn(
                    "w-full rounded-xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/30",
                    isSelected
                      ? "border-[#187a6e] bg-[#e6f4f1] shadow-[0_1px_2px_rgba(24,122,110,0.08)]"
                      : "border-[#dfeae6] bg-white hover:border-[#c3d8d1] hover:bg-[#fafdfc]",
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={cn(
                        "font-mono text-[11px] font-semibold tabular-nums",
                        isSelected ? "text-[#124d46]" : "text-[#187a6e]",
                      )}
                    >
                      #{String(chunk.index + 1).padStart(2, "0")}
                    </span>
                    <span className="truncate text-[11px] font-medium text-[#5b6e6a]">
                      {chunkLocation(chunk)}
                    </span>
                  </div>

                  <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-[#2d403d]">
                    {chunk.text || "无文本内容"}
                  </p>

                  <div className="mt-2 flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] tabular-nums text-[#6e827d]">
                      {chunk.text.length} 字
                    </span>
                    {lowConfidence ? (
                      <Badge variant="warning" className="px-1.5 py-0 text-[10px]">
                        OCR {Math.round((chunk.confidence ?? 0) * 100)}%
                      </Badge>
                    ) : null}
                  </div>
                </button>
              );
            })
          )}
        </div>
      </TabsContent>

      <TabsContent value="toc" className="mt-0 flex min-h-0 flex-1 flex-col overflow-hidden">
        <nav aria-label="文档大纲" className="min-h-0 flex-1 space-y-1 overflow-y-auto px-3 py-3">
          {headings.length === 0 ? (
            <div className="flex flex-col items-center gap-2 py-8 text-center text-xs text-[#5b6e6a]">
              <FileText className="h-5 w-5 text-[#9eb5af]" aria-hidden="true" />
              <p>文档中未检测到 H1–H3 标题。</p>
            </div>
          ) : (
            headings.map((heading) => {
              const isActive = activeHeadingId === heading.id;
              return (
                <button
                  key={heading.id}
                  type="button"
                  onClick={() => onSelectHeading(heading)}
                  className={cn(
                    "block w-full truncate rounded-lg py-1.5 pr-2.5 text-left text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/30",
                    heading.level === 1 && "pl-2.5 font-semibold text-[#162422]",
                    heading.level === 2 && "pl-5 font-medium text-[#2d403d]",
                    heading.level === 3 && "pl-8 text-[#5b6e6a]",
                    isActive
                      ? "bg-[#e6f4f1] text-[#124d46]"
                      : "hover:bg-[#ebf3f0] hover:text-[#162422]",
                  )}
                >
                  {heading.text}
                </button>
              );
            })
          )}
        </nav>
      </TabsContent>
    </Tabs>
  );
}

function chunkLocation(chunk?: DocumentChunk) {
  if (!chunk) return "未定位";
  if (chunk.page) return `第 ${chunk.page} 页`;
  if (chunk.section) return chunk.section;
  if (chunk.char_start != null && chunk.char_end != null) {
    return `${chunk.char_start}–${chunk.char_end}`;
  }
  return "未定位";
}

function pdfTypeLabel(type: string) {
  return (
    ({
      TextBased: "文本型 PDF",
      Scanned: "扫描型 PDF",
      ImageBased: "图片型 PDF",
      Mixed: "混合型 PDF",
    } as Record<string, string>)[type] || type
  );
}
