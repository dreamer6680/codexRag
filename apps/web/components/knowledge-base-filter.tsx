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
  const [open, setOpen] = useState(false);

  const label = !bases.length
    ? "暂无知识库"
    : selected.length
      ? `可访问 ${selected.length}/${bases.length} 个知识库`
      : `可访问全部 ${bases.length} 个知识库`;

  const toggleBase = (id: string) => {
    const next = selected.includes(id)
      ? selected.filter((item) => item !== id)
      : [...selected, id];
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
            <p className="text-sm font-medium text-[#162422]">AI 可访问的知识库</p>
            {saving ? (
              <span className="text-xs text-[#5b6e6a]">保存中…</span>
            ) : null}
          </div>
          <p className="mt-0.5 text-xs leading-5 text-[#5b6e6a]">
            未勾选的知识库不会参与本次聊天检索。
          </p>
        </div>

        <Command>
          {bases.length > 5 ? (
            <CommandInput placeholder="搜索知识库…" />
          ) : null}

          <CommandList className="max-h-60">
            <CommandEmpty>未找到匹配的知识库</CommandEmpty>

            <CommandGroup>
              <CommandItem
                value="全部可访问 全部知识库"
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
                  {bases.length} 个
                </span>
              </CommandItem>
            </CommandGroup>

            <CommandSeparator />

            <CommandGroup>
              {bases.length === 0 ? (
                <p className="px-2.5 py-3 text-sm text-[#5b6e6a]">
                  还没有知识库，请先在「我的文档」中创建。
                </p>
              ) : (
                bases.map((base) => {
                  const isChecked = selected.includes(base.id);
                  return (
                    <CommandItem
                      key={base.id}
                      value={`${base.name} ${base.id}`}
                      title={base.name}
                      onSelect={() => toggleBase(base.id)}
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
                      <span className="min-w-0 flex-1 truncate" title={base.name}>
                        {base.name}
                      </span>
                      <span className="shrink-0 rounded-md bg-[#f2f7f5] px-1.5 py-0.5 text-[11px] tabular-nums text-[#5b6e6a]">
                        {base.document_count} 份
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
            {selected.length ? `已限定 ${selected.length}/${bases.length} 个` : "当前不限范围"}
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
