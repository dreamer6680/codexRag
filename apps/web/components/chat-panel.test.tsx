// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ChatPanel } from "./chat-panel";
import type { ChatMessage } from "@/lib/chat-state";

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
});
