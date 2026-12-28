import type { AgentStep, ChatMessage, ConversationListItem, ToolInvocation } from "@/lib/chat-state";

export type ChatStreamEvent =
  | {
      type: "turn_started";
      conversation: ConversationListItem;
      user_message: ChatMessage;
      assistant_message: ChatMessage;
    }
  | {
      type: "status";
      stage?: string;
      message: string;
    }
  | {
      type: "thinking_delta";
      round?: number;
      delta: string;
    }
  | {
      type: "tool_start";
      round?: number;
      id: string;
      name: string;
      arguments: Record<string, unknown>;
    }
  | {
      type: "tool_end";
      round?: number;
      invocation: ToolInvocation;
    }
  | {
      type: "step";
      step: AgentStep;
    }
  | {
      type: "delta";
      delta: string;
    }
  | {
      type: "clear_delta";
    }
  | {
      type: "done";
      conversation: ConversationListItem;
      user_message: ChatMessage;
      assistant_message: ChatMessage;
    }
  | {
      type: "error";
      error: string;
      conversation?: ConversationListItem;
      user_message?: ChatMessage;
      assistant_message?: ChatMessage;
    };

export type ChatStreamHandlers = {
  onTurnStarted?: (event: Extract<ChatStreamEvent, { type: "turn_started" }>) => void;
  onStatus?: (event: Extract<ChatStreamEvent, { type: "status" }>) => void;
  onThinkingDelta?: (event: Extract<ChatStreamEvent, { type: "thinking_delta" }>) => void;
  onToolStart?: (event: Extract<ChatStreamEvent, { type: "tool_start" }>) => void;
  onToolEnd?: (event: Extract<ChatStreamEvent, { type: "tool_end" }>) => void;
  onStep?: (event: Extract<ChatStreamEvent, { type: "step" }>) => void;
  onDelta?: (delta: string) => void;
  onClearDelta?: () => void;
  onDone?: (event: Extract<ChatStreamEvent, { type: "done" }>) => void;
  onError?: (event: Extract<ChatStreamEvent, { type: "error" }>) => void;
};

async function readErrorMessage(response: Response): Promise<string> {
  const text = await response.text().catch(() => "");
  if (!text) return `请求失败 (${response.status})`;
  try {
    const parsed = JSON.parse(text) as { detail?: unknown; message?: unknown };
    if (typeof parsed.detail === "string" && parsed.detail) return parsed.detail;
    if (typeof parsed.message === "string" && parsed.message) return parsed.message;
  } catch {
    // Plain text fallback.
  }
  return text;
}

function dispatchEvent(event: ChatStreamEvent, handlers: ChatStreamHandlers) {
  switch (event.type) {
    case "turn_started":
      handlers.onTurnStarted?.(event);
      break;
    case "status":
      handlers.onStatus?.(event);
      break;
    case "thinking_delta":
      handlers.onThinkingDelta?.(event);
      break;
    case "tool_start":
      handlers.onToolStart?.(event);
      break;
    case "tool_end":
      handlers.onToolEnd?.(event);
      break;
    case "step":
      handlers.onStep?.(event);
      break;
    case "delta":
      handlers.onDelta?.(event.delta);
      break;
    case "clear_delta":
      handlers.onClearDelta?.();
      break;
    case "done":
      handlers.onDone?.(event);
      break;
    case "error":
      handlers.onError?.(event);
      break;
  }
}

export interface ChatStreamRequestOptions {
  question?: string;
  thinking?: boolean;
  agent_id?: string | null;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export function buildChatRequestHeaders(
  headers?: Record<string, string>,
): Record<string, string> {
  const merged: Record<string, string> = {
    "content-type": "application/json",
    accept: "text/event-stream",
  };
  if (headers) {
    for (const [key, value] of Object.entries(headers)) {
      if (value) {
        merged[key] = value;
      }
    }
  }
  return merged;
}

export function buildChatRequestBody(options: {
  question?: string;
  thinking?: boolean;
  agent_id?: string | null;
}): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (options.question !== undefined) {
    body.question = options.question;
  }
  if (options.thinking !== undefined) {
    body.thinking = options.thinking;
  }
  if (options.agent_id) {
    body.agent_id = options.agent_id;
  }
  return body;
}

export class ChatStreamError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ChatStreamError";
    this.status = status;
  }
}

export async function readChatStream(
  response: Response,
  handlers: ChatStreamHandlers,
): Promise<void>;
export async function readChatStream(
  url: string,
  options: ChatStreamRequestOptions,
  handlers: ChatStreamHandlers,
): Promise<void>;
export async function readChatStream(
  responseOrUrl: Response | string,
  handlersOrOptions: ChatStreamHandlers | ChatStreamRequestOptions,
  maybeHandlers?: ChatStreamHandlers,
): Promise<void> {
  let response: Response;
  let handlers: ChatStreamHandlers;

  if (typeof responseOrUrl === "string") {
    const options = (handlersOrOptions ?? {}) as ChatStreamRequestOptions;
    handlers = maybeHandlers ?? {};
    response = await fetch(responseOrUrl, {
      method: "POST",
      headers: buildChatRequestHeaders(options.headers),
      body: JSON.stringify(buildChatRequestBody(options)),
      signal: options.signal,
    });
  } else {
    response = responseOrUrl;
    handlers = handlersOrOptions as ChatStreamHandlers;
  }
  if (!response.ok) {
    const message = await readErrorMessage(response);
    throw new ChatStreamError(
      response.status === 401 ? "登录已过期，请重新登录" : message,
      response.status,
    );
  }

  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    const payload = (await response.json()) as {
      conversation: ConversationListItem;
      user_message: ChatMessage;
      assistant_message?: ChatMessage;
    };
    if (!payload.assistant_message) {
      throw new Error("服务未返回有效回答消息");
    }
    if (payload.assistant_message.status === "failed") {
      handlers.onError?.({
        type: "error",
        error: payload.assistant_message.error || "回答生成失败，请稍后重试",
        conversation: payload.conversation,
        user_message: payload.user_message,
        assistant_message: payload.assistant_message,
      });
    } else {
      handlers.onDone?.({
        type: "done",
        conversation: payload.conversation,
        user_message: payload.user_message,
        assistant_message: payload.assistant_message,
      });
    }
    return;
  }

  if (!response.body) {
    throw new Error("响应流不可用");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const flushBlock = (block: string) => {
    const dataLines: string[] = [];
    for (const line of block.split(/\r?\n/)) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("data:")) {
        // Per SSE spec, strip at most one optional leading space after `data:`.
        dataLines.push(line.slice(5).replace(/^ /, ""));
      }
      // Safely ignore event:, id:, retry:, and unknown fields.
    }
    if (!dataLines.length) return;
    const raw = dataLines.join("\n").trim();
    if (!raw || raw === "[DONE]") return;
    try {
      const parsed = JSON.parse(raw) as ChatStreamEvent;
      dispatchEvent(parsed, handlers);
    } catch {
      // Ignore malformed SSE comment/heartbeat frames.
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        flushBlock(block);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      flushBlock(buffer);
    }
  } finally {
    reader.releaseLock();
  }
}
