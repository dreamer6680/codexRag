"use client";

import { useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { UI_CONFIG } from "@/lib/ui-config";
import { cn } from "@/lib/utils";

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
  const [open, setOpen] = useState(false);

  const ready = documents.filter((item) => item.status === "ready");
  const label = selected.length ? `已选 ${selected.length} 个文档` : "全部我的文档";

  const toggleDocument = (documentId: string) => {
    const next = selected.includes(documentId)
      ? selected.filter((id) => id !== documentId)
      : [...selected, documentId];
    onChange(next);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            "inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 py-1.5 text-xs font-medium text-[#162422] transition-colors hover:bg-[#edf5f2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/35",
            selected.length > 0 && "border-[#187a6e]/35 bg-[#e6f4f1] text-[#124d46]",
          )}
        >
          <span>{label}</span>
          <ChevronDown
            aria-hidden="true"
            className={cn(
              "h-3.5 w-3.5 shrink-0 text-[#5b6e6a] transition-transform",
              open && "rotate-180",
            )}
          />
        </button>
      </PopoverTrigger>

      <PopoverContent
        align="end"
        collisionPadding={UI_CONFIG.popover.collisionPadding}
        className="w-80 max-w-[calc(100vw-2rem)] p-0"
      >
        <div className="border-b border-[#ebf2ef] px-3.5 py-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-medium text-[#162422]">本次聊天的检索范围</p>
            {saving ? (
              <span className="text-xs text-[#5b6e6a]">保存中…</span>
            ) : null}
          </div>
          <p className="mt-0.5 text-xs leading-5 text-[#5b6e6a]">
            可限定单份或多份已就绪文档参与本次回答。
          </p>
        </div>

        <Command>
          {ready.length > 5 ? (
            <CommandInput placeholder="搜索文档名称…" />
          ) : null}

          <CommandList className="max-h-60">
            <CommandEmpty>未找到匹配的文档</CommandEmpty>

            <CommandGroup>
              <CommandItem
                value="全部可访问 全部我的已就绪文档"
                onSelect={() => onChange([])}
                className={cn(
                  "flex items-center gap-2.5",
                  !selected.length && "bg-[#edf6f3]/80 text-[#124d46]",
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "flex h-4 w-4 shrink-0 items-center justify-center rounded-full border transition-colors",
                    !selected.length
                      ? "border-[#187a6e] bg-[#187a6e] text-white"
                      : "border-[#c2d6cf] bg-white",
                  )}
                >
                  {!selected.length ? (
                    <Check className="h-2.5 w-2.5" strokeWidth={3} />
                  ) : null}
                </span>
                <span className="min-w-0 flex-1 truncate font-medium">全部可访问</span>
                <span className="shrink-0 rounded-md bg-[#f2f7f5] px-1.5 py-0.5 text-[11px] tabular-nums text-[#5b6e6a]">
                  {ready.length} 份
                </span>
              </CommandItem>
            </CommandGroup>

            <CommandSeparator />

            <CommandGroup>
              {ready.length === 0 ? (
                <p className="px-2.5 py-3 text-sm text-[#5b6e6a]">还没有已就绪文档。</p>
              ) : (
                ready.map((doc) => {
                  const isChecked = selected.includes(doc.document_id);
                  return (
                    <CommandItem
                      key={doc.document_id}
                      value={`${doc.document_name} ${doc.document_id}`}
                      title={doc.document_name}
                      onSelect={() => toggleDocument(doc.document_id)}
                      className="flex items-center gap-2.5"
                    >
                      <span
                        aria-hidden="true"
                        className={cn(
                          "flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
                          isChecked
                            ? "border-[#187a6e] bg-[#187a6e] text-white"
                            : "border-[#c2d6cf] bg-white",
                        )}
                      >
                        {isChecked ? (
                          <Check className="h-3 w-3" strokeWidth={2.5} />
                        ) : null}
                      </span>
                      <span className="min-w-0 flex-1 truncate" title={doc.document_name}>
                        {doc.document_name}
                      </span>
                    </CommandItem>
                  );
                })
              )}
            </CommandGroup>
          </CommandList>
        </Command>

        <div className="flex items-center justify-between border-t border-[#ebf2ef] bg-[#f6faf8]/70 px-3 py-2">
          <span className="text-xs text-[#5b6e6a]">
            {selected.length ? `已限定 ${selected.length}/${ready.length} 份` : "当前不限范围"}
          </span>
          <button
            type="button"
            disabled={!selected.length}
            onClick={() => onChange([])}
            className="rounded-md px-2 py-1 text-xs font-medium text-[#187a6e] transition-colors hover:bg-[#e4f0ec] disabled:pointer-events-none disabled:opacity-40"
          >
            清除筛选
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
