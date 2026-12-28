"use client";

import { useEffect, useRef, useState } from "react";

export type FilterKnowledgeBase = {
  id: string;
  name: string;
  document_count: number;
};

export function KnowledgeBaseFilter({
  bases,
  selected,
  saving,
  onChange,
}: {
  bases: FilterKnowledgeBase[];
  selected: string[];
  saving: boolean;
  onChange: (ids: string[]) => void;
}) {
  const detailsRef = useRef<HTMLDetailsElement | null>(null);
  const summaryRef = useRef<HTMLElement | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: MouseEvent) => {
      const details = detailsRef.current;
      if (details && event.target instanceof Node && !details.contains(event.target)) {
        details.open = false;
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && detailsRef.current) {
        const hadFocusInside = detailsRef.current.contains(document.activeElement);
        detailsRef.current.open = false;
        setOpen(false);
        if (hadFocusInside) summaryRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  const label = !bases.length
    ? "暂无知识库"
    : selected.length
      ? `可访问 ${selected.length}/${bases.length} 个知识库`
      : `可访问全部 ${bases.length} 个知识库`;

  return (
    <details
      ref={detailsRef}
      className="relative"
      onToggle={event => setOpen(event.currentTarget.open)}
    >
      <summary
        ref={summaryRef}
        aria-expanded={open}
        className="inline-flex cursor-pointer list-none items-center gap-1.5 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 py-1.5 text-xs font-medium text-[#162422] transition-colors hover:bg-[#edf5f2]"
      >
        <span>{label}</span>
        <svg
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          className="h-3.5 w-3.5 text-[#5b6e6a]"
        >
          <path d="m4.5 6.5 3.5 3.5 3.5-3.5" />
        </svg>
      </summary>
      <div className="absolute right-0 z-20 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-xl border border-[#dfeae6] bg-white p-4 shadow-[0_12px_32px_rgba(22,36,34,0.08)]">
        <div className="flex items-center justify-between">
          <p className="text-sm font-medium text-[#162422]">AI 可访问的知识库</p>
          {saving && <span className="text-xs text-[#5b6e6a]">保存中…</span>}
        </div>
        <p className="mt-1 text-xs leading-5 text-[#5b6e6a]">未勾选的知识库不会参与本次聊天检索。</p>
        <label className="mt-3 flex cursor-pointer items-center gap-2 rounded-lg p-2 text-sm text-[#162422] hover:bg-[#f2f7f5]">
          <input
            type="radio"
            checked={!selected.length}
            onChange={() => onChange([])}
            className="accent-[#187a6e]"
          />
          全部知识库
        </label>
        <div className="mt-2 max-h-56 space-y-1 overflow-y-auto border-t border-[#ebf2ef] pt-2">
          {bases.map(base => (
            <label
              key={base.id}
              className="flex cursor-pointer items-center gap-2 rounded-lg p-2 text-sm text-[#162422] hover:bg-[#f2f7f5]"
            >
              <input
                type="checkbox"
                checked={selected.includes(base.id)}
                className="accent-[#187a6e]"
                onChange={event => {
                  const next = event.target.checked
                    ? [...selected, base.id]
                    : selected.filter(id => id !== base.id);
                  onChange(next);
                }}
              />
              <span className="min-w-0 flex-1 truncate">{base.name}</span>
              <span className="text-xs tabular-nums text-[#5b6e6a]">{base.document_count} 份</span>
            </label>
          ))}
          {!bases.length && (
            <p className="p-2 text-sm text-[#5b6e6a]">还没有知识库，请先在「我的文档」中创建。</p>
          )}
        </div>
      </div>
    </details>
  );
}
