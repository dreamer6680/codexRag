"use client";

import {
  createContext,
  FormEvent,
  memo,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import {
  ActionBarPrimitive,
  AssistantRuntimeProvider,
  AuiIf,
  ComposerPrimitive,
  ErrorPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAuiState,
  useExternalStoreRuntime,
  type AppendMessage,
  type AssistantRuntime,
  type DataMessagePartComponent,
  type DataMessagePartProps,
  type EmptyMessagePartProps,
  type ReasoningMessagePartProps,
  type TextMessagePartProps,
  type ThreadMessageLike,
  type ToolCallMessagePartProps,
} from "@assistant-ui/react";
import {
  Activity,
  AlertCircle,
  ArrowDown,
  Bot,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  FileText,
  GitBranch,
  Loader2,
  RotateCcw,
  Search,
  Square,
  Terminal,
  Wrench,
} from "lucide-react";
import { BrandMark } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { DocumentFilter, type FilterDocument } from "@/components/document-filter";
import { KnowledgeBaseFilter, type FilterKnowledgeBase } from "@/components/knowledge-base-filter";
import { DocumentMarkdown } from "@/components/document-markdown";
import { TraceDrawer } from "@/components/trace-drawer";
import type { ChatMessage } from "@/lib/chat-state";
import type { AgentProfile } from "@/lib/platform-api";
import { evidenceBanner } from "@/lib/query-presentation";
import {
  formatDuration,
  formatTokens,
  stepLabel,
  summarizeTrace,
  TRACE_NOTES,
} from "@/lib/trace-summary";

type ChatPanelContextValue = {
  messagesById: Map<string, ChatMessage>;
  sending: boolean;
  forkingMessageId: string | null;
  activeConversationId: string | null;
  onInspect: (messageId: string) => void;
  onRetry?: (assistantMessageId: string) => void;
  onRegenerate?: (assistantMessageId: string) => void;
  onFork?: (upToMessageId?: string) => void;
};

const MemoDocumentMarkdown = memo(DocumentMarkdown);

const subscribeNoop = () => () => {};
const getClientHydrated = () => true;
const getServerHydrated = () => false;

const ChatPanelContext = createContext<ChatPanelContextValue | null>(null);

function useChatPanelContext() {
  const value = useContext(ChatPanelContext);
  if (!value) {
    throw new Error("ChatPanelContext is not available");
  }
  return value;
}

type ThreadMessageLikePart = Exclude<ThreadMessageLike["content"], string>[number];
type ToolCallLikePart = Extract<ThreadMessageLikePart, { type: "tool-call" }>;
type ToolCallArgs = NonNullable<ToolCallLikePart["args"]>;

type ToolArtifactMeta = {
  duration_ms?: number;
  hits?: number;
  round?: number;
};

type LegacyStepData = {
  title: string;
  queries: string[];
  newEvidence: number;
  noteText: string | null;
};

type PendingStatusData = {
  label: string;
};

type TraceMetaData = {
  messageId: string;
  summaryLabel: string;
  hasUsage: boolean;
  totalTokens: number;
  totalDurationMs: number;
  hasSteps: boolean;
};

function isSearchToolName(name: string): boolean {
  return (
    name === "search_knowledge" ||
    name.startsWith("rag_retrieve") ||
    name === "rag_hybrid_search"
  );
}

function formatInlineArgs(args: Record<string, unknown> | undefined): string {
  if (!args || Object.keys(args).length === 0) return "{}";
  try {
    return JSON.stringify(args, null, 2);
  } catch {
    return String(args);
  }
}

function summarizeReasoningPreview(text: string): string {
  const firstLine =
    text
      .split(/\r?\n/)
      .map(line => line.replace(/^[#>*\-\s]+/, "").trim())
      .find(Boolean) ?? "";
  const compact = firstLine || text.replace(/\s+/g, " ").trim();
  return compact.length > 60 ? `${compact.slice(0, 60)}…` : compact;
}

function parseSearchSnippets(result: unknown): string[] {
  const raw =
    typeof result === "string"
      ? result.trim()
      : result == null
        ? ""
        : formatInlineArgs(result as Record<string, unknown>);
  if (!raw) return [];

  let segments = raw
    .split(/\n{2,}/)
    .map(part => part.trim())
    .filter(Boolean);
  if (segments.length <= 1) {
    const numbered = raw
      .split(/(?=\[\d+\]\s)/)
      .map(part => part.trim())
      .filter(Boolean);
    if (numbered.length > 1) {
      segments = numbered;
    }
  }
  return segments.map(seg => (seg.length > 800 ? `${seg.slice(0, 800)}…` : seg));
}

export function buildAssistantMessageParts(
  message: ChatMessage,
): readonly ThreadMessageLikePart[] {
  const parts: ThreadMessageLikePart[] = [];
  const steps = message.trace ?? [];
  const isPending = message.status === "pending";
  const isFailed = message.status === "failed";
  const hasText = message.content.trim().length > 0;
  const completedRounds = new Set<number>();
  const roundThinkCounts = new Map<number, number>();
  let thinkingCount = 0;
  const toolNames: string[] = [];

  for (let i = 0; i < steps.length; i += 1) {
    const step = steps[i];
    if (typeof step.round === "number" && step.round > 0) {
      completedRounds.add(step.round);
    }
    const thought = step.thought?.trim();
    if (thought) {
      const occ = (roundThinkCounts.get(step.round) ?? 0) + 1;
      roundThinkCounts.set(step.round, occ);
      thinkingCount += 1;
      parts.push({
        type: "reasoning",
        id: occ === 1 ? `think-round-${step.round}` : `think-round-${step.round}-${occ}`,
        text: thought,
        status: { type: "complete" },
      });
    }
    const toolCalls = step.tool_calls ?? [];
    for (let j = 0; j < toolCalls.length; j += 1) {
      const call = toolCalls[j];
      toolNames.push(call.name);
      parts.push({
        type: "tool-call",
        toolCallId: call.id || `tool-round-${step.round}-${call.name}-${j}`,
        toolName: call.name,
        args: (call.arguments ?? {}) as ToolCallArgs,
        argsText: formatInlineArgs(call.arguments),
        result: call.result ?? "",
        isError: call.status === "error",
        artifact: {
          duration_ms: call.duration_ms,
          hits: call.hits,
          round: step.round,
        } satisfies ToolArtifactMeta,
      });
    }
    const noteText = step.note ? TRACE_NOTES[step.note] ?? null : null;
    if (toolCalls.length === 0 && (step.queries.length > 0 || noteText)) {
      parts.push({
        type: "data-legacy_step",
        id: `legacy-step-${step.round}-${i}`,
        data: {
          title: stepLabel(step),
          queries: step.queries,
          newEvidence: step.new_evidence,
          noteText,
        } satisfies LegacyStepData,
      });
    }
  }

  const hasUnpersistedLiveTrace =
    steps.length === 0 &&
    Boolean(
      message.liveThinking?.trim() ||
        Object.keys(message.liveThinkingByRound ?? {}).length > 0 ||
        message.liveToolCalls?.length,
    );

  if (isPending || isFailed || hasUnpersistedLiveTrace) {
    const liveByRound: Record<number, string> = { ...(message.liveThinkingByRound ?? {}) };
    if (Object.keys(liveByRound).length === 0 && message.liveThinking?.trim()) {
      const fallbackRound = steps.length + 1;
      liveByRound[fallbackRound] = message.liveThinking;
    }
    const liveTools = message.liveToolCalls ?? [];
    const activeRoundSet = new Set<number>();
    for (const roundKey of Object.keys(liveByRound)) {
      const roundNum = Number(roundKey);
      if (Number.isFinite(roundNum) && !completedRounds.has(roundNum)) {
        activeRoundSet.add(roundNum);
      }
    }
    for (const call of liveTools) {
      const roundNum = call.round ?? steps.length + 1;
      if (!completedRounds.has(roundNum)) {
        activeRoundSet.add(roundNum);
      }
    }

    const activeRounds = Array.from(activeRoundSet).sort((a, b) => a - b);
    const latestActiveRound = activeRounds[activeRounds.length - 1];

    for (const roundNum of activeRounds) {
      const roundTools = liveTools.filter(
        call => (call.round ?? steps.length + 1) === roundNum,
      );
      const roundThinking = (liveByRound[roundNum] ?? "").trim();
      if (roundThinking) {
        const occ = (roundThinkCounts.get(roundNum) ?? 0) + 1;
        roundThinkCounts.set(roundNum, occ);
        thinkingCount += 1;
        const stillThinking =
          isPending &&
          roundNum === latestActiveRound &&
          roundTools.length === 0 &&
          !hasText;
        parts.push({
          type: "reasoning",
          id: occ === 1 ? `think-round-${roundNum}` : `think-round-${roundNum}-${occ}`,
          text: roundThinking,
          status: stillThinking
            ? { type: "running" }
            : isFailed
              ? { type: "incomplete", reason: "cancelled" }
              : { type: "complete" },
        });
      }
      for (let j = 0; j < roundTools.length; j += 1) {
        const call = roundTools[j];
        const isToolRunning = isPending && Boolean(call.running);
        toolNames.push(call.name);
        parts.push({
          type: "tool-call",
          toolCallId: call.id || `tool-round-${roundNum}-${call.name}-${j}`,
          toolName: call.name,
          args: (call.arguments ?? {}) as ToolCallArgs,
          argsText: formatInlineArgs(call.arguments),
          ...(isToolRunning ? {} : { result: call.result ?? "" }),
          isError: call.status === "error",
          artifact: {
            duration_ms: call.duration_ms,
            hits: call.hits,
            round: roundNum,
          } satisfies ToolArtifactMeta,
        });
      }
    }
  }

  const hasProcessParts = parts.length > 0;
  const hasActivePart = parts.some(
    part =>
      (part.type === "reasoning" && part.status?.type === "running") ||
      (part.type === "tool-call" && part.result === undefined),
  );

  if (isPending && !hasText && hasProcessParts && !hasActivePart) {
    parts.push({
      type: "data-pending_status",
      id: "pending-status",
      data: {
        label: message.stage || "正在思考…",
      } satisfies PendingStatusData,
    });
  }

  if (!isPending && (hasProcessParts || steps.length > 0)) {
    const summary = summarizeTrace(steps);
    const isOnlySearch =
      summary.totalSearches > 0 &&
      (toolNames.length === 0 || toolNames.every(isSearchToolName));

    let summaryLabel = "直接回答";
    if (isOnlySearch) {
      summaryLabel = `检索过程 · ${summary.totalSearches} 次检索`;
    } else if (toolNames.length > 0 && thinkingCount > 0) {
      summaryLabel = `执行过程 · ${thinkingCount} 段思考 · ${toolNames.length} 次工具调用`;
    } else if (toolNames.length > 0) {
      summaryLabel = `执行过程 · ${toolNames.length} 次工具调用`;
    } else if (thinkingCount > 0) {
      summaryLabel = isFailed ? "思考过程（已中断）" : "已深度思考";
    } else if (isFailed) {
      summaryLabel = "执行过程（已中断）";
    }

    parts.push({
      type: "data-trace_meta",
      id: "trace-meta",
      data: {
        messageId: message.id,
        summaryLabel,
        hasUsage: summary.hasUsage,
        totalTokens: summary.totalTokens,
        totalDurationMs: summary.totalDurationMs,
        hasSteps: steps.length > 0,
      } satisfies TraceMetaData,
    });
  }

  if (hasText) {
    parts.push({
      type: "text",
      id: "answer-text",
      text: message.content,
      status: isPending ? { type: "running" } : { type: "complete" },
    });
  }

  return parts;
}

function convertChatMessage(message: ChatMessage): ThreadMessageLike {
  const status =
    message.role === "assistant"
      ? message.status === "pending"
        ? ({ type: "running" } as const)
        : message.status === "failed"
          ? ({
              type: "incomplete",
              reason: "error",
              error: message.error || "回答失败，请重新发送问题",
            } as const)
          : ({ type: "complete", reason: "stop" } as const)
      : undefined;

  return {
    id: message.id,
    role: message.role,
    createdAt: new Date(message.created_at),
    content:
      message.role === "assistant"
        ? buildAssistantMessageParts(message)
        : message.content
          ? [{ type: "text", text: message.content }]
          : [],
    status,
    metadata: {
      custom: {
        chatMessage: message,
      },
    },
  };
}

function extractAppendText(message: AppendMessage): string {
  return message.content
    .filter((part): part is { type: "text"; text: string } => part.type === "text")
    .map(part => part.text)
    .join("\n")
    .trim();
}

const AGENT_TOOL_SHORT_LABELS: Record<string, string> = {
  rag: "知识库",
  biz_query: "业务台账",
  workflow: "工单审批",
  connector: "外部连接器",
  memory: "记忆召回",
};

const AGENT_TOOL_SENTENCE_LABELS: Record<string, string> = {
  rag: "知识库检索",
  biz_query: "业务台账查询",
  workflow: "工单审批",
  connector: "外部连接器",
  memory: "长期记忆",
};

function normalizeAgentToolKey(tool: string): string {
  switch (tool.trim().toLowerCase()) {
    case "rag":
    case "knowledge_search":
      return "rag";
    case "biz_query":
    case "business_query":
      return "biz_query";
    case "workflow":
    case "workflow_action":
      return "workflow";
    case "connector":
    case "external_connector":
      return "connector";
    case "memory":
    case "memory_recall":
      return "memory";
    default:
      return tool.trim().toLowerCase();
  }
}

function getNormalizedAgentTools(tools: string[] | undefined): string[] {
  if (!Array.isArray(tools)) return [];
  const seen = new Set<string>();
  const normalized: string[] = [];
  for (const tool of tools) {
    const key = normalizeAgentToolKey(tool);
    if (key && !seen.has(key)) {
      seen.add(key);
      normalized.push(key);
    }
  }
  return normalized;
}

function formatAgentOptionDescription(agent: AgentProfile): string {
  const toolLabels = getNormalizedAgentTools(agent.tools)
    .map(key => AGENT_TOOL_SHORT_LABELS[key])
    .filter((label): label is string => Boolean(label));
  if (toolLabels.length > 0) {
    return `${agent.mode} · ${toolLabels.join(" + ")}`;
  }
  if (agent.description?.trim()) {
    return `${agent.mode} · ${agent.description.trim()}`;
  }
  return agent.mode;
}

function formatAgentCapabilitySentence(tools: string[] | undefined): string {
  const labels = getNormalizedAgentTools(tools)
    .map(key => AGENT_TOOL_SENTENCE_LABELS[key])
    .filter((label): label is string => Boolean(label));
  if (labels.length === 0) return "多工具协同";
  if (labels.length === 1) return labels[0];
  return `${labels.slice(0, -1).join("、")}与${labels[labels.length - 1]}`;
}

export function ChatPanel({
  messages,
  input = "",
  sending,
  loadingConversation = false,
  forkingMessageId = null,
  activeConversationId = null,
  draftResetKey = 0,
  documents,
  selectedDocumentIds,
  filterSaving,
  onInput,
  onSend,
  onSendText,
  onCancel,
  onRegenerate,
  onRetry,
  onFork,
  onFilter,
  knowledgeBases = [],
  selectedKnowledgeBaseIds = [],
  knowledgeBaseSaving = false,
  onKnowledgeBaseFilter,
  agents = [],
  activeAgentId = "",
  loadingAgents = false,
  onSelectAgent,
  thinkingEnabled = false,
  onToggleThinking,
}: {
  messages: ChatMessage[];
  input?: string;
  sending: boolean;
  loadingConversation?: boolean;
  forkingMessageId?: string | null;
  activeConversationId?: string | null;
  draftResetKey?: number;
  documents: FilterDocument[];
  selectedDocumentIds: string[];
  filterSaving: boolean;
  onInput?: (value: string) => void;
  onSend?: (event: FormEvent) => void;
  onSendText?: (question: string) => Promise<boolean | void> | boolean | void;
  onCancel?: () => void;
  onRegenerate?: (assistantMessageId: string) => void;
  onRetry?: (assistantMessageId: string) => void;
  onFork?: (upToMessageId?: string) => void;
  onFilter: (ids: string[]) => void;
  knowledgeBases?: FilterKnowledgeBase[];
  selectedKnowledgeBaseIds?: string[];
  knowledgeBaseSaving?: boolean;
  onKnowledgeBaseFilter?: (ids: string[]) => void;
  agents?: AgentProfile[];
  activeAgentId?: string;
  loadingAgents?: boolean;
  onSelectAgent?: (agentId: string) => void;
  thinkingEnabled?: boolean;
  onToggleThinking?: () => void;
}) {
  const isHydrated = useSyncExternalStore(
    subscribeNoop,
    getClientHydrated,
    getServerHydrated,
  );
  const [inspectingMessageId, setInspectingMessageId] = useState<string | null>(null);

  useEffect(() => {
    setInspectingMessageId(null);
  }, [activeConversationId]);

  const messagesRef = useRef(messages);
  messagesRef.current = messages;
  const onSendTextRef = useRef(onSendText);
  onSendTextRef.current = onSendText;
  const onInputRef = useRef(onInput);
  onInputRef.current = onInput;
  const onSendRef = useRef(onSend);
  onSendRef.current = onSend;
  const onRegenerateRef = useRef(onRegenerate);
  onRegenerateRef.current = onRegenerate;
  const onRetryRef = useRef(onRetry);
  onRetryRef.current = onRetry;
  const onCancelRef = useRef(onCancel);
  onCancelRef.current = onCancel;
  const runtimeRef = useRef<AssistantRuntime | null>(null);

  const handleNew = useCallback(async (appendMessage: AppendMessage) => {
    const text = extractAppendText(appendMessage);
    if (!text) return;
    if (onSendTextRef.current) {
      const accepted = await onSendTextRef.current(text);
      if (accepted === false) {
        runtimeRef.current?.thread.composer.setText(text);
      }
      return;
    }
    onInputRef.current?.(text);
    onSendRef.current?.({ preventDefault() {} } as FormEvent);
  }, []);

  const handleReload = useCallback(async (parentId: string | null) => {
    const current = messagesRef.current;
    let target: ChatMessage | undefined;
    if (parentId) {
      const parentIndex = current.findIndex(item => item.id === parentId);
      if (parentIndex !== -1 && current[parentIndex + 1]?.role === "assistant") {
        target = current[parentIndex + 1];
      }
    }
    if (!target) {
      target = [...current].reverse().find(item => item.role === "assistant");
    }
    if (!target) return;
    if (target.status === "failed" && onRetryRef.current) {
      onRetryRef.current(target.id);
      return;
    }
    onRegenerateRef.current?.(target.id);
  }, []);

  const handleCancel = useCallback(async () => {
    onCancelRef.current?.();
  }, []);

  const runtime = useExternalStoreRuntime<ChatMessage>({
    messages,
    isRunning: sending,
    isLoading: loadingConversation,
    convertMessage: convertChatMessage,
    onNew: handleNew,
    onReload: onRegenerate || onRetry ? handleReload : undefined,
    onCancel: onCancel ? handleCancel : undefined,
  });
  runtimeRef.current = runtime;

  // Clear the composer on new-chat draft reset, or sync controlled input prop.
  const prevResetKeyRef = useRef(draftResetKey);
  const prevInputPropRef = useRef(input);
  useEffect(() => {
    if (prevResetKeyRef.current !== draftResetKey) {
      prevResetKeyRef.current = draftResetKey;
      prevInputPropRef.current = input;
      runtime.thread.composer.setText("");
      return;
    }
    if (prevInputPropRef.current !== input) {
      prevInputPropRef.current = input;
      runtime.thread.composer.setText(input);
    }
  }, [draftResetKey, input, runtime]);

  const messagesById = useMemo(
    () => new Map(messages.map(item => [item.id, item])),
    [messages],
  );

  const inspectingMessage = inspectingMessageId
    ? messagesById.get(inspectingMessageId) ?? null
    : null;

  const contextValue = useMemo<ChatPanelContextValue>(
    () => ({
      messagesById,
      sending,
      forkingMessageId,
      activeConversationId,
      onInspect: setInspectingMessageId,
      onRetry,
      onRegenerate,
      onFork,
    }),
    [
      messagesById,
      sending,
      forkingMessageId,
      activeConversationId,
      onRetry,
      onRegenerate,
      onFork,
    ],
  );

  // Keep the document picker consistent with the knowledge-base grant while
  // still showing already-selected documents so users can uncheck them.
  const visibleDocuments = useMemo(
    () =>
      selectedKnowledgeBaseIds.length
        ? documents.filter(
            document =>
              selectedDocumentIds.includes(document.document_id) ||
              (document.knowledge_base_id &&
                selectedKnowledgeBaseIds.includes(document.knowledge_base_id)),
          )
        : documents,
    [documents, selectedKnowledgeBaseIds, selectedDocumentIds],
  );

  const resolvedActiveAgent = useMemo(
    () =>
      agents.find(agent => agent.id === activeAgentId) ??
      agents.find(agent => agent.is_default) ??
      agents[0] ??
      null,
    [agents, activeAgentId],
  );

  const canForkConversation = Boolean(
    onFork &&
      activeConversationId &&
      !sending &&
      !loadingConversation &&
      messages.some(item => item.status !== "pending" && !item.optimistic),
  );

  if (!isHydrated) {
    return (
      <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden">
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-[#ebf2ef] pb-4">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">知识问答</h1>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {(loadingAgents || agents.length > 0) && (
              <div className="h-8 w-36 rounded-lg border border-[#d7e5e0] bg-[#f6faf8]" />
            )}
            {onKnowledgeBaseFilter && (
              <div className="h-8 w-28 rounded-lg border border-[#d7e5e0] bg-[#f6faf8]" />
            )}
            <div className="h-8 w-28 rounded-lg border border-[#d7e5e0] bg-[#f6faf8]" />
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
          <div className="mx-auto box-border flex min-h-full w-full max-w-3xl flex-col py-6">
            <ConversationLoadingSkeleton />
          </div>
        </div>
        <div className="mx-auto w-full max-w-3xl shrink-0 border-t border-[#ebf2ef]/80 bg-white pt-3">
          <div className="flex h-[54px] items-center rounded-2xl border border-[#d7e5e0] bg-[#f6faf8] p-2" />
          <p className="mt-1.5 px-1 text-right text-[11px] text-[#849994]">
            Enter 发送 · Shift + Enter 换行
          </p>
        </div>
      </div>
    );
  }

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ChatPanelContext.Provider value={contextValue}>
        <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-[#ebf2ef] pb-4">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">知识问答</h1>
              {canForkConversation && (
                <button
                  type="button"
                  onClick={() => onFork?.()}
                  disabled={forkingMessageId !== null}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-2.5 py-1 text-xs font-medium text-[#187a6e] transition-colors hover:border-[#187a6e]/40 hover:bg-[#e6f4f1] hover:text-[#14554d] disabled:pointer-events-none disabled:opacity-50"
                >
                  {forkingMessageId === "__conversation__" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                  ) : (
                    <GitBranch className="h-3.5 w-3.5" strokeWidth={1.75} />
                  )}
                  从当前切出新会话
                </button>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {loadingAgents && !agents.length ? (
                <Skeleton className="h-8 w-36 rounded-lg" aria-label="正在加载智能体" />
              ) : agents.length > 0 ? (
                <Select
                  value={resolvedActiveAgent?.id ?? ""}
                  onValueChange={nextId => {
                    if (nextId) onSelectAgent?.(nextId);
                  }}
                >
                  <SelectTrigger
                    size="sm"
                    aria-label="选择智能体"
                    className="w-auto min-w-[148px] max-w-[260px] bg-[#f6faf8] hover:bg-white"
                  >
                    <div className="flex min-w-0 items-center gap-1.5">
                      <Bot className="h-3.5 w-3.5 shrink-0 text-[#187a6e]" strokeWidth={1.75} />
                      <span className="max-w-[160px] truncate font-medium text-[#162422]">
                        <SelectValue placeholder="选择智能体" />
                      </span>
                      {resolvedActiveAgent ? (
                        <span className="shrink-0 rounded bg-[#e6f4f1] px-1.5 py-0.5 text-[10px] font-medium text-[#14554d]">
                          {resolvedActiveAgent.mode}
                        </span>
                      ) : null}
                    </div>
                  </SelectTrigger>
                  <SelectContent align="end" className="min-w-[280px] max-w-[340px]">
                    {agents.map(agent => (
                      <SelectItem
                        key={agent.id}
                        value={agent.id}
                        description={formatAgentOptionDescription(agent)}
                      >
                        {agent.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : null}
              {onKnowledgeBaseFilter && (
                <KnowledgeBaseFilter
                  bases={knowledgeBases}
                  selected={selectedKnowledgeBaseIds}
                  saving={knowledgeBaseSaving}
                  onChange={onKnowledgeBaseFilter}
                />
              )}
              <DocumentFilter
                documents={visibleDocuments}
                selected={selectedDocumentIds}
                saving={filterSaving}
                onChange={onFilter}
              />
            </div>
          </div>

          <ThreadPrimitive.Root className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
            <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
              <ThreadPrimitive.Viewport
                data-chat-scroll-viewport="true"
                className="min-h-0 flex-1 overflow-y-auto overscroll-contain"
              >
                <div className="mx-auto box-border flex min-h-full w-full max-w-3xl flex-col py-6">
                  {loadingConversation ? (
                    <ConversationLoadingSkeleton />
                  ) : (
                    <>
                      <ThreadPrimitive.Empty>
                        <div className="my-auto flex flex-col items-center text-center">
                          <BrandMark size="lg" />
                          <h2 className="mt-5 text-[18px] font-semibold tracking-tight text-[#162422]">
                            开始一段有记忆的问答
                          </h2>
                          <p className="mt-2 max-w-md text-sm leading-6 text-[#5b6e6a]">
                            默认检索你有权限访问的全部知识库。可在右上角限定检索范围，后续追问会自动结合对话上下文并保留原文引用。
                          </p>
                          {resolvedActiveAgent &&
                            getNormalizedAgentTools(resolvedActiveAgent.tools).includes("biz_query") && (
                            <div className="mt-4 inline-flex items-center gap-1.5 rounded-full border border-[#c6e3dc] bg-[#edf7f4] px-3 py-1 text-xs font-medium text-[#14554d]">
                              <Bot className="h-3.5 w-3.5 shrink-0 text-[#187a6e]" strokeWidth={1.75} />
                              <span>
                                当前智能体：{resolvedActiveAgent.name} · 支持
                                {formatAgentCapabilitySentence(resolvedActiveAgent.tools)}
                              </span>
                            </div>
                          )}
                        </div>
                      </ThreadPrimitive.Empty>

                      <AuiIf condition={({ thread }) => !thread.isEmpty}>
                        <div className="space-y-7">
                          <ThreadPrimitive.Messages>
                            {({ message }) =>
                              message.role === "user" ? (
                                <UserMessageItem />
                              ) : (
                                <AssistantMessageItem />
                              )
                            }
                          </ThreadPrimitive.Messages>
                        </div>
                      </AuiIf>
                    </>
                  )}
                </div>
              </ThreadPrimitive.Viewport>

              <ThreadPrimitive.ScrollToBottom asChild>
                <button
                  type="button"
                  aria-label="滚动到底部"
                  className="absolute bottom-3 left-1/2 z-10 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-[#d7e5e0] bg-white px-3 py-1 text-xs font-medium text-[#162422] shadow-[0_4px_14px_rgba(22,36,34,0.08)] transition-colors hover:bg-[#f6faf8] disabled:hidden"
                >
                  <ArrowDown className="h-3.5 w-3.5 text-[#187a6e]" strokeWidth={1.75} />
                  回到底部
                </button>
              </ThreadPrimitive.ScrollToBottom>
            </div>

            <div className="mx-auto w-full max-w-3xl shrink-0 border-t border-[#ebf2ef]/80 bg-white pt-3">
              <ComposerPrimitive.Root className="flex items-end gap-2 rounded-2xl border border-[#d7e5e0] bg-[#f6faf8] p-2 transition-colors focus-within:border-[#187a6e] focus-within:bg-white">
                <ComposerPrimitive.Input
                  rows={1}
                  maxRows={6}
                  submitMode="enter"
                  disabled={loadingConversation}
                  placeholder="继续提问，或引用上一条回答中的内容…"
                  aria-label="提问输入框"
                  className="max-h-36 flex-1 resize-none bg-transparent px-3 py-1.5 text-sm leading-6 text-[#162422] outline-none placeholder:text-[#849994] disabled:opacity-50"
                />
                <AuiIf condition={({ thread }) => !thread.isRunning}>
                  <ComposerPrimitive.Send disabled={loadingConversation} asChild>
                    <Button type="submit" className="h-9 shrink-0 px-4">
                      发送
                    </Button>
                  </ComposerPrimitive.Send>
                </AuiIf>
                <AuiIf condition={({ thread }) => thread.isRunning}>
                  <ComposerPrimitive.Cancel asChild>
                    <Button
                      type="button"
                      variant="outline"
                      className="h-9 shrink-0 gap-1.5 px-3.5 text-[#162422]"
                    >
                      <Square className="h-3 w-3 fill-current text-[#c4363c]" />
                      停止
                    </Button>
                  </ComposerPrimitive.Cancel>
                </AuiIf>
              </ComposerPrimitive.Root>
              <div className="mt-1.5 flex items-center justify-between gap-2 px-1">
                <div>
                  {onToggleThinking && (
                    <button
                      type="button"
                      aria-pressed={thinkingEnabled}
                      onClick={onToggleThinking}
                      title={
                        thinkingEnabled
                          ? "已开启深度思考：回答前展示完整推理过程"
                          : "已关闭深度思考：跳过隐藏推理，响应更快"
                      }
                      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                        thinkingEnabled
                          ? "border-[#187a6e]/40 bg-[#e6f4f1] text-[#14554d]"
                          : "border-[#d7e5e0] bg-white text-[#5b6e6a] hover:border-[#187a6e]/30 hover:text-[#162422]"
                      }`}
                    >
                      <Brain className="h-3 w-3" strokeWidth={1.75} />
                      深度思考
                    </button>
                  )}
                </div>
                <p className="text-right text-[11px] text-[#849994]">
                  Enter 发送 · Shift + Enter 换行
                </p>
              </div>
            </div>
          </ThreadPrimitive.Root>

          <TraceDrawer message={inspectingMessage} onClose={() => setInspectingMessageId(null)} />
        </div>
      </ChatPanelContext.Provider>
    </AssistantRuntimeProvider>
  );
}

function ConversationLoadingSkeleton() {
  return (
    <div
      role="status"
      aria-label="正在加载历史对话"
      className="space-y-7 py-2"
    >
      <div className="ml-auto w-2/3 max-w-md space-y-2 rounded-2xl bg-[#ebf4f1]/70 px-4 py-3.5">
        <div className="h-3 w-10 rounded bg-[#d7e5e0] animate-pulse motion-reduce:animate-none" />
        <div className="h-4 w-5/6 rounded bg-[#d7e5e0]/80 animate-pulse motion-reduce:animate-none" />
      </div>

      <div className="max-w-2xl space-y-2.5">
        <div className="h-3 w-16 rounded bg-[#e4f0ec] animate-pulse motion-reduce:animate-none" />
        <div className="h-4 w-full rounded bg-[#f2f7f5] animate-pulse motion-reduce:animate-none" />
        <div className="h-4 w-11/12 rounded bg-[#f2f7f5] animate-pulse motion-reduce:animate-none" />
        <div className="h-4 w-3/4 rounded bg-[#f2f7f5] animate-pulse motion-reduce:animate-none" />
      </div>

      <div className="ml-auto w-1/2 max-w-sm space-y-2 rounded-2xl bg-[#ebf4f1]/70 px-4 py-3.5">
        <div className="h-3 w-10 rounded bg-[#d7e5e0] animate-pulse motion-reduce:animate-none" />
        <div className="h-4 w-4/5 rounded bg-[#d7e5e0]/80 animate-pulse motion-reduce:animate-none" />
      </div>
      <span className="sr-only">正在加载对话记录…</span>
    </div>
  );
}

const UserMessageItem = memo(function UserMessageItem() {
  const { messagesById, sending, forkingMessageId, activeConversationId, onFork } =
    useChatPanelContext();
  const messageId = useAuiState(({ message }) => message.id);
  const chatMessage = messagesById.get(messageId);
  const canForkHere = Boolean(
    onFork && activeConversationId && chatMessage && !chatMessage.optimistic && !sending,
  );
  const isForkingThis = forkingMessageId === messageId;

  return (
    <MessagePrimitive.Root className="group flex flex-col items-end">
      <article className="ml-auto max-w-2xl rounded-2xl bg-[#ebf4f1] px-4 py-3.5 text-[#162422]">
        <p className="mb-1.5 text-xs font-medium text-[#5b6e6a]">你</p>
        <MessagePrimitive.Parts>
          {({ part }) =>
            part.type === "text" ? (
              <p className="whitespace-pre-wrap text-sm leading-7 text-[#162422]">
                {part.text}
              </p>
            ) : null
          }
        </MessagePrimitive.Parts>
      </article>
      <ActionBarPrimitive.Root
        hideWhenRunning
        className="mt-1.5 flex items-center gap-1 opacity-80 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100"
      >
        <CopyActionButton />
        {canForkHere && (
          <button
            type="button"
            onClick={() => onFork?.(messageId)}
            disabled={forkingMessageId !== null}
            aria-label="从此问题切出新会话"
            className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-[#5b6e6a] transition-colors hover:bg-[#edf5f2] hover:text-[#187a6e] disabled:pointer-events-none disabled:opacity-50"
          >
            {isForkingThis ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
            ) : (
              <GitBranch className="h-3.5 w-3.5" strokeWidth={1.75} />
            )}
            <span>{isForkingThis ? "切出中…" : "切出新会话"}</span>
          </button>
        )}
      </ActionBarPrimitive.Root>
    </MessagePrimitive.Root>
  );
});

const AssistantMessageItem = memo(function AssistantMessageItem() {
  const {
    messagesById,
    sending,
    forkingMessageId,
    activeConversationId,
    onRetry,
    onRegenerate,
    onFork,
  } = useChatPanelContext();
  const messageId = useAuiState(({ message }) => message.id);
  const chatMessage = messagesById.get(messageId);
  if (!chatMessage) return null;

  const isPending = chatMessage.status === "pending";
  const isFailed = chatMessage.status === "failed";
  const isCompleted = chatMessage.status === "completed";
  const canForkHere = Boolean(
    onFork && activeConversationId && !chatMessage.optimistic && !isPending && !sending,
  );
  const isForkingThis = forkingMessageId === chatMessage.id;

  return (
    <MessagePrimitive.Root className="group max-w-3xl text-[#162422]">
      <article>
        <div className="mb-1.5 flex items-center gap-2">
          <p className="text-xs font-medium text-[#5b6e6a]">知见助手</p>
        </div>

        <MessagePrimitive.Parts
          components={ASSISTANT_PART_COMPONENTS}
          unstable_showEmptyOnNonTextEnd={false}
        />

        <MessagePrimitive.Error>
          <ErrorPrimitive.Root className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#f0cfd1] bg-[#fdf2f2] px-3.5 py-2.5 text-sm text-[#c4363c]">
            <div className="flex min-w-0 items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" strokeWidth={1.75} />
              <ErrorPrimitive.Message />
            </div>
            {(onRetry || onRegenerate) && (
              <button
                type="button"
                disabled={sending}
                onClick={() =>
                  onRetry ? onRetry(chatMessage.id) : onRegenerate?.(chatMessage.id)
                }
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[#e5b3b6] bg-white px-2.5 py-1 text-xs font-medium text-[#c4363c] transition-colors hover:bg-[#fff7f7] disabled:pointer-events-none disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.75} />
                重试
              </button>
            )}
          </ErrorPrimitive.Root>
        </MessagePrimitive.Error>

        {isCompleted && <EvidenceNotice message={chatMessage} />}
        {chatMessage.citations?.length > 0 && (
          <div className="mt-4 space-y-2 border-l-2 border-[#187a6e] pl-3.5">
            {chatMessage.citations.map((citation, index) => (
              <details key={`${citation.document_id}-${index}`} className="text-xs">
                <summary className="cursor-pointer font-medium text-[#187a6e] hover:text-[#13665c]">
                  [{index + 1}] {citation.document_name}
                  {citation.page ? ` · 第 ${citation.page} 页` : ""}
                </summary>
                <p className="mt-1.5 leading-6 text-[#5b6e6a]">{citation.excerpt}</p>
              </details>
            ))}
          </div>
        )}

        {!isPending && (
          <ActionBarPrimitive.Root
            hideWhenRunning
            className="mt-3 flex flex-wrap items-center gap-1 border-t border-[#ebf2ef] pt-2"
          >
            {isCompleted && chatMessage.content.trim().length > 0 && <CopyActionButton />}
            {(onRegenerate || onRetry) && (
              <ActionBarPrimitive.Reload
                aria-label={isFailed ? "重试回答" : "重新生成回答"}
                className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-[#5b6e6a] transition-colors hover:bg-[#edf5f2] hover:text-[#187a6e] disabled:pointer-events-none disabled:opacity-45"
              >
                <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.75} />
                <span>{isFailed ? "重试" : "重新生成"}</span>
              </ActionBarPrimitive.Reload>
            )}
            {canForkHere && (
              <button
                type="button"
                onClick={() => onFork?.(chatMessage.id)}
                disabled={forkingMessageId !== null}
                aria-label="从此回答切出新会话"
                className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-[#5b6e6a] transition-colors hover:bg-[#edf5f2] hover:text-[#187a6e] disabled:pointer-events-none disabled:opacity-50"
              >
                {isForkingThis ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                ) : (
                  <GitBranch className="h-3.5 w-3.5" strokeWidth={1.75} />
                )}
                <span>{isForkingThis ? "切出中…" : "切出新会话"}</span>
              </button>
            )}
          </ActionBarPrimitive.Root>
        )}
      </article>
    </MessagePrimitive.Root>
  );
});

function CopyActionButton() {
  const isCopied = useAuiState(({ message }) => message.isCopied);
  return (
    <ActionBarPrimitive.Copy
      copiedDuration={2000}
      aria-label={isCopied ? "已复制" : "复制内容"}
      className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-[#5b6e6a] transition-colors hover:bg-[#edf5f2] hover:text-[#187a6e] disabled:pointer-events-none disabled:opacity-45"
    >
      {isCopied ? (
        <>
          <Check className="h-3.5 w-3.5 text-[#16794f]" strokeWidth={1.75} />
          <span className="text-[#16794f]">已复制</span>
        </>
      ) : (
        <>
          <Copy className="h-3.5 w-3.5" strokeWidth={1.75} />
          <span>复制</span>
        </>
      )}
    </ActionBarPrimitive.Copy>
  );
}

function EvidenceNotice({ message }: { message: ChatMessage }) {
  const banner = evidenceBanner(message.confidence ?? "none", message.citations?.length ?? 0);
  if (!banner) return null;
  return (
    <div className={`mt-3 rounded-xl border px-3.5 py-2 text-xs ${banner.className}`}>
      {banner.label}
    </div>
  );
}

const TOOL_LABELS: Record<string, string> = {
  search_knowledge: "知识库检索",
  read_context: "阅读文档上下文",
  query_business_data: "查询业务台账",
  create_service_ticket: "创建服务工单",
  recall_memory: "召回记忆",
  list_documents: "查看文档清单",
  write_report: "生成报告",
  call_api: "调用接口",
  project_platform: "项目平台",
};

function friendlyToolName(name: string): string {
  if (name in TOOL_LABELS) return TOOL_LABELS[name];
  if (name.startsWith("rag_retrieve")) return "知识库检索";
  return name;
}

function summarizeToolArgs(name: string, args: Record<string, unknown> | undefined): string {
  if (!args) return "";
  if (typeof args.query === "string" && args.query.trim()) {
    return `“${args.query.trim().slice(0, 48)}”`;
  }
  if (name === "list_documents") {
    return typeof args.keyword === "string" && args.keyword.trim()
      ? `关键词：${args.keyword.trim()}`
      : "全部文档";
  }
  if (name === "write_report") {
    return args.kind === "weekly" ? "周报" : "日报";
  }
  if (typeof args.url === "string" && args.url.trim()) {
    return args.url.trim().slice(0, 48);
  }
  if (typeof args.path === "string" && args.path.trim()) {
    return args.path.trim().slice(0, 48);
  }
  return "";
}

function ToolIcon({ name, running, isError }: { name: string; running?: boolean; isError?: boolean }) {
  if (running) {
    return <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[#187a6e] motion-reduce:animate-none" strokeWidth={2} />;
  }
  if (isError) {
    return <AlertCircle className="h-3.5 w-3.5 shrink-0 text-[#c4363c]" strokeWidth={1.75} />;
  }
  if (isSearchToolName(name)) {
    return <Search className="h-3.5 w-3.5 shrink-0 text-[#187a6e]" strokeWidth={1.75} />;
  }
  if (name === "list_documents" || name === "write_report") {
    return <FileText className="h-3.5 w-3.5 shrink-0 text-[#187a6e]" strokeWidth={1.75} />;
  }
  return <Wrench className="h-3.5 w-3.5 shrink-0 text-[#187a6e]" strokeWidth={1.75} />;
}

const PendingStatusBar = memo(function PendingStatusBar({ label }: { label: string }) {
  return (
    <div
      role="status"
      data-part-type="pending-status"
      className="mb-1.5 flex items-center gap-2 rounded-lg border border-[#e6efec] bg-[#f8fbfa] px-2.5 py-1.5 text-xs text-[#5b6e6a]"
    >
      <Loader2
        className="h-3.5 w-3.5 shrink-0 animate-spin text-[#187a6e] motion-reduce:animate-none"
        strokeWidth={2}
      />
      <span className="truncate font-medium">{label}</span>
    </div>
  );
});

const AssistantEmptyPart = memo(function AssistantEmptyPart({
  status,
}: EmptyMessagePartProps) {
  const { messagesById } = useChatPanelContext();
  const messageId = useAuiState(({ message }) => message.id);
  if (status.type !== "running") return null;
  const stage = messagesById.get(messageId)?.stage || "正在思考…";
  return <PendingStatusBar label={stage} />;
});

const ReasoningPart = memo(function ReasoningPart({
  text,
  status,
}: ReasoningMessagePartProps) {
  const [isOpen, setIsOpen] = useState(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const stickyBottomRef = useRef(true);
  const isRunning = status.type === "running";
  const preview = useMemo(() => summarizeReasoningPreview(text), [text]);

  useEffect(() => {
    if (!isRunning || !isOpen || !stickyBottomRef.current) return;
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [isRunning, isOpen, text]);

  const handleToggle = () => {
    setIsOpen(current => {
      const next = !current;
      if (next) {
        stickyBottomRef.current = true;
      }
      return next;
    });
  };

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    stickyBottomRef.current = distanceFromBottom <= 16;
  };

  return (
    <div
      data-part-type="reasoning"
      data-timeline-item="thinking"
      className="mb-1.5 rounded-lg border border-[#e6efec] bg-[#f8fbfa] px-2.5 py-1.5 text-xs transition-colors hover:border-[#d5e5e0]"
    >
      <button
        type="button"
        aria-expanded={isOpen}
        onClick={handleToggle}
        className="flex w-full items-center justify-between gap-2 text-left select-none"
      >
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          {isOpen ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[#5b6e6a]" strokeWidth={1.75} />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[#5b6e6a]" strokeWidth={1.75} />
          )}
          {isRunning ? (
            <Loader2
              className="h-3.5 w-3.5 shrink-0 animate-spin text-[#187a6e] motion-reduce:animate-none"
              strokeWidth={2}
            />
          ) : (
            <Brain className="h-3.5 w-3.5 shrink-0 text-[#187a6e]" strokeWidth={1.75} />
          )}
          <span className="shrink-0 whitespace-nowrap font-medium text-[#162422]">
            {isRunning ? "思考中…" : "思考过程"}
          </span>
          {!isOpen && preview && (
            <span className="min-w-0 flex-1 truncate text-[#7b918c]">{preview}</span>
          )}
        </div>
        <span className="shrink-0 whitespace-nowrap text-[11px] text-[#7b918c]">
          {isOpen ? "收起" : "展开"}
        </span>
      </button>

      {isOpen && (
        <div className="mt-2 border-t border-[#e8f0ed] pt-2">
          <div
            ref={scrollRef}
            onScroll={handleScroll}
            className="max-h-60 overflow-y-auto border-l-2 border-[#187a6e]/30 pl-2.5 whitespace-pre-wrap text-xs leading-relaxed text-[#475b57]"
          >
            {text}
          </div>
        </div>
      )}
    </div>
  );
});

const SearchKnowledgeToolUI = memo(function SearchKnowledgeToolUI({
  toolName,
  args,
  argsText,
  result,
  isError,
  status,
  artifact,
}: ToolCallMessagePartProps) {
  const [expanded, setExpanded] = useState(false);
  const isRunning = result === undefined && status.type === "running";
  const meta = (artifact ?? {}) as ToolArtifactMeta;
  const typedArgs = (args ?? {}) as Record<string, unknown>;
  const queryText = typeof typedArgs.query === "string" ? typedArgs.query.trim() : "";
  const topK = typeof typedArgs.top_k === "number" ? typedArgs.top_k : null;
  const snippets = useMemo(
    () => (isRunning ? [] : parseSearchSnippets(result)),
    [isRunning, result],
  );
  const hitCount =
    typeof meta.hits === "number"
      ? meta.hits
      : snippets.length > 0
        ? snippets.length
        : null;

  return (
    <div
      data-part-type="tool-call"
      data-tool-ui="search"
      data-timeline-item="tool"
      className="mb-1.5 rounded-lg border border-[#e6efec] bg-[#f8fbfa] px-2.5 py-1.5 text-xs transition-colors hover:border-[#d5e5e0]"
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded(current => !current)}
        className="flex w-full items-center justify-between gap-2 text-left select-none"
      >
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[#5b6e6a]" strokeWidth={1.75} />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[#5b6e6a]" strokeWidth={1.75} />
          )}
          <ToolIcon name={toolName} running={isRunning} isError={isError} />
          <span className="shrink-0 whitespace-nowrap font-medium text-[#162422]">
            {friendlyToolName(toolName)}
          </span>
          {queryText && (
            <span className="min-w-0 flex-1 truncate text-[#5b6e6a]">
              “{queryText.slice(0, 48)}”
            </span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2 text-[11px] tabular-nums text-[#5b6e6a]">
          {isRunning ? (
            <span className="text-[#187a6e]">检索中…</span>
          ) : (
            <>
              {isError ? (
                <span className="text-[#c4363c]">失败</span>
              ) : (
                <span className="inline-flex items-center gap-0.5 text-[#16794f]">
                  <CheckCircle2 className="h-3 w-3" strokeWidth={1.75} />
                  {hitCount !== null ? `命中 ${hitCount} 条` : "完成"}
                </span>
              )}
              {typeof meta.duration_ms === "number" && meta.duration_ms > 0 && (
                <span>{formatDuration(meta.duration_ms)}</span>
              )}
            </>
          )}
        </div>
      </button>

      {expanded && (
        <div className="mt-2 space-y-2 border-t border-[#e8f0ed] pt-2">
          {queryText && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px]">
              <p className="font-medium text-[#162422]">
                检索词：<span className="font-normal text-[#475b57]">{queryText}</span>
              </p>
              {topK !== null && (
                <span className="text-[#7b918c]">top_k: {topK}</span>
              )}
            </div>
          )}

          {!isRunning && (
            <div>
              <p className="mb-1 text-[10px] font-medium text-[#5b6e6a]">命中片段</p>
              {snippets.length > 0 ? (
                <div className="max-h-56 space-y-1.5 overflow-y-auto">
                  {snippets.map((snippet, index) => (
                    <div
                      key={index}
                      className="rounded border border-[#edf3f1] border-l-2 border-l-[#187a6e]/40 bg-white px-2.5 py-1.5 text-[11px] leading-5 text-[#162422] whitespace-pre-wrap break-words"
                    >
                      {snippet}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="rounded border border-[#edf3f1] bg-white px-2.5 py-1.5 text-[11px] text-[#7b918c]">
                  （无命中片段）
                </p>
              )}
            </div>
          )}

          <div>
            <p className="mb-0.5 flex items-center gap-1 font-mono text-[10px] text-[#5b6e6a]">
              <Terminal className="h-3 w-3" strokeWidth={1.75} />
              {toolName} · 原始参数
            </p>
            <pre className="overflow-x-auto rounded border border-[#edf3f1] bg-white px-2 py-1.5 font-mono text-[11px] leading-4 text-[#162422] whitespace-pre-wrap break-all">
              {argsText || formatInlineArgs(typedArgs)}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
});

const GenericToolFallback = memo(function GenericToolFallback(
  props: ToolCallMessagePartProps,
) {
  const [expanded, setExpanded] = useState(false);

  if (isSearchToolName(props.toolName)) {
    return <SearchKnowledgeToolUI {...props} />;
  }

  const { toolName, args, argsText, result, isError, status, artifact } = props;
  const isRunning = result === undefined && status.type === "running";
  const meta = (artifact ?? {}) as ToolArtifactMeta;
  const typedArgs = (args ?? {}) as Record<string, unknown>;
  const preview = summarizeToolArgs(toolName, typedArgs);
  const rawResult =
    typeof result === "string"
      ? result
      : result == null
        ? ""
        : formatInlineArgs(result as Record<string, unknown>);
  const resultPreview =
    rawResult && rawResult.length > 800 ? `${rawResult.slice(0, 800)}…` : rawResult;

  return (
    <div
      data-part-type="tool-call"
      data-tool-ui="fallback"
      data-timeline-item="tool"
      className="mb-1.5 rounded-lg border border-[#e6efec] bg-[#f8fbfa] px-2.5 py-1.5 text-xs transition-colors hover:border-[#d5e5e0]"
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded(current => !current)}
        className="flex w-full items-center justify-between gap-2 text-left select-none"
      >
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[#5b6e6a]" strokeWidth={1.75} />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[#5b6e6a]" strokeWidth={1.75} />
          )}
          <ToolIcon name={toolName} running={isRunning} isError={isError} />
          <span className="shrink-0 whitespace-nowrap font-medium text-[#162422]">
            {friendlyToolName(toolName)}
          </span>
          {preview && (
            <span className="min-w-0 flex-1 truncate text-[#5b6e6a]">{preview}</span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2 text-[11px] tabular-nums text-[#5b6e6a]">
          {isRunning ? (
            <span className="text-[#187a6e]">执行中…</span>
          ) : (
            <>
              {isError ? (
                <span className="text-[#c4363c]">失败</span>
              ) : (
                <span className="inline-flex items-center gap-0.5 text-[#16794f]">
                  <CheckCircle2 className="h-3 w-3" strokeWidth={1.75} />
                  完成
                </span>
              )}
              {typeof meta.duration_ms === "number" && meta.duration_ms > 0 && (
                <span>{formatDuration(meta.duration_ms)}</span>
              )}
            </>
          )}
        </div>
      </button>

      {expanded && (
        <div className="mt-2 space-y-2 border-t border-[#e8f0ed] pt-2">
          <div>
            <p className="mb-0.5 flex items-center gap-1 font-mono text-[10px] text-[#5b6e6a]">
              <Terminal className="h-3 w-3" strokeWidth={1.75} />
              {toolName} · 参数
            </p>
            <pre className="overflow-x-auto rounded border border-[#edf3f1] bg-white px-2 py-1.5 font-mono text-[11px] leading-4 text-[#162422] whitespace-pre-wrap break-all">
              {argsText || formatInlineArgs(typedArgs)}
            </pre>
          </div>
          {!isRunning && (
            <div>
              <p className="mb-0.5 text-[10px] font-medium text-[#5b6e6a]">返回结果</p>
              <pre className="max-h-48 overflow-y-auto rounded border border-[#edf3f1] bg-white px-2 py-1.5 font-mono text-[11px] leading-4 text-[#162422] whitespace-pre-wrap break-words">
                {resultPreview || "（无返回内容）"}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
});

const LegacyStepPart = memo(function LegacyStepPart({
  data,
}: DataMessagePartProps<LegacyStepData>) {
  return (
    <div
      data-part-type="legacy-step"
      data-timeline-item="legacy_step"
      className="mb-1.5 rounded-lg border border-[#e6efec] bg-[#f8fbfa] px-2.5 py-1.5 text-xs"
    >
      <p className="font-medium text-[#162422]">
        {data.title}
        {data.newEvidence ? ` · 新增 ${data.newEvidence} 条证据` : ""}
      </p>
      {data.queries.length > 0 && (
        <p className="mt-1 text-[#5b6e6a]">查询：{data.queries.join("；")}</p>
      )}
      {data.noteText && <p className="mt-1 text-[#9a5b13]">{data.noteText}</p>}
    </div>
  );
});

const PendingStatusPart = memo(function PendingStatusPart({
  data,
}: DataMessagePartProps<PendingStatusData>) {
  return <PendingStatusBar label={data.label} />;
});

const TraceMetaPart = memo(function TraceMetaPart({
  data,
}: DataMessagePartProps<TraceMetaData>) {
  const { onInspect } = useChatPanelContext();

  return (
    <div
      data-part-type="trace-meta"
      className="mb-2 flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11px] text-[#6d827e]"
    >
      <span className="truncate font-medium">{data.summaryLabel}</span>

      <div className="flex shrink-0 items-center gap-2.5">
        {(data.hasUsage || data.totalDurationMs > 0) && (
          <span className="inline-flex items-center gap-1.5 tabular-nums">
            {data.hasUsage && <span>{formatTokens(data.totalTokens)} tokens</span>}
            {data.hasUsage && data.totalDurationMs > 0 && (
              <span className="text-[#c7ddd7]">·</span>
            )}
            {data.totalDurationMs > 0 && (
              <span>{formatDuration(data.totalDurationMs)}</span>
            )}
          </span>
        )}
        {data.hasSteps && (
          <button
            type="button"
            onClick={() => onInspect(data.messageId)}
            className="inline-flex items-center gap-1 rounded-md border border-[#d7e5e0] bg-white px-2 py-0.5 text-[11px] font-medium text-[#187a6e] transition-colors hover:border-[#187a6e]/40 hover:bg-[#e6f4f1] hover:text-[#14554d]"
          >
            <Activity className="h-3 w-3" strokeWidth={1.75} />
            查看执行详情
          </button>
        )}
      </div>
    </div>
  );
});

const AssistantTextPart = memo(function AssistantTextPart({
  text,
  status,
}: TextMessagePartProps) {
  return (
    <div data-part-type="text">
      <MemoDocumentMarkdown markdown={text} />
      {status.type === "running" && (
        <span
          data-streaming-cursor="true"
          aria-hidden="true"
          className="mt-1 inline-block h-4 w-1.5 rounded-xs bg-[#187a6e] align-middle animate-pulse motion-reduce:animate-none"
        />
      )}
    </div>
  );
});

const ASSISTANT_PART_COMPONENTS = {
  Empty: AssistantEmptyPart,
  Reasoning: ReasoningPart,
  Text: AssistantTextPart,
  tools: {
    by_name: {
      search_knowledge: SearchKnowledgeToolUI,
      rag_retrieve: SearchKnowledgeToolUI,
      rag_hybrid_search: SearchKnowledgeToolUI,
    },
    Fallback: GenericToolFallback,
  },
  data: {
    by_name: {
      legacy_step: LegacyStepPart as DataMessagePartComponent,
      pending_status: PendingStatusPart as DataMessagePartComponent,
      trace_meta: TraceMetaPart as DataMessagePartComponent,
    },
  },
};
