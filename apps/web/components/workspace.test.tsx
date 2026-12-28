// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/app/login/actions", () => ({
  signOut: vi.fn(),
}));

import { Workspace } from "./workspace";

const documents = [
  {
    document_id: "doc-1",
    document_name: "员工手册.pdf",
    version: 1,
    parser: "pypdf",
    status: "ready" as const,
    knowledge_base_id: "kb-1",
    knowledge_base_name: "人事制度",
    chunk_count: 12,
  },
  {
    document_id: "doc-2",
    document_name: "接口规范.md",
    version: 1,
    parser: "markdown",
    status: "ready" as const,
    knowledge_base_id: "kb-2",
    knowledge_base_name: "研发文档",
    chunk_count: 8,
  },
];

const knowledgeBases = [
  { id: "kb-1", name: "人事制度", document_count: 1 },
  { id: "kb-2", name: "研发文档", document_count: 1 },
];

const existingConversation = {
  id: "conv-existing",
  title: "历史对话",
  created_at: "2026-08-17T00:00:00Z",
  updated_at: "2026-08-17T00:01:00Z",
};

const existingDetail = {
  ...existingConversation,
  summary: "",
  selected_document_ids: ["doc-2"],
  knowledge_base_ids: ["kb-2"],
  messages: [
    {
      id: "msg-u-1",
      conversation_id: "conv-existing",
      role: "user" as const,
      content: "旧问题",
      status: "completed" as const,
      citations: [],
      confidence: "none" as const,
      created_at: "2026-08-17T00:00:00Z",
    },
    {
      id: "msg-a-1",
      conversation_id: "conv-existing",
      role: "assistant" as const,
      content: "旧回答内容",
      status: "completed" as const,
      citations: [],
      confidence: "high" as const,
      created_at: "2026-08-17T00:01:00Z",
    },
  ],
};

function setNativeInputValue(element: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto =
    element instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
  descriptor?.set?.call(element, value);
  element.dispatchEvent(new Event("input", { bubbles: true }));
  element.dispatchEvent(new Event("change", { bubbles: true }));
}

function sseResponse(events: Array<Record<string, unknown>>): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      for (const event of events) {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify(event)}\n\n`));
      }
      controller.close();
    },
  });
  return new Response(body, {
    status: 200,
    headers: { "content-type": "text/event-stream; charset=utf-8" },
  });
}

function findComposerInput(root: ParentNode): HTMLTextAreaElement {
  const textarea = root.querySelector<HTMLTextAreaElement>(
    'textarea[placeholder="继续提问，或引用上一条回答中的内容…"]',
  );
  if (!textarea) throw new Error("Chat composer textarea not found");
  return textarea;
}

function findButton(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(
    item => item.textContent?.trim() === label,
  );
  if (!button) throw new Error(`Button "${label}" not found`);
  return button;
}

async function selectFilterOption(root: ParentNode, triggerSubstring: string, optionLabel: string) {
  const trigger = Array.from(root.querySelectorAll("button")).find(btn =>
    btn.textContent?.includes(triggerSubstring),
  );
  if (!trigger) throw new Error(`Filter trigger containing "${triggerSubstring}" not found`);
  await act(async () => {
    trigger.click();
  });
  const option = Array.from(document.body.querySelectorAll("[cmdk-item], [role='option'], button"))
    .find(el => el !== trigger && el.textContent?.includes(optionLabel)) as HTMLElement | undefined;
  if (!option) throw new Error(`Filter option "${optionLabel}" not found`);
  await act(async () => {
    option.click();
  });
}

function mockWorkspaceApi(
  customHandler?: (url: string, init?: RequestInit) => Response | Promise<Response> | null,
) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const custom = customHandler ? await customHandler(url, init) : null;
    if (custom) return custom;

    if (url === "/api/documents" && (!init?.method || init.method === "GET")) {
      return new Response(JSON.stringify({ documents }), { status: 200 });
    }
    if (url === "/api/knowledge-bases" && (!init?.method || init.method === "GET")) {
      return new Response(JSON.stringify({ knowledge_bases: knowledgeBases }), { status: 200 });
    }
    if (url === "/api/conversations" && (!init?.method || init.method === "GET")) {
      return new Response(JSON.stringify({ conversations: [existingConversation] }), { status: 200 });
    }
    if (url === `/api/conversations/${existingConversation.id}` && (!init?.method || init.method === "GET")) {
      return new Response(JSON.stringify(existingDetail), { status: 200 });
    }

    throw new Error(`Unexpected fetch: ${init?.method ?? "GET"} ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("Workspace lazy new-chat draft workflow", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    if (!HTMLElement.prototype.hasPointerCapture) {
      HTMLElement.prototype.hasPointerCapture = () => false;
    }
    if (!HTMLElement.prototype.releasePointerCapture) {
      HTMLElement.prototype.releasePointerCapture = () => undefined;
    }
    if (!HTMLElement.prototype.scrollIntoView) {
      HTMLElement.prototype.scrollIntoView = () => undefined;
    }
    if (typeof globalThis.ResizeObserver === "undefined") {
      globalThis.ResizeObserver = class ResizeObserver {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
    window.history.replaceState(null, "", "/");
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
    vi.unstubAllGlobals();
  });

  it("switches to an empty chat draft on clicking 新建聊天 without calling POST /api/conversations", async () => {
    const fetchMock = mockWorkspaceApi();
    const root = createRoot(container);

    await act(async () => {
      root.render(<Workspace />);
    });

    expect(container.textContent).toContain("旧回答内容");
    expect(container.textContent).toContain("可访问 1/2 个知识库");
    expect(container.textContent).toContain("已选 1 个文档");

    await act(async () => {
      findButton(container, "新建聊天").click();
    });

    expect(container.textContent).toContain("开始一段有记忆的问答");
    expect(container.textContent).not.toContain("旧回答内容");
    expect(container.textContent).toContain("可访问全部 2 个知识库");
    expect(container.textContent).toContain("全部我的文档");

    const postConversationCalls = fetchMock.mock.calls.filter(
      ([url, init]) => url === "/api/conversations" && init?.method === "POST",
    );
    expect(postConversationCalls).toHaveLength(0);

    act(() => root.unmount());
  });

  it("updates knowledge-base and document filters locally on a new draft chat without calling POST or PATCH", async () => {
    const fetchMock = mockWorkspaceApi();
    const root = createRoot(container);

    await act(async () => {
      root.render(<Workspace />);
    });

    await act(async () => {
      findButton(container, "新建聊天").click();
    });

    await selectFilterOption(container, "可访问全部", "人事制度");
    expect(container.textContent).toContain("可访问 1/2 个知识库");

    await selectFilterOption(container, "全部我的文档", "员工手册.pdf");
    expect(container.textContent).toContain("已选 1 个文档");

    const mutationCalls = fetchMock.mock.calls.filter(
      ([url, init]) =>
        (url === "/api/conversations" && init?.method === "POST") ||
        (String(url).startsWith("/api/conversations/") && init?.method === "PATCH"),
    );
    expect(mutationCalls).toHaveLength(0);

    act(() => root.unmount());
  });

  it("lazily creates the conversation, syncs draft filters, sends the message, and shows the AI-summarized title", async () => {
    const callOrder: string[] = [];
    const fetchMock = mockWorkspaceApi((url, init) => {
      const method = init?.method ?? "GET";
      if (url === "/api/conversations" && method === "POST") {
        callOrder.push("POST /api/conversations");
        return new Response(
          JSON.stringify({
            id: "conv-new",
            title: "新对话",
            created_at: "2026-08-18T00:00:00Z",
            updated_at: "2026-08-18T00:00:00Z",
          }),
          { status: 201 },
        );
      }
      if (url === "/api/conversations/conv-new" && method === "PATCH") {
        callOrder.push("PATCH /api/conversations/conv-new");
        const body = JSON.parse(String(init?.body));
        return new Response(
          JSON.stringify({
            id: "conv-new",
            title: "新对话",
            summary: "",
            selected_document_ids: body.document_ids ?? [],
            knowledge_base_ids: body.knowledge_base_ids ?? [],
            messages: [],
            created_at: "2026-08-18T00:00:00Z",
            updated_at: "2026-08-18T00:00:01Z",
          }),
          { status: 200 },
        );
      }
      if (url === "/api/conversations/conv-new/messages/stream" && method === "POST") {
        callOrder.push("POST /api/conversations/conv-new/messages/stream");
        const body = JSON.parse(String(init?.body));
        const userMessage = {
          id: "msg-u-new",
          conversation_id: "conv-new",
          role: "user",
          content: body.question,
          status: "completed",
          citations: [],
          confidence: "none",
          created_at: "2026-08-18T00:00:02Z",
        };
        const pendingAssistant = {
          id: "msg-a-new",
          conversation_id: "conv-new",
          role: "assistant",
          content: "",
          status: "pending",
          citations: [],
          confidence: "none",
          created_at: "2026-08-18T00:00:02Z",
        };
        return sseResponse([
          {
            type: "turn_started",
            conversation: {
              id: "conv-new",
              title: "年假需要提前几天申请？",
              created_at: "2026-08-18T00:00:00Z",
              updated_at: "2026-08-18T00:00:01Z",
            },
            user_message: userMessage,
            assistant_message: pendingAssistant,
          },
          { type: "status", stage: "generating", message: "已定位 1 条证据，正在生成回答…" },
          { type: "delta", delta: "年假需提前 " },
          { type: "delta", delta: "3 个工作日提交申请。" },
          {
            type: "done",
            conversation: {
              id: "conv-new",
              title: "年假审批流程",
              created_at: "2026-08-18T00:00:00Z",
              updated_at: "2026-08-18T00:00:02Z",
            },
            user_message: userMessage,
            assistant_message: {
              ...pendingAssistant,
              content: "年假需提前 3 个工作日提交申请。",
              status: "completed",
              confidence: "high",
            },
          },
        ]);
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    await act(async () => {
      findButton(container, "新建聊天").click();
    });

    await selectFilterOption(container, "可访问全部", "人事制度");
    await selectFilterOption(container, "全部我的文档", "员工手册.pdf");

    const questionInput = findComposerInput(container);

    await act(async () => {
      setNativeInputValue(questionInput, "年假需要提前几天申请？");
    });

    await act(async () => {
      findButton(container, "发送").click();
    });

    expect(callOrder).toEqual([
      "POST /api/conversations",
      "PATCH /api/conversations/conv-new",
      "POST /api/conversations/conv-new/messages/stream",
    ]);

    const patchCall = fetchMock.mock.calls.find(
      ([url, init]) => url === "/api/conversations/conv-new" && init?.method === "PATCH",
    );
    expect(JSON.parse(String(patchCall?.[1]?.body))).toEqual({
      document_ids: ["doc-1"],
      knowledge_base_ids: ["kb-1"],
    });

    const sendCall = fetchMock.mock.calls.find(
      ([url, init]) => url === "/api/conversations/conv-new/messages/stream" && init?.method === "POST",
    );
    expect(JSON.parse(String(sendCall?.[1]?.body))).toEqual({
      question: "年假需要提前几天申请？",
    });

    const sidebar = container.querySelector("aside");
    expect(sidebar?.textContent).toContain("年假审批流程");
    expect(container.textContent).toContain("年假需提前 3 个工作日提交申请。");
    expect(container.textContent).toContain("可访问 1/2 个知识库");
    expect(container.textContent).toContain("已选 1 个文档");

    act(() => root.unmount());
  });

  it("preserves user input and shows a notice if lazy conversation creation fails", async () => {
    mockWorkspaceApi((url, init) => {
      if (url === "/api/conversations" && init?.method === "POST") {
        return new Response(JSON.stringify({ detail: "后端暂时不可用" }), { status: 503 });
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    await act(async () => {
      findButton(container, "新建聊天").click();
    });

    const questionInput = findComposerInput(container);

    await act(async () => {
      setNativeInputValue(questionInput, "保留这段未发出的问题");
    });

    await act(async () => {
      findButton(container, "发送").click();
    });

    expect(container.textContent).toContain("后端暂时不可用");
    expect(findComposerInput(container).value).toBe("保留这段未发出的问题");
    expect(findButton(container, "发送").disabled).toBe(false);

    act(() => root.unmount());
  });

  it("prevents duplicate conversation creation when submit is triggered twice in flight", async () => {
    let resolveCreate!: (response: Response) => void;
    const createPromise = new Promise<Response>(resolve => {
      resolveCreate = resolve;
    });

    const fetchMock = mockWorkspaceApi((url, init) => {
      if (url === "/api/conversations" && init?.method === "POST") {
        return createPromise;
      }
      if (url === "/api/conversations/conv-once/messages/stream" && init?.method === "POST") {
        return sseResponse([
          {
            type: "done",
            conversation: {
              id: "conv-once",
              title: "单次创建",
              created_at: "2026-08-18T00:00:00Z",
              updated_at: "2026-08-18T00:00:01Z",
            },
            user_message: {
              id: "u1",
              conversation_id: "conv-once",
              role: "user",
              content: "测试防重",
              status: "completed",
              citations: [],
              confidence: "none",
              created_at: "2026-08-18T00:00:01Z",
            },
            assistant_message: {
              id: "a1",
              conversation_id: "conv-once",
              role: "assistant",
              content: "已收到",
              status: "completed",
              citations: [],
              confidence: "none",
              created_at: "2026-08-18T00:00:01Z",
            },
          },
        ]);
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    await act(async () => {
      findButton(container, "新建聊天").click();
    });

    const questionInput = findComposerInput(container);
    const form = questionInput.closest("form");
    if (!form) throw new Error("Chat form not found");

    await act(async () => {
      setNativeInputValue(questionInput, "测试防重");
    });

    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });

    await act(async () => {
      resolveCreate(
        new Response(
          JSON.stringify({
            id: "conv-once",
            title: "新对话",
            created_at: "2026-08-18T00:00:00Z",
            updated_at: "2026-08-18T00:00:00Z",
          }),
          { status: 201 },
        ),
      );
      await Promise.resolve();
    });

    const postConversationCalls = fetchMock.mock.calls.filter(
      ([url, init]) => url === "/api/conversations" && init?.method === "POST",
    );
    expect(postConversationCalls).toHaveLength(1);

    act(() => root.unmount());
  });

  it("ignores stale openConversation response if user clicks 新建聊天 while it is in flight", async () => {
    let resolveDetail!: (response: Response) => void;
    const detailPromise = new Promise<Response>(resolve => {
      resolveDetail = resolve;
    });

    mockWorkspaceApi((url, init) => {
      if (url === `/api/conversations/${existingConversation.id}` && (!init?.method || init.method === "GET")) {
        return detailPromise;
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    await act(async () => {
      findButton(container, "新建聊天").click();
    });

    await act(async () => {
      resolveDetail(new Response(JSON.stringify(existingDetail), { status: 200 }));
      await Promise.resolve();
    });

    expect(container.textContent).toContain("开始一段有记忆的问答");
    expect(container.textContent).not.toContain("旧回答内容");
    expect(container.textContent).toContain("可访问全部 2 个知识库");
    expect(container.textContent).toContain("全部我的文档");

    act(() => root.unmount());
  });

  it("supports deleting a conversation from the sidebar with inline confirmation", async () => {
    const fetchMock = mockWorkspaceApi((url, init) => {
      if (url === `/api/conversations/${existingConversation.id}` && init?.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    expect(container.textContent).toContain("旧回答内容");

    const deleteTrigger = container.querySelector<HTMLButtonElement>(
      `button[aria-label="删除对话 ${existingConversation.title}"]`,
    );
    expect(deleteTrigger).not.toBeNull();
    await act(async () => {
      deleteTrigger?.click();
    });

    await act(async () => {
      findButton(container, "确认删除").click();
    });

    const deleteCalls = fetchMock.mock.calls.filter(
      ([url, init]) => url === `/api/conversations/${existingConversation.id}` && init?.method === "DELETE",
    );
    expect(deleteCalls).toHaveLength(1);
    expect(container.textContent).toContain("开始一段有记忆的问答");
    expect(container.textContent).not.toContain("旧回答内容");

    act(() => root.unmount());
  });

  it("retries a failed response and regenerates a completed answer without duplicating user turns", async () => {
    let streamCount = 0;
    const fetchMock = mockWorkspaceApi((url, init) => {
      if (url === `/api/conversations/${existingConversation.id}/messages/stream` && init?.method === "POST") {
        streamCount += 1;
        const userMsg = {
          id: "msg-u-2",
          conversation_id: existingConversation.id,
          role: "user",
          content: "重试测试问题",
          status: "completed",
          citations: [],
          confidence: "none",
          created_at: "2026-08-18T00:00:01Z",
        };
        return sseResponse([
          {
            type: "turn_started",
            conversation: existingConversation,
            user_message: userMsg,
            assistant_message: {
              id: "msg-a-2",
              conversation_id: existingConversation.id,
              role: "assistant",
              content: "",
              status: "pending",
              citations: [],
              confidence: "none",
              created_at: "2026-08-18T00:00:01Z",
            },
          },
          {
            type: "error",
            error: "模型服务超时",
            conversation: existingConversation,
            user_message: userMsg,
            assistant_message: {
              id: "msg-a-2",
              conversation_id: existingConversation.id,
              role: "assistant",
              content: "",
              status: "failed",
              error: "模型服务超时",
              citations: [],
              confidence: "none",
              created_at: "2026-08-18T00:00:01Z",
            },
          },
        ]);
      }
      if (
        url === `/api/conversations/${existingConversation.id}/messages/msg-a-2/regenerate` &&
        init?.method === "POST"
      ) {
        return sseResponse([
          { type: "delta", delta: "重试后的完整回答" },
          {
            type: "done",
            conversation: existingConversation,
            user_message: {
              id: "msg-u-2",
              conversation_id: existingConversation.id,
              role: "user",
              content: "重试测试问题",
              status: "completed",
              citations: [],
              confidence: "none",
              created_at: "2026-08-18T00:00:01Z",
            },
            assistant_message: {
              id: "msg-a-2",
              conversation_id: existingConversation.id,
              role: "assistant",
              content: "重试后的完整回答",
              status: "completed",
              citations: [],
              confidence: "high",
              created_at: "2026-08-18T00:00:02Z",
            },
          },
        ]);
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    const textarea = findComposerInput(container);
    await act(async () => {
      setNativeInputValue(textarea, "重试测试问题");
    });
    await act(async () => {
      findButton(container, "发送").click();
    });

    expect(streamCount).toBe(1);
    expect(container.textContent).toContain("模型服务超时");

    const retryButton = findButton(container, "重试");
    await act(async () => {
      retryButton.click();
    });

    expect(container.textContent).toContain("重试后的完整回答");
    expect(container.textContent).not.toContain("模型服务超时");
    const regenCalls = fetchMock.mock.calls.filter(
      ([url, init]) =>
        url === `/api/conversations/${existingConversation.id}/messages/msg-a-2/regenerate` &&
        init?.method === "POST",
    );
    expect(regenCalls).toHaveLength(1);
    expect(container.textContent?.split("重试测试问题").length).toBe(2);

    const regenerateButtons = Array.from(
      container.querySelectorAll<HTMLButtonElement>('button[aria-label="重新生成回答"]'),
    );
    expect(regenerateButtons.length).toBeGreaterThanOrEqual(2);
    await act(async () => {
      regenerateButtons[regenerateButtons.length - 1]?.click();
    });
    const regenCallsAfter = fetchMock.mock.calls.filter(
      ([url, init]) =>
        url === `/api/conversations/${existingConversation.id}/messages/msg-a-2/regenerate` &&
        init?.method === "POST",
    );
    expect(regenCallsAfter).toHaveLength(2);

    act(() => root.unmount());
  });

  it("forks a new conversation from a specific message record and switches to it", async () => {
    const forkedDetail = {
      id: "conv-forked",
      title: "历史对话（分支）",
      created_at: "2026-08-18T00:00:00Z",
      updated_at: "2026-08-18T00:00:00Z",
      summary: "",
      selected_document_ids: ["doc-2"],
      knowledge_base_ids: ["kb-2"],
      messages: [
        {
          id: "msg-u-fork",
          conversation_id: "conv-forked",
          role: "user",
          content: "旧问题",
          status: "completed",
          citations: [],
          confidence: "none",
          created_at: "2026-08-17T00:00:00Z",
        },
        {
          id: "msg-a-fork",
          conversation_id: "conv-forked",
          role: "assistant",
          content: "旧回答内容",
          status: "completed",
          citations: [],
          confidence: "high",
          created_at: "2026-08-17T00:01:00Z",
        },
      ],
    };

    const fetchMock = mockWorkspaceApi((url, init) => {
      if (url === `/api/conversations/${existingConversation.id}/fork` && init?.method === "POST") {
        return new Response(JSON.stringify(forkedDetail), { status: 201 });
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    const forkBtn = container.querySelector<HTMLButtonElement>(
      'button[aria-label="从此回答切出新会话"]',
    );
    expect(forkBtn).not.toBeNull();
    await act(async () => {
      forkBtn?.click();
    });

    const forkCall = fetchMock.mock.calls.find(
      ([url, init]) => url === `/api/conversations/${existingConversation.id}/fork` && init?.method === "POST",
    );
    expect(forkCall).toBeTruthy();
    expect(JSON.parse(String(forkCall?.[1]?.body))).toEqual({
      up_to_message_id: "msg-a-1",
    });

    const sidebar = container.querySelector("aside");
    expect(sidebar?.textContent).toContain("历史对话（分支）");
    expect(container.textContent).toContain("已从当前记录切出新会话「历史对话（分支）」");
    expect(container.textContent).toContain("旧回答内容");

    act(() => root.unmount());
  });

  it("locks chat and documents into a single-screen viewport and paginates documents", async () => {
    const manyDocs = Array.from({ length: 19 }, (_, index) => ({
      document_id: `doc-${index + 1}`,
      document_name: `资料文档-${String(index + 1).padStart(2, "0")}.pdf`,
      status: "ready",
      parser: "pdf",
      chunk_count: 10 + index,
      knowledge_base_id: index < 12 ? "kb-1" : "kb-2",
    }));

    mockWorkspaceApi(url => {
      if (url === "/api/documents") {
        return new Response(JSON.stringify({ documents: manyDocs }), { status: 200 });
      }
      if (url === "/api/knowledge-bases") {
        return new Response(
          JSON.stringify({
            knowledge_bases: [
              { id: "kb-1", name: "产品资料", document_count: 12 },
              { id: "kb-2", name: "技术文档", document_count: 7 },
            ],
          }),
          { status: 200 },
        );
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    // Outer shell locks to one viewport height; chat messages viewport scrolls internally.
    const shell = container.firstElementChild;
    expect(shell?.className).toContain("h-dvh");
    expect(shell?.className).toContain("overflow-hidden");
    const chatViewport = container.querySelector('[data-chat-scroll-viewport="true"]');
    expect(chatViewport?.className).toContain("overflow-y-auto");
    expect(chatViewport?.className).toContain("flex-1");

    // Switch to Documents view.
    const docsNavBtn = Array.from(container.querySelectorAll("nav button")).find(btn =>
      btn.textContent?.includes("我的文档"),
    ) as HTMLButtonElement | undefined;
    expect(docsNavBtn).toBeDefined();
    await act(async () => {
      docsNavBtn?.click();
    });

    const rowsPage1 = container.querySelectorAll("tbody tr");
    expect(rowsPage1).toHaveLength(8);
    expect(container.textContent).toContain("资料文档-01.pdf");
    expect(container.textContent).toContain("资料文档-08.pdf");
    expect(container.textContent).not.toContain("资料文档-09.pdf");
    expect(container.textContent).toContain("第 1–8 条，共 19 份");

    // Go to page 2.
    const nextBtn = container.querySelector<HTMLButtonElement>('button[aria-label="下一页"]');
    expect(nextBtn?.disabled).toBe(false);
    await act(async () => {
      nextBtn?.click();
    });
    expect(container.querySelectorAll("tbody tr")).toHaveLength(8);
    expect(container.textContent).toContain("资料文档-09.pdf");
    expect(container.textContent).toContain("第 9–16 条，共 19 份");

    // Jump to page 3 (last page, 3 items).
    const page3Btn = container.querySelector<HTMLButtonElement>('button[aria-label="第 3 页"]');
    await act(async () => {
      page3Btn?.click();
    });
    expect(container.querySelectorAll("tbody tr")).toHaveLength(3);
    expect(container.textContent).toContain("资料文档-17.pdf");
    expect(container.textContent).toContain("资料文档-19.pdf");
    expect(container.querySelector<HTMLButtonElement>('button[aria-label="下一页"]')?.disabled).toBe(
      true,
    );

    // No manual page-size selector; table container allows overflow-y-auto as a safety net against clipping.
    expect(container.querySelector('select[aria-label="每页显示条数"]')).toBeNull();
    const tableContainer = container.querySelector<HTMLDivElement>(
      '[data-documents-table-container="true"]',
    );
    expect(tableContainer?.className).toContain("overflow-y-auto");

    // Chat viewport must not carry vertical padding directly (which causes empty-state scroll with min-h-full).
    expect(chatViewport?.className).not.toContain("py-6");

    // Filtering by knowledge base resets back to page 1 and updates total.
    const kb2FilterBtn = Array.from(container.querySelectorAll("button")).find(btn =>
      btn.textContent?.includes("技术文档"),
    ) as HTMLButtonElement | undefined;
    await act(async () => {
      kb2FilterBtn?.click();
    });
    expect(container.querySelectorAll("tbody tr")).toHaveLength(7);
    expect(container.textContent).toContain("资料文档-13.pdf");
    expect(container.textContent).toContain("第 1–7 条，共 7 份");

    act(() => root.unmount());
  });

  it("sends thinking option on regenerate and restores later turns if regenerate fails before confirmation", async () => {
    const multiTurnDetail = {
      ...existingDetail,
      messages: [
        ...existingDetail.messages,
        {
          id: "msg-u-later",
          conversation_id: "conv-existing",
          role: "user" as const,
          content: "后续追问",
          status: "completed" as const,
          citations: [],
          confidence: "none" as const,
          created_at: "2026-08-17T00:02:00Z",
        },
        {
          id: "msg-a-later",
          conversation_id: "conv-existing",
          role: "assistant" as const,
          content: "后续回答内容",
          status: "completed" as const,
          citations: [],
          confidence: "high" as const,
          created_at: "2026-08-17T00:03:00Z",
        },
      ],
    };

    const fetchMock = mockWorkspaceApi((url, init) => {
      if (url === `/api/conversations/${existingConversation.id}` && (!init?.method || init.method === "GET")) {
        return new Response(JSON.stringify(multiTurnDetail), { status: 200 });
      }
      if (
        url === `/api/conversations/${existingConversation.id}/messages/msg-a-1/regenerate` &&
        init?.method === "POST"
      ) {
        return new Response(JSON.stringify({ detail: "服务繁忙" }), { status: 503 });
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    const regenButtons = container.querySelectorAll<HTMLButtonElement>('button[aria-label="重新生成回答"]');
    expect(regenButtons.length).toBeGreaterThanOrEqual(2);
    await act(async () => {
      regenButtons[0].click();
    });

    const regenCall = fetchMock.mock.calls.find(
      ([url, init]) =>
        url === `/api/conversations/${existingConversation.id}/messages/msg-a-1/regenerate` &&
        init?.method === "POST",
    );
    expect(regenCall).toBeDefined();
    expect(JSON.parse(String(regenCall?.[1]?.body))).toEqual({ thinking: true });

    expect(container.textContent).toContain("后续回答内容");
    expect(container.textContent).toContain("旧回答内容");
    const alert = container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain("服务繁忙");

    act(() => root.unmount());
  });

  it("loads tenant agents, sends X-Tenant-Id and agent_id on chat stream, and refreshes pending approvals after done", async () => {
    let approvalListCalls = 0;
    const tenantId = "aa757020-7dfa-4dbb-8da9-92b87f7df952";
    const defaultAgentId = "agent-all-1";

    const fetchMock = mockWorkspaceApi((url, init) => {
      const method = init?.method ?? "GET";
      if (url === "/api/platform/tenants" && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              id: tenantId,
              slug: "tenant_xinghai",
              name: "星海电商",
              role: "tenant_admin",
            },
          ]),
          { status: 200 },
        );
      }
      if (url === "/api/platform/tenants/usage" && method === "GET") {
        return new Response(
          JSON.stringify({
            tenant_id: tenantId,
            used_tokens: 500,
            monthly_token_quota: 100000,
          }),
          { status: 200 },
        );
      }
      if (url === "/api/platform/agents" && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              id: defaultAgentId,
              tenant_id: tenantId,
              name: "全能业务助手",
              mode: "agentic",
              tools: ["rag", "biz_query", "workflow"],
              max_tool_calls: 8,
              is_default: true,
            },
          ]),
          { status: 200 },
        );
      }
      if (url === "/api/platform/approvals?status=pending" && method === "GET") {
        approvalListCalls += 1;
        const approvals =
          approvalListCalls === 1
            ? []
            : [
                {
                  id: "approval-ticket-1",
                  tenant_id: tenantId,
                  tool_name: "create_service_ticket",
                  summary: "为订单 ORD-1001 创建加急售后工单",
                  arguments: { order_no: "ORD-1001" },
                  idempotency_key: "idem-1",
                  status: "pending",
                },
              ];
        return new Response(JSON.stringify(approvals), { status: 200 });
      }
      if (url === `/api/conversations/${existingConversation.id}/messages/stream` && method === "POST") {
        const body = JSON.parse(String(init?.body));
        const userMessage = {
          id: "msg-u-agent",
          conversation_id: existingConversation.id,
          role: "user",
          content: body.question,
          status: "completed",
          citations: [],
          confidence: "none",
          created_at: "2026-08-18T00:00:02Z",
        };
        const completedAssistant = {
          id: "msg-a-agent",
          conversation_id: existingConversation.id,
          role: "assistant",
          content: "已提交售后工单审批请求。",
          status: "completed",
          citations: [],
          confidence: "high",
          created_at: "2026-08-18T00:00:03Z",
        };
        return sseResponse([
          {
            type: "turn_started",
            conversation: existingConversation,
            user_message: userMessage,
            assistant_message: { ...completedAssistant, content: "", status: "pending" },
          },
          {
            type: "done",
            conversation: existingConversation,
            user_message: userMessage,
            assistant_message: completedAssistant,
          },
        ]);
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    const agentTrigger = container.querySelector<HTMLButtonElement>('button[aria-label="选择智能体"]');
    expect(agentTrigger).not.toBeNull();
    expect(agentTrigger?.textContent).toContain("全能业务助手");

    const textarea = findComposerInput(container);
    await act(async () => {
      setNativeInputValue(textarea, "帮我查一下订单 ORD-1001 并建个售后工单");
    });
    await act(async () => {
      findButton(container, "发送").click();
    });

    const streamCall = fetchMock.mock.calls.find(
      ([url, init]) =>
        url === `/api/conversations/${existingConversation.id}/messages/stream` &&
        init?.method === "POST",
    );
    expect(streamCall).toBeDefined();
    const requestHeaders = streamCall?.[1]?.headers as Record<string, string>;
    expect(requestHeaders["X-Tenant-Id"]).toBe(tenantId);
    expect(JSON.parse(String(streamCall?.[1]?.body))).toEqual({
      question: "帮我查一下订单 ORD-1001 并建个售后工单",
      agent_id: defaultAgentId,
    });

    expect(approvalListCalls).toBe(2);
    expect(container.textContent).toContain("为订单 ORD-1001 创建加急售后工单");

    act(() => root.unmount());
  });

  it("updates document visibility and department via PATCH /api/documents/:id with X-Tenant-Id", async () => {
    const tenantId = "tenant-xinghai";
    const financeDeptId = "dept-finance-uuid";
    const supportDeptId = "dept-support-uuid";
    const patchPayloads: Array<{ url: string; headers: Record<string, string>; body: unknown }> = [];

    mockWorkspaceApi((url, init) => {
      const method = init?.method ?? "GET";
      if (url === "/api/platform/tenants" && method === "GET") {
        return new Response(
          JSON.stringify([
            {
              id: tenantId,
              slug: "tenant-xinghai",
              name: "星海商贸",
              role: "tenant_admin",
              departments: [
                { id: supportDeptId, tenant_id: tenantId, name: "售后运营部" },
                { id: financeDeptId, tenant_id: tenantId, name: "财务部" },
              ],
            },
          ]),
          { status: 200 },
        );
      }
      if (url === "/api/platform/tenants/usage" && method === "GET") {
        return new Response(
          JSON.stringify({
            tenant_id: tenantId,
            used_tokens: 100,
            monthly_token_quota: 100000,
          }),
          { status: 200 },
        );
      }
      if (url === "/api/platform/agents" && method === "GET") {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url === "/api/platform/approvals?status=pending" && method === "GET") {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url === "/api/documents" && method === "GET") {
        return new Response(
          JSON.stringify({
            documents: [
              {
                ...documents[0],
                document_id: "doc-finance",
                document_name: "04_finance_refund_approval.md",
                visibility: "private",
                allowed_department_ids: [],
                tenant_id: tenantId,
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url === "/api/documents/doc-finance" && method === "PATCH") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        const headers = (init?.headers ?? {}) as Record<string, string>;
        patchPayloads.push({ url, headers, body });
        return new Response(
          JSON.stringify({
            ...documents[0],
            document_id: "doc-finance",
            document_name: "04_finance_refund_approval.md",
            visibility: body.visibility,
            allowed_department_ids: body.allowed_department_ids,
            tenant_id: tenantId,
          }),
          { status: 200 },
        );
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<Workspace />);
    });

    const docsNavButton = Array.from(container.querySelectorAll("button")).find(btn =>
      btn.textContent?.includes("我的文档"),
    );
    expect(docsNavButton).toBeTruthy();
    await act(async () => {
      docsNavButton!.click();
    });

    expect(container.querySelectorAll("select")).toHaveLength(0);
    expect(container.textContent).toContain("可见权限");

    const visibilityTrigger = container.querySelector<HTMLButtonElement>(
      'button[aria-label="可见权限 04_finance_refund_approval.md"]',
    );
    expect(visibilityTrigger).not.toBeNull();
    await act(async () => {
      visibilityTrigger!.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0 }));
      visibilityTrigger!.click();
    });

    const deptOption = Array.from(document.body.querySelectorAll('[role="option"]')).find(el =>
      el.textContent?.includes("部门可见"),
    ) as HTMLElement | undefined;
    expect(deptOption).toBeTruthy();
    await act(async () => {
      deptOption!.click();
    });

    expect(patchPayloads).toHaveLength(1);
    expect(patchPayloads[0].headers["X-Tenant-Id"]).toBe(tenantId);
    expect(patchPayloads[0].body).toEqual({
      visibility: "department",
      allowed_department_ids: [supportDeptId],
    });

    const deptTrigger = container.querySelector<HTMLButtonElement>(
      'button[aria-label="可见部门 04_finance_refund_approval.md"]',
    );
    expect(deptTrigger).not.toBeNull();
    await act(async () => {
      deptTrigger!.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0 }));
      deptTrigger!.click();
    });

    const financeOption = Array.from(document.body.querySelectorAll('[role="option"]')).find(el =>
      el.textContent?.includes("财务部"),
    ) as HTMLElement | undefined;
    expect(financeOption).toBeTruthy();
    await act(async () => {
      financeOption!.click();
    });

    expect(patchPayloads).toHaveLength(2);
    expect(patchPayloads[1].headers["X-Tenant-Id"]).toBe(tenantId);
    expect(patchPayloads[1].body).toEqual({
      visibility: "department",
      allowed_department_ids: [financeDeptId],
    });

    act(() => root.unmount());
  });
});
