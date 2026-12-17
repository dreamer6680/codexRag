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
});
