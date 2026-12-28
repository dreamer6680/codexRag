export type Citation = {
  document_id: string;
  document_name: string;
  version: number;
  page?: number;
  section?: string;
  excerpt: string;
  confidence: number;
};

export type TokenUsage = {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated?: boolean;
};

export type ToolInvocation = {
  id?: string;
  name: string;
  arguments: Record<string, unknown>;
  result: string;
  status?: "ok" | "error";
  duration_ms?: number;
  hits?: number;
};

export type LiveToolCall = ToolInvocation & {
  round?: number;
  running?: boolean;
};

export type AgentStep = {
  round: number;
  kind?: "agent_round" | "rag_retrieve" | "llm_answer" | "status";
  title?: string | null;
  model?: string | null;
  duration_ms?: number;
  thought?: string | null;
  queries: string[];
  new_evidence: number;
  evidence_total: number;
  usage?: TokenUsage | null;
  tool_calls?: ToolInvocation[];
  note?: string | null;
};

export type ChatMessage = {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  status: "pending" | "completed" | "failed";
  citations: Citation[];
  confidence?: "high" | "medium" | "low" | "none";
  trace?: AgentStep[];
  error?: string | null;
  created_at: string;
  stage?: string | null;
  liveThinking?: string;
  liveThinkingByRound?: Record<number, string>;
  liveToolCalls?: LiveToolCall[];
  optimistic?: boolean;
};

export type ConversationListItem = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
};

export type ConversationDetail = ConversationListItem & {
  summary: string;
  selected_document_ids: string[];
  knowledge_base_ids: string[];
  messages: ChatMessage[];
};

type PendingTurn = {
  conversationId: string;
  question: string;
  userMessageId: string;
  assistantMessageId: string;
  createdAt: string;
};

export function appendPendingTurn(messages: ChatMessage[], turn: PendingTurn) {
  return {
    input: "",
    messages: [
      ...messages,
      {
        id: turn.userMessageId,
        conversation_id: turn.conversationId,
        role: "user" as const,
        content: turn.question,
        status: "completed" as const,
        citations: [],
        confidence: "none" as const,
        created_at: turn.createdAt,
        optimistic: true,
      },
      {
        id: turn.assistantMessageId,
        conversation_id: turn.conversationId,
        role: "assistant" as const,
        content: "",
        status: "pending" as const,
        citations: [],
        confidence: "none" as const,
        created_at: turn.createdAt,
        stage: "正在思考…",
        optimistic: true,
      },
    ],
  };
}

export function completePendingTurn(
  messages: ChatMessage[],
  userMessageId: string,
  assistantMessageId: string,
  savedUser: ChatMessage,
  savedAssistant: ChatMessage,
) {
  return messages.map(item => {
    if (item.id === userMessageId) return savedUser;
    if (item.id === assistantMessageId) return savedAssistant;
    return item;
  });
}

export function failPendingTurn(messages: ChatMessage[], assistantMessageId: string, error: string) {
  return messages.map(item => item.id === assistantMessageId
    ? { ...item, status: "failed" as const, error, stage: null }
    : item);
}

export function applyStreamStarted(
  messages: ChatMessage[],
  userTempId: string,
  assistantTempId: string,
  savedUser: ChatMessage,
  savedAssistant: ChatMessage,
): ChatMessage[] {
  return messages.map(item => {
    if (item.id === userTempId) return { ...savedUser, optimistic: false };
    if (item.id === assistantTempId) {
      return {
        ...savedAssistant,
        content: item.content || savedAssistant.content,
        stage: item.stage ?? "正在思考…",
        liveThinking: item.liveThinking,
        liveThinkingByRound: item.liveThinkingByRound,
        liveToolCalls: item.liveToolCalls,
        optimistic: false,
      };
    }
    return item;
  });
}

export function applyStreamStatus(
  messages: ChatMessage[],
  assistantMessageId: string,
  stage: string,
): ChatMessage[] {
  return messages.map(item =>
    item.id === assistantMessageId ? { ...item, stage } : item,
  );
}

export function appendStreamDelta(
  messages: ChatMessage[],
  assistantMessageId: string,
  delta: string,
): ChatMessage[] {
  if (!delta) return messages;
  return messages.map(item =>
    item.id === assistantMessageId
      ? { ...item, content: `${item.content}${delta}`, stage: "正在生成回答…" }
      : item,
  );
}

export function clearStreamDelta(
  messages: ChatMessage[],
  assistantMessageId: string,
): ChatMessage[] {
  return messages.map(item =>
    item.id === assistantMessageId ? { ...item, content: "" } : item,
  );
}

export function appendStreamThinking(
  messages: ChatMessage[],
  assistantMessageId: string,
  delta: string,
  round = 1,
): ChatMessage[] {
  if (!delta) return messages;
  return messages.map(item => {
    if (item.id !== assistantMessageId) return item;
    const byRound = { ...(item.liveThinkingByRound ?? {}) };
    byRound[round] = `${byRound[round] ?? ""}${delta}`;
    return {
      ...item,
      liveThinking: `${item.liveThinking ?? ""}${delta}`,
      liveThinkingByRound: byRound,
      stage: "深度思考中…",
    };
  });
}

export function applyStreamToolStart(
  messages: ChatMessage[],
  assistantMessageId: string,
  call: { id: string; name: string; arguments: Record<string, unknown>; round?: number },
): ChatMessage[] {
  return messages.map(item => {
    if (item.id !== assistantMessageId) return item;
    const existing = item.liveToolCalls ?? [];
    const nextCall: LiveToolCall = {
      id: call.id,
      name: call.name,
      arguments: call.arguments,
      result: "",
      round: call.round,
      running: true,
    };
    const index = existing.findIndex(entry => entry.id && entry.id === call.id);
    const liveToolCalls =
      index >= 0
        ? existing.map((entry, idx) => (idx === index ? nextCall : entry))
        : [...existing, nextCall];
    return { ...item, liveToolCalls };
  });
}

export function applyStreamToolEnd(
  messages: ChatMessage[],
  assistantMessageId: string,
  invocation: ToolInvocation,
  round?: number,
): ChatMessage[] {
  return messages.map(item => {
    if (item.id !== assistantMessageId) return item;
    const existing = item.liveToolCalls ?? [];
    const finished: LiveToolCall = { ...invocation, round, running: false };
    const index = existing.findIndex(entry => entry.id && invocation.id && entry.id === invocation.id);
    const liveToolCalls =
      index >= 0
        ? existing.map((entry, idx) => (idx === index ? finished : entry))
        : [...existing, finished];
    return { ...item, liveToolCalls };
  });
}

export function appendStreamStep(
  messages: ChatMessage[],
  assistantMessageId: string,
  step: AgentStep,
): ChatMessage[] {
  return messages.map(item => {
    if (item.id !== assistantMessageId) return item;
    const currentTrace = item.trace ?? [];
    return {
      ...item,
      trace: [...currentTrace, step],
    };
  });
}

export function replaceAssistantMessage(
  messages: ChatMessage[],
  assistantMessageId: string,
  savedAssistant: ChatMessage,
): ChatMessage[] {
  return messages.map(item =>
    item.id === assistantMessageId
      ? { ...savedAssistant, stage: null, optimistic: false }
      : item,
  );
}

export function prepareRegenerateTurn(
  messages: ChatMessage[],
  assistantMessageId: string,
): ChatMessage[] {
  const index = messages.findIndex(item => item.id === assistantMessageId);
  if (index === -1) return messages;
  return messages.slice(0, index + 1).map(item =>
    item.id === assistantMessageId
      ? {
          ...item,
          content: "",
          status: "pending" as const,
          citations: [],
          confidence: "none" as const,
          trace: [],
          error: null,
          stage: "正在重新思考…",
          liveThinking: "",
          liveThinkingByRound: {},
          liveToolCalls: [],
        }
      : item,
  );
}

export function cancelPendingTurn(
  messages: ChatMessage[],
  assistantMessageId: string,
): ChatMessage[] {
  return messages.map(item => {
    if (item.id !== assistantMessageId || item.status !== "pending") return item;
    const liveToolCalls = item.liveToolCalls?.map(call =>
      call.running ? { ...call, running: false } : call,
    );
    if (item.content.trim()) {
      return {
        ...item,
        status: "completed" as const,
        stage: null,
        error: null,
        liveToolCalls,
      };
    }
    return {
      ...item,
      status: "failed" as const,
      stage: null,
      error: "已停止生成",
      liveToolCalls,
    };
  });
}
