import { describe, expect, it } from "vitest";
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
  type ChatMessage,
} from "./chat-state";

const existing: ChatMessage = {
  id: "old",
  conversation_id: "conversation",
  role: "assistant",
  content: "旧回答",
  status: "completed",
  citations: [],
  created_at: "2026-08-17T00:00:00Z",
};

describe("optimistic chat state", () => {
  it("keeps the user question and adds exactly one pending answer", () => {
    const result = appendPendingTurn([existing], {
      conversationId: "conversation",
      question: "新问题",
      userMessageId: "temp-user",
      assistantMessageId: "temp-assistant",
      createdAt: "2026-08-17T01:00:00Z",
    });

    expect(result.input).toBe("");
    expect(result.messages.map(item => [item.role, item.content, item.status])).toEqual([
      ["assistant", "旧回答", "completed"],
      ["user", "新问题", "completed"],
      ["assistant", "", "pending"],
    ]);
  });

  it("replaces only the optimistic turn with persisted messages", () => {
    const pending = appendPendingTurn([existing], {
      conversationId: "conversation",
      question: "新问题",
      userMessageId: "temp-user",
      assistantMessageId: "temp-assistant",
      createdAt: "2026-08-17T01:00:00Z",
    }).messages;
    const user = { ...pending[1], id: "saved-user" };
    const assistant = { ...pending[2], id: "saved-assistant", content: "新回答", status: "completed" as const };

    const completed = completePendingTurn(pending, "temp-user", "temp-assistant", user, assistant);

    expect(completed.map(item => item.id)).toEqual(["old", "saved-user", "saved-assistant"]);
    expect(completed[2].content).toBe("新回答");
  });

  it("keeps the question and turns the pending answer into a retryable failure", () => {
    const pending = appendPendingTurn([], {
      conversationId: "conversation",
      question: "新问题",
      userMessageId: "temp-user",
      assistantMessageId: "temp-assistant",
      createdAt: "2026-08-17T01:00:00Z",
    }).messages;

    const failed = failPendingTurn(pending, "temp-assistant", "网络连接失败");

    expect(failed[0].content).toBe("新问题");
    expect(failed[1]).toMatchObject({ status: "failed", error: "网络连接失败" });
  });

  it("applies stream started, status updates, deltas, cancel, and regenerate transitions cleanly", () => {
    const pending = appendPendingTurn([existing], {
      conversationId: "conversation",
      question: "流式问题",
      userMessageId: "temp-u",
      assistantMessageId: "temp-a",
      createdAt: "2026-08-17T01:00:00Z",
    }).messages;

    const started = applyStreamStarted(
      pending,
      "temp-u",
      "temp-a",
      { ...pending[1], id: "saved-u", optimistic: false },
      { ...pending[2], id: "saved-a", optimistic: false },
    );
    expect(started.map(item => item.id)).toEqual(["old", "saved-u", "saved-a"]);

    const withStatus = applyStreamStatus(started, "saved-a", "已定位 2 条证据，正在生成回答…");
    expect(withStatus[2].stage).toBe("已定位 2 条证据，正在生成回答…");

    const streamed = appendStreamDelta(appendStreamDelta(withStatus, "saved-a", "第一段"), "saved-a", "第二段");
    expect(streamed[2].content).toBe("第一段第二段");
    expect(streamed[2].status).toBe("pending");

    const cleared = clearStreamDelta(streamed, "saved-a");
    expect(cleared[2].content).toBe("");
    const restreamed = appendStreamDelta(cleared, "saved-a", "最终回答");
    expect(restreamed[2].content).toBe("最终回答");

    const cancelled = cancelPendingTurn(restreamed, "saved-a");
    expect(cancelled[2]).toMatchObject({ status: "completed", content: "最终回答" });

    const regenerated = prepareRegenerateTurn(
      [...cancelled, { ...existing, id: "later-msg", role: "user", content: "后续追问" }],
      "saved-a",
    );
    expect(regenerated.map(item => item.id)).toEqual(["old", "saved-u", "saved-a"]);
    expect(regenerated[2]).toMatchObject({ status: "pending", content: "" });
  });

  it("tracks live thinking, tool calls, and steps independently from answer body", () => {
    const pending = appendPendingTurn([], {
      conversationId: "conversation",
      question: "查发布流程",
      userMessageId: "u1",
      assistantMessageId: "a1",
      createdAt: "2026-08-17T01:00:00Z",
    }).messages;

    const withThinking = appendStreamThinking(
      appendStreamThinking(pending, "a1", "先检索", 1),
      "a1",
      "知识库",
      1,
    );
    expect(withThinking[1].liveThinking).toBe("先检索知识库");
    expect(withThinking[1].liveThinkingByRound).toEqual({ 1: "先检索知识库" });
    expect(withThinking[1].content).toBe("");

    const withRound2Thinking = appendStreamThinking(withThinking, "a1", "整理最终答案", 2);
    expect(withRound2Thinking[1].liveThinkingByRound).toEqual({
      1: "先检索知识库",
      2: "整理最终答案",
    });

    const withToolStart = applyStreamToolStart(withThinking, "a1", {
      id: "tc-1",
      name: "search_knowledge",
      arguments: { query: "发布流程" },
      round: 1,
    });
    expect(withToolStart[1].liveToolCalls).toHaveLength(1);
    expect(withToolStart[1].liveToolCalls?.[0].running).toBe(true);

    const withToolEnd = applyStreamToolEnd(
      withToolStart,
      "a1",
      {
        id: "tc-1",
        name: "search_knowledge",
        arguments: { query: "发布流程" },
        result: "[1] 发布规范",
        status: "ok",
        duration_ms: 85,
        hits: 1,
      },
      1,
    );
    expect(withToolEnd[1].liveToolCalls?.[0].running).toBe(false);
    expect(withToolEnd[1].liveToolCalls?.[0].hits).toBe(1);

    const withStep = appendStreamStep(withToolEnd, "a1", {
      round: 1,
      kind: "agent_round",
      title: "第 1 轮思考与检索",
      queries: ["发布流程"],
      new_evidence: 1,
      evidence_total: 1,
    });
    expect(withStep[1].trace).toHaveLength(1);

    const withMidflightTool = applyStreamToolStart(withStep, "a1", {
      id: "tc-2",
      name: "read_document",
      arguments: { document_id: "doc-1" },
      round: 2,
    });
    const cancelled = cancelPendingTurn(withMidflightTool, "a1");
    expect(cancelled[1].status).toBe("failed");
    expect(cancelled[1].liveThinking).toBe("先检索知识库");
    expect(cancelled[1].trace).toHaveLength(1);
    expect(cancelled[1].liveToolCalls?.[1].running).toBe(false);
  });
});
