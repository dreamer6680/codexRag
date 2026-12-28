"use client";

import { FormEvent, useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ReactReduxContext } from "react-redux";
import { ChevronLeft, ChevronRight, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton, TopProgressBar } from "@/components/ui/skeleton";
import { ChatPanel } from "@/components/chat-panel";
import { ChatSidebar, type SidebarView } from "@/components/chat-sidebar";
import { DocumentDetailView, type DocumentDetail } from "@/components/document-detail-view";
import { ModelsView } from "@/components/models-view";
import { TenantSwitcher, TenantSwitcherSkeleton } from "@/components/platform/tenant-switcher";
import { formatPathEllipsis } from "@/lib/display-format";
import { AppProviders } from "@/store/provider";
import { useAppDispatch, useAppSelector } from "@/store/hooks";
import {
  finishTenantSwitch,
  setActiveAgentId,
  setTenantAgents,
  setTenantAgentsLoading,
  setTenantsError,
  setTenantsLoaded,
  setTenantsLoading,
  setTenantUsage as setTenantUsageAction,
  startTenantSwitch,
} from "@/store/slices/tenantSlice";
import { setUserIdentity } from "@/store/slices/userSlice";
import {
  setActiveView as setWorkspaceActiveView,
  setLoadingDetail as setWorkspaceLoadingDetail,
  setLoadingDocuments as setWorkspaceLoadingDocuments,
} from "@/store/slices/workspaceSlice";
import { AgentsHubView } from "@/components/platform/agents-hub-view";
import { BusinessDataView } from "@/components/platform/business-data-view";
import { EvalLabView } from "@/components/platform/eval-lab-view";
import { ApprovalCard } from "@/components/platform/approval-card";
import {
  decideApproval,
  getTenantUsage,
  listAgents,
  listApprovals,
  listTenants,
  type ApprovalRecord,
  type TenantDepartment,
  type TenantInfo,
  type TenantUsage,
  type VisibilityLevel,
} from "@/lib/platform-api";
import {
  appendPendingTurn,
  appendStreamDelta,
  appendStreamStep,
  appendStreamThinking,
  applyStreamStarted,
  applyStreamStatus,
  applyStreamToolEnd,
  applyStreamToolStart,
  cancelPendingTurn,
  clearStreamDelta,
  completePendingTurn,
  failPendingTurn,
  prepareRegenerateTurn,
  replaceAssistantMessage,
  type ChatMessage,
  type ConversationDetail,
  type ConversationListItem,
} from "@/lib/chat-state";
import {
  buildChatRequestBody,
  buildChatRequestHeaders,
  readChatStream,
} from "@/lib/chat-stream";
import {
  candidatesFromDataTransfer,
  candidatesFromFileList,
  filterUploadCandidates,
  MAX_BATCH_FILES,
  type UploadCandidate,
} from "@/lib/upload";
import { jsonRequest } from "@/lib/json-request";

type DocumentRecord = {
  document_id: string;
  document_name: string;
  version: number;
  content_type?: string | null;
  parser: string;
  status: "ready" | "index_failed";
  knowledge_base_id?: string | null;
  knowledge_base_name?: string | null;
  visibility?: VisibilityLevel;
  allowed_department_ids?: string[];
  tenant_id?: string | null;
  page_count?: number | null;
  pdf_type?: string | null;
  chunk_count: number;
  created_at?: string | null;
  updated_at?: string | null;
};
type KnowledgeBaseRecord = { id: string; name: string; description?: string; document_count: number };
type View = SidebarView | "detail";
type NoticeState = { message: string; tone: "info" | "error" };

const subscribeNoop = () => () => {};
const getClientHydrated = () => true;
const getServerHydrated = () => false;

export function Workspace() {
  const reduxCtx = useContext(ReactReduxContext);
  if (!reduxCtx?.store) {
    return (
      <AppProviders>
        <WorkspaceInner />
      </AppProviders>
    );
  }
  return <WorkspaceInner />;
}

function WorkspaceInner() {
  const dispatch = useAppDispatch();
  const tenants = useAppSelector(state => state.tenant.tenants);
  const activeTenantId = useAppSelector(state => state.tenant.activeTenantId);
  const tenantAgents = useAppSelector(state => state.tenant.agents);
  const activeAgentId = useAppSelector(state => state.tenant.activeAgentId);
  const loadingAgents = useAppSelector(state => state.tenant.loadingAgents);
  const tenantUsage = useAppSelector(state => state.tenant.usage);
  const tenantStatus = useAppSelector(state => state.tenant.status);
  const activeTenantIdRef = useRef(activeTenantId);
  activeTenantIdRef.current = activeTenantId;
  const activeAgentIdRef = useRef(activeAgentId);
  activeAgentIdRef.current = activeAgentId;
  const currentUser = useAppSelector(state => state.user);
  const loadingDocuments = useAppSelector(state => state.workspace.loadingDocuments);
  const loadingDetail = useAppSelector(state => state.workspace.loadingDetail);
  const isHydrated = useSyncExternalStore(
    subscribeNoop,
    getClientHydrated,
    getServerHydrated,
  );
  const [view, setView] = useState<View>("chat");

  function syncUrl(next: View, docId?: string | null) {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    if (next === "chat") {
      url.searchParams.delete("view");
      url.searchParams.delete("doc");
    } else if (next === "detail" && docId) {
      url.searchParams.set("view", "detail");
      url.searchParams.set("doc", docId);
    } else {
      url.searchParams.set("view", next === "detail" ? "documents" : next);
      url.searchParams.delete("doc");
    }
    window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  }

  function switchView(next: View, docId?: string | null) {
    userNavigatedRef.current = true;
    if (next !== "detail") {
      openDocSeqRef.current += 1;
      openDocAbortRef.current?.abort();
      openDocAbortRef.current = null;
    }
    setView(next);
    dispatch(setWorkspaceActiveView(next));
    syncUrl(next, docId);
  }

  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseRecord[]>([]);
  const [conversations, setConversations] = useState<ConversationListItem[]>([]);
  const conversationsRef = useRef<ConversationListItem[]>([]);
  conversationsRef.current = conversations;
  const [loadingConversations, setLoadingConversations] = useState(true);
  const [loadingConversation, setLoadingConversation] = useState(false);
  const [deletingConversationId, setDeletingConversationId] = useState<string | null>(null);
  const [forkingMessageId, setForkingMessageId] = useState<string | null>(null);
  const [movingDocumentIds, setMovingDocumentIds] = useState<string[]>([]);
  const movingDocumentIdsRef = useRef<Set<string>>(new Set());
  const [updatingAccessIds, setUpdatingAccessIds] = useState<string[]>([]);
  const updatingAccessIdsRef = useRef<Set<string>>(new Set());
  const [draftResetKey, setDraftResetKey] = useState(0);
  const [activeId, setActiveId] = useState<string | null>(null);
  const activeIdRef = useRef<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const messagesRef = useRef<ChatMessage[]>([]);
  messagesRef.current = messages;
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [selectedKnowledgeBaseIds, setSelectedKnowledgeBaseIds] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const [thinkingEnabled, setThinkingEnabled] = useState(true);
  const sendingRef = useRef(false);
  const streamAbortRef = useRef<AbortController | null>(null);
  const openAbortRef = useRef<AbortController | null>(null);
  const openDocAbortRef = useRef<AbortController | null>(null);
  const openDocSeqRef = useRef(0);
  const docFilterSeqRef = useRef(0);
  const kbFilterSeqRef = useRef(0);
  const activeAssistantIdRef = useRef<string | null>(null);
  const userNavigatedRef = useRef(false);
  const draftGenerationRef = useRef(0);
  const mountedRef = useRef(true);
  const pendingRegenerateRef = useRef<{
    conversationId: string;
    assistantMessageId: string;
    snapshot: ChatMessage[];
    confirmed: boolean;
  } | null>(null);
  const streamBatchRef = useRef<{
    rafId: number | null;
    conversationId: string | null;
    assistantId: string | null;
    delta: string;
    thinkingByRound: Map<number, string>;
  }>({
    rafId: null,
    conversationId: null,
    assistantId: null,
    delta: "",
    thinkingByRound: new Map(),
  });
  const [filterSaving, setFilterSaving] = useState(false);
  const [knowledgeBaseSaving, setKnowledgeBaseSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [notice, setNoticeState] = useState<NoticeState | null>(null);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [pendingApprovals, setPendingApprovals] = useState<ApprovalRecord[]>([]);
  const [platformSupported, setPlatformSupported] = useState<boolean>(true);

  function setNotice(message: string | null, tone?: "info" | "error") {
    if (!message) {
      setNoticeState(null);
      return;
    }
    const resolvedTone =
      tone ?? (/(失败|无法|错误|不可用|异常|未找到|超时)/.test(message) ? "error" : "info");
    setNoticeState({
      message,
      tone: resolvedTone,
    });
    if (resolvedTone === "error") {
      toast.error(message);
    } else {
      toast.success(message);
    }
  }

  function cancelStreamBatch() {
    const batch = streamBatchRef.current;
    if (batch.rafId !== null && typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
      window.cancelAnimationFrame(batch.rafId);
    }
    batch.rafId = null;
    batch.conversationId = null;
    batch.assistantId = null;
    batch.delta = "";
    batch.thinkingByRound.clear();
  }

  function clearPendingStreamDelta() {
    streamBatchRef.current.delta = "";
    flushStreamBatch();
  }

  function flushStreamBatch() {
    const batch = streamBatchRef.current;
    if (batch.rafId !== null && typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
      window.cancelAnimationFrame(batch.rafId);
      batch.rafId = null;
    }
    const targetConversationId = batch.conversationId;
    const targetAssistantId = batch.assistantId;
    const delta = batch.delta;
    const thinkingEntries = Array.from(batch.thinkingByRound.entries());
    batch.delta = "";
    batch.thinkingByRound.clear();
    if (!targetConversationId || !targetAssistantId) return;
    if (!delta && !thinkingEntries.length) return;
    if (activeIdRef.current !== targetConversationId) return;
    setMessages(current => {
      let next = current;
      for (const [round, text] of thinkingEntries) {
        if (text) {
          next = appendStreamThinking(next, targetAssistantId, text, round);
        }
      }
      if (delta) {
        next = appendStreamDelta(next, targetAssistantId, delta);
      }
      return next;
    });
  }

  function enqueueStreamBatch(
    conversationId: string,
    assistantId: string,
    patch: { delta?: string; thinking?: { round: number; delta: string } },
  ) {
    const batch = streamBatchRef.current;
    if (batch.conversationId !== conversationId || batch.assistantId !== assistantId) {
      flushStreamBatch();
      batch.conversationId = conversationId;
      batch.assistantId = assistantId;
    }
    if (patch.delta) {
      batch.delta += patch.delta;
    }
    if (patch.thinking?.delta) {
      const prev = batch.thinkingByRound.get(patch.thinking.round) ?? "";
      batch.thinkingByRound.set(patch.thinking.round, `${prev}${patch.thinking.delta}`);
    }
    if (typeof window === "undefined" || typeof window.requestAnimationFrame !== "function") {
      flushStreamBatch();
      return;
    }
    if (batch.rafId === null) {
      batch.rafId = window.requestAnimationFrame(() => {
        batch.rafId = null;
        flushStreamBatch();
      });
    }
  }

  useEffect(() => {
    mountedRef.current = true;
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const initialParam = params?.get("view") ?? null;
    const initialDocId = params?.get("doc") ?? null;
    const restoredView: View =
      initialParam === "detail" && initialDocId
        ? "detail"
        : initialParam === "documents" ||
            initialParam === "models" ||
            initialParam === "agents" ||
            initialParam === "business" ||
            initialParam === "eval"
          ? initialParam
          : "chat";
    if (
      restoredView === "documents" ||
      restoredView === "models" ||
      restoredView === "agents" ||
      restoredView === "business" ||
      restoredView === "eval"
    ) {
      setView(restoredView);
    } else if (restoredView === "detail" && initialDocId) {
      void openDocument(initialDocId, { isInitial: true });
    }
    void loadPlatformContext();
    setLoadingConversations(true);
    void Promise.all([
      loadDocuments(),
      loadKnowledgeBases(),
      jsonRequest<{ conversations: ConversationListItem[] }>("/api/conversations"),
    ])
      .then(([, , payload]) => {
        if (!mountedRef.current) return;
        setConversations(payload.conversations);
        if (payload.conversations[0] && restoredView === "chat" && !userNavigatedRef.current) {
          void openConversation(payload.conversations[0].id, { isInitial: true });
        }
      })
      .catch(error => {
        if (mountedRef.current) {
          setNotice(error instanceof Error ? error.message : "无法加载工作区", "error");
        }
      })
      .finally(() => {
        if (mountedRef.current) setLoadingConversations(false);
      });

    return () => {
      mountedRef.current = false;
      openAbortRef.current?.abort();
      openDocAbortRef.current?.abort();
      streamAbortRef.current?.abort();
      cancelStreamBatch();
    };
  }, []);

  function getTenantHeaders(tenantIdOverride?: string): Record<string, string> {
    const tenantId = tenantIdOverride ?? activeTenantIdRef.current;
    return tenantId ? { "X-Tenant-Id": tenantId } : {};
  }

  async function loadDocuments(tenantIdOverride?: string) {
    dispatch(setWorkspaceLoadingDocuments(true));
    try {
      const headers = getTenantHeaders(tenantIdOverride);
      const payload = await jsonRequest<{ documents: DocumentRecord[] }>(
        "/api/documents",
        Object.keys(headers).length ? { headers } : undefined,
      );
      if (mountedRef.current) {
        setDocuments(payload.documents || []);
      }
    } finally {
      if (mountedRef.current) {
        dispatch(setWorkspaceLoadingDocuments(false));
      }
    }
  }

  async function loadKnowledgeBases() {
    const payload = await jsonRequest<{ knowledge_bases: KnowledgeBaseRecord[] }>("/api/knowledge-bases");
    if (mountedRef.current) {
      setKnowledgeBases(payload.knowledge_bases || []);
    }
  }

  async function loadPlatformContext(preferredTenantId?: string, isSwitch = false) {
    if (!isSwitch) {
      dispatch(setTenantsLoading());
    }
    try {
      const list = await listTenants();
      if (!mountedRef.current || !Array.isArray(list) || !list.length) {
        if (mountedRef.current) {
          setPlatformSupported(false);
          dispatch(setTenantsError("未获取到租户列表"));
        }
        return;
      }
      setPlatformSupported(true);
      const personalTenant = list.find(t => t.slug?.startsWith("personal-") && t.name.includes("@"));
      if (personalTenant) {
        dispatch(setUserIdentity({ email: personalTenant.name }));
      }
      const nextTenantId =
        preferredTenantId && list.some(t => t.id === preferredTenantId)
          ? preferredTenantId
          : list[0].id;
      dispatch(setTenantsLoaded({ tenants: list, activeTenantId: nextTenantId }));
      dispatch(setTenantAgentsLoading(true));
      const [usage, approvals, agents] = await Promise.all([
        getTenantUsage({ tenantId: nextTenantId }).catch(() => null),
        listApprovals("pending", { tenantId: nextTenantId }).catch(() => []),
        listAgents({ tenantId: nextTenantId }).catch(() => []),
      ]);
      if (!mountedRef.current) return;
      dispatch(setTenantUsageAction(usage));
      dispatch(
        setTenantAgents({
          agents: Array.isArray(agents) ? agents : [],
          preferredAgentId: isSwitch ? undefined : activeAgentIdRef.current || undefined,
        }),
      );
      if (isSwitch) {
        dispatch(finishTenantSwitch({ activeTenantId: nextTenantId, usage }));
      }
      if (Array.isArray(approvals)) setPendingApprovals(approvals);
      if (nextTenantId) {
        void loadDocuments(nextTenantId).catch(() => undefined);
      }
    } catch {
      // Optional during legacy single-tenant tests when /api/platform is unmocked.
      if (mountedRef.current) {
        setPlatformSupported(false);
        dispatch(setTenantsError("platform-unavailable"));
      }
    }
  }

  function refreshPendingApprovals(tenantId?: string) {
    const targetTenantId = tenantId || activeTenantIdRef.current;
    if (!targetTenantId) return;
    void listApprovals("pending", { tenantId: targetTenantId })
      .then(approvals => {
        if (
          mountedRef.current &&
          activeTenantIdRef.current === targetTenantId &&
          Array.isArray(approvals)
        ) {
          setPendingApprovals(approvals);
        }
      })
      .catch(() => undefined);
  }

  async function handleSwitchTenant(nextTenantId: string) {
    dispatch(startTenantSwitch(nextTenantId));
    setPendingApprovals([]);
    await loadPlatformContext(nextTenantId, true);
  }

  async function handleApprovalDecision(
    approvalId: string,
    decision: "approve" | "reject",
    note?: string,
  ) {
    try {
      const updated = await decideApproval(
        approvalId,
        { decision, note },
        { tenantId: activeTenantId || undefined },
      );
      setPendingApprovals(prev =>
        prev.map(item => (item.id === approvalId ? updated : item)).filter(item => item.status === "pending"),
      );
      setNotice(decision === "approve" ? "已批准并执行操作" : "已拒绝该操作", "info");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "审批操作失败", "error");
    }
  }

  function activate(id: string | null) {
    docFilterSeqRef.current += 1;
    kbFilterSeqRef.current += 1;
    activeIdRef.current = id;
    setActiveId(id);
  }

  function abortActiveStream() {
    cancelStreamBatch();
    pendingRegenerateRef.current = null;
    if (streamAbortRef.current) {
      streamAbortRef.current.abort();
      streamAbortRef.current = null;
    }
    activeAssistantIdRef.current = null;
    sendingRef.current = false;
    setSending(false);
  }

  async function openConversation(id: string, options?: { isInitial?: boolean }) {
    if (!options?.isInitial) {
      userNavigatedRef.current = true;
    }
    draftGenerationRef.current += 1;
    openAbortRef.current?.abort();
    const controller = new AbortController();
    openAbortRef.current = controller;
    abortActiveStream();
    activate(id);
    setFilterSaving(false);
    setKnowledgeBaseSaving(false);
    if (!options?.isInitial) {
      switchView("chat");
    } else {
      setView("chat");
    }
    setMessages([]);
    setLoadingConversation(true);
    try {
      const payload = await jsonRequest<ConversationDetail>(`/api/conversations/${id}`, {
        signal: controller.signal,
      });
      if (activeIdRef.current !== id || controller.signal.aborted) return;
      setMessages(payload.messages);
      setSelectedDocumentIds(payload.selected_document_ids);
      setSelectedKnowledgeBaseIds(payload.knowledge_base_ids ?? []);
    } catch (error) {
      if (
        ((error instanceof DOMException || error instanceof Error) && error.name === "AbortError") ||
        controller.signal.aborted
      ) {
        return;
      }
      if (activeIdRef.current === id) {
        setNotice(error instanceof Error ? error.message : "无法加载对话记录", "error");
      }
    } finally {
      if (openAbortRef.current === controller) {
        openAbortRef.current = null;
      }
      if (activeIdRef.current === id) {
        setLoadingConversation(false);
      }
    }
  }

  function startNewChat() {
    userNavigatedRef.current = true;
    draftGenerationRef.current += 1;
    openAbortRef.current?.abort();
    openAbortRef.current = null;
    abortActiveStream();
    activate(null);
    setFilterSaving(false);
    setKnowledgeBaseSaving(false);
    setLoadingConversation(false);
    setMessages([]);
    setSelectedDocumentIds([]);
    setSelectedKnowledgeBaseIds([]);
    setDraftResetKey(current => current + 1);
    switchView("chat");
  }

  async function createConversation(
    draftDocumentIds: string[] = [],
    draftKnowledgeBaseIds: string[] = [],
    isStale?: () => boolean,
  ): Promise<ConversationListItem> {
    const item = await jsonRequest<ConversationListItem>("/api/conversations", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: "{}",
    });
    if (draftDocumentIds.length > 0 || draftKnowledgeBaseIds.length > 0) {
      const updated = await jsonRequest<ConversationDetail>(`/api/conversations/${item.id}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ...(draftDocumentIds.length ? { document_ids: draftDocumentIds } : {}),
          ...(draftKnowledgeBaseIds.length ? { knowledge_base_ids: draftKnowledgeBaseIds } : {}),
        }),
      });
      if (!isStale?.()) {
        if (Array.isArray(updated.selected_document_ids)) {
          setSelectedDocumentIds(updated.selected_document_ids);
        }
        if (Array.isArray(updated.knowledge_base_ids)) {
          setSelectedKnowledgeBaseIds(updated.knowledge_base_ids);
        }
      }
    }
    setConversations(current => [item, ...current.filter(value => value.id !== item.id)]);
    if (!isStale?.()) {
      activate(item.id);
      setView("chat");
    }
    return item;
  }

  function promoteConversation(conversation: ConversationListItem) {
    setConversations(current => [
      conversation,
      ...current.filter(item => item.id !== conversation.id),
    ]);
  }

  async function sendQuestion(rawQuestion: string, baseMessages?: ChatMessage[]): Promise<boolean> {
    const question = rawQuestion.trim();
    if (!question || sending || sendingRef.current) return false;
    sendingRef.current = true;
    setSending(true);
    const priorMessages = baseMessages ?? messagesRef.current;
    let conversationId = activeIdRef.current;
    let currentUserId = `user-${crypto.randomUUID()}`;
    let currentAssistantId = `assistant-${crypto.randomUUID()}`;
    const optimistic = appendPendingTurn(priorMessages, {
      conversationId: conversationId ?? "draft",
      question,
      userMessageId: currentUserId,
      assistantMessageId: currentAssistantId,
      createdAt: new Date().toISOString(),
    });
    // Render the user message and pending thinking state immediately without waiting
    // on lazy conversation creation.
    setMessages(optimistic.messages);
    if (!conversationId) {
      const generation = draftGenerationRef.current;
      const isStale = () => draftGenerationRef.current !== generation || !mountedRef.current;
      try {
        conversationId = (
          await createConversation(selectedDocumentIds, selectedKnowledgeBaseIds, isStale)
        ).id;
        if (isStale()) {
          return true;
        }
        const resolvedId = conversationId;
        setMessages(current =>
          current.map(item =>
            item.id === currentUserId || item.id === currentAssistantId
              ? { ...item, conversation_id: resolvedId }
              : item,
          ),
        );
      } catch (error) {
        if (!isStale()) {
          setMessages(priorMessages);
          setNotice(error instanceof Error ? error.message : "无法创建聊天", "error");
          sendingRef.current = false;
          setSending(false);
        }
        return false;
      }
    }

    const controller = new AbortController();
    streamAbortRef.current = controller;
    activeAssistantIdRef.current = currentAssistantId;
    const requestTenantId = activeTenantIdRef.current;
    const requestAgentId = activeAgentIdRef.current;
    let settled = false;

    try {
      const response = await fetch(`/api/conversations/${conversationId}/messages/stream`, {
        method: "POST",
        headers: buildChatRequestHeaders(
          requestTenantId ? { "X-Tenant-Id": requestTenantId } : undefined,
        ),
        body: JSON.stringify(
          buildChatRequestBody({
            question,
            thinking: thinkingEnabled ? undefined : false,
            agent_id: requestAgentId || undefined,
          }),
        ),
        signal: controller.signal,
      });

      if (response.status === 401) {
        window.location.assign("/login");
        throw new Error("请先登录");
      }

      await readChatStream(response, {
        onTurnStarted: event => {
          flushStreamBatch();
          promoteConversation(event.conversation);
          const prevUserId = currentUserId;
          const prevAssistantId = currentAssistantId;
          currentUserId = event.user_message.id;
          currentAssistantId = event.assistant_message.id;
          if (activeIdRef.current === conversationId) {
            activeAssistantIdRef.current = currentAssistantId;
            setMessages(current =>
              applyStreamStarted(
                current,
                prevUserId,
                prevAssistantId,
                event.user_message,
                event.assistant_message,
              ),
            );
          }
        },
        onStatus: event => {
          if (activeIdRef.current === conversationId && event.message) {
            flushStreamBatch();
            setMessages(current =>
              applyStreamStatus(current, currentAssistantId, event.message),
            );
          }
        },
        onThinkingDelta: event => {
          if (activeIdRef.current === conversationId && event.delta) {
            enqueueStreamBatch(conversationId, currentAssistantId, {
              thinking: { round: event.round ?? 1, delta: event.delta },
            });
          }
        },
        onToolStart: event => {
          if (activeIdRef.current === conversationId) {
            flushStreamBatch();
            setMessages(current =>
              applyStreamToolStart(current, currentAssistantId, event),
            );
          }
        },
        onToolEnd: event => {
          if (activeIdRef.current === conversationId) {
            flushStreamBatch();
            setMessages(current =>
              applyStreamToolEnd(current, currentAssistantId, event.invocation, event.round),
            );
          }
        },
        onStep: event => {
          if (activeIdRef.current === conversationId) {
            flushStreamBatch();
            setMessages(current =>
              appendStreamStep(current, currentAssistantId, event.step),
            );
          }
        },
        onDelta: delta => {
          if (activeIdRef.current === conversationId) {
            enqueueStreamBatch(conversationId, currentAssistantId, { delta });
          }
        },
        onClearDelta: () => {
          if (activeIdRef.current === conversationId) {
            clearPendingStreamDelta();
            setMessages(current =>
              clearStreamDelta(current, currentAssistantId),
            );
          }
        },
        onDone: event => {
          flushStreamBatch();
          settled = true;
          promoteConversation(event.conversation);
          if (activeIdRef.current === conversationId) {
            setMessages(current =>
              completePendingTurn(
                current,
                currentUserId,
                currentAssistantId,
                event.user_message,
                event.assistant_message,
              ),
            );
          }
          refreshPendingApprovals(requestTenantId);
        },
        onError: event => {
          flushStreamBatch();
          settled = true;
          if (event.conversation) promoteConversation(event.conversation);
          if (activeIdRef.current === conversationId) {
            if (event.assistant_message) {
              setMessages(current =>
                replaceAssistantMessage(current, currentAssistantId, event.assistant_message!),
              );
            } else {
              setMessages(current =>
                failPendingTurn(
                  current,
                  currentAssistantId,
                  event.error || "回答生成失败，请稍后重试",
                ),
              );
            }
          }
        },
      });

      if (!settled && activeIdRef.current === conversationId && !controller.signal.aborted) {
        flushStreamBatch();
        setMessages(current =>
          failPendingTurn(current, currentAssistantId, "流式响应意外中断，请重试"),
        );
      }
    } catch (error) {
      if (controller.signal.aborted) {
        return true;
      }
      flushStreamBatch();
      if (activeIdRef.current === conversationId) {
        setMessages(current =>
          failPendingTurn(
            current,
            currentAssistantId,
            error instanceof Error ? error.message : "发送失败",
          ),
        );
      }
    } finally {
      if (streamAbortRef.current === controller) {
        streamAbortRef.current = null;
      }
      if (activeAssistantIdRef.current === currentAssistantId) {
        activeAssistantIdRef.current = null;
      }
      if (streamAbortRef.current === null) {
        sendingRef.current = false;
        if (activeIdRef.current === conversationId) setSending(false);
      }
    }
    return true;
  }

  function cancelStream() {
    flushStreamBatch();
    const targetAssistantId = activeAssistantIdRef.current;
    const pendingRegenerate = pendingRegenerateRef.current;
    pendingRegenerateRef.current = null;
    if (streamAbortRef.current) {
      streamAbortRef.current.abort();
      streamAbortRef.current = null;
    }
    activeAssistantIdRef.current = null;
    sendingRef.current = false;
    setSending(false);
    if (
      pendingRegenerate &&
      !pendingRegenerate.confirmed &&
      activeIdRef.current === pendingRegenerate.conversationId
    ) {
      setMessages(pendingRegenerate.snapshot);
      return;
    }
    if (targetAssistantId) {
      setMessages(current => cancelPendingTurn(current, targetAssistantId));
    }
  }

  async function regenerateMessage(assistantMessageId: string) {
    const conversationId = activeIdRef.current;
    if (!conversationId || sending || sendingRef.current) return;

    const currentMessages = messagesRef.current;
    const targetIndex = currentMessages.findIndex(item => item.id === assistantMessageId);
    if (targetIndex === -1) return;
    const target = currentMessages[targetIndex];

    // If this turn never persisted to the backend (e.g., network failure before turn_started),
    // drop the failed optimistic turn and re-send the preceding user question cleanly.
    if (target.optimistic) {
      const userIndex = [...currentMessages.slice(0, targetIndex)]
        .map((item, idx) => ({ item, idx }))
        .reverse()
        .find(entry => entry.item.role === "user")?.idx;
      if (userIndex === undefined) return;
      const question = currentMessages[userIndex].content;
      const trimmed = currentMessages.slice(0, userIndex);
      await sendQuestion(question, trimmed);
      return;
    }

    const snapshot = currentMessages;
    const regenState = {
      conversationId,
      assistantMessageId,
      snapshot,
      confirmed: false,
    };
    const markConfirmed = () => {
      regenState.confirmed = true;
    };

    sendingRef.current = true;
    setSending(true);
    pendingRegenerateRef.current = regenState;
    setMessages(current => prepareRegenerateTurn(current, assistantMessageId));

    const controller = new AbortController();
    streamAbortRef.current = controller;
    activeAssistantIdRef.current = assistantMessageId;
    const requestTenantId = activeTenantIdRef.current;
    const requestAgentId = activeAgentIdRef.current;
    let settled = false;

    try {
      const response = await fetch(
        `/api/conversations/${conversationId}/messages/${encodeURIComponent(assistantMessageId)}/regenerate`,
        {
          method: "POST",
          headers: buildChatRequestHeaders(
            requestTenantId ? { "X-Tenant-Id": requestTenantId } : undefined,
          ),
          body: JSON.stringify(
            buildChatRequestBody({
              thinking: thinkingEnabled,
              agent_id: requestAgentId || undefined,
            }),
          ),
          signal: controller.signal,
        },
      );

      if (response.status === 401) {
        window.location.assign("/login");
        throw new Error("请先登录");
      }

      await readChatStream(response, {
        onTurnStarted: event => {
          markConfirmed();
          flushStreamBatch();
          promoteConversation(event.conversation);
        },
        onStatus: event => {
          markConfirmed();
          if (activeIdRef.current === conversationId && event.message) {
            flushStreamBatch();
            setMessages(current =>
              applyStreamStatus(current, assistantMessageId, event.message),
            );
          }
        },
        onThinkingDelta: event => {
          markConfirmed();
          if (activeIdRef.current === conversationId && event.delta) {
            enqueueStreamBatch(conversationId, assistantMessageId, {
              thinking: { round: event.round ?? 1, delta: event.delta },
            });
          }
        },
        onToolStart: event => {
          markConfirmed();
          if (activeIdRef.current === conversationId) {
            flushStreamBatch();
            setMessages(current =>
              applyStreamToolStart(current, assistantMessageId, event),
            );
          }
        },
        onToolEnd: event => {
          markConfirmed();
          if (activeIdRef.current === conversationId) {
            flushStreamBatch();
            setMessages(current =>
              applyStreamToolEnd(current, assistantMessageId, event.invocation, event.round),
            );
          }
        },
        onStep: event => {
          markConfirmed();
          if (activeIdRef.current === conversationId) {
            flushStreamBatch();
            setMessages(current =>
              appendStreamStep(current, assistantMessageId, event.step),
            );
          }
        },
        onDelta: delta => {
          markConfirmed();
          if (activeIdRef.current === conversationId) {
            enqueueStreamBatch(conversationId, assistantMessageId, { delta });
          }
        },
        onClearDelta: () => {
          if (activeIdRef.current === conversationId) {
            clearPendingStreamDelta();
            setMessages(current =>
              clearStreamDelta(current, assistantMessageId),
            );
          }
        },
        onDone: event => {
          markConfirmed();
          flushStreamBatch();
          settled = true;
          promoteConversation(event.conversation);
          if (activeIdRef.current === conversationId) {
            setMessages(current =>
              replaceAssistantMessage(current, assistantMessageId, event.assistant_message),
            );
          }
          refreshPendingApprovals(requestTenantId);
        },
        onError: event => {
          flushStreamBatch();
          settled = true;
          if (event.conversation) promoteConversation(event.conversation);
          if (activeIdRef.current === conversationId) {
            if (event.assistant_message) {
              markConfirmed();
              setMessages(current =>
                replaceAssistantMessage(current, assistantMessageId, event.assistant_message!),
              );
            } else if (!regenState.confirmed) {
              setMessages(snapshot);
              setNotice(event.error || "重新生成失败，请稍后重试", "error");
            } else {
              setMessages(current =>
                failPendingTurn(
                  current,
                  assistantMessageId,
                  event.error || "重新生成失败，请稍后重试",
                ),
              );
            }
          }
        },
      });

      if (!settled && activeIdRef.current === conversationId && !controller.signal.aborted) {
        flushStreamBatch();
        if (!regenState.confirmed) {
          setMessages(snapshot);
          setNotice("流式响应意外中断，请重试", "error");
        } else {
          setMessages(current =>
            failPendingTurn(current, assistantMessageId, "流式响应意外中断，请重试"),
          );
        }
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      flushStreamBatch();
      if (activeIdRef.current === conversationId) {
        const message = error instanceof Error ? error.message : "重新生成失败";
        if (!regenState.confirmed) {
          setMessages(snapshot);
          setNotice(message, "error");
        } else {
          setMessages(current => failPendingTurn(current, assistantMessageId, message));
        }
      }
    } finally {
      if (pendingRegenerateRef.current === regenState) {
        pendingRegenerateRef.current = null;
      }
      if (streamAbortRef.current === controller) {
        streamAbortRef.current = null;
      }
      if (activeAssistantIdRef.current === assistantMessageId) {
        activeAssistantIdRef.current = null;
      }
      if (streamAbortRef.current === null) {
        sendingRef.current = false;
        if (activeIdRef.current === conversationId) setSending(false);
      }
    }
  }

  async function deleteConversation(id: string) {
    if (deletingConversationId) return;
    setDeletingConversationId(id);
    try {
      await jsonRequest(`/api/conversations/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });

      const remaining = conversationsRef.current.filter(item => item.id !== id);
      setConversations(prev => prev.filter(item => item.id !== id));

      if (activeIdRef.current === id) {
        draftGenerationRef.current += 1;
        abortActiveStream();
        if (remaining[0]) {
          await openConversation(remaining[0].id);
        } else {
          startNewChat();
        }
      }
      setNotice("已删除会话", "info");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法删除会话", "error");
    } finally {
      setDeletingConversationId(null);
    }
  }

  async function forkConversation(upToMessageId?: string) {
    const conversationId = activeIdRef.current;
    if (!conversationId || sending || sendingRef.current || forkingMessageId) return;
    setForkingMessageId(upToMessageId ?? "__conversation__");
    try {
      const forked = await jsonRequest<ConversationDetail>(
        `/api/conversations/${encodeURIComponent(conversationId)}/fork`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(
            upToMessageId ? { up_to_message_id: upToMessageId } : {},
          ),
        },
      );
      const summary: ConversationListItem = {
        id: forked.id,
        title: forked.title,
        created_at: forked.created_at,
        updated_at: forked.updated_at,
      };
      setConversations(current => [summary, ...current.filter(item => item.id !== summary.id)]);
      activate(forked.id);
      setMessages(forked.messages);
      setSelectedDocumentIds(forked.selected_document_ids);
      setSelectedKnowledgeBaseIds(forked.knowledge_base_ids ?? []);
      switchView("chat");
      setNotice(`已从当前记录切出新会话「${forked.title}」`);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法切出新会话");
    } finally {
      setForkingMessageId(null);
    }
  }

  async function saveFilter(ids: string[]) {
    const conversationId = activeIdRef.current;
    if (!conversationId) {
      setSelectedDocumentIds(ids);
      return;
    }
    const seq = ++docFilterSeqRef.current;
    const previous = selectedDocumentIds;
    setSelectedDocumentIds(ids);
    setFilterSaving(true);
    try {
      const result = await jsonRequest<ConversationDetail>(
        `/api/conversations/${encodeURIComponent(conversationId)}`,
        {
          method: "PATCH",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ document_ids: ids }),
        },
      );
      if (activeIdRef.current === conversationId && docFilterSeqRef.current === seq) {
        setSelectedDocumentIds(result.selected_document_ids);
      }
    } catch (error) {
      if (activeIdRef.current === conversationId && docFilterSeqRef.current === seq) {
        setSelectedDocumentIds(previous);
        setNotice(error instanceof Error ? error.message : "无法保存文档范围", "error");
      }
    } finally {
      if (activeIdRef.current === conversationId && docFilterSeqRef.current === seq) {
        setFilterSaving(false);
      }
    }
  }

  async function saveKnowledgeBaseFilter(ids: string[]) {
    const conversationId = activeIdRef.current;
    if (!conversationId) {
      setSelectedKnowledgeBaseIds(ids);
      return;
    }
    const seq = ++kbFilterSeqRef.current;
    const previous = selectedKnowledgeBaseIds;
    setSelectedKnowledgeBaseIds(ids);
    setKnowledgeBaseSaving(true);
    try {
      const result = await jsonRequest<ConversationDetail>(
        `/api/conversations/${encodeURIComponent(conversationId)}`,
        {
          method: "PATCH",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ knowledge_base_ids: ids }),
        },
      );
      if (activeIdRef.current === conversationId && kbFilterSeqRef.current === seq) {
        setSelectedKnowledgeBaseIds(result.knowledge_base_ids ?? []);
      }
    } catch (error) {
      if (activeIdRef.current === conversationId && kbFilterSeqRef.current === seq) {
        setSelectedKnowledgeBaseIds(previous);
        setNotice(error instanceof Error ? error.message : "无法保存知识库权限", "error");
      }
    } finally {
      if (activeIdRef.current === conversationId && kbFilterSeqRef.current === seq) {
        setKnowledgeBaseSaving(false);
      }
    }
  }

  async function upload(
    uploads: UploadCandidate[],
    knowledgeBaseId?: string,
    warnings: string[] = [],
    access?: { visibility: VisibilityLevel; allowedDepartmentIds: string[] },
  ) {
    if (!uploads.length) return;
    setUploading(true);
    const warningsSuffix = warnings.length ? `；${warnings.join("；")}` : "";
    let indexed = 0;
    let succeeded = 0;
    const failures: string[] = [];
    const headers = getTenantHeaders();

    try {
      for (const [index, item] of uploads.entries()) {
        const label = item.relativePath || item.file.name;
        if (mountedRef.current) {
          setNotice(
            (uploads.length > 1
              ? `正在解析 ${label}（${index + 1}/${uploads.length}）…`
              : `正在解析 ${label}…`) + warningsSuffix,
            "info",
          );
        }
        try {
          const form = new FormData();
          form.append("file", item.file, item.file.name);
          form.append("relative_path", item.relativePath || item.file.name);
          if (knowledgeBaseId) form.append("knowledge_base_id", knowledgeBaseId);
          if (access?.visibility) {
            form.append("visibility", access.visibility);
          }
          if (access?.visibility === "department" && access.allowedDepartmentIds.length > 0) {
            form.append("allowed_department_ids", access.allowedDepartmentIds.join(","));
          }
          const result = await jsonRequest<{ indexed_chunks: number }>("/api/documents/upload", {
            method: "POST",
            headers: Object.keys(headers).length ? headers : undefined,
            body: form,
          });
          indexed += result.indexed_chunks;
          succeeded += 1;
        } catch (error) {
          const reason = error instanceof Error ? error.message : "上传失败";
          failures.push(`${label}（${reason}）`);
          if (reason === "请先登录") {
            break;
          }
        }
      }

      if (mountedRef.current) {
        if (failures.length) {
          const preview = failures.slice(0, 3).join("、");
          const more = failures.length > 3 ? ` 等 ${failures.length} 个` : "";
          setNotice(
            `上传完成：成功 ${succeeded} 个（索引 ${indexed} 个分块），失败 ${failures.length} 个：${preview}${more}${warningsSuffix}`,
            "error",
          );
        } else {
          setNotice(
            (uploads.length > 1
              ? `已完成 ${succeeded} 个文件，共索引 ${indexed} 个内容分块`
              : `已完成解析并索引 ${indexed} 个内容分块`) + warningsSuffix,
            "info",
          );
        }
      }
    } finally {
      // Reload even after a partial failure so successful files still appear.
      await Promise.all([loadDocuments(), loadKnowledgeBases()]).catch(() => undefined);
      if (mountedRef.current) setUploading(false);
    }
  }

  async function createKnowledgeBase(name: string) {
    try {
      const created = await jsonRequest<KnowledgeBaseRecord>("/api/knowledge-bases", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name }),
      });
      await loadKnowledgeBases();
      setNotice(`已创建知识库「${created.name}」`, "info");
      return created;
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法创建知识库", "error");
      return null;
    }
  }

  async function moveDocument(documentId: string, knowledgeBaseId: string) {
    const existing = documents.find(item => item.document_id === documentId);
    if (!existing || existing.knowledge_base_id === knowledgeBaseId) return;
    if (movingDocumentIdsRef.current.has(documentId)) return;
    movingDocumentIdsRef.current.add(documentId);
    setMovingDocumentIds(Array.from(movingDocumentIdsRef.current));
    try {
      await jsonRequest<DocumentRecord>(`/api/documents/${encodeURIComponent(documentId)}`, {
        method: "PATCH",
        headers: { "content-type": "application/json", ...getTenantHeaders() },
        body: JSON.stringify({ knowledge_base_id: knowledgeBaseId }),
      });
      await Promise.all([loadDocuments(), loadKnowledgeBases()]);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法移动资料", "error");
    } finally {
      movingDocumentIdsRef.current.delete(documentId);
      if (mountedRef.current) {
        setMovingDocumentIds(Array.from(movingDocumentIdsRef.current));
      }
    }
  }

  async function updateDocumentAccess(
    documentId: string,
    visibility: VisibilityLevel,
    allowedDepartmentIds: string[],
  ) {
    if (updatingAccessIdsRef.current.has(documentId)) return;
    updatingAccessIdsRef.current.add(documentId);
    setUpdatingAccessIds(Array.from(updatingAccessIdsRef.current));
    const normalizedDeptIds = visibility === "department" ? allowedDepartmentIds : [];
    try {
      const updated = await jsonRequest<DocumentRecord>(
        `/api/documents/${encodeURIComponent(documentId)}`,
        {
          method: "PATCH",
          headers: { "content-type": "application/json", ...getTenantHeaders() },
          body: JSON.stringify({
            visibility,
            allowed_department_ids: normalizedDeptIds,
          }),
        },
      );
      if (mountedRef.current) {
        setDocuments(prev =>
          prev.map(item =>
            item.document_id === documentId
              ? {
                  ...item,
                  ...updated,
                  visibility: updated?.visibility ?? visibility,
                  allowed_department_ids: updated?.allowed_department_ids ?? normalizedDeptIds,
                }
              : item,
          ),
        );
      }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法更新文档可见权限", "error");
    } finally {
      updatingAccessIdsRef.current.delete(documentId);
      if (mountedRef.current) {
        setUpdatingAccessIds(Array.from(updatingAccessIdsRef.current));
      }
    }
  }

  async function openDocument(id: string, options?: { isInitial?: boolean }) {
    if (options?.isInitial && userNavigatedRef.current) return;
    if (!options?.isInitial) {
      userNavigatedRef.current = true;
    }
    const seq = ++openDocSeqRef.current;
    openDocAbortRef.current?.abort();
    const controller = new AbortController();
    openDocAbortRef.current = controller;
    setDetail(current => (current?.document_id === id ? current : null));
    dispatch(setWorkspaceLoadingDetail({ loading: true, detailId: id }));
    setView("detail");
    dispatch(setWorkspaceActiveView("detail"));
    syncUrl("detail", id);
    try {
      const headers = getTenantHeaders();
      const loaded = await jsonRequest<DocumentDetail>(
        `/api/documents/${encodeURIComponent(id)}`,
        {
          signal: controller.signal,
          headers: Object.keys(headers).length ? headers : undefined,
        },
      );
      if (
        !mountedRef.current ||
        controller.signal.aborted ||
        openDocSeqRef.current !== seq ||
        (options?.isInitial && userNavigatedRef.current)
      ) {
        return;
      }
      setDetail(loaded);
    } catch (error) {
      if (
        ((error instanceof DOMException || error instanceof Error) && error.name === "AbortError") ||
        controller.signal.aborted ||
        openDocSeqRef.current !== seq ||
        (options?.isInitial && userNavigatedRef.current)
      ) {
        return;
      }
      if (!mountedRef.current) return;
      setNotice(error instanceof Error ? error.message : "无法读取文档", "error");
      setView("documents");
      dispatch(setWorkspaceActiveView("documents"));
      syncUrl("documents");
    } finally {
      if (openDocAbortRef.current === controller) {
        openDocAbortRef.current = null;
      }
      if (mountedRef.current && openDocSeqRef.current === seq) {
        dispatch(setWorkspaceLoadingDetail({ loading: false, detailId: id }));
      }
    }
  }

  const isSingleScreenView = view === "chat" || view === "documents" || view === "detail";
  const detailKnowledgeBaseName = detail
    ? documents.find(doc => doc.document_id === detail.document_id)?.knowledge_base_name ?? null
    : null;
  const globalRefreshing =
    tenantStatus === "switching" ||
    loadingDetail ||
    (loadingDocuments && documents.length > 0);

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-[#f2f7f5] text-[#162422] lg:block">
      <ChatSidebar
        conversations={conversations}
        activeId={activeId}
        view={view}
        loadingConversations={loadingConversations}
        deletingId={deletingConversationId}
        user={currentUser.email || currentUser.displayName ? currentUser : null}
        tenantHeader={
          tenants.length > 0 ? (
            <TenantSwitcher
              tenants={tenants}
              activeTenantId={activeTenantId}
              usage={tenantUsage}
              switching={tenantStatus === "switching"}
              onSwitchTenant={id => void handleSwitchTenant(id)}
              className="p-2.5"
            />
          ) : platformSupported && (tenantStatus === "idle" || tenantStatus === "loading") ? (
            <TenantSwitcherSkeleton className="p-2.5" />
          ) : undefined
        }
        onNew={startNewChat}
        onSelect={id => void openConversation(id)}
        onDelete={id => void deleteConversation(id)}
        onView={next => switchView(next)}
      />
      <main className="flex min-h-0 flex-1 flex-col lg:h-full lg:p-2 lg:pl-[236px]">
        <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden bg-white lg:rounded-2xl lg:border lg:border-[#dfeae6]">
          <TopProgressBar active={globalRefreshing} />
          <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[#ebf2ef] px-4 lg:hidden">
            <span className="text-xs font-medium text-[#5b6e6a]">最近对话</span>
            <div className="flex items-center gap-1.5">
              {isHydrated ? (
                <Select
                  value={activeId ?? ""}
                  disabled={!conversations.length}
                  onValueChange={next => next && void openConversation(next)}
                >
                  <SelectTrigger
                    aria-label="选择历史聊天"
                    className="h-8 w-44 bg-[#f6faf8] px-2.5 text-xs"
                  >
                    <SelectValue placeholder="选择历史聊天" />
                  </SelectTrigger>
                  <SelectContent>
                    {conversations.map(item => (
                      <SelectItem key={item.id} value={item.id}>
                        {item.title}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <div className="h-8 w-44 rounded-lg border border-[#d7e5e0] bg-[#f6faf8]" />
              )}
              {activeId && (
                <button
                  type="button"
                  disabled={deletingConversationId !== null}
                  onClick={() => {
                    if (window.confirm("确定删除当前对话吗？此操作无法撤销。")) {
                      void deleteConversation(activeId);
                    }
                  }}
                  aria-label="删除当前对话"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[#d7e5e0] bg-[#f6faf8] text-[#5b6e6a] transition-colors hover:border-[#f0cfd1] hover:bg-[#fdf2f2] hover:text-[#c4363c] disabled:opacity-40"
                >
                  <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
                </button>
              )}
            </div>
          </header>

          {isSingleScreenView ? (
            <div
              className={
                view === "detail"
                  ? "flex min-h-0 w-full flex-1 flex-col overflow-hidden"
                  : "mx-auto flex min-h-0 w-full max-w-6xl flex-1 flex-col overflow-hidden px-5 py-5 sm:px-8 sm:py-6"
              }
            >
              {notice && (
                <div
                  role={notice.tone === "error" ? "alert" : "status"}
                  className={`mb-4 flex shrink-0 items-center justify-between gap-3 rounded-xl border px-4 py-2.5 text-sm ${
                    notice.tone === "error"
                      ? "border-[#f0cfd1] bg-[#fdf2f2] text-[#c4363c]"
                      : "border-[#c6e3dc] bg-[#edf7f4] text-[#14554d]"
                  }`}
                >
                  <span>{notice.message}</span>
                  <button
                    type="button"
                    onClick={() => setNotice(null)}
                    aria-label="关闭"
                    className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md ${
                      notice.tone === "error"
                        ? "text-[#c4363c]/70 hover:bg-[#fae2e3] hover:text-[#c4363c]"
                        : "text-[#14554d]/70 hover:bg-[#dceee9] hover:text-[#14554d]"
                    }`}
                  >
                    ×
                  </button>
                </div>
              )}

              {view === "chat" && pendingApprovals.length > 0 && (
                <div className="mb-3 shrink-0 space-y-2">
                  {pendingApprovals.map(approval => (
                    <ApprovalCard
                      key={approval.id}
                      approval={approval}
                      onApprove={(id, note) => handleApprovalDecision(id, "approve", note)}
                      onReject={(id, note) => handleApprovalDecision(id, "reject", note)}
                    />
                  ))}
                </div>
              )}
              {view === "chat" && (
                <ChatPanel
                  messages={messages}
                  sending={sending}
                  loadingConversation={loadingConversation}
                  forkingMessageId={forkingMessageId}
                  activeConversationId={activeId}
                  draftResetKey={draftResetKey}
                  documents={documents}
                  selectedDocumentIds={selectedDocumentIds}
                  filterSaving={filterSaving}
                  onSendText={question => sendQuestion(question)}
                  onCancel={cancelStream}
                  onRegenerate={messageId => void regenerateMessage(messageId)}
                  onRetry={messageId => void regenerateMessage(messageId)}
                  onFork={upToMessageId => void forkConversation(upToMessageId)}
                  onFilter={ids => void saveFilter(ids)}
                  knowledgeBases={knowledgeBases}
                  selectedKnowledgeBaseIds={selectedKnowledgeBaseIds}
                  knowledgeBaseSaving={knowledgeBaseSaving}
                  onKnowledgeBaseFilter={ids => void saveKnowledgeBaseFilter(ids)}
                  agents={tenantAgents}
                  activeAgentId={activeAgentId}
                  loadingAgents={loadingAgents}
                  onSelectAgent={id => dispatch(setActiveAgentId(id))}
                  thinkingEnabled={thinkingEnabled}
                  onToggleThinking={() => setThinkingEnabled(current => !current)}
                />
              )}
              {view === "documents" && (
                <DocumentsView
                  documents={documents}
                  knowledgeBases={knowledgeBases}
                  departments={tenants.find(t => t.id === activeTenantId)?.departments ?? []}
                  loading={loadingDocuments}
                  uploading={uploading}
                  movingDocumentIds={movingDocumentIds}
                  updatingAccessIds={updatingAccessIds}
                  onUpload={upload}
                  onOpen={id => void openDocument(id)}
                  onCreateKnowledgeBase={createKnowledgeBase}
                  onMoveDocument={moveDocument}
                  onUpdateAccess={updateDocumentAccess}
                  onNotice={setNotice}
                />
              )}
              {view === "detail" && (
                <DocumentDetailView
                  detail={detail}
                  loading={loadingDetail && !detail}
                  knowledgeBaseName={detailKnowledgeBaseName}
                  onBack={() => switchView("documents")}
                  onAskInChat={docId => {
                    setSelectedDocumentIds([docId]);
                    switchView("chat");
                  }}
                />
              )}
            </div>
          ) : (
            <div className="min-h-0 flex-1 overflow-y-auto">
              <div className="mx-auto w-full max-w-6xl px-5 py-6 sm:px-8 sm:py-8">
                {notice && (
                  <div
                    role={notice.tone === "error" ? "alert" : "status"}
                    className={`mb-5 flex items-center justify-between gap-3 rounded-xl border px-4 py-2.5 text-sm ${
                      notice.tone === "error"
                        ? "border-[#f0cfd1] bg-[#fdf2f2] text-[#c4363c]"
                        : "border-[#c6e3dc] bg-[#edf7f4] text-[#14554d]"
                    }`}
                  >
                    <span>{notice.message}</span>
                    <button
                      type="button"
                      onClick={() => setNotice(null)}
                      aria-label="关闭"
                      className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md ${
                        notice.tone === "error"
                          ? "text-[#c4363c]/70 hover:bg-[#fae2e3] hover:text-[#c4363c]"
                          : "text-[#14554d]/70 hover:bg-[#dceee9] hover:text-[#14554d]"
                      }`}
                    >
                      ×
                    </button>
                  </div>
                )}

                {view === "agents" && (
                  <AgentsHubView tenantId={activeTenantId || "default"} />
                )}
                {view === "business" && (
                  <BusinessDataView tenantId={activeTenantId || "default"} />
                )}
                {view === "eval" && (
                  <EvalLabView tenantId={activeTenantId || "default"} />
                )}
                {view === "models" && <ModelsView onNotice={setNotice} />}
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}

const DEFAULT_DOCUMENT_PAGE_SIZE = 8;
const DOCUMENT_TABLE_HEADER_HEIGHT = 38;
const DOCUMENT_TABLE_ROW_HEIGHT = 53;

function computeDocumentPageSize(containerHeight: number): number {
  if (containerHeight <= DOCUMENT_TABLE_HEADER_HEIGHT) return DEFAULT_DOCUMENT_PAGE_SIZE;
  return Math.max(
    1,
    Math.floor((containerHeight - DOCUMENT_TABLE_HEADER_HEIGHT) / DOCUMENT_TABLE_ROW_HEIGHT),
  );
}

function buildPaginationItems(currentPage: number, totalPages: number): Array<number | "ellipsis"> {
  if (totalPages <= 7) {
    return Array.from({ length: totalPages }, (_, index) => index + 1);
  }
  const items: Array<number | "ellipsis"> = [1];
  const start = Math.max(2, currentPage - 1);
  const end = Math.min(totalPages - 1, currentPage + 1);
  if (start > 2) items.push("ellipsis");
  for (let page = start; page <= end; page += 1) {
    items.push(page);
  }
  if (end < totalPages - 1) items.push("ellipsis");
  items.push(totalPages);
  return items;
}

function DocumentsView({
  documents,
  knowledgeBases,
  departments = [],
  loading = false,
  uploading,
  movingDocumentIds,
  updatingAccessIds = [],
  onUpload,
  onOpen,
  onCreateKnowledgeBase,
  onMoveDocument,
  onUpdateAccess,
  onNotice,
}: {
  documents: DocumentRecord[];
  knowledgeBases: KnowledgeBaseRecord[];
  departments?: TenantDepartment[];
  loading?: boolean;
  uploading: boolean;
  movingDocumentIds: string[];
  updatingAccessIds?: string[];
  onUpload: (
    uploads: UploadCandidate[],
    knowledgeBaseId?: string,
    warnings?: string[],
    access?: { visibility: VisibilityLevel; allowedDepartmentIds: string[] },
  ) => void;
  onOpen: (id: string) => void;
  onCreateKnowledgeBase: (name: string) => Promise<KnowledgeBaseRecord | null>;
  onMoveDocument: (documentId: string, knowledgeBaseId: string) => void;
  onUpdateAccess?: (
    documentId: string,
    visibility: VisibilityLevel,
    allowedDepartmentIds: string[],
  ) => void;
  onNotice: (message: string | null, tone?: "info" | "error") => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const tableContainerRef = useRef<HTMLDivElement>(null);
  const dragDepth = useRef(0);
  const [dragging, setDragging] = useState(false);
  const [filter, setFilter] = useState<string>("all");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(DEFAULT_DOCUMENT_PAGE_SIZE);
  const [target, setTarget] = useState<string>("");
  const [uploadVisibility, setUploadVisibility] = useState<VisibilityLevel>("private");
  const [uploadDepartmentId, setUploadDepartmentId] = useState<string>("");
  const [creating, setCreating] = useState(false);
  const [creatingSubmitting, setCreatingSubmitting] = useState(false);
  const [name, setName] = useState("");
  const effectiveTarget = target || knowledgeBases[0]?.id || "";
  const effectiveUploadDepartmentId = departments.some(dept => dept.id === uploadDepartmentId)
    ? uploadDepartmentId
    : departments[0]?.id || "";
  const visible =
    filter === "all"
      ? documents
      : documents.filter(document => document.knowledge_base_id === filter);
  const hasVisibleDocuments = visible.length > 0;
  const totalPages = Math.max(1, Math.ceil(visible.length / pageSize));
  const currentPage = Math.min(page, totalPages);
  const startIndex = (currentPage - 1) * pageSize;
  const pagedDocuments = visible.slice(startIndex, startIndex + pageSize);
  const paginationItems = buildPaginationItems(currentPage, totalPages);

  // Fit as many rows as the remaining table height allows so the table fills
  // the single screen cleanly without creating a vertical scrollbar.
  useEffect(() => {
    if (!hasVisibleDocuments) return;
    const container = tableContainerRef.current;
    if (!container) return;

    const updateFitSize = () => {
      const height = container.clientHeight;
      if (height <= DOCUMENT_TABLE_HEADER_HEIGHT) return;
      const next = computeDocumentPageSize(height);
      setPageSize(current => (current === next ? current : next));
    };

    updateFitSize();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(updateFitSize);
    observer.observe(container);
    return () => observer.disconnect();
  }, [hasVisibleDocuments]);

  // Stop the browser from navigating to a file dropped outside the zone.
  useEffect(() => {
    if (!dragging) return;
    const block = (event: DragEvent) => event.preventDefault();
    window.addEventListener("dragover", block);
    window.addEventListener("drop", block);
    return () => {
      window.removeEventListener("dragover", block);
      window.removeEventListener("drop", block);
    };
  }, [dragging]);

  function queue(candidates: UploadCandidate[]) {
    if (!candidates.length || uploading) return;
    const { accepted, skipped } = filterUploadCandidates(candidates);
    const warnings: string[] = [];
    if (skipped.length) {
      warnings.push(
        `已跳过 ${skipped.length} 个不支持的文件（仅支持 PDF、TXT、Markdown）：${skipped
          .slice(0, 5)
          .map(candidate => candidate.relativePath)
          .join("、")}${skipped.length > 5 ? " 等" : ""}`,
      );
    }
    const batch = accepted.slice(0, MAX_BATCH_FILES);
    if (accepted.length > MAX_BATCH_FILES) {
      warnings.push(`一次最多上传 ${MAX_BATCH_FILES} 个文件，本次先处理前 ${MAX_BATCH_FILES} 个`);
    }
    if (batch.length) {
      const allowedDepartmentIds =
        uploadVisibility === "department" && effectiveUploadDepartmentId
          ? [effectiveUploadDepartmentId]
          : [];
      onUpload(batch, effectiveTarget, warnings, {
        visibility: uploadVisibility,
        allowedDepartmentIds,
      });
    } else if (warnings.length) {
      onNotice(warnings.join("；"), "info");
    }
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || creatingSubmitting) return;
    setCreatingSubmitting(true);
    try {
      const created = await onCreateKnowledgeBase(name.trim());
      if (created) {
        setTarget(created.id);
        setName("");
        setCreating(false);
      }
    } finally {
      setCreatingSubmitting(false);
    }
  }

  const targetBaseName =
    knowledgeBases.find(base => base.id === effectiveTarget)?.name || "所选知识库";

  return (
    <div
      className="flex h-full min-h-0 flex-1 flex-col overflow-hidden"
      onDragEnter={event => {
        if (!Array.from(event.dataTransfer?.types ?? []).includes("Files")) return;
        event.preventDefault();
        dragDepth.current += 1;
        setDragging(true);
      }}
      onDragOver={event => {
        if (!Array.from(event.dataTransfer?.types ?? []).includes("Files")) return;
        event.preventDefault();
      }}
      onDragLeave={() => {
        if (!dragDepth.current) return;
        dragDepth.current = Math.max(0, dragDepth.current - 1);
        if (!dragDepth.current) setDragging(false);
      }}
      onDrop={event => {
        if (!Array.from(event.dataTransfer?.types ?? []).includes("Files")) return;
        event.preventDefault();
        dragDepth.current = 0;
        setDragging(false);
        if (uploading) return;
        void candidatesFromDataTransfer(event.dataTransfer).then(queue);
      }}
    >
      <div className="flex shrink-0 flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">我的文档</h1>
          <p className="mt-1 text-sm text-[#5b6e6a]">
            资料按知识库归档，聊天时仅访问你授权的知识库。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={effectiveTarget || undefined}
            disabled={!knowledgeBases.length}
            onValueChange={next => setTarget(next)}
          >
            <SelectTrigger aria-label="上传到知识库" className="w-40">
              <SelectValue placeholder="选择知识库" />
            </SelectTrigger>
            <SelectContent>
              {knowledgeBases.map(base => (
                <SelectItem key={base.id} value={base.id}>
                  {base.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={uploadVisibility}
            onValueChange={next => setUploadVisibility(next as VisibilityLevel)}
          >
            <SelectTrigger aria-label="默认上传权限" size="sm" className="w-32">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="private">私有</SelectItem>
              <SelectItem value="tenant">租户可见</SelectItem>
              <SelectItem value="department">仅指定部门</SelectItem>
            </SelectContent>
          </Select>
          {uploadVisibility === "department" && departments.length > 0 ? (
            <Select
              value={effectiveUploadDepartmentId || undefined}
              onValueChange={next => setUploadDepartmentId(next)}
            >
              <SelectTrigger aria-label="默认可见部门" size="sm" className="w-32">
                <SelectValue placeholder="选择部门" />
              </SelectTrigger>
              <SelectContent>
                {departments.map(dept => (
                  <SelectItem key={dept.id} value={dept.id}>
                    {dept.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : null}
          <Button
            disabled={uploading || !effectiveTarget}
            onClick={() => input.current?.click()}
          >
            {uploading ? "解析中…" : "上传资料"}
          </Button>
          <Button
            variant="outline"
            disabled={uploading || !effectiveTarget}
            onClick={() => folderInput.current?.click()}
          >
            上传文件夹
          </Button>
          <Button variant="outline" onClick={() => setCreating(value => !value)}>
            {creating ? "取消" : "新建知识库"}
          </Button>
          <input
            ref={input}
            className="hidden"
            type="file"
            multiple
            accept=".pdf,.txt,.md"
            onChange={event => {
              queue(candidatesFromFileList(event.target.files || []));
              event.target.value = "";
            }}
          />
          <input
            ref={folderInput}
            className="hidden"
            type="file"
            multiple
            accept=".pdf,.txt,.md"
            {...{ webkitdirectory: "", directory: "" }}
            onChange={event => {
              queue(candidatesFromFileList(event.target.files || []));
              event.target.value = "";
            }}
          />
        </div>
      </div>

      {creating && (
        <form
          onSubmit={create}
          onKeyDown={event => {
            if (event.key === "Escape" && !creatingSubmitting) {
              setCreating(false);
            }
          }}
          className="mt-4 flex shrink-0 gap-2 rounded-xl border border-[#dfeae6] bg-[#f6faf8] p-3"
        >
          <Input
            value={name}
            disabled={creatingSubmitting}
            aria-label="知识库名称"
            onChange={event => setName(event.target.value)}
            placeholder="知识库名称，例如「产品资料」"
            maxLength={60}
          />
          <Button type="submit" disabled={creatingSubmitting || !name.trim()}>
            {creatingSubmitting ? "创建中…" : "创建"}
          </Button>
        </form>
      )}

      <div
        role="button"
        tabIndex={0}
        aria-label="拖拽或点击上传资料"
        aria-disabled={uploading || !effectiveTarget}
        onClick={() => !uploading && effectiveTarget && input.current?.click()}
        onKeyDown={event => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            if (!uploading && effectiveTarget) {
              input.current?.click();
            }
          }
        }}
        className={`mt-4 shrink-0 cursor-pointer rounded-xl border border-dashed px-5 py-4 text-center transition-colors ${
          dragging
            ? "border-[#187a6e] bg-[#e6f4f1]"
            : "border-[#c7ddd7] bg-[#f6faf8] hover:border-[#187a6e] hover:bg-[#ecf6f3]"
        } ${uploading ? "cursor-progress opacity-70" : ""}`}
      >
        <p className="text-sm font-medium text-[#162422]">
          {uploading
            ? "正在解析资料…"
            : dragging
              ? "松开即可上传文件或文件夹"
              : "把文件或文件夹拖到这里上传"}
        </p>
        <p className="mt-1 text-xs text-[#5b6e6a]">
          支持 PDF、TXT、Markdown，文件夹会递归展开（自动跳过隐藏目录和 node_modules）
          {effectiveTarget ? `，归档到「${targetBaseName}」` : ""}。
        </p>
      </div>

      <div className="mt-4 flex shrink-0 flex-wrap gap-2">
        <button
          type="button"
          onClick={() => {
            setFilter("all");
            setPage(1);
          }}
          className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
            filter === "all"
              ? "border-[#187a6e] bg-[#187a6e] text-white"
              : "border-[#dfeae6] bg-white text-[#526662] hover:bg-[#f2f7f5] hover:text-[#162422]"
          }`}
        >
          全部 <span className="tabular-nums opacity-75">{documents.length}</span>
        </button>
        {knowledgeBases.map(base => (
          <button
            key={base.id}
            type="button"
            onClick={() => {
              setFilter(base.id);
              setPage(1);
            }}
            className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
              filter === base.id
                ? "border-[#187a6e] bg-[#187a6e] text-white"
                : "border-[#dfeae6] bg-white text-[#526662] hover:bg-[#f2f7f5] hover:text-[#162422]"
            }`}
          >
            {base.name} <span className="tabular-nums opacity-75">{base.document_count}</span>
          </button>
        ))}
      </div>

      <div className="mt-4 flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-[#dfeae6] bg-white">
        <div className="flex shrink-0 items-center justify-between border-b border-[#ebf2ef] px-5 py-3 text-sm font-medium text-[#162422]">
          <span>
            {filter === "all"
              ? "全部资料"
              : knowledgeBases.find(base => base.id === filter)?.name || "知识库"}
          </span>
          <span className="text-xs font-normal tabular-nums text-[#5b6e6a]">
            共 {visible.length} 份
          </span>
        </div>

        {loading && !documents.length ? (
          <div
            role="status"
            aria-label="正在加载文档列表"
            className="min-h-0 flex-1 space-y-2.5 p-5"
          >
            {Array.from({ length: 6 }).map((_, idx) => (
              <div
                key={idx}
                className="flex items-center justify-between gap-4 border-b border-[#edf3f1] pb-3 last:border-b-0"
              >
                <div className="min-w-0 flex-1 space-y-1.5">
                  <Skeleton className="h-4 w-48" />
                  <Skeleton className="h-3 w-28" />
                </div>
                <Skeleton className="h-8 w-32 rounded-lg" />
                <Skeleton className="h-4 w-14 rounded-full" />
                <Skeleton className="h-4 w-8" />
                <Skeleton className="h-4 w-16" />
                <Skeleton className="h-7 w-12 rounded-lg" />
              </div>
            ))}
          </div>
        ) : visible.length ? (
          <>
            <div
              ref={tableContainerRef}
              data-documents-table-container="true"
              className="min-h-0 flex-1 overflow-x-auto overflow-y-auto"
            >
              <table className="w-full min-w-[880px] text-left text-sm">
                <thead className="border-b border-[#e2ece9] bg-white text-xs text-[#5b6e6a]">
                  <tr className="h-9">
                    <th className="whitespace-nowrap px-5 font-medium">名称</th>
                    <th className="whitespace-nowrap px-5 font-medium">知识库</th>
                    <th className="whitespace-nowrap px-5 font-medium">可见权限</th>
                    <th className="whitespace-nowrap px-5 font-medium">状态</th>
                    <th className="whitespace-nowrap px-5 text-right font-medium">分块</th>
                    <th className="whitespace-nowrap px-5 font-medium">解析器</th>
                    <th className="px-5" />
                  </tr>
                </thead>
                <tbody>
                  {pagedDocuments.map(document => {
                    const formattedPath = formatPathEllipsis(document.document_name, 38);
                    const docVisibility: VisibilityLevel = document.visibility ?? "private";
                    const docAllowedDeptIds = document.allowed_department_ids ?? [];
                    const selectedDeptId = docAllowedDeptIds[0] || departments[0]?.id || "";
                    const accessDisabled =
                      updatingAccessIds.includes(document.document_id) || !onUpdateAccess;
                    return (
                    <tr
                      key={document.document_id}
                      className="h-[52px] border-t border-[#edf3f1] transition-colors hover:bg-[#f6faf8]/60"
                    >
                      <td
                        title={document.document_name}
                        className="max-w-[280px] px-5 py-2"
                      >
                        <div className="min-w-0">
                          <div className="truncate font-medium text-[#162422]">
                            {formattedPath.fileName}
                          </div>
                          {formattedPath.directory ? (
                            <div className="truncate font-mono text-[11px] text-[#6b7f7b]">
                              {formattedPath.directory}
                            </div>
                          ) : null}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-5 py-2">
                        <Select
                          value={document.knowledge_base_id || undefined}
                          disabled={movingDocumentIds.includes(document.document_id)}
                          onValueChange={next => {
                            if (next && next !== document.knowledge_base_id) {
                              onMoveDocument(document.document_id, next);
                            }
                          }}
                        >
                          <SelectTrigger
                            aria-label={`移动 ${document.document_name}`}
                            className="h-8 w-36 px-2.5 text-xs"
                          >
                            <SelectValue placeholder="未分组" />
                          </SelectTrigger>
                          <SelectContent>
                            {knowledgeBases.map(base => (
                              <SelectItem key={base.id} value={base.id}>
                                {base.name}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </td>
                      <td className="whitespace-nowrap px-5 py-2">
                        <div className="flex items-center gap-1.5">
                          <Select
                            value={docVisibility}
                            disabled={accessDisabled}
                            onValueChange={next => {
                              const nextVisibility = next as VisibilityLevel;
                              if (nextVisibility === docVisibility) return;
                              const nextDeptIds =
                                nextVisibility === "department"
                                  ? docAllowedDeptIds.length > 0
                                    ? docAllowedDeptIds
                                    : departments[0]?.id
                                      ? [departments[0].id]
                                      : []
                                  : [];
                              onUpdateAccess?.(document.document_id, nextVisibility, nextDeptIds);
                            }}
                          >
                            <SelectTrigger
                              size="sm"
                              aria-label={`可见权限 ${document.document_name}`}
                              className="w-28 text-xs"
                            >
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="private">私有</SelectItem>
                              <SelectItem value="tenant">租户可见</SelectItem>
                              <SelectItem value="department">部门可见</SelectItem>
                            </SelectContent>
                          </Select>
                          {docVisibility === "department" && departments.length > 0 ? (
                            <Select
                              value={selectedDeptId || undefined}
                              disabled={accessDisabled}
                              onValueChange={nextDeptId => {
                                if (!nextDeptId || docAllowedDeptIds[0] === nextDeptId) return;
                                onUpdateAccess?.(document.document_id, "department", [nextDeptId]);
                              }}
                            >
                              <SelectTrigger
                                size="sm"
                                aria-label={`可见部门 ${document.document_name}`}
                                className="w-28 text-xs"
                              >
                                <SelectValue placeholder="选择部门" />
                              </SelectTrigger>
                              <SelectContent>
                                {departments.map(dept => (
                                  <SelectItem key={dept.id} value={dept.id}>
                                    {dept.name}
                                  </SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          ) : null}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-5 py-2">
                        {document.status === "ready" ? (
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#16794f]">
                            <span className="h-1.5 w-1.5 rounded-full bg-[#16794f]" />
                            已就绪
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#c4363c]">
                            <span className="h-1.5 w-1.5 rounded-full bg-[#c4363c]" />
                            索引失败
                          </span>
                        )}
                      </td>
                      <td className="whitespace-nowrap px-5 py-2 text-right font-mono text-xs tabular-nums text-[#5b6e6a]">
                        {document.chunk_count}
                      </td>
                      <td className="whitespace-nowrap px-5 py-2 font-mono text-xs text-[#5b6e6a]">
                        {document.parser}
                      </td>
                      <td className="whitespace-nowrap px-5 py-2 text-right">
                        <Button
                          variant="ghost"
                          className="h-8 px-2.5 text-xs"
                          onClick={() => onOpen(document.document_id)}
                        >
                          查看
                        </Button>
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <nav
              aria-label="文档分页"
              className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-[#ebf2ef] bg-[#fafcfb] px-5 py-2.5 text-xs text-[#5b6e6a]"
            >
              <span className="tabular-nums">
                第 {startIndex + 1}–{Math.min(startIndex + pageSize, visible.length)} 条，共{" "}
                {visible.length} 份
              </span>

              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={currentPage <= 1}
                  onClick={() => setPage(Math.max(1, currentPage - 1))}
                  aria-label="上一页"
                  className="inline-flex h-7 items-center gap-1 rounded-lg border border-[#dfeae6] bg-white px-2 text-xs font-medium text-[#162422] transition-colors hover:bg-[#f2f7f5] disabled:pointer-events-none disabled:opacity-40"
                >
                  <ChevronLeft className="h-3.5 w-3.5" strokeWidth={1.75} />
                  上一页
                </button>

                {paginationItems.map((item, index) =>
                  item === "ellipsis" ? (
                    <span
                      key={`ellipsis-${index}`}
                      aria-hidden="true"
                      className="px-1.5 text-[#849994]"
                    >
                      …
                    </span>
                  ) : (
                    <button
                      key={item}
                      type="button"
                      onClick={() => setPage(item)}
                      aria-label={`第 ${item} 页`}
                      aria-current={item === currentPage ? "page" : undefined}
                      className={`inline-flex h-7 min-w-7 items-center justify-center rounded-lg border px-2 text-xs font-medium tabular-nums transition-colors ${
                        item === currentPage
                          ? "border-[#187a6e] bg-[#187a6e] text-white"
                          : "border-[#dfeae6] bg-white text-[#526662] hover:bg-[#f2f7f5] hover:text-[#162422]"
                      }`}
                    >
                      {item}
                    </button>
                  ),
                )}

                <button
                  type="button"
                  disabled={currentPage >= totalPages}
                  onClick={() => setPage(Math.min(totalPages, currentPage + 1))}
                  aria-label="下一页"
                  className="inline-flex h-7 items-center gap-1 rounded-lg border border-[#dfeae6] bg-white px-2 text-xs font-medium text-[#162422] transition-colors hover:bg-[#f2f7f5] disabled:pointer-events-none disabled:opacity-40"
                >
                  下一页
                  <ChevronRight className="h-3.5 w-3.5" strokeWidth={1.75} />
                </button>
              </div>
            </nav>
          </>
        ) : (
          <div className="grid min-h-48 flex-1 place-items-center px-6 text-center">
            <div>
              <p className="text-sm font-medium text-[#162422]">
                {filter === "all" ? "还没有个人文档" : "这个知识库还没有资料"}
              </p>
              <p className="mt-1.5 text-xs text-[#5b6e6a]">
                上传 PDF、TXT 或 Markdown 后即可开始检索。
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
