import type { AgentStep, TokenUsage } from "./chat-state";

export const TRACE_NOTES: Record<string, string> = {
  no_new_evidence: "连续检索没有新资料，已用现有资料作答",
  budget_exhausted: "检索次数已用完，已用现有资料作答",
  pipeline_fallback: "Agent 不可用，已降级为固定流程",
  low_relevance: "检索结果相关性偏低，已谨慎作答",
  insufficient_evidence: "现有证据不足以完整回答，已说明局限",
  empty_context: "知识库未命中可用资料",
};

export type TokenBreakdownItem = {
  label: string;
  kind: string;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  percent: number;
  estimated: boolean;
};

export type TraceSummary = {
  modeLabel: "RAG 流程" | "Agent 降级 RAG" | "Agent 推理";
  totalSearches: number;
  totalToolCalls: number;
  totalDurationMs: number;
  hasUsage: boolean;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  anyEstimated: boolean;
  models: string[];
  tokenBreakdown: TokenBreakdownItem[];
};

const KIND_FALLBACK_LABELS: Record<NonNullable<AgentStep["kind"]>, string> = {
  agent_round: "思考与检索",
  rag_retrieve: "知识库检索",
  llm_answer: "回答生成",
  status: "状态说明",
};

export function stepLabel(step: AgentStep): string {
  const explicit = step.title?.trim();
  if (explicit) return explicit;
  if (step.kind && step.kind !== "agent_round") {
    return KIND_FALLBACK_LABELS[step.kind];
  }
  return step.round > 0 ? `第 ${step.round} 轮思考与检索` : KIND_FALLBACK_LABELS.agent_round;
}

export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 1) return "< 1 ms";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function formatTokens(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return "0";
  return Math.round(count).toLocaleString("en-US");
}

function resolveUsage(usage: TokenUsage | null | undefined) {
  if (!usage) return null;
  const inputTokens = Math.max(0, usage.input_tokens || 0);
  const outputTokens = Math.max(0, usage.output_tokens || 0);
  const totalTokens = usage.total_tokens > 0 ? usage.total_tokens : inputTokens + outputTokens;
  if (totalTokens <= 0 && inputTokens <= 0 && outputTokens <= 0) return null;
  return {
    inputTokens,
    outputTokens,
    totalTokens,
    estimated: Boolean(usage.estimated),
  };
}

function resolveModeLabel(steps: AgentStep[]): TraceSummary["modeLabel"] {
  if (steps.some(step => step.note === "pipeline_fallback")) {
    return "Agent 降级 RAG";
  }
  const hasRagRetrieve = steps.some(step => step.kind === "rag_retrieve");
  const hasAgentRound = steps.some(step => step.kind === "agent_round");
  if (hasRagRetrieve && !hasAgentRound) {
    return "RAG 流程";
  }
  return "Agent 推理";
}

export function summarizeTrace(steps: AgentStep[]): TraceSummary {
  let totalSearches = 0;
  let totalToolCalls = 0;
  let totalDurationMs = 0;
  let inputTokens = 0;
  let outputTokens = 0;
  let totalTokens = 0;
  let anyEstimated = false;

  const modelSet = new Set<string>();
  const rawBreakdown: Array<Omit<TokenBreakdownItem, "percent">> = [];

  for (const step of steps) {
    const toolCount = step.tool_calls?.length ?? 0;
    totalToolCalls += toolCount;
    totalSearches += toolCount > 0 ? toolCount : step.queries.length;

    if (typeof step.duration_ms === "number" && Number.isFinite(step.duration_ms) && step.duration_ms > 0) {
      totalDurationMs += step.duration_ms;
    }

    const model = step.model?.trim();
    if (model) modelSet.add(model);

    const usage = resolveUsage(step.usage);
    if (usage) {
      inputTokens += usage.inputTokens;
      outputTokens += usage.outputTokens;
      totalTokens += usage.totalTokens;
      if (usage.estimated) anyEstimated = true;
      rawBreakdown.push({
        label: stepLabel(step),
        kind: step.kind ?? "agent_round",
        inputTokens: usage.inputTokens,
        outputTokens: usage.outputTokens,
        totalTokens: usage.totalTokens,
        estimated: usage.estimated,
      });
    }
  }

  const tokenBreakdown: TokenBreakdownItem[] = rawBreakdown.map(item => ({
    ...item,
    percent: totalTokens > 0 ? Math.round((item.totalTokens / totalTokens) * 100) : 0,
  }));

  return {
    modeLabel: resolveModeLabel(steps),
    totalSearches,
    totalToolCalls,
    totalDurationMs,
    hasUsage: rawBreakdown.length > 0,
    inputTokens,
    outputTokens,
    totalTokens,
    anyEstimated,
    models: Array.from(modelSet),
    tokenBreakdown,
  };
}
