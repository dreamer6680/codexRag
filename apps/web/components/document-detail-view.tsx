"use client";

import React, { useEffect, useState } from "react";
import { DocumentMarkdown } from "./document-markdown";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import { Card } from "./ui/card";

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

type MarkdownMode = "rendered" | "raw" | "chunk";

export function DocumentDetailView({
  detail,
  onBack,
}: {
  detail: DocumentDetail | null;
  onBack: () => void;
}) {
  const [selectedPosition, setSelectedPosition] = useState(0);
  const [mode, setMode] = useState<MarkdownMode>("rendered");

  useEffect(() => {
    setSelectedPosition(0);
    setMode("rendered");
  }, [detail?.document_id, detail?.version]);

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

  const selectedChunk = detail.chunks[selectedPosition];
  const isPdf = detail.content_type?.split(";")[0].trim().toLowerCase() === "application/pdf";
  const pageHash = selectedChunk?.page ? `#page=${selectedChunk.page}` : "";
  const sourceUrl = detail.original_url ? `${detail.original_url}${pageHash}` : "";
  const sourceType = detail.pdf_type ? pdfTypeLabel(detail.pdf_type) : fileType(detail.document_name);

  return (
    <div>
      <Button
        variant="ghost"
        className="h-8 gap-1.5 px-2 text-xs text-[#5b6e6a] hover:text-[#162422]"
        onClick={onBack}
      >
        <svg
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          className="h-3.5 w-3.5"
        >
          <path d="M9.75 3.75 5.5 8l4.25 4.25" />
        </svg>
        返回我的文档
      </Button>

      <div className="mt-4 flex flex-col justify-between gap-3 sm:flex-row sm:items-start">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">
            {detail.document_name}
          </h1>
          <p className="mt-1 font-mono text-xs text-[#5b6e6a]">
            v{detail.version} · {detail.parser}
          </p>
        </div>
        <Badge
          className={`self-start ${
            detail.status === "ready"
              ? "border-[#c5e5d5] bg-[#edf8f2] text-[#16794f]"
              : "border-[#f0cfd1] bg-[#fdf2f2] text-[#c4363c]"
          }`}
        >
          {detail.status === "ready" ? "已就绪" : "索引失败"}
        </Badge>
      </div>

      <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Metric label="内容分块" value={String(detail.chunk_count)} />
        <Metric label="页数" value={detail.page_count ? `${detail.page_count} 页` : "未记录"} />
        <Metric label="原文类型" value={sourceType} />
        <Metric label="当前定位" value={chunkLocation(selectedChunk)} />
      </div>

      <Card className="mt-5 overflow-hidden">
        <div className="border-b border-[#ebf2ef] bg-white px-4 py-3">
          {detail.chunks.length ? (
            <div className="flex gap-2 overflow-x-auto pb-1" aria-label="文档 Chunk 导航">
              {detail.chunks.map((chunk, position) => (
                <button
                  key={`${chunk.index}-${position}`}
                  type="button"
                  aria-label={`查看 Chunk ${chunk.index + 1}`}
                  aria-pressed={selectedPosition === position}
                  onClick={() => setSelectedPosition(position)}
                  className={`min-w-28 rounded-lg border px-3 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/30 ${
                    selectedPosition === position
                      ? "border-[#187a6e] bg-[#e6f4f1] text-[#124d46]"
                      : "border-[#dfeae6] bg-white text-[#526662] hover:bg-[#f6faf8]"
                  }`}
                >
                  <span
                    className={`block font-mono text-[11px] tabular-nums ${
                      selectedPosition === position ? "text-[#187a6e]" : "text-[#5b6e6a]"
                    }`}
                  >
                    Chunk {String(chunk.index + 1).padStart(2, "0")}
                  </span>
                  <span className="mt-0.5 block truncate text-xs font-medium text-[#162422]">
                    {chunkLocation(chunk)}
                  </span>
                </button>
              ))}
            </div>
          ) : (
            <p className="py-1 text-sm text-[#5b6e6a]">该文档暂无可用 Chunk。</p>
          )}
        </div>

        <div className="grid min-h-[620px] xl:grid-cols-2">
          <section className="border-b border-[#ebf2ef] bg-[#f6faf8] xl:border-b-0 xl:border-r">
            <div className="flex h-12 items-center justify-between border-b border-[#ebf2ef] bg-white px-4">
              <h2 className="text-sm font-semibold text-[#162422]">原文</h2>
              <span className="text-xs text-[#5b6e6a]">{isPdf ? "PDF 原文" : "文本原文"}</span>
            </div>
            {isPdf && sourceUrl ? (
              <iframe
                key={sourceUrl}
                title="原始 PDF"
                src={sourceUrl}
                className="h-[568px] w-full bg-white"
              />
            ) : (
              <pre className="h-[568px] overflow-auto whitespace-pre-wrap p-5 text-sm leading-7 text-[#162422]">
                {detail.markdown || "暂无原文内容。"}
              </pre>
            )}
          </section>

          <section className="bg-white">
            <div className="flex min-h-12 flex-col justify-between gap-2 border-b border-[#ebf2ef] px-4 py-2 sm:flex-row sm:items-center">
              <h2 className="text-sm font-semibold text-[#162422]">Markdown 解析</h2>
              <div
                className="flex rounded-lg bg-[#f2f7f5] p-0.5 text-xs"
                aria-label="Markdown 查看模式"
              >
                {(
                  [
                    ["rendered", "渲染视图"],
                    ["raw", "原始 Markdown"],
                    ["chunk", "当前 Chunk"],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={mode === id}
                    onClick={() => setMode(id)}
                    className={`rounded-md border px-2.5 py-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/30 ${
                      mode === id
                        ? "border-[#dfeae6] bg-white font-medium text-[#162422]"
                        : "border-transparent text-[#5b6e6a] hover:text-[#162422]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="h-[568px] overflow-auto p-6" aria-label="Markdown 解析内容">
              {mode === "rendered" && <DocumentMarkdown markdown={detail.markdown} />}
              {mode === "raw" && (
                <pre className="whitespace-pre-wrap rounded-xl border border-[#dfeae6] bg-[#f6faf8] p-4 font-mono text-xs leading-6 text-[#162422]">
                  {detail.markdown || "暂无 Markdown 内容。"}
                </pre>
              )}
              {mode === "chunk" &&
                (selectedChunk ? (
                  <div>
                    <p className="mb-3 font-mono text-xs text-[#187a6e]">
                      Chunk {selectedChunk.index + 1} · {chunkLocation(selectedChunk)}
                    </p>
                    <div className="rounded-xl border-l-2 border-[#187a6e] bg-[#edf7f4] p-4 text-sm leading-7 text-[#162422]">
                      {selectedChunk.text || "当前 Chunk 没有文本内容。"}
                    </div>
                  </div>
                ) : (
                  <p className="text-sm text-[#5b6e6a]">该文档暂无可用 Chunk。</p>
                ))}
            </div>
          </section>
        </div>
      </Card>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl bg-[#f6faf8] px-4 py-3.5">
      <p className="text-lg font-semibold tabular-nums text-[#162422]">{value}</p>
      <p className="mt-0.5 text-xs text-[#5b6e6a]">{label}</p>
    </div>
  );
}

function chunkLocation(chunk?: DocumentChunk) {
  if (!chunk) return "未定位";
  if (chunk.page) return `第 ${chunk.page} 页`;
  if (chunk.section) return chunk.section;
  if (chunk.char_start != null && chunk.char_end != null) return `${chunk.char_start}–${chunk.char_end}`;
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

function fileType(name: string) {
  return name.split(".").pop()?.toUpperCase() || "文件";
}
