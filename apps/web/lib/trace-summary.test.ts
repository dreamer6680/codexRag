import { describe, expect, it } from "vitest";
import type { AgentStep } from "./chat-state";
import {
  formatDuration,
  formatTokens,
  stepLabel,
  summarizeTrace,
  TRACE_NOTES,
} from "./trace-summary";

describe("summarizeTrace", () => {
  it("aggregates multi-round agent execution, token breakdown, and deduplicated models", () => {
    const steps: AgentStep[] = [
      {
        round: 1,
        kind: "agent_round",
        title: "第 1 轮思考与检索",
        model: "gpt-4o-mini",
        duration_ms: 620,
        thought: "先检索发布流程规范",
        queries: ["发布流程"],
        new_evidence: 2,
        evidence_total: 2,
        usage: { input_tokens: 400, output_tokens: 100, total_tokens: 500 },
        tool_calls: [
          {
            id: "call-1",
            name: "search_knowledge",
            arguments: { query: "发布流程", top_k: 5 },
            result: "命中 2 条关于发布审批的片段",
            status: "ok",
            duration_ms: 140,
            hits: 2,
          },
        ],
      },
      {
        round: 2,
        kind: "llm_answer",
        title: "生成最终回答",
        model: "gpt-4o-mini",
        duration_ms: 1180,
        queries: [],
        new_evidence: 0,
        evidence_total: 2,
        usage: { input_tokens: 1100, output_tokens: 400, total_tokens: 1500, estimated: true },
      },
    ];

    const summary = summarizeTrace(steps);

    expect(summary.modeLabel).toBe("Agent 推理");
    expect(summary.totalToolCalls).toBe(1);
    expect(summary.totalSearches).toBe(1);
    expect(summary.totalDurationMs).toBe(1800);
    expect(summary.hasUsage).toBe(true);
    expect(summary.inputTokens).toBe(1500);
    expect(summary.outputTokens).toBe(500);
    expect(summary.totalTokens).toBe(2000);
    expect(summary.anyEstimated).toBe(true);
    expect(summary.models).toEqual(["gpt-4o-mini"]);
    expect(summary.tokenBreakdown).toEqual([
      {
        label: "第 1 轮思考与检索",
        kind: "agent_round",
        inputTokens: 400,
        outputTokens: 100,
        totalTokens: 500,
        percent: 25,
        estimated: false,
      },
      {
        label: "生成最终回答",
        kind: "llm_answer",
        inputTokens: 1100,
        outputTokens: 400,
        totalTokens: 1500,
        percent: 75,
        estimated: true,
      },
    ]);
  });

  it("classifies rag_retrieve without agent_round as RAG 流程", () => {
    const steps: AgentStep[] = [
      {
        round: 1,
        kind: "rag_retrieve",
        duration_ms: 210,
        queries: ["季度预算"],
        new_evidence: 3,
        evidence_total: 3,
      },
      {
        round: 2,
        kind: "llm_answer",
        model: "qwen-plus",
        duration_ms: 890,
        queries: [],
        new_evidence: 0,
        evidence_total: 3,
        usage: { input_tokens: 900, output_tokens: 300, total_tokens: 1200 },
      },
    ];

    const summary = summarizeTrace(steps);

    expect(summary.modeLabel).toBe("RAG 流程");
    expect(summary.totalSearches).toBe(1);
    expect(summary.totalToolCalls).toBe(0);
    expect(summary.totalDurationMs).toBe(1100);
    expect(summary.tokenBreakdown).toHaveLength(1);
    expect(summary.tokenBreakdown[0].percent).toBe(100);
    expect(summary.tokenBreakdown[0].label).toBe("回答生成");
  });

  it("classifies pipeline_fallback as Agent 降级 RAG even when followed by rag_retrieve", () => {
    const steps: AgentStep[] = [
      {
        round: 1,
        kind: "status",
        queries: [],
        new_evidence: 0,
        evidence_total: 0,
        note: "pipeline_fallback",
      },
      {
        round: 2,
        kind: "rag_retrieve",
        queries: ["备份策略"],
        new_evidence: 1,
        evidence_total: 1,
      },
    ];

    const summary = summarizeTrace(steps);
    expect(summary.modeLabel).toBe("Agent 降级 RAG");
  });

  it("handles legacy trace steps without usage or tool_calls", () => {
    const steps: AgentStep[] = [
      {
        round: 1,
        thought: "先查发布流程",
        queries: ["发布流程", "回滚规范"],
        new_evidence: 2,
        evidence_total: 2,
        note: null,
      },
    ];

    const summary = summarizeTrace(steps);

    expect(summary.modeLabel).toBe("Agent 推理");
    expect(summary.hasUsage).toBe(false);
    expect(summary.totalTokens).toBe(0);
    expect(summary.totalToolCalls).toBe(0);
    expect(summary.totalSearches).toBe(2);
    expect(summary.totalDurationMs).toBe(0);
    expect(summary.tokenBreakdown).toEqual([]);
  });
});

describe("trace formatting helpers", () => {
  it("formats durations cleanly across sub-ms, ms, and seconds", () => {
    expect(formatDuration(0)).toBe("< 1 ms");
    expect(formatDuration(0.4)).toBe("< 1 ms");
    expect(formatDuration(340)).toBe("340 ms");
    expect(formatDuration(1800)).toBe("1.8 s");
  });

  it("formats token counts with thousands separators", () => {
    expect(formatTokens(0)).toBe("0");
    expect(formatTokens(850)).toBe("850");
    expect(formatTokens(1240)).toBe("1,240");
    expect(formatTokens(125430)).toBe("125,430");
  });

  it("derives readable step labels from title or kind fallback", () => {
    expect(
      stepLabel({ round: 1, title: "自定义步骤", queries: [], new_evidence: 0, evidence_total: 0 }),
    ).toBe("自定义步骤");
    expect(
      stepLabel({ round: 1, kind: "rag_retrieve", queries: [], new_evidence: 0, evidence_total: 0 }),
    ).toBe("知识库检索");
    expect(
      stepLabel({ round: 2, kind: "llm_answer", queries: [], new_evidence: 0, evidence_total: 0 }),
    ).toBe("回答生成");
    expect(
      stepLabel({ round: 2, queries: [], new_evidence: 0, evidence_total: 0 }),
    ).toBe("第 2 轮思考与检索");
  });

  it("covers all expected trace notes", () => {
    expect(TRACE_NOTES.no_new_evidence).toBeTruthy();
    expect(TRACE_NOTES.budget_exhausted).toBeTruthy();
    expect(TRACE_NOTES.pipeline_fallback).toBeTruthy();
    expect(TRACE_NOTES.low_relevance).toBeTruthy();
    expect(TRACE_NOTES.insufficient_evidence).toBeTruthy();
    expect(TRACE_NOTES.empty_context).toBeTruthy();
  });
});
