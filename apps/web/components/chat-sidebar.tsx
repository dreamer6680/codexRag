"use client";

import { useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ReactReduxContext } from "react-redux";
import { ChevronsUpDown, Loader2, LogOut, Trash2 } from "lucide-react";
import { BrandMark } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { signOut } from "@/app/login/actions";
import type { ConversationListItem } from "@/lib/chat-state";
import { formatUserDisplay } from "@/lib/display-format";
import { UI_CONFIG, type UiDensity } from "@/lib/ui-config";
import type { RootState } from "@/store";
import { setDensity } from "@/store/slices/uiConfigSlice";

export type SidebarView = "chat" | "agents" | "documents" | "business" | "eval" | "models";

export interface SidebarUserIdentity {
  displayName?: string | null;
  email?: string | null;
}

const NOOP_SUBSCRIBE = () => () => {};

export function ChatSidebar({
  conversations,
  activeId,
  view,
  loadingConversations = false,
  deletingId = null,
  tenantHeader,
  user,
  density,
  onDensityChange,
  onNew,
  onSelect,
  onDelete,
  onView,
}: {
  conversations: ConversationListItem[];
  activeId: string | null;
  view: SidebarView | "detail";
  loadingConversations?: boolean;
  deletingId?: string | null;
  tenantHeader?: React.ReactNode;
  user?: SidebarUserIdentity | null;
  density?: UiDensity;
  onDensityChange?: (d: UiDensity) => void;
  onNew: () => void;
  onSelect: (id: string) => void;
  onDelete?: (id: string) => void;
  onView: (view: SidebarView) => void;
}) {
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [localDensity, setLocalDensity] = useState<UiDensity>(UI_CONFIG.density);
  const cancelDeleteRef = useRef<HTMLButtonElement | null>(null);
  const deleteTriggerRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const prevConfirmDeleteIdRef = useRef<string | null>(null);
  const signOutFormRef = useRef<HTMLFormElement | null>(null);
  const signOutSubmitRef = useRef<HTMLButtonElement | null>(null);

  const reduxCtx = useContext(ReactReduxContext);
  const store = reduxCtx?.store ?? null;

  const storeDensity = useSyncExternalStore<UiDensity>(
    store ? (listener) => store.subscribe(listener) : NOOP_SUBSCRIBE,
    () =>
      store
        ? ((store.getState() as Partial<RootState> | undefined)?.uiConfig?.density ??
          UI_CONFIG.density)
        : UI_CONFIG.density,
    () => UI_CONFIG.density,
  );

  const storeUser = useSyncExternalStore<SidebarUserIdentity | null>(
    store ? (listener) => store.subscribe(listener) : NOOP_SUBSCRIBE,
    () =>
      store
        ? ((store.getState() as Partial<RootState> | undefined)?.user ?? null)
        : null,
    () => null,
  );

  const effectiveDensity: UiDensity = density ?? (store ? storeDensity : localDensity);
  const effectiveUser: SidebarUserIdentity | null =
    user !== undefined
      ? user
      : storeUser && (storeUser.displayName || storeUser.email)
        ? storeUser
        : null;

  const userDisplay = formatUserDisplay(
    effectiveUser && (effectiveUser.displayName || effectiveUser.email)
      ? effectiveUser
      : { displayName: "当前账号" },
  );

  function handleDensityChange(value: string) {
    if (value !== "comfortable" && value !== "compact") return;
    if (onDensityChange) {
      onDensityChange(value);
      return;
    }
    if (store) {
      store.dispatch(setDensity(value));
      return;
    }
    setLocalDensity(value);
    if (typeof document !== "undefined") {
      document.documentElement.dataset.density = value;
    }
  }

  function triggerSignOut() {
    if (signOutFormRef.current?.requestSubmit) {
      signOutFormRef.current.requestSubmit();
    } else {
      signOutSubmitRef.current?.click();
    }
  }

  useEffect(() => {
    const prev = prevConfirmDeleteIdRef.current;
    prevConfirmDeleteIdRef.current = confirmDeleteId;
    if (confirmDeleteId) {
      cancelDeleteRef.current?.focus();
    } else if (prev) {
      deleteTriggerRefs.current.get(prev)?.focus();
    }
  }, [confirmDeleteId]);

  return (
    <aside className="shrink-0 border-b border-[#dfeae6] bg-[#f2f7f5] text-[#162422] lg:fixed lg:inset-y-0 lg:left-0 lg:w-[236px] lg:border-b-0">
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
            <button
              type="submit"
              className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-[#5b6e6a] hover:bg-[#e8f2ef] hover:text-[#162422]"
            >
              退出登录
            </button>
          </form>
        </div>

        {tenantHeader && <div className="mt-3">{tenantHeader}</div>}

        <Button
          type="button"
          variant="outline"
          onClick={onNew}
          className="mt-3 w-full justify-start gap-2 rounded-lg border-[#d7e5e0] bg-white px-3 text-sm font-medium text-[#162422] hover:bg-[#fafcfb]"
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
            aria-current={view === "chat" ? "page" : undefined}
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
            aria-current={view === "documents" || view === "detail" ? "page" : undefined}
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
            aria-current={view === "agents" ? "page" : undefined}
            onClick={() => onView("agents")}
            className={`flex items-center justify-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors lg:justify-start ${
              view === "agents"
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
              <rect x="2.5" y="4" width="11" height="8.5" rx="2" />
              <path d="M8 2v2M5.75 8h.01M10.25 8h.01M6 10.5h4" />
            </svg>
            <span className="truncate">Agent 广场</span>
          </button>

          <button
            type="button"
            aria-current={view === "business" ? "page" : undefined}
            onClick={() => onView("business")}
            className={`flex items-center justify-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors lg:justify-start ${
              view === "business"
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
              <rect x="2.25" y="2.75" width="11.5" height="10.5" rx="1.5" />
              <path d="M2.25 6.25h11.5M6.25 6.25v7" />
            </svg>
            <span className="truncate">业务台账</span>
          </button>

          <button
            type="button"
            aria-current={view === "eval" ? "page" : undefined}
            onClick={() => onView("eval")}
            className={`flex items-center justify-center gap-2 rounded-lg px-2.5 py-2 text-sm transition-colors lg:justify-start ${
              view === "eval"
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
              <path d="M6 2.5h4M6.75 2.5v3.25L3.5 11.75A1.25 1.25 0 0 0 4.6 13.5h6.8a1.25 1.25 0 0 0 1.1-1.75L9.25 5.75V2.5" />
            </svg>
            <span className="truncate">评测与巡检</span>
          </button>

          <button
            type="button"
            aria-current={view === "models" ? "page" : undefined}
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
            {loadingConversations && !conversations.length ? (
              <div role="status" aria-label="正在加载对话列表" className="space-y-1.5 px-1 py-1">
                <div className="h-8 rounded-lg bg-[#e4f0ec]/70 animate-pulse motion-reduce:animate-none" />
                <div className="h-8 rounded-lg bg-[#e4f0ec]/55 animate-pulse motion-reduce:animate-none" />
                <div className="h-8 rounded-lg bg-[#e4f0ec]/40 animate-pulse motion-reduce:animate-none" />
              </div>
            ) : (
              conversations.map(item => {
                const isActive = activeId === item.id && view === "chat";
                const isConfirming = confirmDeleteId === item.id;
                const isDeleting = deletingId === item.id;

                if (isConfirming) {
                  return (
                    <div
                      key={item.id}
                      onKeyDown={event => {
                        if (event.key === "Escape") setConfirmDeleteId(null);
                      }}
                      className="flex items-center justify-between gap-1.5 rounded-lg border border-[#f0cfd1] bg-[#fdf2f2] px-2 py-1.5 text-xs"
                    >
                      <span className="min-w-0 truncate font-medium text-[#c4363c]">
                        删除此对话？
                      </span>
                      <div className="flex shrink-0 items-center gap-1">
                        <button
                          type="button"
                          disabled={isDeleting}
                          onClick={() => {
                            setConfirmDeleteId(null);
                            onDelete?.(item.id);
                          }}
                          className="rounded-md bg-[#c4363c] px-2 py-0.5 font-medium text-white transition-colors hover:bg-[#a92a30] disabled:opacity-50"
                        >
                          确认删除
                        </button>
                        <button
                          ref={cancelDeleteRef}
                          type="button"
                          disabled={isDeleting}
                          onClick={() => setConfirmDeleteId(null)}
                          className="rounded-md px-1.5 py-0.5 text-[#5b6e6a] hover:bg-white/70 hover:text-[#162422]"
                        >
                          取消
                        </button>
                      </div>
                    </div>
                  );
                }

                return (
                  <div
                    key={item.id}
                    className={`group flex items-center gap-1 rounded-lg pr-1 transition-colors ${
                      isActive
                        ? "bg-[#e4f0ec] text-[#124d46]"
                        : "text-[#526662] hover:bg-[#e8f2ef]/70 hover:text-[#162422]"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => onSelect(item.id)}
                      className={`min-w-0 flex-1 truncate rounded-lg px-2.5 py-2 text-left text-sm ${
                        isActive ? "font-medium" : ""
                      }`}
                    >
                      {item.title}
                    </button>
                    {onDelete && (
                      <button
                        ref={el => {
                          if (el) deleteTriggerRefs.current.set(item.id, el);
                          else deleteTriggerRefs.current.delete(item.id);
                        }}
                        type="button"
                        disabled={deletingId !== null}
                        onClick={() => setConfirmDeleteId(item.id)}
                        aria-label={`删除对话 ${item.title}`}
                        title="删除对话"
                        className={`inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[#6e827d] transition-all hover:bg-[#fdf2f2] hover:text-[#c4363c] focus:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/25 disabled:pointer-events-none disabled:opacity-40 ${
                          isActive || isDeleting
                            ? "opacity-100"
                            : "opacity-70 sm:opacity-0 sm:group-hover:opacity-100"
                        }`}
                      >
                        {isDeleting ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                        ) : (
                          <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
                        )}
                      </button>
                    )}
                  </div>
                );
              })
            )}
            {!loadingConversations && !conversations.length && (
              <p className="px-2.5 py-2 text-xs leading-5 text-[#6e827d]">
                发送第一条问题后，聊天会保存在这里。
              </p>
            )}
          </div>
        </div>

        <div className="mt-3 hidden border-t border-[#dfeae6] pt-3 lg:block">
          <form ref={signOutFormRef} action={signOut} className="hidden" aria-hidden="true">
            <button ref={signOutSubmitRef} type="submit" tabIndex={-1}>
              退出登录
            </button>
          </form>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label="账号与界面设置"
                title={userDisplay.fullLabel}
                className="flex w-full items-center gap-2.5 rounded-xl border border-transparent bg-[#f6faf8]/80 px-2 py-2 text-left transition-colors hover:border-[#dfeae6] hover:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#187a6e]/35 data-[state=open]:border-[#d7e5e0] data-[state=open]:bg-white"
              >
                <span
                  aria-hidden="true"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-[#187a6e] to-[#124d46] text-xs font-semibold text-white select-none"
                >
                  {userDisplay.initials}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium leading-tight text-[#162422]">
                    {userDisplay.primary}
                  </div>
                  <div className="mt-0.5 truncate font-mono text-[11px] leading-tight text-[#5b6e6a]">
                    {userDisplay.secondary || "账号与偏好"}
                  </div>
                </div>
                <ChevronsUpDown
                  aria-hidden="true"
                  className="h-3.5 w-3.5 shrink-0 text-[#6e827d]"
                />
              </button>
            </DropdownMenuTrigger>

            <DropdownMenuContent side="top" align="start" className="w-[228px]">
              <div className="px-2.5 py-2">
                <div className="break-words text-sm font-semibold leading-snug text-[#162422]">
                  {userDisplay.primary}
                </div>
                {userDisplay.secondary ? (
                  <div className="mt-0.5 break-all font-mono text-xs leading-relaxed text-[#5b6e6a]">
                    {userDisplay.secondary}
                  </div>
                ) : null}
              </div>

              <DropdownMenuSeparator />

              <DropdownMenuLabel>界面密度</DropdownMenuLabel>
              <DropdownMenuRadioGroup
                value={effectiveDensity}
                onValueChange={handleDensityChange}
              >
                <DropdownMenuRadioItem value="comfortable">
                  舒适 (Comfortable)
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="compact">
                  紧凑 (Compact)
                </DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>

              <DropdownMenuSeparator />

              <DropdownMenuItem
                onSelect={() => triggerSignOut()}
                className="text-[#c4363c] focus:bg-[#fdf2f2] focus:text-[#c4363c]"
              >
                <LogOut className="h-4 w-4 shrink-0" />
                <span>退出登录</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </aside>
  );
}
