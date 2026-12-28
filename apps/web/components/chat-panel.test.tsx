// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatPanel } from "./chat-panel";
import type { ChatMessage } from "@/lib/chat-state";
import type { AgentProfile } from "@/lib/platform-api";

const message: ChatMessage = {
  id: "assistant-1",
  conversation_id: "conversation-1",
  role: "assistant",
  content: "谨慎回答。[1]",
  status: "completed",
  confidence: "low",
  citations: [{
    document_id: "doc-1",
    document_name: "规范.pdf",
    version: 1,
    excerpt: "相关性较弱的依据",
    confidence: 0.55,
  }],
  created_at: "2026-08-17T00:00:00Z",
};

describe("ChatPanel evidence confidence", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    if (typeof globalThis.ResizeObserver === "undefined") {
      globalThis.ResizeObserver = class ResizeObserver {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
    if (typeof Element !== "undefined" && !Element.prototype.scrollIntoView) {
      Element.prototype.scrollIntoView = () => {};
    }
    if (typeof HTMLElement !== "undefined" && !HTMLElement.prototype.hasPointerCapture) {
      HTMLElement.prototype.hasPointerCapture = () => false;
    }
    if (typeof HTMLElement !== "undefined" && !HTMLElement.prototype.releasePointerCapture) {
      HTMLElement.prototype.releasePointerCapture = () => undefined;
    }
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => container.remove());

  it("renders the persisted backend confidence instead of inferring it from citation count", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[message]}
        input=""
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onInput={() => undefined}
        onSend={() => undefined}
        onFilter={() => undefined}
      />,
    ));

    expect(container.textContent).toContain("检索到 1 条相关性较弱的证据，请结合原文核验");
    expect(container.textContent).not.toContain("高相关证据");
    act(() => root.unmount());
  });

  it("renders assistant answers as Markdown instead of raw markers", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[{
          ...message,
          confidence: "none",
          citations: [],
          content: "## 结论\n\n- 第一点\n- 第二点\n\n**重点**和[参考](https://example.com)",
        }]}
        input=""
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onInput={() => undefined}
        onSend={() => undefined}
        onFilter={() => undefined}
      />,
    ));

    expect(container.querySelector("h2")?.textContent).toBe("结论");
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.querySelector("strong")?.textContent).toBe("重点");
    expect(container.querySelector("a")?.getAttribute("href")).toBe("https://example.com");
    expect(container.textContent).not.toContain("## 结论");
    act(() => root.unmount());
  });

  it("keeps user messages as literal text", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[{
          ...message,
          role: "user",
          content: "**不要加粗**",
        }]}
        input=""
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onInput={() => undefined}
        onSend={() => undefined}
        onFilter={() => undefined}
      />,
    ));

    expect(container.textContent).toContain("**不要加粗**");
    expect(container.querySelector("strong")).toBeNull();
    act(() => root.unmount());
  });

  it("shows each persisted agent round and why the loop stopped", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[{
          ...message,
          trace: [
            { round: 1, thought: "先查发布流程", queries: ["发布流程"], new_evidence: 2, evidence_total: 2, note: null },
            { round: 2, queries: [], new_evidence: 0, evidence_total: 2, note: "budget_exhausted" },
          ],
        }]}
        input=""
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onInput={() => undefined}
        onSend={() => undefined}
        onFilter={() => undefined}
      />,
    ));

    expect(container.textContent).toContain("检索过程 · 1 次检索");
    expect(container.textContent).toContain("先查发布流程");
    expect(container.textContent).toContain("检索次数已用完，已用现有资料作答");
    act(() => root.unmount());
  });

  it("opens the trace drawer with token breakdown, tool arguments, and tool reply content", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[{
          ...message,
          trace: [
            {
              round: 1,
              kind: "agent_round",
              title: "第 1 轮思考与检索",
              model: "gpt-4o-mini",
              duration_ms: 420,
              thought: "先查发布流程再核对回滚步骤",
              queries: ["发布流程"],
              new_evidence: 2,
              evidence_total: 2,
              usage: { input_tokens: 400, output_tokens: 100, total_tokens: 500 },
              tool_calls: [{
                id: "tc-1",
                name: "search_knowledge",
                arguments: { query: "发布流程", top_k: 4 },
                result: "《发布规范》第 2 节：先过灰度再全量发布。",
                status: "ok",
                duration_ms: 120,
                hits: 2,
              }],
            },
            {
              round: 2,
              kind: "llm_answer",
              title: "生成最终回答",
              model: "gpt-4o-mini",
              duration_ms: 1380,
              queries: [],
              new_evidence: 0,
              evidence_total: 2,
              usage: { input_tokens: 700, output_tokens: 300, total_tokens: 1000 },
            },
          ],
        }]}
        input=""
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onInput={() => undefined}
        onSend={() => undefined}
        onFilter={() => undefined}
      />,
    ));

    expect(container.textContent).toContain("1,500 tokens");
    expect(container.textContent).toContain("1.8 s");
    expect(container.querySelector('[role="dialog"]')).toBeNull();

    const inspectButton = Array.from(container.querySelectorAll("button")).find(
      button => button.textContent?.includes("查看执行详情"),
    );
    expect(inspectButton).toBeTruthy();

    act(() => {
      inspectButton?.click();
    });

    const dialog = container.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog?.textContent).toContain("执行过程详情");
    expect(dialog?.textContent).toContain("Agent 推理");
    expect(dialog?.textContent).toContain("1,500");
    expect(dialog?.textContent).toContain("1,100 / 400");
    expect(dialog?.textContent).toContain("第 1 轮思考与检索");
    expect(dialog?.textContent).toContain("生成最终回答");
    expect(dialog?.textContent).toContain("33%");
    expect(dialog?.textContent).toContain("67%");
    expect(dialog?.textContent).toContain("search_knowledge");
    expect(dialog?.textContent).toContain("发布流程");
    expect(dialog?.textContent).toContain("《发布规范》第 2 节：先过灰度再全量发布。");

    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    });
    expect(container.querySelector('[role="dialog"]')).toBeNull();
    act(() => root.unmount());
  });

  it("inspects RAG pipeline traces and closes cleanly via the close button", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[{
          ...message,
          trace: [
            {
              round: 1,
              kind: "rag_retrieve",
              title: "知识库向量与关键词检索",
              duration_ms: 180,
              queries: ["年假审批"],
              new_evidence: 1,
              evidence_total: 1,
              tool_calls: [{
                name: "rag_hybrid_search",
                arguments: { query: "年假审批" },
                result: "员工手册：年假需提前 3 个工作日提交。",
                status: "ok",
                duration_ms: 180,
                hits: 1,
              }],
            },
            {
              round: 2,
              kind: "llm_answer",
              title: "生成回答",
              model: "deepseek-chat",
              duration_ms: 920,
              queries: [],
              new_evidence: 0,
              evidence_total: 1,
              usage: { input_tokens: 600, output_tokens: 200, total_tokens: 800, estimated: true },
            },
          ],
        }]}
        input=""
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onInput={() => undefined}
        onSend={() => undefined}
        onFilter={() => undefined}
      />,
    ));

    const inspectButton = Array.from(container.querySelectorAll("button")).find(
      button => button.textContent?.includes("查看执行详情"),
    );
    act(() => {
      inspectButton?.click();
    });

    const dialog = container.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog?.textContent).toContain("RAG 流程");
    expect(dialog?.textContent).toContain("估算");
    expect(dialog?.textContent).toContain("rag_hybrid_search");
    expect(dialog?.textContent).toContain("员工手册：年假需提前 3 个工作日提交。");

    const closeButton = dialog?.querySelector<HTMLButtonElement>('button[aria-label="关闭执行过程详情"]');
    expect(closeButton).not.toBeNull();
    act(() => {
      closeButton?.click();
    });
    expect(container.querySelector('[role="dialog"]')).toBeNull();
    act(() => root.unmount());
  });

  it("shows honest legacy usage fallback and expands long tool replies", () => {
    const longTail = "TAIL_MARKER_END";
    const longResult = `${"资料片段。".repeat(90)}${longTail}`;
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[{
          ...message,
          trace: [
            {
              round: 1,
              queries: ["历史规范"],
              new_evidence: 1,
              evidence_total: 1,
              tool_calls: [{
                name: "read_chunk",
                arguments: { id: "chunk-9" },
                result: longResult,
                status: "ok",
              }],
            },
          ],
        }]}
        input=""
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onInput={() => undefined}
        onSend={() => undefined}
        onFilter={() => undefined}
      />,
    ));

    const inspectButton = Array.from(container.querySelectorAll("button")).find(
      button => button.textContent?.includes("查看执行详情"),
    );
    act(() => {
      inspectButton?.click();
    });

    const dialog = container.querySelector('[role="dialog"]');
    expect(dialog?.textContent).toContain("旧消息未记录 Token 明细");
    expect(dialog?.textContent).not.toContain(longTail);

    const expandButton = Array.from(dialog?.querySelectorAll("button") ?? []).find(
      button => button.textContent?.includes("展开全部"),
    );
    expect(expandButton).toBeTruthy();
    act(() => {
      expandButton?.click();
    });
    expect(dialog?.textContent).toContain(longTail);
    act(() => root.unmount());
  });

  it("renders conversation loading skeleton instead of empty state when loadingConversation is true", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[]}
        sending={false}
        loadingConversation={true}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
      />,
    ));

    expect(container.querySelector('[role="status"][aria-label="正在加载历史对话"]')).not.toBeNull();
    expect(container.textContent).not.toContain("开始一段有记忆的问答");
    act(() => root.unmount());
  });

  it("renders streaming stage and live content while pending, and exposes retry, regenerate, and fork actions", async () => {
    const onRetry = vi.fn();
    const onRegenerate = vi.fn();
    const onFork = vi.fn();
    const root = createRoot(container);

    act(() => root.render(
      <ChatPanel
        messages={[
          {
            id: "u-1",
            conversation_id: "conv-1",
            role: "user",
            content: "年假怎么请？",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:00Z",
          },
          {
            id: "a-1",
            conversation_id: "conv-1",
            role: "assistant",
            content: "正在输出的片段",
            status: "pending",
            stage: "正在生成回答…",
            citations: [],
            created_at: "2026-08-17T00:00:01Z",
          },
        ]}
        sending={true}
        activeConversationId="conv-1"
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
        onCancel={() => undefined}
        onRetry={onRetry}
        onRegenerate={onRegenerate}
        onFork={onFork}
      />,
    ));

    expect(container.textContent).toContain("流式输出中");
    expect(container.textContent).toContain("正在输出的片段");
    expect(container.textContent).toContain("停止");

    act(() => root.render(
      <ChatPanel
        messages={[
          {
            id: "u-1",
            conversation_id: "conv-1",
            role: "user",
            content: "年假怎么请？",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:00Z",
          },
          {
            id: "a-1",
            conversation_id: "conv-1",
            role: "assistant",
            content: "",
            status: "failed",
            error: "模型连接超时",
            citations: [],
            created_at: "2026-08-17T00:00:01Z",
          },
        ]}
        sending={false}
        activeConversationId="conv-1"
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
        onRetry={onRetry}
        onRegenerate={onRegenerate}
        onFork={onFork}
      />,
    ));

    expect(container.textContent).toContain("模型连接超时");
    const retryBtn = Array.from(container.querySelectorAll("button")).find(
      button => button.textContent?.trim() === "重试",
    );
    expect(retryBtn).toBeTruthy();
    act(() => {
      retryBtn?.click();
    });
    expect(onRetry).toHaveBeenCalledWith("a-1");

    act(() => root.render(
      <ChatPanel
        messages={[
          {
            id: "u-1",
            conversation_id: "conv-1",
            role: "user",
            content: "年假怎么请？",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:00Z",
          },
          {
            id: "a-1",
            conversation_id: "conv-1",
            role: "assistant",
            content: "提前 3 天提交申请。",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:01Z",
          },
        ]}
        sending={false}
        activeConversationId="conv-1"
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
        onRegenerate={onRegenerate}
        onFork={onFork}
      />,
    ));

    const regenBtn = container.querySelector<HTMLButtonElement>('button[aria-label="重新生成回答"]');
    expect(regenBtn).not.toBeNull();
    await act(async () => {
      regenBtn?.click();
    });
    expect(onRegenerate).toHaveBeenCalledWith("a-1");

    const forkBtn = container.querySelector<HTMLButtonElement>('button[aria-label="从此回答切出新会话"]');
    expect(forkBtn).not.toBeNull();
    act(() => {
      forkBtn?.click();
    });
    expect(onFork).toHaveBeenCalledWith("a-1");

    act(() => root.unmount());
  });

  it("renders separate thinking and tool-call timeline above the answer and toggles deep thinking", () => {
    const onToggleThinking = vi.fn();
    const root = createRoot(container);

    // 1. While pending: live thinking and running tool call expand automatically above body.
    act(() => root.render(
      <ChatPanel
        messages={[
          {
            id: "u-1",
            conversation_id: "conv-1",
            role: "user",
            content: "查一下发布文档",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:00Z",
          },
          {
            id: "a-1",
            conversation_id: "conv-1",
            role: "assistant",
            content: "",
            status: "pending",
            stage: "正在调用工具…",
            liveThinking: "先查看用户的知识库文档",
            liveToolCalls: [
              {
                id: "tc-1",
                name: "search_knowledge",
                arguments: { query: "发布规范" },
                result: "",
                running: true,
              },
            ],
            citations: [],
            created_at: "2026-08-17T00:00:01Z",
          },
        ]}
        sending={true}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
        thinkingEnabled={true}
        onToggleThinking={onToggleThinking}
      />,
    ));

    const processPanel = container.querySelector('[data-agent-process="true"]');
    expect(processPanel).not.toBeNull();
    expect(processPanel?.textContent).toContain("正在调用 知识库检索");
    expect(processPanel?.textContent).toContain("先查看用户的知识库文档");
    expect(processPanel?.textContent).toContain("执行中…");

    const thinkingToggle = Array.from(container.querySelectorAll("button")).find(
      button => button.textContent?.includes("深度思考"),
    );
    expect(thinkingToggle?.getAttribute("aria-pressed")).toBe("true");
    act(() => {
      thinkingToggle?.click();
    });
    expect(onToggleThinking).toHaveBeenCalledTimes(1);

    // 2. When completed: collapses by default above the answer and expands on click.
    act(() => root.render(
      <ChatPanel
        messages={[
          {
            id: "u-1",
            conversation_id: "conv-1",
            role: "user",
            content: "你好",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:00Z",
          },
          {
            id: "a-2",
            conversation_id: "conv-1",
            role: "assistant",
            content: "你好！有什么我可以帮你的？",
            status: "completed",
            citations: [],
            trace: [
              {
                round: 1,
                kind: "llm_answer",
                title: "生成最终回答",
                thought: "用户只是打招呼，直接礼貌回复。",
                queries: [],
                new_evidence: 0,
                evidence_total: 0,
                duration_ms: 480,
                usage: { input_tokens: 400, output_tokens: 20, total_tokens: 420 },
              },
            ],
            created_at: "2026-08-17T00:00:02Z",
          },
        ]}
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
      />,
    ));

    const completedPanel = container.querySelector('[data-agent-process="true"]');
    expect(completedPanel?.textContent).toContain("已深度思考");
    expect(completedPanel?.textContent).not.toContain("检索过程 · 0 次检索");
    const toggleBtn = completedPanel?.querySelector<HTMLButtonElement>("button[aria-expanded]");
    expect(toggleBtn?.getAttribute("aria-expanded")).toBe("false");
    act(() => {
      toggleBtn?.click();
    });
    expect(toggleBtn?.getAttribute("aria-expanded")).toBe("true");
    expect(completedPanel?.textContent).toContain("用户只是打招呼，直接礼貌回复。");

    act(() => root.unmount());
  });

  it("renders multi-round thinking and tool calls in strict chronological order with independent collapse", () => {
    const root = createRoot(container);

    act(() => root.render(
      <ChatPanel
        messages={[
          {
            id: "u-1",
            conversation_id: "conv-1",
            role: "user",
            content: "查发布流程并列出文档",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:00Z",
          },
          {
            id: "a-multi",
            conversation_id: "conv-1",
            role: "assistant",
            content: "发布前需提交检查表 [1]。",
            status: "completed",
            citations: [],
            trace: [
              {
                round: 1,
                kind: "agent_round",
                title: "第 1 轮思考与检索",
                thought: "第一轮思考：先检索发布流程文档",
                queries: ["发布流程"],
                new_evidence: 1,
                evidence_total: 1,
                tool_calls: [
                  {
                    id: "tc-1",
                    name: "search_knowledge",
                    arguments: { query: "发布流程" },
                    result: "[1] 发布前提交检查表",
                    status: "ok",
                    duration_ms: 120,
                    hits: 1,
                  },
                ],
              },
              {
                round: 2,
                kind: "agent_round",
                title: "第 2 轮思考与工具调用",
                thought: "第二轮思考：再查看用户文档清单",
                queries: [],
                new_evidence: 0,
                evidence_total: 1,
                tool_calls: [
                  {
                    id: "tc-2",
                    name: "list_documents",
                    arguments: {},
                    result: "共 1 份文档",
                    status: "ok",
                    duration_ms: 35,
                    hits: 1,
                  },
                ],
              },
              {
                round: 3,
                kind: "llm_answer",
                title: "生成最终回答",
                thought: "第三轮思考：整合证据生成正文",
                queries: [],
                new_evidence: 0,
                evidence_total: 1,
              },
            ],
            created_at: "2026-08-17T00:00:05Z",
          },
        ]}
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
      />,
    ));

    const items = Array.from(container.querySelectorAll("[data-timeline-item]"));
    expect(items.map(el => el.getAttribute("data-timeline-item"))).toEqual([
      "thinking",
      "tool",
      "thinking",
      "tool",
      "thinking",
    ]);
    expect(items[0].textContent).toContain("第一轮思考：先检索发布流程文档");
    expect(items[1].textContent).toContain("知识库检索");
    expect(items[2].textContent).toContain("第二轮思考：再查看用户文档清单");
    expect(items[3].textContent).toContain("查看文档清单");
    expect(items[4].textContent).toContain("第三轮思考：整合证据生成正文");

    // Each thinking card and tool card toggles independently.
    const buttons = items.map(el => el.querySelector<HTMLButtonElement>("button[aria-expanded]")!);
    expect(buttons.every(btn => btn.getAttribute("aria-expanded") === "false")).toBe(true);
    act(() => {
      buttons[0].click();
      buttons[1].click();
    });
    expect(buttons[0].getAttribute("aria-expanded")).toBe("true");
    expect(buttons[1].getAttribute("aria-expanded")).toBe("true");
    expect(buttons[2].getAttribute("aria-expanded")).toBe("false");

    act(() => root.unmount());
  });

  it("keeps captured thinking and tool timeline visible on failed/canceled turns", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[
          {
            id: "u-1",
            conversation_id: "conv-1",
            role: "user",
            content: "查资料",
            status: "completed",
            citations: [],
            created_at: "2026-08-17T00:00:00Z",
          },
          {
            id: "a-canceled",
            conversation_id: "conv-1",
            role: "assistant",
            content: "",
            status: "failed",
            error: "已停止生成",
            liveThinking: "中断前的思考摘要",
            citations: [],
            created_at: "2026-08-17T00:00:01Z",
          },
        ]}
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
      />,
    ));

    const panel = container.querySelector('[data-agent-process="true"]');
    expect(panel).not.toBeNull();
    expect(panel?.textContent).toContain("中断前的思考摘要");
    expect(panel?.textContent).toContain("思考过程（已中断）");
    expect(container.textContent).toContain("已停止生成");
    act(() => root.unmount());
  });

  it("keeps already-selected documents visible in DocumentFilter even when hidden by KB filter", () => {
    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[]}
        sending={false}
        knowledgeBases={[
          { id: "kb-1", name: "人事", document_count: 1 },
          { id: "kb-2", name: "研发", document_count: 1 },
        ]}
        selectedKnowledgeBaseIds={["kb-1"]}
        documents={[
          { document_id: "doc-1", document_name: "人事手册.pdf", status: "ready", knowledge_base_id: "kb-1" },
          { document_id: "doc-2", document_name: "隐藏但已选.md", status: "ready", knowledge_base_id: "kb-2" },
        ]}
        selectedDocumentIds={["doc-2"]}
        filterSaving={false}
        onFilter={() => undefined}
        onKnowledgeBaseFilter={() => undefined}
      />,
    ));

    const docTrigger = Array.from(container.querySelectorAll("button")).find(btn =>
      btn.textContent?.includes("已选 1 个文档"),
    );
    expect(docTrigger).not.toBeUndefined();
    act(() => {
      docTrigger?.click();
    });

    expect(document.body.textContent).toContain("隐藏但已选.md");
    expect(document.body.textContent).toContain("人事手册.pdf");
    act(() => root.unmount());
  });

  it("renders agent selector with capability descriptions, welcome hint pill, and fires onSelectAgent", () => {
    const onSelectAgent = vi.fn();
    const agents: AgentProfile[] = [
      {
        id: "agent-all",
        tenant_id: "tenant-1",
        name: "全能业务助手",
        mode: "agentic",
        tools: ["knowledge_search", "business_query", "workflow_action"],
        max_tool_calls: 8,
        is_default: true,
      },
      {
        id: "agent-ops",
        tenant_id: "tenant-1",
        name: "售后运营专员",
        mode: "hybrid",
        tools: ["rag", "biz_query", "workflow"],
        max_tool_calls: 6,
      },
      {
        id: "agent-compliance",
        tenant_id: "tenant-1",
        name: "合规知识顾问",
        mode: "pipeline",
        tools: ["rag"],
        max_tool_calls: 4,
      },
    ];

    const root = createRoot(container);
    act(() => root.render(
      <ChatPanel
        messages={[]}
        sending={false}
        documents={[]}
        selectedDocumentIds={[]}
        filterSaving={false}
        onFilter={() => undefined}
        agents={agents}
        activeAgentId="agent-all"
        onSelectAgent={onSelectAgent}
      />,
    ));

    const trigger = container.querySelector<HTMLButtonElement>('button[aria-label="选择智能体"]');
    expect(trigger).not.toBeNull();
    expect(trigger?.textContent).toContain("全能业务助手");
    expect(trigger?.textContent).toContain("agentic");

    // Welcome screen shows capability hint pill for agents with business tools
    expect(container.textContent).toContain(
      "当前智能体：全能业务助手 · 支持知识库检索、业务台账查询与工单审批",
    );

    // Open Radix Select menu and verify option descriptions and selection callback
    act(() => {
      trigger?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });

    const options = Array.from(document.body.querySelectorAll<HTMLElement>('[role="option"]'));
    expect(options.length).toBe(3);
    expect(document.body.textContent).toContain("agentic · 知识库 + 业务台账 + 工单审批");
    expect(document.body.textContent).toContain("hybrid · 知识库 + 业务台账 + 工单审批");
    expect(document.body.textContent).toContain("pipeline · 知识库");

    const opsOption = options.find(el => el.textContent?.includes("售后运营专员"));
    expect(opsOption).toBeTruthy();
    act(() => {
      opsOption?.click();
    });

    expect(onSelectAgent).toHaveBeenCalledWith("agent-ops");
    act(() => root.unmount());
  });
});
