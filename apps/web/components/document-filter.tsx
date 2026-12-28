"use client";

import { useEffect, useRef, useState } from "react";

export type FilterDocument = {
  document_id: string;
  document_name: string;
  status: string;
  knowledge_base_id?: string | null;
};

export function DocumentFilter({
  documents,
  selected,
  saving,
  onChange,
}: {
  documents: FilterDocument[];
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

  const ready = documents.filter(item => item.status === "ready");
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
        <span>{selected.length ? `已选 ${selected.length} 个文档` : "全部我的文档"}</span>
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
          <p className="text-sm font-medium text-[#162422]">本次聊天的检索范围</p>
          {saving && <span className="text-xs text-[#5b6e6a]">保存中…</span>}
        </div>
        <label className="mt-3 flex cursor-pointer items-center gap-2 rounded-lg p-2 text-sm text-[#162422] hover:bg-[#f2f7f5]">
          <input
            type="radio"
            checked={!selected.length}
            onChange={() => onChange([])}
            className="accent-[#187a6e]"
          />
          全部我的已就绪文档
        </label>
        <div className="mt-2 max-h-56 space-y-1 overflow-y-auto border-t border-[#ebf2ef] pt-2">
          {ready.map(document => (
            <label
              key={document.document_id}
              className="flex cursor-pointer items-start gap-2 rounded-lg p-2 text-sm text-[#162422] hover:bg-[#f2f7f5]"
            >
              <input
                type="checkbox"
                checked={selected.includes(document.document_id)}
                className="mt-0.5 accent-[#187a6e]"
                onChange={event => {
                  const next = event.target.checked
                    ? [...selected, document.document_id]
                    : selected.filter(id => id !== document.document_id);
                  onChange(next);
                }}
              />
              <span className="min-w-0 truncate">{document.document_name}</span>
            </label>
          ))}
          {!ready.length && <p className="p-2 text-sm text-[#5b6e6a]">还没有已就绪文档。</p>}
        </div>
      </div>
    </details>
  );
}
