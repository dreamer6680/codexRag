"use client";

import { BrandMark } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";
import { signOut } from "@/app/login/actions";
import type { ConversationListItem } from "@/lib/chat-state";

export function ChatSidebar({
  conversations,
  activeId,
  view,
  onNew,
  onSelect,
  onView,
}: {
  conversations: ConversationListItem[];
  activeId: string | null;
  view: "chat" | "documents" | "detail" | "models";
  onNew: () => void;
  onSelect: (id: string) => void;
  onView: (view: "chat" | "documents" | "models") => void;
}) {
  return (
    <aside className="border-b border-[#dfeae6] bg-[#f2f7f5] text-[#162422] lg:fixed lg:inset-y-0 lg:left-0 lg:w-[236px] lg:border-b-0">
      <div className="flex h-full flex-col px-3.5 py-4">
        <div className="flex items-center justify-between lg:block">
          <button
            type="button"
            onClick={() => onView("chat")}
            className="flex items-center gap-2.5 px-1.5 py-1 text-[16px] font-semibold tracking-tight text-[#162422]"
          >
            <BrandMark size="sm" />
            <span>知见</span>
          </button>
          <form action={signOut} className="lg:hidden">
            <button className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-[#5b6e6a] hover:bg-[#e8f2ef] hover:text-[#162422]">
              退出登录
            </button>
          </form>
        </div>

        <Button
          type="button"
          variant="outline"
          onClick={onNew}
          className="mt-4 w-full justify-start gap-2 rounded-lg border-[#d7e5e0] bg-white px-3 text-sm font-medium text-[#162422] hover:bg-[#fafcfb]"
        >
          <svg
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            aria-hidden="true"
            className="h-4 w-4 text-[#187a6e]"
          >
            <path d="M8 3.25v9.5M3.25 8h9.5" />
          </svg>
          新建聊天
        </Button>

        <nav className="mt-4 grid grid-cols-3 gap-1 lg:grid-cols-1" aria-label="主导航">
          <button
            type="button"
            onClick={() => onView("chat")}
            className={`flex items-center justify-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors lg:justify-start ${
              view === "chat"
                ? "bg-[#e4f0ec] font-medium text-[#124d46]"
                : "text-[#526662] hover:bg-[#e8f2ef]/70 hover:text-[#162422]"
            }`}
          >
            <svg
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className="h-4 w-4 shrink-0"
            >
              <path d="M2.5 4.25A1.75 1.75 0 0 1 4.25 2.5h7.5A1.75 1.75 0 0 1 13.5 4.25v5.5a1.75 1.75 0 0 1-1.75 1.75H6.5l-3 2.25V11.5h-.25A.75.75 0 0 1 2.5 10.75v-6.5Z" />
            </svg>
            <span className="truncate">知识问答</span>
          </button>

          <button
            type="button"
            onClick={() => onView("documents")}
            className={`flex items-center justify-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors lg:justify-start ${
              view === "documents" || view === "detail"
                ? "bg-[#e4f0ec] font-medium text-[#124d46]"
                : "text-[#526662] hover:bg-[#e8f2ef]/70 hover:text-[#162422]"
            }`}
          >
            <svg
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className="h-4 w-4 shrink-0"
            >
              <path d="M4.25 2.25h5.25L12.75 5.5v8.25a.75.75 0 0 1-.75.75H4.25a.75.75 0 0 1-.75-.75V3a.75.75 0 0 1 .75-.75Z" />
              <path d="M9.5 2.25V5.5h3.25" />
            </svg>
            <span className="truncate">我的文档</span>
          </button>

          <button
            type="button"
            onClick={() => onView("models")}
            className={`flex items-center justify-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors lg:justify-start ${
              view === "models"
                ? "bg-[#e4f0ec] font-medium text-[#124d46]"
                : "text-[#526662] hover:bg-[#e8f2ef]/70 hover:text-[#162422]"
            }`}
          >
            <svg
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className="h-4 w-4 shrink-0"
            >
              <path d="M2.5 5h7M12.5 5h1M2.5 11h1M6.5 11h7" />
              <circle cx="11" cy="5" r="1.5" />
              <circle cx="5" cy="11" r="1.5" />
            </svg>
            <span className="truncate">API 与模型</span>
          </button>
        </nav>

        <div className="mt-6 hidden min-h-0 flex-1 flex-col lg:flex">
          <p className="px-2.5 text-xs font-medium text-[#6e827d]">最近对话</p>
          <div className="mt-2 flex-1 space-y-0.5 overflow-y-auto pr-0.5">
            {conversations.map(item => (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelect(item.id)}
                className={`w-full truncate rounded-lg px-2.5 py-2 text-left text-sm transition-colors ${
                  activeId === item.id && view === "chat"
                    ? "bg-[#e4f0ec] font-medium text-[#124d46]"
                    : "text-[#526662] hover:bg-[#e8f2ef]/70 hover:text-[#162422]"
                }`}
              >
                {item.title}
              </button>
            ))}
            {!conversations.length && (
              <p className="px-2.5 py-2 text-xs leading-5 text-[#6e827d]">
                发送第一条问题后，聊天会保存在这里。
              </p>
            )}
          </div>
        </div>

        <form action={signOut} className="mt-3 hidden border-t border-[#dfeae6] pt-3 lg:block">
          <button className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm text-[#5b6e6a] transition-colors hover:bg-[#e8f2ef]/70 hover:text-[#162422]">
            <svg
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className="h-4 w-4 shrink-0"
            >
              <path d="M6.25 2.5H4A1.5 1.5 0 0 0 2.5 4v8A1.5 1.5 0 0 0 4 13.5h2.25" />
              <path d="M10.25 11 13.5 8l-3.25-3M13.25 8H6.5" />
            </svg>
            退出登录
          </button>
        </form>
      </div>
    </aside>
  );
}
