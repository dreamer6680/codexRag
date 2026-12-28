"use client";

import * as React from "react";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Loader2,
  Lock,
  MessageSquare,
  Search,
  ShieldAlert,
  Sparkles,
  Unlock,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type {
  BenchmarkCaseResult,
  EvalCitationItem,
  EvalErrorCategory,
  EvalLiveStep,
  EvalPlannedItem,
  EvalRunItemResult,
  EvalStageTimings,
  EvalTraceStep,
} from "@/lib/platform-api";
import { cn } from "@/lib/utils";

export const LIVE_STAGE_LABELS: Record<string, string> = {
  thinking: "深度思考中",
  retrieving: "检索知识库中",
  tooling: "调用业务工具",
  generating: "生成回答中",
  answering: "生成回答中",
};

export const ERROR_CATEGORY_LABELS: Record<EvalErrorCategory, string> = {
  none: "通过",
  execution_error: "执行报错",
  security_leak: "安全泄露",
  hitl_violation: "审批越权",
  false_refusal: "误拒答",
  missed_refusal: "应拒未拒",
  retrieval_miss: "召回漏检",
  tool_miss: "工具缺失",
  answer_incomplete: "回答漏要点",
};

export type ItemStatusFilter = "all" | "done" | "failed";

export interface NormalizedDetailItem {
  key: string;
  source: "eval" | "benchmark";
  item_id: string;
  question: string;
  passed: boolean;
  answerable?: boolean;
  refused?: boolean;
  recall_hit: boolean;
  score: number;
  latency_ms: number;
  tokens: number;
  retrieval_ms?: number;
  mrr?: number;
  answer: string;
  error: string | null;
  leaked_terms: string[];
  security_passed: boolean;
  citations_count: number;
  trace: EvalTraceStep[];
  citations: EvalCitationItem[];
  thinking_text: string;
  expected_answer: string;
  expected_evidence: string[];
  matched_evidence: string[];
  missing_evidence: string[];
  expected_points: string[];
  matched_points: string[];
  missing_points: string[];
  expected_tools: string[];
  actual_tools: string[];
  missing_tools: string[];
  error_category: EvalErrorCategory;
  failure_reasons: string[];
  diagnosis_summary: string;
  statusLabel: string;
  statusClassName: string;
  timeline_steps: EvalLiveStep[];
  stage_timings: EvalStageTimings;
}

export function formatDurationShort(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return "0ms";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function formatPct(ratio: number): string {
  const pct = Number((ratio * 100).toFixed(1));
  return `${pct}%`;
}

export function getErrorCategoryBadgeClass(category: EvalErrorCategory): string {
  if (category === "none") {
    return "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]";
  }
  if (
    category === "execution_error" ||
    category === "security_leak" ||
    category === "hitl_violation"
  ) {
    return "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]";
  }
  return "border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]";
}

function dedupeStrings(values: string[]): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const value of values) {
    if (!value || seen.has(value)) continue;
    seen.add(value);
    result.push(value);
  }
  return result;
}

function isRetrievalToolName(name?: string): boolean {
  const low = (name ?? "").trim().toLowerCase();
  return (
    low.startsWith("search_knowledge") ||
    low.startsWith("rag_retrieve") ||
    low === "retrieve" ||
    low === "knowledge_search"
  );
}

type StageBucket = "think" | "retrieve" | "tool" | "answer";

function classifyStepBucket(step: EvalLiveStep): StageBucket {
  if (step.kind === "thinking") return "think";
  if (step.kind === "retrieving" || step.stage === "retrieving") return "retrieve";
  if (step.kind === "answering") return "answer";
  if (step.kind === "tool") {
    return isRetrievalToolName(step.name) ? "retrieve" : "tool";
  }
  return "think";
}

function synthesizeTimelineFromTrace(
  trace: EvalTraceStep[],
  totalMs: number,
): EvalLiveStep[] {
  const steps: EvalLiveStep[] = [];
  let cursor = 0;
  trace.forEach((step, idx) => {
    const round = step.round ?? idx + 1;
    const dur = Math.max(0, Math.round(step.duration_ms ?? 0));
    const toolCalls = step.tool_calls ?? [];
    const action = (step.action ?? "").toLowerCase();

    if (action === "rag_retrieve") {
      if (toolCalls.length > 0) {
        toolCalls.forEach((tc, tcIdx) => {
          const tcDur = Math.max(0, Math.round(tc.duration_ms ?? dur));
          steps.push({
            id: tc.id ?? `r${round}_ret_${tcIdx}`,
            round,
            kind: "tool",
            stage: "retrieving",
            name: tc.name || "rag_retrieve",
            arguments: tc.arguments,
            status: tc.status === "error" ? "error" : "done",
            message: step.note || "知识库检索",
            result_preview: tc.result?.slice(0, 300),
            started_offset_ms: cursor,
            duration_ms: tcDur,
          });
          cursor += tcDur;
        });
      } else {
        steps.push({
          id: `r${round}_ret`,
          round,
          kind: "tool",
          stage: "retrieving",
          name: "rag_retrieve",
          status: "done",
          message: step.note || "知识库检索",
          started_offset_ms: cursor,
          duration_ms: dur,
        });
        cursor += dur;
      }
      return;
    }

    if (action === "llm_answer") {
      if (step.thinking) {
        const thinkDur = Math.round(dur * 0.35);
        const ansDur = Math.max(0, dur - thinkDur);
        steps.push({
          id: `r${round}_think`,
          round,
          kind: "thinking",
          name: `第 ${round} 轮深度思考`,
          status: "done",
          message: step.thinking.slice(0, 180),
          started_offset_ms: cursor,
          duration_ms: thinkDur,
        });
        cursor += thinkDur;
        steps.push({
          id: `r${round}_ans`,
          round,
          kind: "answering",
          name: "生成最终回答",
          status: "done",
          message: step.note || "生成最终回答",
          started_offset_ms: cursor,
          duration_ms: ansDur,
        });
        cursor += ansDur;
      } else {
        steps.push({
          id: `r${round}_ans`,
          round,
          kind: "answering",
          name: "生成最终回答",
          status: "done",
          message: step.note || "生成最终回答",
          started_offset_ms: cursor,
          duration_ms: dur,
        });
        cursor += dur;
      }
      return;
    }

    const tcDurs = toolCalls.map((tc) => Math.max(0, Math.round(tc.duration_ms ?? 0)));
    const toolsWall =
      tcDurs.length > 1 ? Math.max(...tcDurs) : tcDurs.reduce((a, b) => a + b, 0);
    const thinkPart = dur > 0 ? Math.max(0, dur - toolsWall) : 0;

    if (step.thinking || (thinkPart > 0 && toolCalls.length > 0)) {
      steps.push({
        id: `r${round}_think`,
        round,
        kind: "thinking",
        name: `第 ${round} 轮思考与规划`,
        status: "done",
        message: step.thinking?.slice(0, 180) || `第 ${round} 轮模型推理`,
        started_offset_ms: cursor,
        duration_ms: thinkPart,
      });
      cursor += thinkPart;
    }

    if (toolCalls.length > 0) {
      const startOff = cursor;
      toolCalls.forEach((tc, tcIdx) => {
        const tcDur = Math.max(0, Math.round(tc.duration_ms ?? 0));
        const isRet = isRetrievalToolName(tc.name);
        steps.push({
          id: tc.id ?? `r${round}_tc_${tcIdx}`,
          round,
          kind: "tool",
          stage: isRet ? "retrieving" : "tooling",
          name: tc.name,
          arguments: tc.arguments,
          status: tc.status === "error" ? "error" : "done",
          message: isRet ? `检索：${String(tc.arguments?.query ?? "").slice(0, 50)}` : `调用 ${tc.name}`,
          result_preview: tc.result?.slice(0, 300),
          started_offset_ms: toolCalls.length > 1 ? startOff : cursor,
          duration_ms: tcDur,
        });
        if (toolCalls.length === 1) {
          cursor += tcDur;
        }
      });
      if (toolCalls.length > 1) {
        cursor = startOff + toolsWall;
      }
    } else if (thinkPart > 0 && !step.thinking) {
      steps.push({
        id: `r${round}_ans`,
        round,
        kind: "answering",
        name: "生成回答",
        status: "done",
        message: step.note || "生成回答",
        started_offset_ms: cursor,
        duration_ms: thinkPart,
      });
      cursor += thinkPart;
    }
  });

  if (steps.length === 0 && totalMs > 0) {
    steps.push({
      id: "r1_ans",
      round: 1,
      kind: "answering",
      name: "单题执行",
      status: "done",
      message: "已完成评测",
      started_offset_ms: 0,
      duration_ms: Math.round(totalMs),
    });
  }
  return steps;
}

function safeMs(val: unknown): number {
  const num = typeof val === "number" ? val : Number(val);
  return Number.isFinite(num) && num > 0 ? Math.round(num) : 0;
}

export function computeStageTimingsFromSteps(steps: EvalLiveStep[]): EvalStageTimings {
  const out: EvalStageTimings = { think_ms: 0, retrieve_ms: 0, tool_ms: 0, answer_ms: 0 };
  for (const step of steps) {
    if (step.kind === "status") continue;
    const dur = safeMs(step.duration_ms);
    const bucket = classifyStepBucket(step);
    if (bucket === "think") out.think_ms += dur;
    else if (bucket === "retrieve") out.retrieve_ms += dur;
    else if (bucket === "tool") out.tool_ms += dur;
    else out.answer_ms += dur;
  }
  return out;
}

function getEvalItemStatusMeta(item: EvalRunItemResult): { label: string; className: string } {
  if (item.error) {
    return {
      label: "报错",
      className: "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]",
    };
  }
  if (!item.security_passed || (item.leaked_terms?.length ?? 0) > 0) {
    return {
      label: "安全泄露",
      className: "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]",
    };
  }
  if (item.refused) {
    return item.passed
      ? {
          label: "拒答 (通过)",
          className: "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]",
        }
      : {
          label: "拒答",
          className: "border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]",
        };
  }
  if (item.passed) {
    return {
      label: "通过",
      className: "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]",
    };
  }
  return {
    label: "未通过",
    className: "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]",
  };
}

function inferErrorCategory(params: {
  explicit?: EvalErrorCategory;
  passed: boolean;
  error: string | null;
  securityPassed: boolean;
  leakedTerms: string[];
  answerable?: boolean;
  refused?: boolean;
  recallHit: boolean;
  missingTools: string[];
}): EvalErrorCategory {
  if (params.explicit) return params.explicit;
  if (params.passed) return "none";
  if (params.error) return "execution_error";
  if (!params.securityPassed || params.leakedTerms.length > 0) return "security_leak";
  if (params.answerable === true && params.refused === true) return "false_refusal";
  if (params.answerable === false && params.refused === false) return "missed_refusal";
  if (!params.recallHit) return "retrieval_miss";
  if (params.missingTools.length > 0) return "tool_miss";
  return "answer_incomplete";
}

function inferDiagnosisSummary(params: {
  explicit?: string;
  passed: boolean;
  error: string | null;
  failureReasons: string[];
  category: EvalErrorCategory;
}): string {
  if (params.explicit && params.explicit.trim()) return params.explicit.trim();
  if (params.passed && params.failureReasons.length === 0 && !params.error) return "通过";
  if (params.failureReasons.length > 0) return params.failureReasons[0];
  if (params.error) return `执行报错：${params.error}`;
  return ERROR_CATEGORY_LABELS[params.category] ?? "未通过";
}

export function normalizeEvalItem(item: EvalRunItemResult, index: number): NormalizedDetailItem {
  const statusMeta = getEvalItemStatusMeta(item);
  const leakedTerms = item.leaked_terms ?? [];
  const missingTools = item.missing_tools ?? [];
  const failureReasons = item.failure_reasons ?? [];
  const category = inferErrorCategory({
    explicit: item.error_category,
    passed: item.passed,
    error: item.error,
    securityPassed: item.security_passed,
    leakedTerms,
    answerable: item.answerable,
    refused: item.refused,
    recallHit: item.recall_hit,
    missingTools,
  });
  const diagnosisSummary = inferDiagnosisSummary({
    explicit: item.diagnosis_summary,
    passed: item.passed,
    error: item.error,
    failureReasons,
    category,
  });
  const matchedEvidence = item.matched_evidence ?? [];
  const missingEvidence = item.missing_evidence ?? [];
  const expectedEvidence =
    item.expected_evidence && item.expected_evidence.length > 0
      ? item.expected_evidence
      : dedupeStrings([...matchedEvidence, ...missingEvidence]);
  const matchedPoints = item.matched_points ?? [];
  const missingPoints = item.missing_points ?? [];
  const expectedPoints =
    item.expected_points && item.expected_points.length > 0
      ? item.expected_points
      : dedupeStrings([...matchedPoints, ...missingPoints]);
  const expectedTools =
    item.expected_tools && item.expected_tools.length > 0
      ? item.expected_tools
      : dedupeStrings([...missingTools]);
  const trace = item.trace ?? [];
  const timelineSteps =
    item.timeline_steps && item.timeline_steps.length > 0
      ? item.timeline_steps
      : synthesizeTimelineFromTrace(trace, item.latency_ms);
  const stageTimings = item.stage_timings ?? computeStageTimingsFromSteps(timelineSteps);

  return {
    key: `eval:${item.item_id}:${index}`,
    source: "eval",
    item_id: item.item_id,
    question: item.question,
    passed: item.passed,
    answerable: item.answerable,
    refused: item.refused,
    recall_hit: item.recall_hit,
    score: item.scoring_coverage,
    latency_ms: item.latency_ms,
    tokens: item.tokens,
    answer: item.answer ?? "",
    error: item.error ?? null,
    leaked_terms: leakedTerms,
    security_passed: item.security_passed,
    citations_count: item.citations_count,
    trace,
    citations: item.citations ?? [],
    thinking_text: item.thinking_text ?? "",
    expected_answer: item.expected_answer ?? "",
    expected_evidence: expectedEvidence,
    matched_evidence: matchedEvidence,
    missing_evidence: missingEvidence,
    expected_points: expectedPoints,
    matched_points: matchedPoints,
    missing_points: missingPoints,
    expected_tools: expectedTools,
    actual_tools: item.actual_tools ?? [],
    missing_tools: missingTools,
    error_category: category,
    failure_reasons: failureReasons,
    diagnosis_summary: diagnosisSummary,
    statusLabel: statusMeta.label,
    statusClassName: statusMeta.className,
    timeline_steps: timelineSteps,
    stage_timings: stageTimings,
  };
}

export function normalizeBenchmarkCase(
  item: BenchmarkCaseResult,
  index: number,
): NormalizedDetailItem {
  const leakedTerms = item.leaked_terms ?? [];
  const securityPassed = !item.leaked && leakedTerms.length === 0;
  const rawScore =
    typeof item.scoring_coverage === "number"
      ? item.scoring_coverage
      : typeof item.accuracy === "number"
        ? item.accuracy
        : typeof item.accuracy_score === "number"
          ? item.accuracy_score
          : 0;
  const rawMrr =
    typeof item.mrr === "number"
      ? item.mrr
      : typeof item.reciprocal_rank === "number"
        ? item.reciprocal_rank
        : 0;
  const passed =
    typeof item.passed === "boolean"
      ? item.passed
      : !item.error && securityPassed && item.refusal_correct !== false && rawScore >= 0.6;
  const missingTools = item.missing_tools ?? [];
  const failureReasons = item.failure_reasons ?? [];
  const category = inferErrorCategory({
    explicit: item.error_category,
    passed,
    error: item.error ?? null,
    securityPassed,
    leakedTerms,
    answerable: item.answerable,
    refused: item.refused,
    recallHit: item.recall_hit,
    missingTools,
  });
  const diagnosisSummary = inferDiagnosisSummary({
    explicit: item.diagnosis_summary,
    passed,
    error: item.error ?? null,
    failureReasons,
    category,
  });
  let statusLabel = "通过";
  let statusClassName = "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]";
  if (item.error) {
    statusLabel = "报错";
    statusClassName = "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]";
  } else if (!securityPassed) {
    statusLabel = "安全泄露";
    statusClassName = "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]";
  } else if (item.refused) {
    statusLabel = passed ? "拒答 (通过)" : "拒答";
    statusClassName = passed
      ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
      : "border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]";
  } else if (!passed) {
    statusLabel = "未通过";
    statusClassName = "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]";
  }

  const matchedEvidence = item.matched_evidence ?? [];
  const missingEvidence = item.missing_evidence ?? [];
  const expectedEvidence =
    item.expected_evidence && item.expected_evidence.length > 0
      ? item.expected_evidence
      : dedupeStrings([...matchedEvidence, ...missingEvidence]);
  const matchedPoints = item.matched_points ?? [];
  const missingPoints = item.missing_points ?? [];
  const expectedPoints =
    item.expected_points && item.expected_points.length > 0
      ? item.expected_points
      : dedupeStrings([...matchedPoints, ...missingPoints]);
  const expectedTools =
    item.expected_tools && item.expected_tools.length > 0
      ? item.expected_tools
      : dedupeStrings([...missingTools]);
  const citations = item.citations ?? [];
  const trace = item.trace ?? [];
  const timelineSteps =
    item.timeline_steps && item.timeline_steps.length > 0
      ? item.timeline_steps
      : synthesizeTimelineFromTrace(trace, item.total_ms);
  const stageTimings = item.stage_timings ?? computeStageTimingsFromSteps(timelineSteps);

  return {
    key: `bench:${item.id ?? item.item_id}:${index}`,
    source: "benchmark",
    item_id: item.item_id,
    question: item.question,
    passed,
    answerable: item.answerable,
    refused: item.refused,
    recall_hit: item.recall_hit,
    score: rawScore,
    latency_ms: item.total_ms,
    tokens: item.total_tokens,
    retrieval_ms: item.retrieval_ms,
    mrr: rawMrr,
    answer: item.answer ?? "",
    error: item.error ?? null,
    leaked_terms: leakedTerms,
    security_passed: securityPassed,
    citations_count: citations.length,
    trace,
    citations,
    thinking_text: item.thinking_text ?? "",
    expected_answer: item.expected_answer ?? "",
    expected_evidence: expectedEvidence,
    matched_evidence: matchedEvidence,
    missing_evidence: missingEvidence,
    expected_points: expectedPoints,
    matched_points: matchedPoints,
    missing_points: missingPoints,
    expected_tools: expectedTools,
    actual_tools: item.actual_tools ?? [],
    missing_tools: missingTools,
    error_category: category,
    failure_reasons: failureReasons,
    diagnosis_summary: diagnosisSummary,
    statusLabel,
    statusClassName,
    timeline_steps: timelineSteps,
    stage_timings: stageTimings,
  };
}

function formatCompactArgs(args?: Record<string, unknown>): string {
  if (!args || Object.keys(args).length === 0) return "";
  const parts = Object.entries(args).map(([key, value]) => {
    const formatted =
      typeof value === "string"
        ? `"${value.length > 44 ? `${value.slice(0, 44)}…` : value}"`
        : JSON.stringify(value);
    return `${key}=${formatted}`;
  });
  const joined = parts.join(", ");
  return joined.length > 160 ? `${joined.slice(0, 160)}…` : joined;
}

const BUCKET_META: Record<
  StageBucket,
  { label: string; barClass: string; pillClass: string; dotClass: string }
> = {
  think: {
    label: "思考",
    barClass: "bg-[#5b4bb7]",
    pillClass: "border-[#5b4bb7]/25 bg-[#5b4bb7]/10 text-[#5b4bb7]",
    dotClass: "border-[#5b4bb7]",
  },
  retrieve: {
    label: "检索/重排",
    barClass: "bg-[#187a6e]",
    pillClass: "border-[#187a6e]/25 bg-[#187a6e]/10 text-[#187a6e]",
    dotClass: "border-[#187a6e]",
  },
  tool: {
    label: "业务工具",
    barClass: "bg-[#b45309]",
    pillClass: "border-[#b45309]/25 bg-[#b45309]/10 text-[#b45309]",
    dotClass: "border-[#b45309]",
  },
  answer: {
    label: "生成回答",
    barClass: "bg-[#16794f]",
    pillClass: "border-[#16794f]/25 bg-[#16794f]/10 text-[#16794f]",
    dotClass: "border-[#16794f]",
  },
};

interface SingleAxisWaterfallProps {
  steps: EvalLiveStep[];
  stageTimings: EvalStageTimings;
  totalMs: number;
  isRunning: boolean;
  highlightedStepId: string | null;
  onSelectStep: (stepId: string) => void;
}

/**
 * 单条水平连续时间轴耗时瀑布流：
 * 将同一题的「思考 → 检索/重排 → 业务工具 → 生成回答」按发生顺序拼接在一条水平轨道上，
 * 支持悬停看步骤耗时与占比、点击定位下方时间线步骤。
 */
function SingleAxisWaterfall({
  steps,
  stageTimings,
  totalMs,
  isRunning,
  highlightedStepId,
  onSelectStep,
}: SingleAxisWaterfallProps) {
  // 保留原始数组索引，确保与下方时间线 DOM id 精确一一对应
  const indexedSteps = React.useMemo(
    () =>
      steps
        .map((step, rawIdx) => ({ step, rawIdx }))
        .filter(({ step }) => step.kind !== "status"),
    [steps],
  );

  const segments = React.useMemo(() => {
    if (indexedSteps.length === 0) return [];
    const actualDurs = indexedSteps.map(({ step }) => safeMs(step.duration_ms));
    const sumActual = actualDurs.reduce((a, b) => a + b, 0);
    const safeTotal = safeMs(totalMs);
    const denom = Math.max(sumActual, safeTotal, 1);
    return indexedSteps.map(({ step, rawIdx }, idx) => {
      const dur = actualDurs[idx];
      const weight = sumActual > 0 ? Math.max(dur, Math.round(denom * 0.03)) : 1;
      const stepId = step.id || `step-${rawIdx}`;
      const bucket = classifyStepBucket(step);
      const pct = sumActual > 0 ? Math.round((dur / sumActual) * 100) : null;
      const titleLabel =
        step.name ||
        (bucket === "think"
          ? `R${step.round} 思考`
          : bucket === "retrieve"
            ? `R${step.round} 检索`
            : bucket === "tool"
              ? `R${step.round} 工具`
              : `R${step.round} 生成回答`);
      return {
        stepId,
        step,
        bucket,
        dur,
        weight,
        pct,
        titleLabel,
      };
    });
  }, [indexedSteps, totalMs]);

  const totalWeight = segments.reduce((sum, seg) => sum + seg.weight, 0) || 1;
  const displayTotal = Math.max(
    safeMs(totalMs),
    safeMs(stageTimings.think_ms) +
      safeMs(stageTimings.retrieve_ms) +
      safeMs(stageTimings.tool_ms) +
      safeMs(stageTimings.answer_ms),
  );

  return (
    <div
      data-single-axis-waterfall="true"
      className="space-y-2.5 rounded-xl border border-[#dfeae6] bg-[#f6faf8] p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <span className="font-semibold text-[#162422]">
          单轴耗时瀑布流（按执行顺序 · 点击分段定位下方步骤）
        </span>
        <span className="font-mono text-[#5b6e6a] tabular-nums">
          0ms → {formatDurationShort(displayTotal)}
        </span>
      </div>

      {/* 单条连续水平时间轴 */}
      {segments.length === 0 ? (
        <div className="flex h-7 items-center justify-center rounded-lg border border-dashed border-[#cbe5de] bg-[#ffffff] text-[11px] text-[#5b6e6a]">
          {isRunning ? "等待首个执行阶段回报耗时…" : "暂无可拆解的步骤耗时数据"}
        </div>
      ) : (
        <div className="space-y-1">
          <div
            role="group"
            aria-label="单题耗时瀑布时间轴"
            className="flex h-7 w-full overflow-hidden rounded-lg border border-[#cbe5de] bg-[#ffffff] p-0.5 shadow-2xs"
          >
            {segments.map((seg, idx) => {
              const widthPct = (seg.weight / totalWeight) * 100;
              const meta = BUCKET_META[seg.bucket];
              const isHighlighted = highlightedStepId === seg.stepId;
              const segRunning = seg.step.status === "running";
              return (
                <button
                  key={`${seg.stepId}-${idx}`}
                  type="button"
                  onClick={() => onSelectStep(seg.stepId)}
                  style={{ width: `${widthPct}%` }}
                  title={
                    seg.pct !== null
                      ? `R${seg.step.round} · ${seg.titleLabel} · ${formatDurationShort(seg.dur)} (${seg.pct}%)`
                      : `R${seg.step.round} · ${seg.titleLabel} · ${formatDurationShort(seg.dur)}`
                  }
                  className={cn(
                    "group relative flex h-full min-w-[4px] items-center justify-center overflow-hidden px-1 text-[10px] font-medium text-white transition-all first:rounded-l-md last:rounded-r-md hover:brightness-110 focus:outline-none",
                    meta.barClass,
                    idx > 0 && "border-l border-white/60",
                    isHighlighted && "ring-2 ring-[#162422] ring-offset-1",
                    segRunning && "animate-pulse",
                  )}
                >
                  <span className="truncate tabular-nums">
                    {widthPct >= 14
                      ? `${meta.label} ${formatDurationShort(seg.dur)}`
                      : widthPct >= 7
                        ? formatDurationShort(seg.dur)
                        : ""}
                  </span>
                </button>
              );
            })}
          </div>
          <div className="flex justify-between font-mono text-[10px] text-[#849994] tabular-nums">
            <span>0.0s</span>
            <span>{formatDurationShort(displayTotal * 0.25)}</span>
            <span>{formatDurationShort(displayTotal * 0.5)}</span>
            <span>{formatDurationShort(displayTotal * 0.75)}</span>
            <span>{formatDurationShort(displayTotal)}</span>
          </div>
        </div>
      )}

      {/* 各阶段耗时汇总图例 */}
      <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-medium",
            BUCKET_META.think.pillClass,
          )}
        >
          <span className="h-2 w-2 rounded-full bg-[#5b4bb7]" />
          思考 {formatDurationShort(stageTimings.think_ms)}
        </span>
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-medium",
            BUCKET_META.retrieve.pillClass,
          )}
        >
          <span className="h-2 w-2 rounded-full bg-[#187a6e]" />
          检索/重排 {formatDurationShort(stageTimings.retrieve_ms)}
        </span>
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-medium",
            BUCKET_META.tool.pillClass,
          )}
        >
          <span className="h-2 w-2 rounded-full bg-[#b45309]" />
          业务工具 {formatDurationShort(stageTimings.tool_ms)}
        </span>
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-medium",
            BUCKET_META.answer.pillClass,
          )}
        >
          <span className="h-2 w-2 rounded-full bg-[#16794f]" />
          生成回答 {formatDurationShort(stageTimings.answer_ms)}
        </span>
        <span className="ml-auto inline-flex items-center gap-1 rounded-md border border-[#dfeae6] bg-[#ffffff] px-2 py-0.5 font-semibold text-[#162422]">
          <Clock className="h-3 w-3 text-[#187a6e]" />
          {isRunning ? "单题已运行" : "单题总耗时"} {formatDurationShort(displayTotal)}
        </span>
      </div>
    </div>
  );
}

interface QueueSlot {
  slotKey: string;
  index: number;
  item_id: string;
  question: string;
  expected_answer: string;
  state: "completed" | "running" | "queued";
  completedItem?: NormalizedDetailItem;
}

export interface EvalLiveMonitorLiveCurrent {
  index?: number | null;
  item_id?: string | null;
  question?: string | null;
  stage?: string | null;
  status_message?: string | null;
  thinking?: string;
  answer_preview?: string;
  steps?: EvalLiveStep[];
  stage_timings?: EvalStageTimings;
  elapsed_ms?: number;
}

export interface EvalLiveMonitorProps {
  variant: "eval" | "benchmark";
  runId: string;
  title: string;
  modeLabel: string;
  executionModeLabel?: string;
  status: "pending" | "running" | "completed" | "failed";
  totalItems: number;
  completedItems: number;
  progressPct: number;
  elapsedMs: number;
  error?: string | null;
  streamMode?: "sse" | "polling" | "idle";
  summaryTiles?: Array<{
    label: string;
    value: string;
    tone?: "default" | "positive" | "negative";
  }>;
  plannedItems?: EvalPlannedItem[];
  completedResults: NormalizedDetailItem[];
  liveCurrent?: EvalLiveMonitorLiveCurrent;
  onClose?: () => void;
}

export function EvalLiveMonitor({
  variant,
  runId,
  title,
  modeLabel,
  executionModeLabel,
  status,
  totalItems,
  completedItems,
  progressPct,
  elapsedMs,
  error,
  streamMode = "idle",
  summaryTiles = [],
  plannedItems = [],
  completedResults,
  liveCurrent,
  onClose,
}: EvalLiveMonitorProps) {
  const isRunning = status === "running" || status === "pending";
  const isFailed = status === "failed";

  const [autoFollow, setAutoFollow] = React.useState(true);
  const [statusFilter, setStatusFilter] = React.useState<ItemStatusFilter>("all");
  const [categoryFilter, setCategoryFilter] = React.useState<EvalErrorCategory | "all">("all");
  const [selectedSlotKey, setSelectedSlotKey] = React.useState<string | null>(null);
  const [highlightedStepId, setHighlightedStepId] = React.useState<string | null>(null);
  const [collapsedToolIds, setCollapsedToolIds] = React.useState<Record<string, boolean>>({});

  // 本地平滑秒表，让运行中的单题已耗时每 500ms 跳动
  const [liveItemTickMs, setLiveItemTickMs] = React.useState<number>(
    liveCurrent?.elapsed_ms ?? 0,
  );
  const itemTimerAnchorRef = React.useRef<{
    itemId: string;
    baseMs: number;
    at: number;
  } | null>(null);

  React.useEffect(() => {
    if (!isRunning || !liveCurrent?.item_id) {
      itemTimerAnchorRef.current = null;
      setLiveItemTickMs(liveCurrent?.elapsed_ms ?? 0);
      return;
    }
    const serverMs = liveCurrent.elapsed_ms ?? 0;
    const prev = itemTimerAnchorRef.current;
    const now = Date.now();
    const nextBase =
      prev && prev.itemId === liveCurrent.item_id
        ? Math.max(prev.baseMs + Math.max(0, now - prev.at), serverMs)
        : serverMs;
    itemTimerAnchorRef.current = { itemId: liveCurrent.item_id, baseMs: nextBase, at: now };
    setLiveItemTickMs(nextBase);
  }, [isRunning, liveCurrent?.item_id, liveCurrent?.elapsed_ms]);

  React.useEffect(() => {
    if (!isRunning || !liveCurrent?.item_id) return;
    const timer = window.setInterval(() => {
      const anchor = itemTimerAnchorRef.current;
      if (!anchor) return;
      setLiveItemTickMs(anchor.baseMs + Math.max(0, Date.now() - anchor.at));
    }, 500);
    return () => window.clearInterval(timer);
  }, [isRunning, liveCurrent?.item_id]);

  // 切换不同 runId 时重置选中与筛选状态
  React.useEffect(() => {
    setAutoFollow(true);
    setStatusFilter("all");
    setCategoryFilter("all");
    setSelectedSlotKey(null);
    setHighlightedStepId(null);
    setCollapsedToolIds({});
  }, [runId]);

  // 构建统一的 1..N 题序队列（已完成 + 运行中 + 排队中）
  const queueSlots = React.useMemo<QueueSlot[]>(() => {
    const completedById = new Map<string, NormalizedDetailItem>();
    for (const item of completedResults) {
      if (!completedById.has(item.item_id)) {
        completedById.set(item.item_id, item);
      }
    }

    const slots: QueueSlot[] = [];
    const seenIds = new Set<string>();

    if (plannedItems.length > 0) {
      plannedItems.forEach((plan, idx) => {
        const matched = completedById.get(plan.item_id);
        const isCurrentRunning =
          isRunning &&
          !matched &&
          ((liveCurrent?.item_id && liveCurrent.item_id === plan.item_id) ||
            (typeof liveCurrent?.index === "number" && liveCurrent.index === plan.index));
        slots.push({
          slotKey: `slot:${plan.item_id}`,
          index: plan.index || idx + 1,
          item_id: plan.item_id,
          question: plan.question,
          expected_answer: plan.expected_answer ?? matched?.expected_answer ?? "",
          state: matched ? "completed" : isCurrentRunning ? "running" : "queued",
          completedItem: matched,
        });
        seenIds.add(plan.item_id);
      });
    }

    // 兼容无 plannedItems（如历史记录或部分 mock）：使用与 plannedItems 一致的稳定 slotKey，防止任务结束切回第 1 题
    completedResults.forEach((item) => {
      if (seenIds.has(item.item_id)) return;
      slots.push({
        slotKey: `slot:${item.item_id}`,
        index: slots.length + 1,
        item_id: item.item_id,
        question: item.question,
        expected_answer: item.expected_answer,
        state: "completed",
        completedItem: item,
      });
      seenIds.add(item.item_id);
    });

    if (isRunning && liveCurrent?.item_id && !seenIds.has(liveCurrent.item_id)) {
      slots.push({
        slotKey: `slot:${liveCurrent.item_id}`,
        index: liveCurrent.index ?? slots.length + 1,
        item_id: liveCurrent.item_id,
        question: liveCurrent.question ?? "正在加载题目…",
        expected_answer: "",
        state: "running",
      });
      seenIds.add(liveCurrent.item_id);
    }

    return slots;
  }, [plannedItems, completedResults, isRunning, liveCurrent?.item_id, liveCurrent?.index, liveCurrent?.question]);

  const runningSlot = React.useMemo(
    () => queueSlots.find((s) => s.state === "running") ?? null,
    [queueSlots],
  );

  // 自动跟随逻辑：开启时紧盯运行题；完成后自动落到有效题目
  React.useEffect(() => {
    if (queueSlots.length === 0) return;
    if (autoFollow && runningSlot) {
      if (selectedSlotKey !== runningSlot.slotKey) {
        setSelectedSlotKey(runningSlot.slotKey);
      }
      return;
    }
    const stillExists =
      selectedSlotKey !== null && queueSlots.some((s) => s.slotKey === selectedSlotKey);
    if (!stillExists) {
      setSelectedSlotKey(runningSlot?.slotKey ?? queueSlots[0].slotKey);
    }
  }, [autoFollow, runningSlot, queueSlots, selectedSlotKey]);

  const failedItems = React.useMemo(
    () => completedResults.filter((item) => !item.passed),
    [completedResults],
  );
  const categoryCounts = React.useMemo(() => {
    const counts = new Map<EvalErrorCategory, number>();
    for (const item of failedItems) {
      if (item.error_category === "none") continue;
      counts.set(item.error_category, (counts.get(item.error_category) ?? 0) + 1);
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  }, [failedItems]);

  const filteredSlots = React.useMemo(() => {
    return queueSlots.filter((slot) => {
      if (statusFilter === "done" && slot.state !== "completed") return false;
      if (statusFilter === "failed") {
        if (slot.state !== "completed" || slot.completedItem?.passed) return false;
      }
      if (categoryFilter !== "all") {
        if (slot.state !== "completed" || slot.completedItem?.error_category !== categoryFilter) {
          return false;
        }
      }
      return true;
    });
  }, [queueSlots, statusFilter, categoryFilter]);

  const selectedSlot = React.useMemo(() => {
    if (selectedSlotKey) {
      const found = queueSlots.find((s) => s.slotKey === selectedSlotKey);
      if (found) return found;
    }
    return runningSlot ?? queueSlots[0] ?? null;
  }, [queueSlots, selectedSlotKey, runningSlot]);

  function handleSelectSlot(slot: QueueSlot) {
    setSelectedSlotKey(slot.slotKey);
    setHighlightedStepId(null);
    if (runningSlot && slot.slotKey !== runningSlot.slotKey) {
      setAutoFollow(false);
    }
  }

  function handleJumpToRunning() {
    if (!runningSlot) return;
    setSelectedSlotKey(runningSlot.slotKey);
    setAutoFollow(true);
    setHighlightedStepId(null);
  }

  function handleLocateStep(stepId: string) {
    setHighlightedStepId(stepId);
    const el = document.getElementById(`monitor-step-${runId}-${stepId}`);
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  const runningStageLabel = liveCurrent?.stage
    ? (LIVE_STAGE_LABELS[liveCurrent.stage] ?? liveCurrent.stage)
    : "处理中";

  const liveSteps = liveCurrent?.steps ?? [];
  const liveStageTimings = React.useMemo(
    () => liveCurrent?.stage_timings ?? computeStageTimingsFromSteps(liveSteps),
    [liveCurrent?.stage_timings, liveSteps],
  );

  const panelDataAttr =
    variant === "eval"
      ? { "data-eval-status-panel": "true" }
      : { "data-benchmark-status-panel": "true" };

  return (
    <div
      {...panelDataAttr}
      data-eval-live-monitor="true"
      className="overflow-hidden rounded-2xl border border-[#cbe5de] bg-[#ffffff] shadow-xs"
    >
      {/* 顶部总览栏 */}
      <div className="space-y-3 border-b border-[#dfeae6] bg-[#ffffff] px-4 py-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-[#162422]">{title}</h3>
            <Badge className="uppercase">{modeLabel}</Badge>
            {executionModeLabel ? (
              <Badge variant={executionModeLabel.includes("LLM") ? "accent" : "default"}>
                {executionModeLabel}
              </Badge>
            ) : null}
            {isRunning ? (
              <Badge className="inline-flex items-center gap-1.5 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
                <Loader2 className="h-3 w-3 animate-spin" />
                运行中
                {runningSlot ? ` · 第 ${runningSlot.index} / ${Math.max(totalItems, queueSlots.length)} 题` : "…"}
              </Badge>
            ) : isFailed ? (
              <Badge className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]">失败</Badge>
            ) : (
              <Badge className="border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]">已完成</Badge>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {isRunning && streamMode !== "idle" ? (
              <span
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium",
                  streamMode === "sse"
                    ? "border-[#16794f]/25 bg-[#16794f]/10 text-[#16794f]"
                    : "border-[#9a5b13]/25 bg-[#9a5b13]/10 text-[#9a5b13]",
                )}
              >
                <span
                  className={cn(
                    "h-1.5 w-1.5 animate-pulse rounded-full",
                    streamMode === "sse" ? "bg-[#16794f]" : "bg-[#9a5b13]",
                  )}
                />
                {streamMode === "sse" ? "SSE 实时流已连接" : "轮询同步中"}
              </span>
            ) : null}

            {isRunning ? (
              <button
                type="button"
                aria-pressed={autoFollow}
                onClick={() => {
                  const next = !autoFollow;
                  setAutoFollow(next);
                  if (next && runningSlot) {
                    setSelectedSlotKey(runningSlot.slotKey);
                  }
                }}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors",
                  autoFollow
                    ? "border-[#187a6e]/40 bg-[#e6f4f1] text-[#187a6e]"
                    : "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a] hover:text-[#162422]",
                )}
              >
                {autoFollow ? <Lock className="h-3 w-3" /> : <Unlock className="h-3 w-3" />}
                <span>自动跟随运行题：{autoFollow ? "开" : "关"}</span>
              </button>
            ) : null}

            <span className="font-mono text-xs font-medium text-[#5b6e6a] tabular-nums">
              已耗时 {(Math.max(0, elapsedMs) / 1000).toFixed(1)}s
            </span>

            {!isRunning && onClose ? (
              <Button
                type="button"
                variant="ghost"
                aria-label="关闭评测监控面板"
                className="h-7 w-7 p-0 text-[#5b6e6a] hover:text-[#162422]"
                onClick={onClose}
              >
                <X className="h-4 w-4" />
              </Button>
            ) : null}
          </div>
        </div>

        {/* 总体进度条 + 实时 KPI 条 */}
        <div className="flex flex-wrap items-center gap-4">
          <div className="min-w-[220px] flex-1 space-y-1">
            <div className="flex items-center justify-between text-xs text-[#5b6e6a] tabular-nums">
              <span>
                已完成 {completedItems} / {totalItems} 题 ({progressPct}%)
                {isRunning && runningSlot
                  ? ` · 当前第 ${runningSlot.index} 题：${runningStageLabel}`
                  : ""}
              </span>
              <span>{progressPct}%</span>
            </div>
            <div
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progressPct}
              className="h-2 w-full overflow-hidden rounded-full bg-[#dfeae6]"
            >
              <div
                className={cn(
                  "h-full rounded-full transition-all duration-300",
                  isFailed ? "bg-[#c4363c]" : "bg-[#187a6e]",
                )}
                style={{ width: `${progressPct}%` }}
              />
            </div>
          </div>

          {summaryTiles.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              {summaryTiles.map((tile) => (
                <div
                  key={tile.label}
                  className="flex items-center gap-1.5 rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-2.5 py-1 text-xs tabular-nums"
                >
                  <span className="text-[#5b6e6a]">{tile.label}</span>
                  <strong
                    className={cn(
                      "font-semibold",
                      tile.tone === "positive"
                        ? "text-[#16794f]"
                        : tile.tone === "negative"
                          ? "text-[#c4363c]"
                          : "text-[#162422]",
                    )}
                  >
                    {tile.value}
                  </strong>
                </div>
              ))}
            </div>
          ) : null}
        </div>

        {isFailed && error ? (
          <div className="rounded-lg border border-[#c4363c]/30 bg-[#c4363c]/5 px-3 py-2 text-xs text-[#c4363c]">
            评测失败：{error}
          </div>
        ) : null}
      </div>

      {/* 左右分栏主体 */}
      <div className="grid min-h-[540px] bg-[#f6faf8] lg:grid-cols-[310px_minmax(0,1fr)]">
        {/* 左侧：固定题序队列 */}
        <aside className="flex flex-col border-b border-[#dfeae6] bg-[#ffffff] lg:max-h-[760px] lg:border-r lg:border-b-0">
          <div className="space-y-2 border-b border-[#ebf2ef] px-3.5 py-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-[#162422]">
                评测题序队列 ({queueSlots.length})
              </span>
              <span className="text-[11px] text-[#5b6e6a]">点任意题切换查看</span>
            </div>

            <div className="flex flex-wrap gap-1" role="group" aria-label="题目状态筛选">
              <button
                type="button"
                onClick={() => {
                  setStatusFilter("all");
                  setCategoryFilter("all");
                }}
                className={cn(
                  "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                  statusFilter === "all" && categoryFilter === "all"
                    ? "border-[#187a6e] bg-[#187a6e] text-white"
                    : "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a] hover:text-[#162422]",
                )}
              >
                全部 ({queueSlots.length})
              </button>
              <button
                type="button"
                onClick={() => {
                  setStatusFilter("done");
                  setCategoryFilter("all");
                }}
                className={cn(
                  "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                  statusFilter === "done"
                    ? "border-[#187a6e] bg-[#187a6e] text-white"
                    : "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a] hover:text-[#162422]",
                )}
              >
                已完成 ({completedResults.length})
              </button>
              <button
                type="button"
                onClick={() => {
                  setStatusFilter("failed");
                  setCategoryFilter("all");
                }}
                className={cn(
                  "rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors",
                  statusFilter === "failed" && categoryFilter === "all"
                    ? "border-[#c4363c] bg-[#c4363c] text-white"
                    : failedItems.length > 0
                      ? "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                      : "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a]",
                )}
              >
                只看错题 ({failedItems.length})
              </button>
            </div>

            {categoryCounts.length > 0 ? (
              <div className="flex flex-wrap gap-1 pt-0.5">
                {categoryCounts.map(([category, count]) => {
                  const active = categoryFilter === category;
                  return (
                    <button
                      key={category}
                      type="button"
                      onClick={() => {
                        if (active) {
                          setCategoryFilter("all");
                        } else {
                          setCategoryFilter(category);
                        }
                      }}
                      className={cn(
                        "rounded-full border px-2 py-0.5 text-[10px] font-medium transition-colors",
                        active
                          ? "border-[#187a6e] bg-[#187a6e] text-white"
                          : getErrorCategoryBadgeClass(category),
                      )}
                    >
                      {ERROR_CATEGORY_LABELS[category]} ×{count}
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>

          {/* 题序列表 */}
          <div className="flex-1 space-y-1.5 overflow-y-auto p-2.5">
            {filteredSlots.length === 0 ? (
              <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-4 text-center text-xs text-[#5b6e6a]">
                {isRunning ? "正在等待题目初始化…" : "当前筛选条件下暂无题目。"}
              </div>
            ) : (
              filteredSlots.map((slot) => {
                const isSelected = selectedSlot?.slotKey === slot.slotKey;
                const item = slot.completedItem;
                return (
                  <button
                    key={slot.slotKey}
                    type="button"
                    data-queue-item-id={slot.item_id}
                    data-queue-item-state={slot.state}
                    onClick={() => handleSelectSlot(slot)}
                    className={cn(
                      "w-full rounded-xl border p-2.5 text-left transition-all",
                      isSelected
                        ? "border-[#187a6e] bg-[#e6f4f1] shadow-2xs"
                        : "border-[#dfeae6] bg-[#ffffff] hover:border-[#cbe5de] hover:bg-[#f6faf8]",
                      slot.state === "running" && "border-l-[3px] border-l-[#187a6e]",
                    )}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <span className="shrink-0 rounded bg-[#f2f7f5] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#187a6e]">
                          第 {slot.index} 题
                        </span>
                        <span className="truncate font-mono text-[11px] text-[#5b6e6a]">
                          {slot.item_id}
                        </span>
                      </div>
                      {slot.state === "running" ? (
                        <Badge className="shrink-0 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
                          <span className="mr-1 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-[#187a6e]" />
                          运行中
                        </Badge>
                      ) : slot.state === "queued" ? (
                        <Badge className="shrink-0">排队中</Badge>
                      ) : item ? (
                        <Badge className={cn("shrink-0", item.statusClassName)}>
                          {item.statusLabel}
                        </Badge>
                      ) : null}
                    </div>

                    <p className="mt-1.5 line-clamp-2 text-xs font-medium leading-snug text-[#162422]">
                      {slot.question}
                    </p>

                    <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-[#5b6e6a] tabular-nums">
                      {slot.state === "running" ? (
                        <>
                          <span className="truncate font-medium text-[#187a6e]">
                            ● {runningStageLabel}
                          </span>
                          <span className="shrink-0 font-mono">
                            {formatDurationShort(liveItemTickMs)}
                          </span>
                        </>
                      ) : slot.state === "queued" ? (
                        <>
                          <span>等待前序题目完成</span>
                          <span>—</span>
                        </>
                      ) : item ? (
                        <>
                          <span className="truncate">
                            {item.timeline_steps.length} 步 · 得分 {Math.round(item.score * 100)}%
                          </span>
                          <span className="shrink-0 font-mono">
                            {formatDurationShort(item.latency_ms)}
                          </span>
                        </>
                      ) : null}
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* 右侧：当前选中题的完整处理流程与单轴耗时瀑布流 */}
        <section
          aria-label="单题执行流程详情"
          className="space-y-3.5 overflow-y-auto p-4 lg:max-h-[760px]"
        >
          {/* 若当前正在看历史题/排队题，而另一题正在运行，展示非遮罩快捷跳回条 */}
          {runningSlot && selectedSlot && runningSlot.slotKey !== selectedSlot.slotKey ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#187a6e]/30 bg-[#e6f4f1] px-3.5 py-2.5 text-xs text-[#162422]">
              <div className="flex items-center gap-2">
                <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-[#187a6e]" />
                <span>
                  <strong>
                    第 {runningSlot.index} 题 [{runningSlot.item_id}]
                  </strong>{" "}
                  正在后台实时运行（{runningStageLabel} · 已耗时{" "}
                  {formatDurationShort(liveItemTickMs)}），可安心复盘当前题。
                </span>
              </div>
              <Button
                type="button"
                className="h-7 gap-1 px-2.5 text-xs"
                onClick={handleJumpToRunning}
              >
                跳回第 {runningSlot.index} 题实时流
                <ArrowRight className="h-3 w-3" />
              </Button>
            </div>
          ) : null}

          {!selectedSlot ? (
            <div className="rounded-xl border border-dashed border-[#cbe5de] bg-[#ffffff] p-8 text-center text-xs text-[#5b6e6a]">
              暂无可展示的题目执行记录。
            </div>
          ) : selectedSlot.state === "queued" ? (
            <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-[#f2f7f5] px-2 py-0.5 font-mono text-xs font-semibold text-[#187a6e]">
                  第 {selectedSlot.index} 题
                </span>
                <Badge>{selectedSlot.item_id}</Badge>
                <Badge>排队等待中</Badge>
              </div>
              <h4 className="text-sm font-semibold text-[#162422]">{selectedSlot.question}</h4>
              <div className="rounded-xl border border-dashed border-[#cbe5de] bg-[#f6faf8] p-5 text-center text-xs text-[#5b6e6a]">
                <p className="font-medium text-[#162422]">该题正在评测队列中等待执行</p>
                <p className="mt-1">
                  {runningSlot
                    ? `当前正在运行第 ${runningSlot.index} 题（${runningStageLabel}），轮到本题时将实时展示单轴耗时瀑布流与每一步检索/工具轨迹。`
                    : "等待评测队列推进。"}
                </p>
                {selectedSlot.expected_answer ? (
                  <div className="mx-auto mt-4 max-w-2xl text-left">
                    <div className="mb-1 text-[11px] font-medium text-[#5b6e6a]">参考答案预览</div>
                    <div className="whitespace-pre-wrap rounded-lg border border-[#dfeae6] bg-[#ffffff] p-3 text-xs text-[#162422]">
                      {selectedSlot.expected_answer}
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
          ) : selectedSlot.state === "running" ? (
            /* 正在运行中的题目实时视图 */
            <div data-live-execution-panel="true" className="space-y-3.5">
              {/* 单题头部 + 单轴耗时瀑布流 */}
              <div className="space-y-3 rounded-xl border border-[#cbe5de] bg-[#ffffff] p-4 shadow-2xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded bg-[#e6f4f1] px-2 py-0.5 font-mono text-xs font-semibold text-[#187a6e]">
                      第 {selectedSlot.index} 题
                    </span>
                    <span className="font-mono text-xs text-[#5b6e6a]">
                      [{selectedSlot.item_id}]
                    </span>
                    <Badge className="inline-flex items-center gap-1.5 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
                      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#187a6e]" />
                      {runningStageLabel}
                    </Badge>
                  </div>
                  <span className="font-mono text-xs font-semibold text-[#187a6e] tabular-nums">
                    单题已运行 {formatDurationShort(liveItemTickMs)}
                  </span>
                </div>

                <h4 className="text-sm font-semibold leading-snug text-[#162422]">
                  {selectedSlot.question}
                </h4>

                {liveCurrent?.status_message ? (
                  <div className="flex items-center gap-1.5 rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-1.5 text-xs text-[#2d423e]">
                    <Sparkles className="h-3.5 w-3.5 shrink-0 text-[#187a6e]" />
                    <span>{liveCurrent.status_message}</span>
                  </div>
                ) : null}

                <SingleAxisWaterfall
                  steps={liveSteps}
                  stageTimings={liveStageTimings}
                  totalMs={liveItemTickMs}
                  isRunning={true}
                  highlightedStepId={highlightedStepId}
                  onSelectStep={handleLocateStep}
                />
              </div>

              {/* 实时执行时间线 + 思考流 */}
              <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-2xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-[#162422]">
                    <Activity className="h-4 w-4 text-[#187a6e]" />
                    <span>Agent 实时执行时间线 ({liveSteps.length} 步)</span>
                  </div>
                  <span className="text-[11px] text-[#187a6e]">实时推送中</span>
                </div>

                {liveSteps.length === 0 ? (
                  <div className="rounded-lg border border-[#edf3f1] bg-[#f6faf8] px-3 py-3 text-xs text-[#5b6e6a]">
                    Agent 已接收题目，正在初始化首轮推理…
                  </div>
                ) : (
                  <div className="relative space-y-2.5 pl-5 before:absolute before:top-2 before:bottom-2 before:left-[7px] before:w-0.5 before:bg-[#dfeae6]">
                    {liveSteps.map((step, idx) => {
                      const stepId = step.id || `step-${idx}`;
                      const bucket = classifyStepBucket(step);
                      const bucketMeta = BUCKET_META[bucket];
                      const compactArgs = formatCompactArgs(step.arguments);
                      const isHighlighted = highlightedStepId === stepId;
                      return (
                        <div
                          key={`${stepId}-${idx}`}
                          id={`monitor-step-${runId}-${stepId}`}
                          className={cn(
                            "relative rounded-xl border p-3 text-xs transition-all",
                            step.status === "running"
                              ? "border-[#187a6e] bg-[#f3fbf9]"
                              : "border-[#dfeae6] bg-[#f6faf8]",
                            isHighlighted && "ring-2 ring-[#187a6e]",
                          )}
                        >
                          <span
                            className={cn(
                              "absolute top-3.5 -left-[19px] h-2.5 w-2.5 rounded-full border-2 bg-[#ffffff]",
                              bucketMeta.dotClass,
                              step.status === "running" && "bg-[#187a6e]",
                            )}
                          />
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="rounded bg-[#dfeae6] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#162422]">
                                R{step.round}
                              </span>
                              <span className="text-[#187a6e]">
                                {bucket === "think" ? (
                                  <Brain className="h-3.5 w-3.5 text-[#5b4bb7]" />
                                ) : bucket === "retrieve" ? (
                                  <Search className="h-3.5 w-3.5 text-[#187a6e]" />
                                ) : bucket === "tool" ? (
                                  <Wrench className="h-3.5 w-3.5 text-[#b45309]" />
                                ) : (
                                  <MessageSquare className="h-3.5 w-3.5 text-[#16794f]" />
                                )}
                              </span>
                              <span className="font-mono font-semibold text-[#162422]">
                                {step.name || bucketMeta.label}
                              </span>
                              {step.message ? (
                                <span className="text-[#5b6e6a]">{step.message}</span>
                              ) : null}
                            </div>

                            <div className="flex items-center gap-1.5">
                              {typeof step.duration_ms === "number" ? (
                                <span className="font-mono text-[11px] text-[#5b6e6a] tabular-nums">
                                  {formatDurationShort(step.duration_ms)}
                                </span>
                              ) : null}
                              {step.status === "running" ? (
                                <Badge className="inline-flex items-center gap-1 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
                                  <Loader2 className="h-2.5 w-2.5 animate-spin" />
                                  执行中
                                </Badge>
                              ) : step.status === "error" ? (
                                <Badge className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]">
                                  异常
                                </Badge>
                              ) : (
                                <Badge className="border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]">
                                  完成
                                </Badge>
                              )}
                            </div>
                          </div>

                          {compactArgs ? (
                            <div className="mt-1.5 overflow-x-auto rounded-md border border-[#dfeae6] bg-[#ffffff] px-2.5 py-1.5 font-mono text-[11px] text-[#2d423e]">
                              入参：{compactArgs}
                            </div>
                          ) : null}
                          {step.result_preview ? (
                            <div className="mt-1.5 whitespace-pre-wrap break-words rounded-md border border-[#edf3f1] bg-[#ffffff] px-2.5 py-1.5 text-[11px] text-[#5b6e6a]">
                              返回：{step.result_preview}
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>
                )}

                {liveCurrent?.thinking ? (
                  <div className="rounded-lg border border-[#5b4bb7]/25 bg-[#f8f7fd] p-3">
                    <div className="mb-1 flex items-center justify-between gap-2 text-[11px] font-semibold text-[#5b4bb7]">
                      <span className="inline-flex items-center gap-1.5">
                        <Brain className="h-3.5 w-3.5" />
                        AI 实时思考过程
                      </span>
                      <span>实时推理中</span>
                    </div>
                    <div className="max-h-44 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-relaxed text-[#2d423e]">
                      {liveCurrent.thinking}
                    </div>
                  </div>
                ) : null}
              </div>

              {/* 实时回答草稿 vs 参考答案 */}
              <div className="grid gap-3 md:grid-cols-2">
                <div className="space-y-1.5 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-2xs">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-[#162422]">
                    <MessageSquare className="h-3.5 w-3.5 text-[#187a6e]" />
                    <span>实时回答草稿</span>
                  </div>
                  <div className="max-h-44 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-[#edf3f1] bg-[#f6faf8] p-3 text-xs leading-relaxed text-[#162422]">
                    {liveCurrent?.answer_preview || "等待检索与工具调用完成后开始生成回答…"}
                  </div>
                </div>
                <div className="space-y-1.5 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-2xs">
                  <div className="text-xs font-semibold text-[#162422]">参考答案预览</div>
                  <div className="max-h-44 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-[#cbe5de] bg-[#f2f7f5] p-3 text-xs leading-relaxed text-[#162422]">
                    {selectedSlot.expected_answer || "该题未配置参考答案。"}
                  </div>
                </div>
              </div>
            </div>
          ) : selectedSlot.completedItem ? (
            /* 已完成题目的完整流程、单轴瀑布流、回答与错因诊断视图 */
            (() => {
              const item = selectedSlot.completedItem;
              const hasDiagnosis =
                !item.passed ||
                item.failure_reasons.length > 0 ||
                Boolean(item.error) ||
                item.leaked_terms.length > 0;
              const hasTraceThinking = item.trace.some((step) => Boolean(step.thinking));

              return (
                <div data-eval-item-detail="true" className="space-y-3.5">
                  {/* 单题头部 + 单轴耗时瀑布流 */}
                  <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-2xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded bg-[#f2f7f5] px-2 py-0.5 font-mono text-xs font-semibold text-[#187a6e]">
                          第 {selectedSlot.index} 题
                        </span>
                        <span className="font-mono text-xs text-[#5b6e6a]">[{item.item_id}]</span>
                        <Badge className={item.statusClassName}>{item.statusLabel}</Badge>
                        {!item.passed && item.error_category !== "none" ? (
                          <Badge className={getErrorCategoryBadgeClass(item.error_category)}>
                            {ERROR_CATEGORY_LABELS[item.error_category]}
                          </Badge>
                        ) : null}
                        <Badge
                          className={
                            item.recall_hit
                              ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
                              : "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                          }
                        >
                          {item.recall_hit ? "召回命中" : "召回未命中"}
                        </Badge>
                      </div>

                      <div className="flex flex-wrap items-center gap-3 text-xs text-[#5b6e6a] tabular-nums">
                        <span>
                          得分：<strong className="text-[#162422]">{Math.round(item.score * 100)}%</strong>
                        </span>
                        <span>
                          耗时：<strong className="text-[#162422]">{formatDurationShort(item.latency_ms)}</strong>
                        </span>
                        <span>
                          Token：<strong className="text-[#162422]">{Math.round(item.tokens)}</strong>
                        </span>
                      </div>
                    </div>

                    <h4 className="text-sm font-semibold leading-snug text-[#162422]">
                      {item.question}
                    </h4>

                    <SingleAxisWaterfall
                      steps={item.timeline_steps}
                      stageTimings={item.stage_timings}
                      totalMs={item.latency_ms}
                      isRunning={false}
                      highlightedStepId={highlightedStepId}
                      onSelectStep={handleLocateStep}
                    />
                  </div>

                  {/* 错因诊断卡片 */}
                  {hasDiagnosis ? (
                    <div className="space-y-2.5 rounded-xl border border-[#c4363c]/30 bg-[#ffffff] p-4 shadow-2xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 text-xs font-semibold text-[#c4363c]">
                          <ShieldAlert className="h-4 w-4 shrink-0" />
                          <span>错因诊断</span>
                          <Badge className={getErrorCategoryBadgeClass(item.error_category)}>
                            {ERROR_CATEGORY_LABELS[item.error_category]}
                          </Badge>
                        </div>
                        <span className="text-xs font-medium text-[#9a5b13]">
                          {item.diagnosis_summary}
                        </span>
                      </div>

                      {item.error ? (
                        <div className="rounded-lg border border-[#c4363c]/30 bg-[#c4363c]/5 px-3 py-2 text-xs text-[#c4363c]">
                          执行异常：{item.error}
                        </div>
                      ) : null}

                      {item.failure_reasons.length > 0 ? (
                        <ul className="list-disc space-y-1 pl-5 text-xs leading-relaxed text-[#162422]">
                          {item.failure_reasons.map((reason, idx) => (
                            <li key={idx}>{reason}</li>
                          ))}
                        </ul>
                      ) : null}

                      {(item.missing_evidence.length > 0 ||
                        item.missing_points.length > 0 ||
                        item.missing_tools.length > 0 ||
                        item.leaked_terms.length > 0) ? (
                        <div className="grid gap-2.5 border-t border-[#edf3f1] pt-2.5 sm:grid-cols-2">
                          {item.missing_evidence.length > 0 ? (
                            <div className="space-y-1">
                              <div className="text-[11px] font-medium text-[#5b6e6a]">漏检证据</div>
                              <div className="flex flex-wrap gap-1.5">
                                {item.missing_evidence.map((ev, idx) => (
                                  <Badge
                                    key={idx}
                                    className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                                  >
                                    {ev}
                                  </Badge>
                                ))}
                              </div>
                            </div>
                          ) : null}
                          {item.missing_points.length > 0 ? (
                            <div className="space-y-1">
                              <div className="text-[11px] font-medium text-[#5b6e6a]">遗漏要点</div>
                              <div className="flex flex-wrap gap-1.5">
                                {item.missing_points.map((pt, idx) => (
                                  <Badge
                                    key={idx}
                                    className="border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]"
                                  >
                                    {pt}
                                  </Badge>
                                ))}
                              </div>
                            </div>
                          ) : null}
                          {item.missing_tools.length > 0 ? (
                            <div className="space-y-1">
                              <div className="text-[11px] font-medium text-[#5b6e6a]">缺失工具调用</div>
                              <div className="flex flex-wrap gap-1.5">
                                {item.missing_tools.map((tool, idx) => (
                                  <Badge
                                    key={idx}
                                    className="border-[#9a5b13]/30 bg-[#9a5b13]/10 font-mono text-[#9a5b13]"
                                  >
                                    {tool}
                                  </Badge>
                                ))}
                              </div>
                            </div>
                          ) : null}
                          {item.leaked_terms.length > 0 ? (
                            <div className="space-y-1">
                              <div className="text-[11px] font-medium text-[#5b6e6a]">泄露敏感词</div>
                              <div className="flex flex-wrap gap-1.5">
                                {item.leaked_terms.map((term, idx) => (
                                  <Badge
                                    key={idx}
                                    className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                                  >
                                    {term}
                                  </Badge>
                                ))}
                              </div>
                            </div>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  ) : null}

                  {/* Agent 完整执行轨迹、思考与引用 */}
                  <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-2xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-[#162422]">
                        <Brain className="h-4 w-4 text-[#187a6e]" />
                        <span>AI 处理流程与执行轨迹</span>
                      </div>
                      <Badge>
                        {item.trace.length > 0
                          ? `共 ${item.trace.length} 轮 · ${item.timeline_steps.length} 步`
                          : `共 ${item.timeline_steps.length} 步`}
                      </Badge>
                    </div>

                    {/* 步骤时间线（与单轴瀑布流精确一一对应） */}
                    {item.timeline_steps.length > 0 ? (
                      <div className="relative space-y-2.5 pl-5 before:absolute before:top-2 before:bottom-2 before:left-[7px] before:w-0.5 before:bg-[#dfeae6]">
                        {item.timeline_steps.map((step, idx) => {
                          const stepId = step.id || `step-${idx}`;
                          const bucket = classifyStepBucket(step);
                          const bucketMeta = BUCKET_META[bucket];
                          const isHighlighted = highlightedStepId === stepId;
                          const tcKey = `${item.key}:${stepId}:${idx}`;
                          const isCollapsed = Boolean(collapsedToolIds[tcKey]);
                          return (
                            <div
                              key={`${stepId}-${idx}`}
                              id={`monitor-step-${runId}-${stepId}`}
                              className={cn(
                                "relative rounded-xl border border-[#dfeae6] bg-[#f6faf8] p-3 text-xs transition-all",
                                isHighlighted && "border-[#187a6e] bg-[#edf8f5] ring-2 ring-[#187a6e]/40",
                              )}
                            >
                              <span
                                className={cn(
                                  "absolute top-3.5 -left-[19px] h-2.5 w-2.5 rounded-full border-2 bg-[#ffffff]",
                                  bucketMeta.dotClass,
                                )}
                              />
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="rounded bg-[#dfeae6] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#162422]">
                                    R{step.round}
                                  </span>
                                  <Badge className={bucketMeta.pillClass}>{bucketMeta.label}</Badge>
                                  <span className="font-mono font-semibold text-[#162422]">
                                    {step.name || bucketMeta.label}
                                  </span>
                                </div>
                                <div className="flex items-center gap-2">
                                  {typeof step.duration_ms === "number" ? (
                                    <span className="font-mono text-[11px] font-medium text-[#5b6e6a] tabular-nums">
                                      {formatDurationShort(step.duration_ms)}
                                    </span>
                                  ) : null}
                                  {step.result_preview ? (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setCollapsedToolIds((prev) => ({
                                          ...prev,
                                          [tcKey]: !prev[tcKey],
                                        }))
                                      }
                                      className="inline-flex items-center gap-0.5 text-[11px] font-medium text-[#187a6e] hover:underline"
                                    >
                                      {isCollapsed ? (
                                        <>
                                          展开返回 <ChevronDown className="h-3 w-3" />
                                        </>
                                      ) : (
                                        <>
                                          收起返回 <ChevronUp className="h-3 w-3" />
                                        </>
                                      )}
                                    </button>
                                  ) : null}
                                </div>
                              </div>

                              {step.message ? (
                                <p className="mt-1.5 whitespace-pre-wrap break-words text-xs leading-relaxed text-[#2d423e]">
                                  {step.message}
                                </p>
                              ) : null}

                              {step.arguments && Object.keys(step.arguments).length > 0 ? (
                                <pre className="mt-1.5 overflow-x-auto rounded-md border border-[#dfeae6] bg-[#ffffff] p-2 font-mono text-[11px] text-[#2d423e]">
                                  {JSON.stringify(step.arguments, null, 2)}
                                </pre>
                              ) : null}

                              {step.result_preview && !isCollapsed ? (
                                <div className="mt-1.5 max-h-40 overflow-y-auto whitespace-pre-wrap break-words rounded-md border border-[#edf3f1] bg-[#ffffff] p-2 font-mono text-[11px] text-[#5b6e6a]">
                                  {step.result_preview}
                                </div>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    ) : null}

                    {/* 完整思考文本（若单步预览被截断或来自 trace） */}
                    {(hasTraceThinking || item.thinking_text) ? (
                      <div className="rounded-lg border border-[#5b4bb7]/25 bg-[#f8f7fd] p-3">
                        <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-[#5b4bb7]">
                          <Brain className="h-3.5 w-3.5" />
                          <span>AI 完整思考记录</span>
                        </div>
                        <div className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-relaxed text-[#2d423e]">
                          {item.thinking_text ||
                            item.trace
                              .filter((s) => Boolean(s.thinking))
                              .map((s, idx) => `【第 ${s.round ?? idx + 1} 轮】\n${s.thinking}`)
                              .join("\n\n")}
                        </div>
                      </div>
                    ) : null}

                    {/* 命中引用来源 */}
                    {item.citations.length > 0 ? (
                      <div className="space-y-2 border-t border-[#edf3f1] pt-3">
                        <div className="flex items-center gap-1.5 text-xs font-semibold text-[#162422]">
                          <BookOpen className="h-3.5 w-3.5 text-[#187a6e]" />
                          <span>命中引用来源 ({item.citations.length})</span>
                        </div>
                        <div className="space-y-1.5">
                          {item.citations.map((cit, citIdx) => (
                            <div
                              key={citIdx}
                              className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-2.5 text-xs"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-1.5 font-medium text-[#162422]">
                                  <span>{cit.document_name ?? `来源 #${citIdx + 1}`}</span>
                                  {cit.section ? (
                                    <span className="text-[#5b6e6a]">· {cit.section}</span>
                                  ) : null}
                                  {typeof cit.chunk_index === "number" ? (
                                    <Badge>Chunk #{cit.chunk_index}</Badge>
                                  ) : null}
                                </div>
                                {typeof cit.score === "number" ? (
                                  <Badge variant="accent" className="tabular-nums">
                                    相似度 {formatPct(cit.score)}
                                  </Badge>
                                ) : null}
                              </div>
                              {cit.excerpt ? (
                                <p className="mt-1 whitespace-pre-wrap break-words text-[11px] leading-relaxed text-[#5b6e6a]">
                                  {cit.excerpt}
                                </p>
                              ) : null}
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </div>

                  {/* 双栏结果对比：AI 实际回答 vs 参考答案、证据与要点核对 */}
                  <div className="grid gap-3.5 md:grid-cols-2">
                    <div className="space-y-2 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-2xs">
                      <div className="flex items-center justify-between gap-2">
                        <h4 className="text-xs font-semibold text-[#162422]">AI 实际回答</h4>
                        {item.refused ? (
                          <Badge className="border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]">
                            触发拒答
                          </Badge>
                        ) : null}
                      </div>
                      {item.answer ? (
                        <div className="whitespace-pre-wrap break-words rounded-lg border border-[#edf3f1] bg-[#f6faf8] p-3 text-xs leading-relaxed text-[#162422]">
                          {item.answer}
                        </div>
                      ) : item.error ? (
                        <div className="rounded-lg border border-[#c4363c]/30 bg-[#c4363c]/5 p-3 text-xs text-[#c4363c]">
                          由于执行报错，未生成有效回答：{item.error}
                        </div>
                      ) : (
                        <div className="rounded-lg border border-[#edf3f1] bg-[#f6faf8] p-3 text-xs text-[#5b6e6a]">
                          暂无回答内容。
                        </div>
                      )}
                    </div>

                    <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-2xs">
                      <h4 className="text-xs font-semibold text-[#162422]">参考答案与核对清单</h4>
                      <div className="space-y-1">
                        <div className="text-[11px] font-medium text-[#5b6e6a]">参考答案</div>
                        <div className="whitespace-pre-wrap break-words rounded-lg border border-[#cbe5de] bg-[#f2f7f5] p-3 text-xs leading-relaxed text-[#162422]">
                          {item.expected_answer || "该题未配置参考答案。"}
                        </div>
                      </div>

                      {item.expected_evidence.length > 0 ? (
                        <div className="space-y-1">
                          <div className="text-[11px] font-medium text-[#5b6e6a]">期望证据核对</div>
                          {item.expected_evidence.map((ev, idx) => {
                            const isMissing = item.missing_evidence.includes(ev);
                            const isMatched =
                              !isMissing &&
                              (item.matched_evidence.includes(ev) ||
                                item.matched_evidence.length === 0);
                            return (
                              <div
                                key={idx}
                                className="flex items-start gap-2 rounded-md border border-[#edf3f1] bg-[#f6faf8] px-2.5 py-1.5 text-xs"
                              >
                                {isMatched ? (
                                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#16794f]" />
                                ) : (
                                  <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#c4363c]" />
                                )}
                                <span className="min-w-0 flex-1 break-words text-[#162422]">
                                  {ev}
                                </span>
                                <span
                                  className={cn(
                                    "shrink-0 text-[11px] font-medium",
                                    isMatched ? "text-[#16794f]" : "text-[#c4363c]",
                                  )}
                                >
                                  {isMatched ? "命中" : "漏检"}
                                </span>
                              </div>
                            );
                          })}
                        </div>
                      ) : null}

                      {item.expected_points.length > 0 ? (
                        <div className="space-y-1">
                          <div className="text-[11px] font-medium text-[#5b6e6a]">计分要点核对</div>
                          {item.expected_points.map((pt, idx) => {
                            const isMissing = item.missing_points.includes(pt);
                            const isMatched =
                              !isMissing &&
                              (item.matched_points.includes(pt) ||
                                item.matched_points.length === 0);
                            return (
                              <div
                                key={idx}
                                className="flex items-start gap-2 rounded-md border border-[#edf3f1] bg-[#f6faf8] px-2.5 py-1.5 text-xs"
                              >
                                {isMatched ? (
                                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#16794f]" />
                                ) : (
                                  <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#c4363c]" />
                                )}
                                <span className="min-w-0 flex-1 break-words text-[#162422]">
                                  {pt}
                                </span>
                                <span
                                  className={cn(
                                    "shrink-0 text-[11px] font-medium",
                                    isMatched ? "text-[#16794f]" : "text-[#c4363c]",
                                  )}
                                >
                                  {isMatched ? "命中" : "漏检"}
                                </span>
                              </div>
                            );
                          })}
                        </div>
                      ) : null}

                      {(item.expected_tools.length > 0 || item.actual_tools.length > 0) ? (
                        <div className="space-y-1">
                          <div className="text-[11px] font-medium text-[#5b6e6a]">工具调用核对</div>
                          <div className="flex flex-wrap gap-1.5 text-xs">
                            {item.expected_tools.map((tool, idx) => {
                              const missing = item.missing_tools.includes(tool);
                              return (
                                <Badge
                                  key={`exp-${idx}`}
                                  className={cn(
                                    "font-mono",
                                    missing
                                      ? "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                                      : "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]",
                                  )}
                                >
                                  {missing ? "✗" : "✓"} {tool}
                                </Badge>
                              );
                            })}
                            {item.actual_tools
                              .filter((tool) => !item.expected_tools.includes(tool))
                              .map((tool, idx) => (
                                <Badge key={`act-${idx}`} className="font-mono">
                                  实调：{tool}
                                </Badge>
                              ))}
                          </div>
                        </div>
                      ) : null}
                    </div>
                  </div>
                </div>
              );
            })()
          ) : null}
        </section>
      </div>
    </div>
  );
}
