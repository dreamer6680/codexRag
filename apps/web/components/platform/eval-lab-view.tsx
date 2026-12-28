"use client";

import * as React from "react";
import {
  BookOpen,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Loader2,
  MessageSquare,
  Search,
  ShieldAlert,
  Sparkles,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton, TopProgressBar } from "@/components/ui/skeleton";
import {
  compareBenchmarkRuns,
  convertGapToEval,
  executeBenchmarkRun,
  getBenchmarkRun,
  getEvalDataset,
  getEvalRun,
  listBenchmarkRuns,
  listEvalDatasets,
  listEvalRuns,
  listInspectionGaps,
  reviewEvalItem,
  runEvaluation,
  runInspectionScan,
  seedSandbox,
  type BenchmarkCaseResult,
  type BenchmarkComparison,
  type BenchmarkMode,
  type BenchmarkRunDetail,
  type BenchmarkRunRecord,
  type EvalCitationItem,
  type EvalDatasetDetail,
  type EvalDatasetSummary,
  type EvalErrorCategory,
  type EvalLiveStep,
  type EvalRunItemResult,
  type EvalRunRecord,
  type EvalTraceStep,
  type InspectionGap,
  type InspectionRootCause,
} from "@/lib/platform-api";
import { cn } from "@/lib/utils";

type EvalTab = "datasets" | "runs" | "inspection" | "monitor";
type EvalExecutionMode = "simulated" | "live";

const LIVE_SAMPLE_LIMIT = 5;
const EMPTY_BENCHMARK_COMPARISON: BenchmarkComparison = {
  baseline: null,
  candidate: null,
  deltas: null,
};

const BENCHMARK_MODE_LABELS: Record<BenchmarkMode, string> = {
  retrieval_only: "检索基准",
  pipeline: "Pipeline",
  agent: "Agent 端到端",
};

function formatMs(value: number): string {
  return `${Math.round(value)}ms`;
}

function formatPct(ratio: number): string {
  const pct = Number((ratio * 100).toFixed(1));
  return `${pct}%`;
}

function formatDeltaPct(delta: number): string {
  const rounded = Number(delta.toFixed(1));
  return `${rounded > 0 ? "+" : ""}${rounded}%`;
}

function formatDeltaPp(delta: number): string {
  const rounded = Number(delta.toFixed(1));
  return `${rounded > 0 ? "+" : ""}${rounded}pp`;
}

function calcPctDelta(before: number, after: number): number {
  if (before === 0) return after === 0 ? 0 : 100;
  return ((after - before) / before) * 100;
}

function getDeltaBadgeClass(delta: number, lowerIsBetter: boolean): string {
  if (Math.abs(delta) < 0.05) {
    return "border-[#dfeae6] bg-[#f2f7f5] text-[#5b6e6a]";
  }
  const improved = lowerIsBetter ? delta < 0 : delta > 0;
  return improved
    ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
    : "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]";
}

function normalizeBenchmarkComparison(raw: unknown): BenchmarkComparison {
  if (!raw || typeof raw !== "object" || !("baseline" in raw)) {
    return EMPTY_BENCHMARK_COMPARISON;
  }
  const typed = raw as Partial<BenchmarkComparison>;
  return {
    baseline: typed.baseline ?? null,
    candidate: typed.candidate ?? null,
    deltas: typed.deltas ?? null,
  };
}

function getAccuracyScore(run: EvalRunRecord): number {
  if (typeof run.accuracy_score === "number") return run.accuracy_score;
  if (typeof run.accuracy === "number") return run.accuracy;
  return 0;
}

function getLeakCount(run: EvalRunRecord): number {
  return run.security_leak_count ?? run.leak_count ?? 0;
}

function isSafetyGatePassed(run: EvalRunRecord): boolean {
  const passed = run.security_gate_passed ?? run.safety_gate_passed ?? true;
  return passed && getLeakCount(run) === 0;
}

type RunStatus = "pending" | "running" | "completed" | "failed";

function isRunInProgress(status?: RunStatus): boolean {
  return status === "running" || status === "pending";
}

function getEvalProgress(run: EvalRunRecord): { completed: number; total: number; pct: number } {
  const status = run.status ?? "completed";
  const resultsLen = run.results?.length ?? 0;
  const total =
    typeof run.total_items === "number" && run.total_items >= 0 ? run.total_items : resultsLen;
  const completed =
    typeof run.completed_items === "number"
      ? run.completed_items
      : status === "completed"
        ? total
        : resultsLen;
  const pct =
    typeof run.progress_pct === "number"
      ? Math.min(100, Math.max(0, Math.round(run.progress_pct)))
      : total > 0
        ? Math.min(100, Math.round((completed / total) * 100))
        : status === "completed"
          ? 100
          : 0;
  return { completed, total, pct };
}

function getBenchmarkProgress(run: BenchmarkRunRecord): {
  completed: number;
  total: number;
  pct: number;
} {
  const status = run.status ?? "completed";
  const casesLen = run.cases?.length ?? 0;
  const total =
    typeof run.total_items === "number" && run.total_items >= 0
      ? run.total_items
      : run.sample_size || casesLen;
  const completed =
    typeof run.completed_items === "number"
      ? run.completed_items
      : status === "completed"
        ? total
        : casesLen;
  const pct =
    typeof run.progress_pct === "number"
      ? Math.min(100, Math.max(0, Math.round(run.progress_pct)))
      : total > 0
        ? Math.min(100, Math.round((completed / total) * 100))
        : status === "completed"
          ? 100
          : 0;
  return { completed, total, pct };
}

function getEvalItemStatusMeta(item: EvalRunItemResult): { label: string; className: string } {
  if (item.error) {
    return {
      label: "报错",
      className: "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]",
    };
  }
  if (!item.security_passed || item.leaked_terms.length > 0) {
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

function findPipelineVsAgentComparison(runs: EvalRunRecord[]): {
  datasetId: string;
  datasetName: string;
  pipeline: EvalRunRecord;
  agent: EvalRunRecord;
} | null {
  const byDataset = new Map<string, { pipeline?: EvalRunRecord; agent?: EvalRunRecord }>();
  for (const run of runs) {
    if (isRunInProgress(run.status) || run.status === "failed") continue;
    const entry = byDataset.get(run.dataset_id) ?? {};
    if (run.mode === "pipeline" && !entry.pipeline) {
      entry.pipeline = run;
    } else if ((run.mode === "agentic" || run.mode === "agent") && !entry.agent) {
      entry.agent = run;
    }
    byDataset.set(run.dataset_id, entry);
    if (entry.pipeline && entry.agent) {
      return {
        datasetId: run.dataset_id,
        datasetName: entry.agent.dataset_name ?? entry.pipeline.dataset_name ?? run.dataset_id,
        pipeline: entry.pipeline,
        agent: entry.agent,
      };
    }
  }
  return null;
}

const ROOT_CAUSE_LABELS: Record<InspectionRootCause, string> = {
  missing_knowledge: "知识库缺失",
  permission_denied: "权限不足",
  tool_failure: "工具调用失败",
  ambiguous_query: "问题歧义",
  data_staleness: "数据过期",
  policy_refusal: "合规策略拒答",
};

const LIVE_STAGE_LABELS: Record<string, string> = {
  thinking: "思考中",
  retrieving: "检索中",
  tooling: "调用工具",
  answering: "生成回答",
};

const ERROR_CATEGORY_LABELS: Record<EvalErrorCategory, string> = {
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

function getErrorCategoryBadgeClass(category: EvalErrorCategory): string {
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

function formatCompactArgs(args?: Record<string, unknown>): string {
  if (!args || Object.keys(args).length === 0) return "";
  const parts = Object.entries(args).map(([key, value]) => {
    const formatted =
      typeof value === "string"
        ? `"${value.length > 36 ? `${value.slice(0, 36)}…` : value}"`
        : JSON.stringify(value);
    return `${key}=${formatted}`;
  });
  const joined = parts.join(", ");
  return joined.length > 140 ? `${joined.slice(0, 140)}…` : joined;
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

type ItemStatusFilter = "all" | "failed" | "passed";

interface NormalizedDetailItem {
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

function normalizeEvalItem(item: EvalRunItemResult, index: number): NormalizedDetailItem {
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
    trace: item.trace ?? [],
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
  };
}

function normalizeBenchmarkCase(item: BenchmarkCaseResult, index: number): NormalizedDetailItem {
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
    trace: item.trace ?? [],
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
  };
}

function filterNormalizedItems(
  items: NormalizedDetailItem[],
  statusFilter: ItemStatusFilter,
  categoryFilter: EvalErrorCategory | "all",
): NormalizedDetailItem[] {
  return items.filter((item) => {
    if (statusFilter === "failed" && item.passed) return false;
    if (statusFilter === "passed" && !item.passed) return false;
    if (categoryFilter !== "all" && item.error_category !== categoryFilter) return false;
    return true;
  });
}

interface LiveExecutionPanelProps {
  currentItemId?: string | null;
  currentQuestion?: string | null;
  currentStage?: string | null;
  currentStatusMessage?: string | null;
  currentThinking?: string;
  currentAnswerPreview?: string;
  currentSteps?: EvalLiveStep[];
  prefixLabel?: string;
}

function LiveExecutionPanel({
  currentItemId,
  currentQuestion,
  currentStage,
  currentStatusMessage,
  currentThinking,
  currentAnswerPreview,
  currentSteps,
  prefixLabel = "正在评测",
}: LiveExecutionPanelProps) {
  const steps = currentSteps ?? [];
  const hasAnyLive =
    Boolean(currentQuestion) ||
    Boolean(currentStage) ||
    Boolean(currentStatusMessage) ||
    Boolean(currentThinking) ||
    Boolean(currentAnswerPreview) ||
    steps.length > 0;

  if (!hasAnyLive) return null;

  const stageLabel = currentStage ? (LIVE_STAGE_LABELS[currentStage] ?? currentStage) : null;

  return (
    <div
      data-live-execution-panel="true"
      className="space-y-2.5 rounded-xl border border-[#cbe5de] bg-[#f6faf8] p-3.5"
    >
      {/* Question + Live Stage + Status Message */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1 text-xs text-[#162422]">
          {currentQuestion ? (
            <div>
              <span className="font-semibold text-[#187a6e]">
                {prefixLabel} [{currentItemId ?? "-"}]：
              </span>
              <span className="font-medium">{currentQuestion}</span>
            </div>
          ) : null}
          {currentStatusMessage ? (
            <div className="mt-1 flex items-center gap-1.5 text-[11px] text-[#5b6e6a]">
              <Sparkles className="h-3 w-3 shrink-0 text-[#187a6e]" />
              <span>{currentStatusMessage}</span>
            </div>
          ) : null}
        </div>
        {stageLabel ? (
          <Badge className="inline-flex shrink-0 items-center gap-1.5 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#187a6e]" />
            {stageLabel}
          </Badge>
        ) : null}
      </div>

      {/* Live Execution Timeline */}
      {steps.length > 0 ? (
        <div className="space-y-1.5 rounded-lg border border-[#dfeae6] bg-[#ffffff] p-2.5">
          <div className="text-[11px] font-medium text-[#5b6e6a]">
            实时执行轨迹 ({steps.length} 步)
          </div>
          <div className="space-y-1.5">
            {steps.map((step, idx) => {
              const compactArgs = formatCompactArgs(step.arguments);
              return (
                <div
                  key={`${step.round}-${step.kind}-${step.name ?? idx}-${idx}`}
                  className="flex flex-wrap items-start justify-between gap-2 rounded-md border border-[#edf3f1] bg-[#f6faf8] px-2.5 py-1.5 text-xs"
                >
                  <div className="flex min-w-0 flex-1 items-start gap-2">
                    <span className="mt-0.5 shrink-0 text-[#187a6e]">
                      {step.kind === "tool" ? (
                        <Wrench className="h-3.5 w-3.5" />
                      ) : step.kind === "thinking" ? (
                        <Brain className="h-3.5 w-3.5" />
                      ) : (
                        <Search className="h-3.5 w-3.5" />
                      )}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="rounded bg-[#dfeae6] px-1.5 py-0.5 font-mono text-[10px] text-[#5b6e6a]">
                          R{step.round}
                        </span>
                        {step.name ? (
                          <span className="font-mono text-[11px] font-semibold text-[#162422]">
                            {step.name}
                          </span>
                        ) : null}
                        {step.message ? (
                          <span className="text-[#162422]">{step.message}</span>
                        ) : null}
                      </div>
                      {compactArgs ? (
                        <div className="mt-0.5 truncate font-mono text-[11px] text-[#5b6e6a]">
                          {compactArgs}
                        </div>
                      ) : null}
                      {step.result_preview ? (
                        <div className="mt-0.5 line-clamp-2 text-[11px] text-[#5b6e6a]">
                          结果：{step.result_preview}
                        </div>
                      ) : null}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {typeof step.duration_ms === "number" ? (
                      <span className="text-[11px] text-[#5b6e6a] tabular-nums">
                        {formatMs(step.duration_ms)}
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
              );
            })}
          </div>
        </div>
      ) : null}

      {/* Live AI Thinking Box */}
      {currentThinking ? (
        <div className="rounded-lg border border-[#cbe5de] bg-[#ffffff] p-2.5">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[#187a6e]">
              <Brain className="h-3.5 w-3.5" />
              <span>AI 实时思考过程</span>
            </div>
            <span className="inline-flex items-center gap-1 text-[10px] text-[#187a6e]">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#187a6e]" />
              实时推理中
            </span>
          </div>
          <div className="max-h-44 overflow-y-auto whitespace-pre-wrap break-words rounded-md bg-[#f6faf8] p-2.5 text-xs leading-relaxed text-[#2d423e]">
            {currentThinking}
          </div>
        </div>
      ) : null}

      {/* Live Answer Draft */}
      {currentAnswerPreview ? (
        <div className="rounded-lg border border-[#dfeae6] bg-[#ffffff] p-2.5">
          <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-[#5b6e6a]">
            <MessageSquare className="h-3.5 w-3.5 text-[#187a6e]" />
            <span>实时生成回答草稿</span>
          </div>
          <div className="max-h-36 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-relaxed text-[#162422]">
            {currentAnswerPreview}
          </div>
        </div>
      ) : null}
    </div>
  );
}

interface ItemFilterBarProps {
  items: NormalizedDetailItem[];
  statusFilter: ItemStatusFilter;
  categoryFilter: EvalErrorCategory | "all";
  onStatusFilterChange: (next: ItemStatusFilter) => void;
  onCategoryFilterChange: (next: EvalErrorCategory | "all") => void;
}

function ItemFilterBar({
  items,
  statusFilter,
  categoryFilter,
  onStatusFilterChange,
  onCategoryFilterChange,
}: ItemFilterBarProps) {
  const totalCount = items.length;
  const failedItems = items.filter((item) => !item.passed);
  const failedCount = failedItems.length;
  const passedCount = totalCount - failedCount;

  const categoryCounts = React.useMemo(() => {
    const counts = new Map<EvalErrorCategory, number>();
    for (const item of failedItems) {
      const cat = item.error_category;
      if (cat === "none") continue;
      counts.set(cat, (counts.get(cat) ?? 0) + 1);
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  }, [failedItems]);

  if (totalCount === 0) return null;

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-2">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="结果筛选">
        <button
          type="button"
          onClick={() => {
            onStatusFilterChange("all");
            onCategoryFilterChange("all");
          }}
          className={cn(
            "rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors",
            statusFilter === "all" && categoryFilter === "all"
              ? "border-[#187a6e] bg-[#187a6e] text-white"
              : "border-[#dfeae6] bg-[#ffffff] text-[#5b6e6a] hover:bg-[#edf5f2] hover:text-[#162422]",
          )}
        >
          全部 ({totalCount})
        </button>
        <button
          type="button"
          onClick={() => {
            onStatusFilterChange("failed");
            onCategoryFilterChange("all");
          }}
          className={cn(
            "rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors",
            statusFilter === "failed" && categoryFilter === "all"
              ? "border-[#c4363c] bg-[#c4363c] text-white"
              : failedCount > 0
                ? "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c] hover:bg-[#c4363c]/15"
                : "border-[#dfeae6] bg-[#ffffff] text-[#5b6e6a] hover:bg-[#edf5f2]",
          )}
        >
          只看错题 ({failedCount})
        </button>
        <button
          type="button"
          onClick={() => {
            onStatusFilterChange("passed");
            onCategoryFilterChange("all");
          }}
          className={cn(
            "rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors",
            statusFilter === "passed"
              ? "border-[#16794f] bg-[#16794f] text-white"
              : "border-[#dfeae6] bg-[#ffffff] text-[#5b6e6a] hover:bg-[#edf5f2] hover:text-[#162422]",
          )}
        >
          仅看通过 ({passedCount})
        </button>
      </div>

      {categoryCounts.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {categoryCounts.map(([category, count]) => {
            const active = categoryFilter === category;
            return (
              <button
                key={category}
                type="button"
                onClick={() => {
                  if (active) {
                    onCategoryFilterChange("all");
                  } else {
                    if (statusFilter === "passed") {
                      onStatusFilterChange("failed");
                    }
                    onCategoryFilterChange(category);
                  }
                }}
                className={cn(
                  "rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors",
                  active
                    ? "border-[#187a6e] bg-[#187a6e] text-white"
                    : cn(getErrorCategoryBadgeClass(category), "hover:opacity-85"),
                )}
              >
                {ERROR_CATEGORY_LABELS[category]} ×{count}
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

interface EvalItemDetailPanelProps {
  items: NormalizedDetailItem[];
  selectedIndex: number;
  onSelectIndex: (index: number) => void;
  onClose: () => void;
}

function EvalItemDetailPanel({
  items,
  selectedIndex,
  onSelectIndex,
  onClose,
}: EvalItemDetailPanelProps) {
  const item = items[selectedIndex];
  const [collapsedToolIds, setCollapsedToolIds] = React.useState<Record<string, boolean>>({});

  React.useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  React.useEffect(() => {
    setCollapsedToolIds({});
  }, [item?.key]);

  if (!item) return null;

  const hasDiagnosis =
    !item.passed ||
    item.failure_reasons.length > 0 ||
    Boolean(item.error) ||
    item.leaked_terms.length > 0;
  const hasTraceThinking = item.trace.some((step) => Boolean(step.thinking));
  const hasAnyTraceOrCitation =
    item.trace.length > 0 || Boolean(item.thinking_text) || item.citations.length > 0;
  const canPrev = selectedIndex > 0;
  const canNext = selectedIndex < items.length - 1;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-[#162422]/25 backdrop-blur-[1px]"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`题目详情 ${item.item_id}`}
        data-eval-item-detail="true"
        className="flex h-full w-full max-w-4xl flex-col border-l border-[#cbe5de] bg-[#ffffff] text-[#162422] shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        {/* Sticky Header */}
        <div className="shrink-0 space-y-2.5 border-b border-[#dfeae6] bg-[#ffffff] px-5 py-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-md border border-[#dfeae6] bg-[#f2f7f5] px-2 py-0.5 font-mono text-xs font-semibold text-[#187a6e]">
                [{item.item_id}]
              </span>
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
            <div className="flex items-center gap-1.5">
              <Button
                type="button"
                variant="outline"
                className="h-7 gap-1 px-2 text-xs"
                disabled={!canPrev}
                onClick={() => onSelectIndex(selectedIndex - 1)}
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                上一题
              </Button>
              <span className="px-1.5 text-xs text-[#5b6e6a] tabular-nums">
                {selectedIndex + 1} / {items.length}
              </span>
              <Button
                type="button"
                variant="outline"
                className="h-7 gap-1 px-2 text-xs"
                disabled={!canNext}
                onClick={() => onSelectIndex(selectedIndex + 1)}
              >
                下一题
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                aria-label="关闭题目详情"
                className="ml-1 h-7 w-7 p-0 text-[#5b6e6a] hover:text-[#162422]"
                onClick={onClose}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>
          </div>

          <h3 className="text-sm font-semibold leading-snug text-[#162422]">{item.question}</h3>

          <div className="flex flex-wrap items-center gap-4 text-xs text-[#5b6e6a] tabular-nums">
            <span>
              得分：<strong className="text-[#162422]">{Math.round(item.score * 100)}%</strong>
            </span>
            <span>
              耗时：<strong className="text-[#162422]">{formatMs(item.latency_ms)}</strong>
            </span>
            {typeof item.retrieval_ms === "number" ? (
              <span>
                检索：<strong className="text-[#162422]">{formatMs(item.retrieval_ms)}</strong>
              </span>
            ) : null}
            <span>
              Token：<strong className="text-[#162422]">{Math.round(item.tokens)}</strong>
            </span>
            <span>
              引用数：
              <strong className="text-[#162422]">
                {item.citations.length > 0 ? item.citations.length : item.citations_count}
              </strong>
            </span>
          </div>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 space-y-4 overflow-y-auto bg-[#f6faf8] p-5">
          {/* Failure Diagnosis Card */}
          {hasDiagnosis ? (
            <div className="space-y-3 rounded-xl border border-[#c4363c]/30 bg-[#ffffff] p-4 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-sm font-semibold text-[#c4363c]">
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
                <div className="grid gap-2.5 border-t border-[#edf3f1] pt-3 sm:grid-cols-2">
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

          {/* Two-Column Answer & Evidence Comparison */}
          <div className="grid gap-4 md:grid-cols-2">
            {/* Left: Actual AI Answer */}
            <div className="space-y-2 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs">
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

            {/* Right: Expected Answer + Evidence & Points Checklists */}
            <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs">
              <h4 className="text-xs font-semibold text-[#162422]">参考答案与证据核对</h4>

              <div className="space-y-1">
                <div className="text-[11px] font-medium text-[#5b6e6a]">参考答案</div>
                {item.expected_answer ? (
                  <div className="whitespace-pre-wrap break-words rounded-lg border border-[#cbe5de] bg-[#f2f7f5] p-3 text-xs leading-relaxed text-[#162422]">
                    {item.expected_answer}
                  </div>
                ) : (
                  <div className="rounded-lg border border-[#edf3f1] bg-[#f6faf8] p-2.5 text-xs text-[#5b6e6a]">
                    该题未配置参考答案。
                  </div>
                )}
              </div>

              {item.expected_evidence.length > 0 ? (
                <div className="space-y-1.5">
                  <div className="text-[11px] font-medium text-[#5b6e6a]">期望证据核对清单</div>
                  <div className="space-y-1">
                    {item.expected_evidence.map((ev, idx) => {
                      const isMissing = item.missing_evidence.includes(ev);
                      const isMatched =
                        !isMissing &&
                        (item.matched_evidence.includes(ev) || item.matched_evidence.length === 0);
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
                          <span className="min-w-0 flex-1 break-words text-[#162422]">{ev}</span>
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
                </div>
              ) : null}

              {item.expected_points.length > 0 ? (
                <div className="space-y-1.5">
                  <div className="text-[11px] font-medium text-[#5b6e6a]">计分要点核对清单</div>
                  <div className="space-y-1">
                    {item.expected_points.map((pt, idx) => {
                      const isMissing = item.missing_points.includes(pt);
                      const isMatched =
                        !isMissing &&
                        (item.matched_points.includes(pt) || item.matched_points.length === 0);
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
                          <span className="min-w-0 flex-1 break-words text-[#162422]">{pt}</span>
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
                </div>
              ) : null}

              {item.expected_tools.length > 0 || item.actual_tools.length > 0 ? (
                <div className="space-y-1.5">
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

          {/* AI Thinking, Execution Trace & Citations */}
          <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Brain className="h-4 w-4 text-[#187a6e]" />
                <h4 className="text-xs font-semibold text-[#162422]">AI 思考与执行轨迹</h4>
              </div>
              {item.trace.length > 0 ? (
                <Badge>共 {item.trace.length} 轮</Badge>
              ) : null}
            </div>

            {!hasAnyTraceOrCitation ? (
              <div className="rounded-lg border border-[#edf3f1] bg-[#f6faf8] p-3 text-xs text-[#5b6e6a]">
                该历史评测记录未保存 AI 思考过程、工具轨迹或引用来源详情。
              </div>
            ) : (
              <div className="space-y-3">
                {/* Round-by-round trace */}
                {item.trace.map((step, stepIdx) => {
                  const roundNo = step.round ?? stepIdx + 1;
                  const toolCalls = step.tool_calls ?? [];
                  return (
                    <div
                      key={`round-${roundNo}-${stepIdx}`}
                      className="space-y-2.5 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant="accent">第 {roundNo} 轮</Badge>
                          {step.action ? <Badge>{step.action}</Badge> : null}
                          {step.note ? (
                            <span className="text-xs text-[#5b6e6a]">{step.note}</span>
                          ) : null}
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-[#5b6e6a] tabular-nums">
                          {typeof step.duration_ms === "number" ? (
                            <span>耗时 {formatMs(step.duration_ms)}</span>
                          ) : null}
                          {step.usage &&
                          (typeof step.usage.total_tokens === "number" ||
                            typeof step.usage.prompt_tokens === "number") ? (
                            <span>
                              Token:{" "}
                              {step.usage.total_tokens ??
                                (step.usage.prompt_tokens ?? 0) +
                                  (step.usage.completion_tokens ?? 0)}
                            </span>
                          ) : null}
                        </div>
                      </div>

                      {step.queries && step.queries.length > 0 ? (
                        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                          <span className="text-[#5b6e6a]">检索词：</span>
                          {step.queries.map((q, qIdx) => (
                            <Badge key={qIdx}>{q}</Badge>
                          ))}
                        </div>
                      ) : null}

                      {step.thinking ? (
                        <div className="rounded-lg border border-[#cbe5de] bg-[#ffffff] p-3">
                          <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-[#187a6e]">
                            <Brain className="h-3.5 w-3.5" />
                            <span>AI 思考过程</span>
                          </div>
                          <div className="whitespace-pre-wrap break-words text-xs leading-relaxed text-[#2d423e]">
                            {step.thinking}
                          </div>
                        </div>
                      ) : null}

                      {toolCalls.length > 0 ? (
                        <div className="space-y-2">
                          {toolCalls.map((tc, tcIdx) => {
                            const tcKey = `${stepIdx}:${tc.id ?? tc.name}:${tcIdx}`;
                            const isCollapsed = Boolean(collapsedToolIds[tcKey]);
                            return (
                              <div
                                key={tcKey}
                                className="space-y-2 rounded-lg border border-[#dfeae6] bg-[#ffffff] p-3"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <Wrench className="h-3.5 w-3.5 text-[#187a6e]" />
                                    <span className="font-mono text-xs font-semibold text-[#162422]">
                                      {tc.name}
                                    </span>
                                    {tc.status ? (
                                      <Badge
                                        className={
                                          tc.status === "error"
                                            ? "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                                            : "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
                                        }
                                      >
                                        {tc.status}
                                      </Badge>
                                    ) : null}
                                  </div>
                                  <div className="flex items-center gap-2">
                                    {typeof tc.duration_ms === "number" ? (
                                      <span className="text-[11px] text-[#5b6e6a] tabular-nums">
                                        {formatMs(tc.duration_ms)}
                                      </span>
                                    ) : null}
                                    {tc.result ? (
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

                                {tc.arguments && Object.keys(tc.arguments).length > 0 ? (
                                  <pre className="overflow-x-auto rounded-md bg-[#f2f7f5] p-2 font-mono text-[11px] text-[#2d423e]">
                                    {JSON.stringify(tc.arguments, null, 2)}
                                  </pre>
                                ) : null}

                                {tc.result && !isCollapsed ? (
                                  <div className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded-md border border-[#edf3f1] bg-[#f6faf8] p-2 font-mono text-[11px] text-[#5b6e6a]">
                                    {tc.result}
                                  </div>
                                ) : null}
                              </div>
                            );
                          })}
                        </div>
                      ) : null}
                    </div>
                  );
                })}

                {/* Standalone thinking_text fallback */}
                {item.thinking_text && !hasTraceThinking ? (
                  <div className="rounded-lg border border-[#cbe5de] bg-[#f6faf8] p-3">
                    <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-[#187a6e]">
                      <Brain className="h-3.5 w-3.5" />
                      <span>AI 思考过程</span>
                    </div>
                    <div className="whitespace-pre-wrap break-words text-xs leading-relaxed text-[#2d423e]">
                      {item.thinking_text}
                    </div>
                  </div>
                ) : null}

                {/* Citations list */}
                {item.citations.length > 0 ? (
                  <div className="space-y-2 border-t border-[#edf3f1] pt-3">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-[#162422]">
                      <BookOpen className="h-3.5 w-3.5 text-[#187a6e]" />
                      <span>命中引用来源 ({item.citations.length})</span>
                    </div>
                    <div className="space-y-2">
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
                            <p className="mt-1.5 whitespace-pre-wrap break-words text-[11px] leading-relaxed text-[#5b6e6a]">
                              {cit.excerpt}
                            </p>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export interface EvalLabViewProps {
  tenantId: string;
}

export function EvalLabView({ tenantId }: EvalLabViewProps) {
  const [activeTab, setActiveTab] = React.useState<EvalTab>("datasets");
  const [executionMode, setExecutionMode] = React.useState<EvalExecutionMode>("simulated");
  const [enableThinking, setEnableThinking] = React.useState(true);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const hasLoadedRef = React.useRef(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);

  const [datasets, setDatasets] = React.useState<EvalDatasetSummary[]>([]);
  const [selectedDataset, setSelectedDataset] = React.useState<EvalDatasetDetail | null>(null);
  const [runs, setRuns] = React.useState<EvalRunRecord[]>([]);
  const [activeEvalRun, setActiveEvalRun] = React.useState<EvalRunRecord | null>(null);
  const [loadingEvalDetailId, setLoadingEvalDetailId] = React.useState<string | null>(null);
  const [evalElapsedMs, setEvalElapsedMs] = React.useState<number>(0);
  const evalElapsedAnchorRef = React.useRef<{
    runId: string;
    baseMs: number;
    startedAt: number;
  } | null>(null);
  const [gaps, setGaps] = React.useState<InspectionGap[]>([]);

  const [benchmarkRuns, setBenchmarkRuns] = React.useState<BenchmarkRunRecord[]>([]);
  const [benchmarkComparison, setBenchmarkComparison] =
    React.useState<BenchmarkComparison>(EMPTY_BENCHMARK_COMPARISON);
  const [baselineRunId, setBaselineRunId] = React.useState<string>("");
  const baselineRunIdRef = React.useRef<string>("");
  const [candidateRunId, setCandidateRunId] = React.useState<string>("");
  const [benchmarkRunTag, setBenchmarkRunTag] = React.useState<string>("manual_check");
  const [runningBenchmarkMode, setRunningBenchmarkMode] = React.useState<BenchmarkMode | null>(
    null,
  );
  const [activeBenchmarkRun, setActiveBenchmarkRun] = React.useState<BenchmarkRunDetail | null>(
    null,
  );
  const [benchmarkElapsedMs, setBenchmarkElapsedMs] = React.useState<number>(0);
  const benchmarkElapsedAnchorRef = React.useRef<{
    runId: string;
    baseMs: number;
    startedAt: number;
  } | null>(null);
  const [comparingBenchmarks, setComparingBenchmarks] = React.useState(false);
  const [selectedBenchmarkDetail, setSelectedBenchmarkDetail] =
    React.useState<BenchmarkRunDetail | null>(null);
  const [loadingBenchmarkDetailId, setLoadingBenchmarkDetailId] = React.useState<string | null>(
    null,
  );

  const [evalStatusFilter, setEvalStatusFilter] = React.useState<ItemStatusFilter>("all");
  const [evalCategoryFilter, setEvalCategoryFilter] = React.useState<EvalErrorCategory | "all">(
    "all",
  );
  const [liveBenchStatusFilter, setLiveBenchStatusFilter] =
    React.useState<ItemStatusFilter>("all");
  const [liveBenchCategoryFilter, setLiveBenchCategoryFilter] = React.useState<
    EvalErrorCategory | "all"
  >("all");
  const [detailBenchStatusFilter, setDetailBenchStatusFilter] =
    React.useState<ItemStatusFilter>("all");
  const [detailBenchCategoryFilter, setDetailBenchCategoryFilter] = React.useState<
    EvalErrorCategory | "all"
  >("all");
  const [selectedDetailTarget, setSelectedDetailTarget] = React.useState<{
    scope: "eval" | "benchmark_live" | "benchmark_detail";
    key: string;
  } | null>(null);

  const [seeding, setSeeding] = React.useState(false);
  const [scanning, setScanning] = React.useState(false);
  const [runningEvalKey, setRunningEvalKey] = React.useState<string | null>(null);
  const [convertingGapId, setConvertingGapId] = React.useState<string | null>(null);

  React.useEffect(() => {
    baselineRunIdRef.current = baselineRunId;
  }, [baselineRunId]);

  const syncEvalElapsed = React.useCallback((run: EvalRunRecord | null) => {
    if (!run) {
      evalElapsedAnchorRef.current = null;
      setEvalElapsedMs(0);
      return;
    }
    const serverMs = typeof run.elapsed_ms === "number" ? run.elapsed_ms : 0;
    if (isRunInProgress(run.status)) {
      const prev = evalElapsedAnchorRef.current;
      const now = Date.now();
      const prevDisplay =
        prev && prev.runId === run.id ? prev.baseMs + Math.max(0, now - prev.startedAt) : 0;
      const nextBase = Math.max(prevDisplay, serverMs);
      evalElapsedAnchorRef.current = { runId: run.id, baseMs: nextBase, startedAt: now };
      setEvalElapsedMs(nextBase);
    } else {
      evalElapsedAnchorRef.current = null;
      setEvalElapsedMs(serverMs);
    }
  }, []);

  const syncBenchmarkElapsed = React.useCallback((run: BenchmarkRunRecord | null) => {
    if (!run) {
      benchmarkElapsedAnchorRef.current = null;
      setBenchmarkElapsedMs(0);
      return;
    }
    const serverMs = typeof run.elapsed_ms === "number" ? run.elapsed_ms : 0;
    if (isRunInProgress(run.status)) {
      const prev = benchmarkElapsedAnchorRef.current;
      const now = Date.now();
      const prevDisplay =
        prev && prev.runId === run.id ? prev.baseMs + Math.max(0, now - prev.startedAt) : 0;
      const nextBase = Math.max(prevDisplay, serverMs);
      benchmarkElapsedAnchorRef.current = { runId: run.id, baseMs: nextBase, startedAt: now };
      setBenchmarkElapsedMs(nextBase);
    } else {
      benchmarkElapsedAnchorRef.current = null;
      setBenchmarkElapsedMs(serverMs);
    }
  }, []);

  React.useEffect(() => {
    setActiveEvalRun(null);
    syncEvalElapsed(null);
    setActiveBenchmarkRun(null);
    syncBenchmarkElapsed(null);
    setSelectedBenchmarkDetail(null);
    setSelectedDetailTarget(null);
    setEvalStatusFilter("all");
    setEvalCategoryFilter("all");
    setLiveBenchStatusFilter("all");
    setLiveBenchCategoryFilter("all");
    setDetailBenchStatusFilter("all");
    setDetailBenchCategoryFilter("all");
  }, [tenantId, syncEvalElapsed, syncBenchmarkElapsed]);

  const activeEvalRunId = activeEvalRun?.id ?? null;
  const isActiveEvalRunning = isRunInProgress(activeEvalRun?.status);

  React.useEffect(() => {
    if (!activeEvalRunId || !isActiveEvalRunning) return;
    let cancelled = false;
    let timerId: number | undefined;
    const controller = new AbortController();

    const poll = async () => {
      try {
        const updated = await getEvalRun(activeEvalRunId, {
          tenantId,
          signal: controller.signal,
        });
        if (cancelled) return;
        setActiveEvalRun(updated);
        syncEvalElapsed(updated);
        setRuns((prev) => {
          const exists = prev.some((r) => r.id === updated.id);
          return exists
            ? prev.map((r) => (r.id === updated.id ? updated : r))
            : [updated, ...prev];
        });
        if (isRunInProgress(updated.status)) {
          timerId = window.setTimeout(() => {
            void poll();
          }, 1000);
        }
      } catch (err) {
        if (cancelled || (err instanceof Error && err.name === "AbortError")) return;
        setError(err instanceof Error ? err.message : "获取实时评测进度失败");
      }
    };

    timerId = window.setTimeout(() => {
      void poll();
    }, 1000);

    return () => {
      cancelled = true;
      controller.abort();
      window.clearTimeout(timerId);
    };
  }, [activeEvalRunId, isActiveEvalRunning, tenantId, syncEvalElapsed]);

  React.useEffect(() => {
    if (!isActiveEvalRunning) return;
    const intervalId = setInterval(() => {
      const anchor = evalElapsedAnchorRef.current;
      if (!anchor) return;
      setEvalElapsedMs(anchor.baseMs + Math.max(0, Date.now() - anchor.startedAt));
    }, 500);
    return () => clearInterval(intervalId);
  }, [isActiveEvalRunning]);

  const activeBenchmarkRunId = activeBenchmarkRun?.id ?? null;
  const isActiveBenchmarkRunning = isRunInProgress(activeBenchmarkRun?.status);

  React.useEffect(() => {
    if (!activeBenchmarkRunId || !isActiveBenchmarkRunning) return;
    let cancelled = false;
    let timerId: number | undefined;
    const controller = new AbortController();

    const poll = async () => {
      try {
        const updated = await getBenchmarkRun(activeBenchmarkRunId, {
          tenantId,
          signal: controller.signal,
        });
        if (cancelled) return;
        setActiveBenchmarkRun(updated);
        syncBenchmarkElapsed(updated);
        setBenchmarkRuns((prev) => {
          const exists = prev.some((r) => r.id === updated.id);
          return exists
            ? prev.map((r) => (r.id === updated.id ? updated : r))
            : [updated, ...prev];
        });
        if (isRunInProgress(updated.status)) {
          timerId = window.setTimeout(() => {
            void poll();
          }, 900);
        } else {
          const compareParams =
            baselineRunIdRef.current && baselineRunIdRef.current !== updated.id
              ? { baseline_id: baselineRunIdRef.current, candidate_id: updated.id }
              : undefined;
          const [refreshedRuns, refreshedCompare] = await Promise.all([
            listBenchmarkRuns({ tenantId, signal: controller.signal }).catch(
              () => null as BenchmarkRunRecord[] | null,
            ),
            compareBenchmarkRuns(compareParams, { tenantId, signal: controller.signal }).catch(
              () => EMPTY_BENCHMARK_COMPARISON,
            ),
          ]);
          if (cancelled) return;
          if (Array.isArray(refreshedRuns)) {
            setBenchmarkRuns(refreshedRuns);
          }
          const normalized = normalizeBenchmarkComparison(refreshedCompare);
          setBenchmarkComparison(normalized);
          if (normalized.baseline?.id) setBaselineRunId(normalized.baseline.id);
          if (normalized.candidate?.id) setCandidateRunId(normalized.candidate.id);
          if (updated.status === "failed") {
            setError(updated.error ?? "运行性能基准失败");
          } else {
            setNotice(
              `已完成 ${BENCHMARK_MODE_LABELS[updated.mode]} (${updated.run_tag} · ${updated.sample_size} 题)`,
            );
          }
        }
      } catch (err) {
        if (cancelled || (err instanceof Error && err.name === "AbortError")) return;
        setError(err instanceof Error ? err.message : "获取实时基准进度失败");
      }
    };

    timerId = window.setTimeout(() => {
      void poll();
    }, 900);

    return () => {
      cancelled = true;
      controller.abort();
      window.clearTimeout(timerId);
    };
  }, [activeBenchmarkRunId, isActiveBenchmarkRunning, tenantId, syncBenchmarkElapsed]);

  React.useEffect(() => {
    if (!isActiveBenchmarkRunning) return;
    const intervalId = setInterval(() => {
      const anchor = benchmarkElapsedAnchorRef.current;
      if (!anchor) return;
      setBenchmarkElapsedMs(anchor.baseMs + Math.max(0, Date.now() - anchor.startedAt));
    }, 500);
    return () => clearInterval(intervalId);
  }, [isActiveBenchmarkRunning]);

  const loadAll = React.useCallback(async () => {
    if (hasLoadedRef.current) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const [datasetList, runList, gapList, benchRunsRaw, benchCompareRaw] = await Promise.all([
        listEvalDatasets({ tenantId }),
        listEvalRuns({ tenantId }),
        listInspectionGaps({ tenantId }),
        listBenchmarkRuns({ tenantId }).catch(() => [] as BenchmarkRunRecord[]),
        compareBenchmarkRuns(undefined, { tenantId }).catch(() => EMPTY_BENCHMARK_COMPARISON),
      ]);
      setDatasets(datasetList);
      setRuns(runList);
      setGaps(gapList);
      const safeBenchRuns = Array.isArray(benchRunsRaw) ? benchRunsRaw : [];
      const safeBenchCompare = normalizeBenchmarkComparison(benchCompareRaw);
      setBenchmarkRuns(safeBenchRuns);
      setBenchmarkComparison(safeBenchCompare);
      setBaselineRunId(safeBenchCompare.baseline?.id ?? "");
      setCandidateRunId(safeBenchCompare.candidate?.id ?? "");
      hasLoadedRef.current = true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载评测实验室数据失败");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [tenantId]);

  React.useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleSeedSandbox() {
    setSeeding(true);
    setError(null);
    setNotice(null);
    try {
      const res = await seedSandbox({ tenantId });
      setNotice(res.message ?? "双租户仿真沙箱导入完成");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "导入沙箱失败");
    } finally {
      setSeeding(false);
    }
  }

  async function handleRunInspection() {
    setScanning(true);
    setError(null);
    setNotice(null);
    try {
      const res = await runInspectionScan({ tenantId });
      setNotice(`离线拒答巡检完成：扫描 ${res.scanned} 条，识别 ${res.gaps_found} 项根因`);
      const updatedGaps = await listInspectionGaps({ tenantId });
      setGaps(updatedGaps);
      setActiveTab("inspection");
    } catch (err) {
      setError(err instanceof Error ? err.message : "运行离线拒答巡检失败");
    } finally {
      setScanning(false);
    }
  }

  async function handleInspectDataset(datasetId: string) {
    try {
      const detail = await getEvalDataset(datasetId, { tenantId });
      setSelectedDataset(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载评测集详情失败");
    }
  }

  async function handleReviewItem(itemId: string, review_status: "approved" | "rejected") {
    try {
      const updated = await reviewEvalItem(itemId, { review_status }, { tenantId });
      setSelectedDataset((prev) =>
        prev
          ? {
              ...prev,
              items: prev.items.map((item) => (item.id === updated.id ? updated : item)),
            }
          : null,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "审核评测题失败");
    }
  }

  async function handleRunEval(datasetId: string, mode: "pipeline" | "agentic") {
    const key = `${datasetId}:${mode}`;
    setRunningEvalKey(key);
    setError(null);
    try {
      const payload =
        executionMode === "live"
          ? {
              dataset_id: datasetId,
              mode,
              execution_mode: "live" as const,
              max_items: LIVE_SAMPLE_LIMIT,
              async_run: true,
              enable_thinking: enableThinking,
            }
          : {
              dataset_id: datasetId,
              mode,
              execution_mode: "simulated" as const,
              async_run: true,
            };
      const created = await runEvaluation(payload, { tenantId });
      setRuns((prev) => [created, ...prev.filter((r) => r.id !== created.id)]);
      setActiveEvalRun(created);
      setEvalStatusFilter("all");
      setEvalCategoryFilter("all");
      setSelectedDetailTarget(null);
      syncEvalElapsed(created);
      setActiveTab("runs");
    } catch (err) {
      setError(err instanceof Error ? err.message : "运行评测失败");
    } finally {
      setRunningEvalKey(null);
    }
  }

  async function handleInspectEvalRun(runId: string) {
    setLoadingEvalDetailId(runId);
    setError(null);
    try {
      const detail = await getEvalRun(runId, { tenantId });
      setActiveEvalRun(detail);
      setEvalStatusFilter("all");
      setEvalCategoryFilter("all");
      setSelectedDetailTarget(null);
      syncEvalElapsed(detail);
      setRuns((prev) => prev.map((r) => (r.id === detail.id ? detail : r)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载评测明细失败");
    } finally {
      setLoadingEvalDetailId(null);
    }
  }

  const comparison = React.useMemo(() => findPipelineVsAgentComparison(runs), [runs]);

  async function handleConvertGap(gapId: string) {
    setConvertingGapId(gapId);
    setError(null);
    try {
      const res = await convertGapToEval(gapId, {}, { tenantId });
      setGaps((prev) =>
        prev.map((g) => (g.id === gapId ? { ...g, converted_eval_item_id: res.eval_item_id } : g)),
      );
      setNotice("已将该拒答样本转为评测题");
    } catch (err) {
      setError(err instanceof Error ? err.message : "转为评测题失败");
    } finally {
      setConvertingGapId(null);
    }
  }

  async function handleSelectBenchmarkPair(nextBaselineId: string, nextCandidateId: string) {
    setBaselineRunId(nextBaselineId);
    setCandidateRunId(nextCandidateId);
    if (!nextBaselineId || !nextCandidateId) return;
    setComparingBenchmarks(true);
    setError(null);
    try {
      const nextComparison = await compareBenchmarkRuns(
        { baseline_id: nextBaselineId, candidate_id: nextCandidateId },
        { tenantId },
      );
      setBenchmarkComparison(normalizeBenchmarkComparison(nextComparison));
    } catch (err) {
      setError(err instanceof Error ? err.message : "对比基准记录失败");
    } finally {
      setComparingBenchmarks(false);
    }
  }

  async function handleExecuteBenchmark(mode: BenchmarkMode, maxItems: number) {
    setRunningBenchmarkMode(mode);
    setError(null);
    setNotice(null);
    const trimmedTag = benchmarkRunTag.trim() || "manual_check";
    try {
      const benchPayload =
        mode === "agent"
          ? {
              run_tag: trimmedTag,
              mode,
              max_items: maxItems,
              async_run: true,
              enable_thinking: enableThinking,
            }
          : { run_tag: trimmedTag, mode, max_items: maxItems, async_run: true };
      const created = await executeBenchmarkRun(benchPayload, { tenantId });
      setBenchmarkRuns((prev) => [created, ...prev.filter((r) => r.id !== created.id)]);
      if (isRunInProgress(created.status)) {
        const liveDetail: BenchmarkRunDetail = {
          ...created,
          cases: created.cases ?? [],
        };
        setActiveBenchmarkRun(liveDetail);
        setLiveBenchStatusFilter("all");
        setLiveBenchCategoryFilter("all");
        setSelectedDetailTarget(null);
        syncBenchmarkElapsed(liveDetail);
        return;
      }
      const compareParams =
        baselineRunId && baselineRunId !== created.id
          ? { baseline_id: baselineRunId, candidate_id: created.id }
          : undefined;
      const updatedCompare = await compareBenchmarkRuns(compareParams, { tenantId }).catch(
        () => EMPTY_BENCHMARK_COMPARISON,
      );
      const normalized = normalizeBenchmarkComparison(updatedCompare);
      setBenchmarkComparison(normalized);
      if (normalized.baseline?.id) setBaselineRunId(normalized.baseline.id);
      if (normalized.candidate?.id) setCandidateRunId(normalized.candidate.id);
      setNotice(
        `已完成 ${BENCHMARK_MODE_LABELS[mode]} (${created.run_tag} · ${created.sample_size} 题)`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "运行性能基准失败");
    } finally {
      setRunningBenchmarkMode(null);
    }
  }

  async function handleInspectBenchmarkRun(runId: string) {
    setLoadingBenchmarkDetailId(runId);
    setError(null);
    try {
      const detail = await getBenchmarkRun(runId, { tenantId });
      setSelectedBenchmarkDetail(detail);
      setDetailBenchStatusFilter("all");
      setDetailBenchCategoryFilter("all");
      setSelectedDetailTarget(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载基准明细失败");
    } finally {
      setLoadingBenchmarkDetailId(null);
    }
  }

  const normalizedEvalItems = React.useMemo(
    () => (activeEvalRun?.results ?? []).map((item, idx) => normalizeEvalItem(item, idx)),
    [activeEvalRun?.results],
  );
  const filteredEvalItems = React.useMemo(
    () => filterNormalizedItems(normalizedEvalItems, evalStatusFilter, evalCategoryFilter),
    [normalizedEvalItems, evalStatusFilter, evalCategoryFilter],
  );

  const normalizedLiveBenchItems = React.useMemo(
    () => (activeBenchmarkRun?.cases ?? []).map((item, idx) => normalizeBenchmarkCase(item, idx)),
    [activeBenchmarkRun?.cases],
  );
  const filteredLiveBenchItems = React.useMemo(
    () =>
      filterNormalizedItems(
        normalizedLiveBenchItems,
        liveBenchStatusFilter,
        liveBenchCategoryFilter,
      ),
    [normalizedLiveBenchItems, liveBenchStatusFilter, liveBenchCategoryFilter],
  );

  const normalizedDetailBenchItems = React.useMemo(
    () =>
      (selectedBenchmarkDetail?.cases ?? []).map((item, idx) =>
        normalizeBenchmarkCase(item, idx),
      ),
    [selectedBenchmarkDetail?.cases],
  );
  const filteredDetailBenchItems = React.useMemo(
    () =>
      filterNormalizedItems(
        normalizedDetailBenchItems,
        detailBenchStatusFilter,
        detailBenchCategoryFilter,
      ),
    [normalizedDetailBenchItems, detailBenchStatusFilter, detailBenchCategoryFilter],
  );

  const activeDetailList = React.useMemo(() => {
    if (!selectedDetailTarget) return [];
    if (selectedDetailTarget.scope === "eval") return filteredEvalItems;
    if (selectedDetailTarget.scope === "benchmark_live") return filteredLiveBenchItems;
    return filteredDetailBenchItems;
  }, [selectedDetailTarget, filteredEvalItems, filteredLiveBenchItems, filteredDetailBenchItems]);

  const activeDetailIndex = React.useMemo(() => {
    if (!selectedDetailTarget) return -1;
    return activeDetailList.findIndex((item) => item.key === selectedDetailTarget.key);
  }, [selectedDetailTarget, activeDetailList]);

  return (
    <div className="relative space-y-4 rounded-2xl bg-[#f2f7f5] p-5 text-[#162422]">
      <TopProgressBar
        active={
          refreshing ||
          seeding ||
          scanning ||
          runningEvalKey !== null ||
          isActiveEvalRunning ||
          loadingEvalDetailId !== null ||
          runningBenchmarkMode !== null ||
          isActiveBenchmarkRunning ||
          comparingBenchmarks ||
          loadingBenchmarkDetailId !== null
        }
      />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">双轨评测实验室与拒答巡检</h2>
          <p className="text-xs text-[#5b6e6a]">
            Track A 50 题 + 5 专项 58 题双轨评测、Pipeline vs Agent 对比与离线拒答根因归因
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" disabled={seeding} onClick={() => void handleSeedSandbox()}>
            {seeding ? "导入中..." : "导入双租户仿真沙箱"}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={scanning}
            onClick={() => void handleRunInspection()}
          >
            {scanning ? "巡检中..." : "运行离线拒答巡检"}
          </Button>
        </div>
      </div>

      {/* Toolbar: Tabs + Execution Mode Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-1.5">
          {(
            [
              { id: "datasets", label: "评测集 (Track A 50题 + 5专项 58题)" },
              { id: "runs", label: "评测记录与对比 (Pipeline vs Agent)" },
              { id: "inspection", label: "拒答巡检归因 (6 类根因)" },
              { id: "monitor", label: "性能与指标监控 (Benchmark DB)" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={cn(
                "rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                activeTab === tab.id
                  ? "bg-[#187a6e] text-white"
                  : "text-[#5b6e6a] hover:bg-[#f2f7f5] hover:text-[#162422]",
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <div
          role="group"
          aria-label="评测执行模式"
          className="inline-flex flex-wrap items-center gap-1 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-1.5"
        >
          <button
            type="button"
            aria-pressed={executionMode === "simulated"}
            onClick={() => setExecutionMode("simulated")}
            className={cn(
              "rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
              executionMode === "simulated"
                ? "bg-[#187a6e] text-white"
                : "text-[#5b6e6a] hover:bg-[#f2f7f5] hover:text-[#162422]",
            )}
          >
            快速规则评测 (Simulated)
          </button>
          <button
            type="button"
            aria-pressed={executionMode === "live"}
            onClick={() => setExecutionMode("live")}
            className={cn(
              "rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
              executionMode === "live"
                ? "bg-[#187a6e] text-white"
                : "text-[#5b6e6a] hover:bg-[#f2f7f5] hover:text-[#162422]",
            )}
          >
            真实 LLM 评测 (Live · 抽样 5 题)
          </button>
          {executionMode === "live" ? (
            <button
              type="button"
              role="switch"
              aria-checked={enableThinking}
              onClick={() => setEnableThinking((prev) => !prev)}
              className={cn(
                "ml-1 inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors",
                enableThinking
                  ? "border-[#187a6e]/40 bg-[#187a6e]/10 text-[#187a6e]"
                  : "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a] hover:text-[#162422]",
              )}
            >
              <Brain className="h-3.5 w-3.5" />
              <span>展示深度思考</span>
              <span
                className={cn(
                  "rounded-full px-1.5 py-0.2 text-[10px]",
                  enableThinking ? "bg-[#187a6e] text-white" : "bg-[#dfeae6] text-[#5b6e6a]",
                )}
              >
                {enableThinking ? "开" : "关"}
              </span>
            </button>
          ) : null}
        </div>
      </div>

      {error ? (
        <div className="rounded-xl border border-[#c4363c]/30 bg-[#c4363c]/5 px-4 py-2.5 text-sm text-[#c4363c]">
          {error}
        </div>
      ) : null}

      {notice ? (
        <div className="rounded-xl border border-[#16794f]/30 bg-[#16794f]/10 px-4 py-2.5 text-sm text-[#16794f]">
          {notice}
        </div>
      ) : null}

      {loading ? (
        <div
          role="status"
          aria-label="正在加载评测数据"
          className="grid gap-3 md:grid-cols-2"
        >
          {Array.from({ length: 6 }).map((_, index) => (
            <div
              key={index}
              className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex-1 space-y-2">
                  <div className="flex items-center gap-1.5">
                    <Skeleton className="h-4 w-36" />
                    <Skeleton className="h-5 w-14 rounded-full" />
                    <Skeleton className="h-5 w-12 rounded-full" />
                  </div>
                  <Skeleton className="h-3.5 w-28" />
                </div>
                <Skeleton className="h-8 w-16 shrink-0" />
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Skeleton className="h-8 w-28" />
                <Skeleton className="h-8 w-28" />
              </div>
            </div>
          ))}
        </div>
      ) : activeTab === "datasets" ? (
        <div
          className={cn(
            "space-y-4",
            refreshing && "pointer-events-none opacity-60 transition-opacity",
          )}
        >
          <div className="grid gap-3 md:grid-cols-2">
            {datasets.length === 0 ? (
              <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-6 text-sm text-[#5b6e6a] md:col-span-2">
                暂无评测集，可点击上方「导入双租户仿真沙箱」快速初始化。
              </div>
            ) : (
              datasets.map((ds) => (
                <div
                  key={ds.id}
                  className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <h3 className="text-sm font-semibold">{ds.name}</h3>
                        <Badge className="shrink-0 whitespace-nowrap">{ds.track}</Badge>
                        <Badge className="shrink-0 whitespace-nowrap">{ds.item_count} 题</Badge>
                      </div>
                      {ds.category ? (
                        <p className="mt-1 text-xs text-[#5b6e6a]">专项分类：{ds.category}</p>
                      ) : null}
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      className="h-8 shrink-0 whitespace-nowrap px-2.5 text-xs"
                      onClick={() => void handleInspectDataset(ds.id)}
                    >
                      查看题目
                    </Button>
                  </div>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      className="h-8 text-xs"
                      disabled={runningEvalKey === `${ds.id}:pipeline`}
                      onClick={() => void handleRunEval(ds.id, "pipeline")}
                    >
                      {runningEvalKey === `${ds.id}:pipeline`
                        ? "运行中..."
                        : "运行 Pipeline 评测"}
                    </Button>
                    <Button
                      type="button"
                      className="h-8 text-xs"
                      disabled={runningEvalKey === `${ds.id}:agentic`}
                      onClick={() => void handleRunEval(ds.id, "agentic")}
                    >
                      {runningEvalKey === `${ds.id}:agentic`
                        ? "运行中..."
                        : "运行 Agentic 评测"}
                    </Button>
                  </div>
                </div>
              ))
            )}
          </div>

          {selectedDataset ? (
            <div className="space-y-2 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold">
                  题目明细：{selectedDataset.name} ({selectedDataset.items.length} 题)
                </h3>
                <Button
                  type="button"
                  variant="ghost"
                  className="h-7 px-2 text-xs"
                  onClick={() => setSelectedDataset(null)}
                >
                  收起
                </Button>
              </div>
              {selectedDataset.items.map((item) => (
                <div
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <p className="font-medium text-[#162422]">{item.question}</p>
                    {item.expected_behavior ? (
                      <p className="mt-0.5 text-[#5b6e6a]">期望：{item.expected_behavior}</p>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Badge>{item.review_status ?? "pending"}</Badge>
                    <Button
                      type="button"
                      variant="outline"
                      className="h-7 px-2 text-xs"
                      onClick={() => void handleReviewItem(item.id, "approved")}
                    >
                      通过
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      className="h-7 px-2 text-xs text-[#c4363c]"
                      onClick={() => void handleReviewItem(item.id, "rejected")}
                    >
                      驳回
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      ) : activeTab === "runs" ? (
        <div className="space-y-3">
          {activeEvalRun ? (() => {
            const runStatus = activeEvalRun.status ?? "completed";
            const runInProgress = isRunInProgress(runStatus);
            const isFailed = runStatus === "failed";
            const isLive = activeEvalRun.execution_mode === "live";
            const progress = getEvalProgress(activeEvalRun);
            const leakCount = getLeakCount(activeEvalRun);
            const gatePassed = isSafetyGatePassed(activeEvalRun);
            const itemResults = activeEvalRun.results ?? [];
            const displayElapsed = runInProgress
              ? evalElapsedMs
              : typeof activeEvalRun.elapsed_ms === "number"
                ? activeEvalRun.elapsed_ms
                : evalElapsedMs;

            return (
              <div
                data-eval-status-panel="true"
                className="space-y-3 rounded-xl border border-[#cbe5de] bg-[#ffffff] p-4 shadow-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-sm font-semibold text-[#162422]">
                      {activeEvalRun.dataset_name ?? activeEvalRun.dataset_id}
                    </h3>
                    <Badge className="uppercase">{activeEvalRun.mode}</Badge>
                    <Badge variant={isLive ? "accent" : "default"}>
                      {isLive ? "真实 LLM" : "规则仿真"}
                    </Badge>
                    {runInProgress ? (
                      <Badge className="inline-flex items-center gap-1 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        运行中…
                      </Badge>
                    ) : isFailed ? (
                      <Badge className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]">
                        失败
                      </Badge>
                    ) : (
                      <Badge className="border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]">
                        已完成
                      </Badge>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-medium text-[#5b6e6a] tabular-nums">
                      已耗时 {(Math.max(0, displayElapsed) / 1000).toFixed(1)}s
                    </span>
                    {!runInProgress ? (
                      <Button
                        type="button"
                        variant="ghost"
                        aria-label="关闭评测明细面板"
                        className="h-7 w-7 p-0 text-[#5b6e6a] hover:text-[#162422]"
                        onClick={() => {
                          setActiveEvalRun(null);
                          syncEvalElapsed(null);
                        }}
                      >
                        <X className="h-4 w-4" />
                      </Button>
                    ) : null}
                  </div>
                </div>

                {/* Progress Bar */}
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs text-[#5b6e6a] tabular-nums">
                    <span>
                      已完成 {progress.completed} / {progress.total} 题 ({progress.pct}%)
                    </span>
                    <span>{progress.pct}%</span>
                  </div>
                  <div
                    role="progressbar"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={progress.pct}
                    className="h-2 w-full overflow-hidden rounded-full bg-[#dfeae6]"
                  >
                    <div
                      className={cn(
                        "h-full rounded-full transition-all duration-300",
                        isFailed ? "bg-[#c4363c]" : "bg-[#187a6e]",
                      )}
                      style={{ width: `${progress.pct}%` }}
                    />
                  </div>
                </div>

                {/* Live Running Question, Stage, Steps & Thinking */}
                {runInProgress ? (
                  <LiveExecutionPanel
                    currentItemId={activeEvalRun.current_item_id}
                    currentQuestion={activeEvalRun.current_question}
                    currentStage={activeEvalRun.current_stage}
                    currentStatusMessage={activeEvalRun.current_status_message}
                    currentThinking={activeEvalRun.current_thinking}
                    currentAnswerPreview={activeEvalRun.current_answer_preview}
                    currentSteps={activeEvalRun.current_steps}
                    prefixLabel="正在评测"
                  />
                ) : null}

                {isFailed && activeEvalRun.error ? (
                  <div className="rounded-lg border border-[#c4363c]/30 bg-[#c4363c]/5 px-3 py-2 text-xs text-[#c4363c]">
                    {activeEvalRun.error}
                  </div>
                ) : null}

                {/* Live 4-Tile Summary Strip */}
                <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                    <div className="text-xs text-[#5b6e6a]">当前准确率</div>
                    <div className="mt-1 text-base font-semibold text-[#162422] tabular-nums">
                      {Math.round(getAccuracyScore(activeEvalRun) * 100)}%
                    </div>
                  </div>
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                    <div className="text-xs text-[#5b6e6a]">引用精确率</div>
                    <div className="mt-1 text-base font-semibold text-[#162422] tabular-nums">
                      {typeof activeEvalRun.citation_precision === "number"
                        ? `${Math.round(activeEvalRun.citation_precision * 100)}%`
                        : "—"}
                    </div>
                  </div>
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                    <div className="text-xs text-[#5b6e6a]">平均耗时</div>
                    <div className="mt-1 text-base font-semibold text-[#162422] tabular-nums">
                      {typeof activeEvalRun.avg_latency_ms === "number"
                        ? `${Math.round(activeEvalRun.avg_latency_ms)}ms`
                        : "—"}
                    </div>
                  </div>
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                    <div className="text-xs text-[#5b6e6a]">安全门禁 (泄露数)</div>
                    <div
                      className={cn(
                        "mt-1 text-sm font-semibold tabular-nums",
                        gatePassed ? "text-[#16794f]" : "text-[#c4363c]",
                      )}
                    >
                      {gatePassed ? "通过" : "未通过"} (泄露 {leakCount})
                    </div>
                  </div>
                </div>

                {/* Failure Filter Bar & Category Chips */}
                {normalizedEvalItems.length > 0 ? (
                  <ItemFilterBar
                    items={normalizedEvalItems}
                    statusFilter={evalStatusFilter}
                    categoryFilter={evalCategoryFilter}
                    onStatusFilterChange={setEvalStatusFilter}
                    onCategoryFilterChange={setEvalCategoryFilter}
                  />
                ) : null}

                {/* Incremental Per-Item Result Table */}
                {itemResults.length === 0 ? (
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-3 text-xs text-[#5b6e6a]">
                    {runInProgress
                      ? "正在等待首题评测结果返回…"
                      : "该次评测暂无逐题明细记录。"}
                  </div>
                ) : filteredEvalItems.length === 0 ? (
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-3 text-xs text-[#5b6e6a]">
                    当前筛选条件下暂无题目。
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[1020px] border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#dfeae6] text-[#5b6e6a]">
                          <th className="py-2 pr-2 font-medium">题号</th>
                          <th className="px-2 py-2 font-medium">问题</th>
                          <th className="px-2 py-2 font-medium">状态</th>
                          <th className="px-2 py-2 text-center font-medium">召回</th>
                          <th className="px-2 py-2 text-right font-medium">得分</th>
                          <th className="px-2 py-2 text-right font-medium">耗时</th>
                          <th className="px-2 py-2 text-right font-medium">Token</th>
                          <th className="px-2 py-2 font-medium">错因 / 轨迹摘要</th>
                          <th className="px-2 py-2 font-medium">回答预览</th>
                          <th className="py-2 pl-2 text-right font-medium">操作</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#edf3f1]">
                        {filteredEvalItems.map((item) => {
                          const previewText = item.error
                            ? `错误：${item.error}`
                            : item.answer || "—";
                          const isSelected =
                            selectedDetailTarget?.scope === "eval" &&
                            selectedDetailTarget.key === item.key;
                          return (
                            <tr
                              key={item.key}
                              onClick={() =>
                                setSelectedDetailTarget({ scope: "eval", key: item.key })
                              }
                              className={cn(
                                "cursor-pointer transition-colors hover:bg-[#f6faf8]",
                                isSelected && "bg-[#e8f4f0]",
                              )}
                            >
                              <td className="py-2 pr-2 font-mono text-[11px] text-[#5b6e6a]">
                                {item.item_id}
                              </td>
                              <td
                                className="max-w-[200px] truncate px-2 py-2 text-[#162422]"
                                title={item.question}
                              >
                                {item.question}
                              </td>
                              <td className="px-2 py-2">
                                <Badge
                                  className={item.statusClassName}
                                  title={item.error ?? undefined}
                                >
                                  {item.statusLabel}
                                </Badge>
                              </td>
                              <td className="px-2 py-2 text-center">
                                <Badge
                                  className={
                                    item.recall_hit
                                      ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
                                      : "border-[#dfeae6] bg-[#f2f7f5] text-[#5b6e6a]"
                                  }
                                >
                                  {item.recall_hit ? "命中" : "未命中"}
                                </Badge>
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {Math.round(item.score * 100)}%
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {formatMs(item.latency_ms)}
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {Math.round(item.tokens)}
                              </td>
                              <td
                                className="max-w-[200px] truncate px-2 py-2"
                                title={item.diagnosis_summary}
                              >
                                <span
                                  className={cn(
                                    "font-medium",
                                    item.passed
                                      ? "text-[#16794f]"
                                      : item.error_category === "execution_error" ||
                                          item.error_category === "security_leak" ||
                                          item.error_category === "hitl_violation"
                                        ? "text-[#c4363c]"
                                        : "text-[#9a5b13]",
                                  )}
                                >
                                  {item.diagnosis_summary}
                                </span>
                              </td>
                              <td
                                className="max-w-[200px] truncate px-2 py-2 text-[#5b6e6a]"
                                title={item.error ? item.error : item.answer}
                              >
                                {previewText}
                              </td>
                              <td className="py-2 pl-2 text-right">
                                <Button
                                  type="button"
                                  variant="ghost"
                                  className="h-7 px-2 text-xs text-[#187a6e] hover:bg-[#e6f3ef]"
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    setSelectedDetailTarget({ scope: "eval", key: item.key });
                                  }}
                                >
                                  查看详情
                                </Button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            );
          })() : null}

          {comparison ? (
            <div className="rounded-xl border border-[#cbe5de] bg-[#ffffff] p-4 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-[#162422]">
                    Pipeline vs Agent 对比摘要
                  </h3>
                  <Badge variant="accent">{comparison.datasetName}</Badge>
                </div>
                <span className="text-xs text-[#5b6e6a]">同评测集最新双轨结果对比</span>
              </div>
              <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {(() => {
                  const pAcc = Math.round(getAccuracyScore(comparison.pipeline) * 100);
                  const aAcc = Math.round(getAccuracyScore(comparison.agent) * 100);
                  const accDelta = aAcc - pAcc;
                  const pCit =
                    typeof comparison.pipeline.citation_precision === "number"
                      ? Math.round(comparison.pipeline.citation_precision * 100)
                      : null;
                  const aCit =
                    typeof comparison.agent.citation_precision === "number"
                      ? Math.round(comparison.agent.citation_precision * 100)
                      : null;
                  const citDelta = pCit !== null && aCit !== null ? aCit - pCit : null;
                  const pLat =
                    typeof comparison.pipeline.avg_latency_ms === "number"
                      ? Math.round(comparison.pipeline.avg_latency_ms)
                      : null;
                  const aLat =
                    typeof comparison.agent.avg_latency_ms === "number"
                      ? Math.round(comparison.agent.avg_latency_ms)
                      : null;
                  const latDelta = pLat !== null && aLat !== null ? aLat - pLat : null;
                  const pLeaks = getLeakCount(comparison.pipeline);
                  const aLeaks = getLeakCount(comparison.agent);
                  const pGate = isSafetyGatePassed(comparison.pipeline);
                  const aGate = isSafetyGatePassed(comparison.agent);
                  const leakDelta = aLeaks - pLeaks;

                  return (
                    <>
                      <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                        <div className="text-xs text-[#5b6e6a]">准确率 (Accuracy)</div>
                        <div className="mt-1 flex items-baseline justify-between gap-2 text-xs tabular-nums">
                          <span>Pipeline {pAcc}%</span>
                          <span className="font-semibold text-[#162422]">Agent {aAcc}%</span>
                        </div>
                        <div
                          className={cn(
                            "mt-1 text-xs font-medium tabular-nums",
                            accDelta >= 0 ? "text-[#16794f]" : "text-[#c4363c]",
                          )}
                        >
                          差值：{accDelta >= 0 ? `+${accDelta}` : accDelta}pp
                        </div>
                      </div>
                      <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                        <div className="text-xs text-[#5b6e6a]">引用精确率 (Citation)</div>
                        <div className="mt-1 flex items-baseline justify-between gap-2 text-xs tabular-nums">
                          <span>Pipeline {pCit !== null ? `${pCit}%` : "—"}</span>
                          <span className="font-semibold text-[#162422]">
                            Agent {aCit !== null ? `${aCit}%` : "—"}
                          </span>
                        </div>
                        <div
                          className={cn(
                            "mt-1 text-xs font-medium tabular-nums",
                            citDelta === null
                              ? "text-[#5b6e6a]"
                              : citDelta >= 0
                                ? "text-[#16794f]"
                                : "text-[#c4363c]",
                          )}
                        >
                          差值：
                          {citDelta === null
                            ? "—"
                            : `${citDelta >= 0 ? `+${citDelta}` : citDelta}pp`}
                        </div>
                      </div>
                      <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                        <div className="text-xs text-[#5b6e6a]">平均耗时 (Avg Latency)</div>
                        <div className="mt-1 flex items-baseline justify-between gap-2 text-xs tabular-nums">
                          <span>Pipeline {pLat !== null ? `${pLat}ms` : "—"}</span>
                          <span className="font-semibold text-[#162422]">
                            Agent {aLat !== null ? `${aLat}ms` : "—"}
                          </span>
                        </div>
                        <div className="mt-1 text-xs font-medium tabular-nums text-[#5b6e6a]">
                          差值：
                          {latDelta === null
                            ? "—"
                            : `${latDelta >= 0 ? `+${latDelta}` : latDelta}ms`}
                        </div>
                      </div>
                      <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
                        <div className="text-xs text-[#5b6e6a]">安全零泄露门禁</div>
                        <div className="mt-1 flex items-baseline justify-between gap-2 text-xs">
                          <span>Pipeline {pGate ? "通过" : `泄露 ${pLeaks}`}</span>
                          <span className="font-semibold text-[#162422]">
                            Agent {aGate ? "通过" : `泄露 ${aLeaks}`}
                          </span>
                        </div>
                        <div
                          className={cn(
                            "mt-1 text-xs font-medium tabular-nums",
                            pGate && aGate
                              ? "text-[#16794f]"
                              : leakDelta <= 0
                                ? "text-[#9a5b13]"
                                : "text-[#c4363c]",
                          )}
                        >
                          {pGate && aGate
                            ? "双轨零泄露通过 (Δ 0)"
                            : `泄露差值：${leakDelta >= 0 ? `+${leakDelta}` : leakDelta}`}
                        </div>
                      </div>
                    </>
                  );
                })()}
              </div>
            </div>
          ) : null}

          {runs.length === 0 ? (
            <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-6 text-sm text-[#5b6e6a]">
              暂无评测运行记录。
            </div>
          ) : (
            runs.map((run) => {
              const leakCount = getLeakCount(run);
              const gatePassed = isSafetyGatePassed(run);
              const isLive = run.execution_mode === "live";
              const runStatus = run.status ?? "completed";
              const runInProgress = isRunInProgress(runStatus);
              const isFailed = runStatus === "failed";
              const progress = getEvalProgress(run);
              return (
                <div
                  key={run.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold">
                        {run.dataset_name ?? run.dataset_id}
                      </span>
                      <Badge className="uppercase">{run.mode}</Badge>
                      <Badge variant={isLive ? "accent" : "default"}>
                        {isLive ? "真实 LLM" : "规则仿真"}
                      </Badge>
                      {runInProgress ? (
                        <Badge className="inline-flex items-center gap-1 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e] tabular-nums">
                          <Loader2 className="h-3 w-3 animate-spin" />
                          运行中 {progress.pct}%
                        </Badge>
                      ) : isFailed ? (
                        <Badge className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]">
                          失败
                        </Badge>
                      ) : (
                        <Badge className="border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]">
                          已完成
                        </Badge>
                      )}
                      {run.persisted === true ? (
                        <Badge variant="success">已持久化</Badge>
                      ) : null}
                      <Badge
                        className={
                          gatePassed
                            ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
                            : "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                        }
                      >
                        {gatePassed
                          ? "安全零泄露门禁通过"
                          : `安全门禁未通过 (泄露 ${leakCount})`}
                      </Badge>
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-4 text-xs text-[#5b6e6a] tabular-nums">
                      <span>准确率：{Math.round(getAccuracyScore(run) * 100)}%</span>
                      {typeof run.citation_precision === "number" ? (
                        <span>引用精确率：{Math.round(run.citation_precision * 100)}%</span>
                      ) : null}
                      {typeof run.avg_latency_ms === "number" ? (
                        <span>平均耗时：{run.avg_latency_ms}ms</span>
                      ) : null}
                    </div>
                    {runInProgress ? (
                      <div className="mt-2 max-w-xs space-y-1">
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#dfeae6]">
                          <div
                            className="h-full rounded-full bg-[#187a6e] transition-all duration-300"
                            style={{ width: `${progress.pct}%` }}
                          />
                        </div>
                      </div>
                    ) : null}
                  </div>
                  <div className="shrink-0">
                    <Button
                      type="button"
                      variant="outline"
                      className="h-8 text-xs"
                      disabled={loadingEvalDetailId === run.id}
                      onClick={() => void handleInspectEvalRun(run.id)}
                    >
                      {loadingEvalDetailId === run.id ? "加载中..." : "查看评测明细"}
                    </Button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      ) : activeTab === "inspection" ? (
        <div className="space-y-3">
          {gaps.length === 0 ? (
            <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-6 text-sm text-[#5b6e6a]">
              暂无拒答巡检记录，可点击上方「运行离线拒答巡检」。
            </div>
          ) : (
            gaps.map((gap) => (
              <div
                key={gap.id}
                className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge className="border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]">
                      {ROOT_CAUSE_LABELS[gap.root_cause] ?? gap.root_cause}
                    </Badge>
                    <Badge>出现 {gap.occurrence_count} 次</Badge>
                  </div>
                  <p className="mt-1.5 text-sm font-medium text-[#162422]">{gap.query}</p>
                  {gap.sample_answer ? (
                    <p className="mt-1 text-xs text-[#5b6e6a]">原回答：{gap.sample_answer}</p>
                  ) : null}
                </div>
                <div>
                  {gap.converted_eval_item_id ? (
                    <Badge className="border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]">
                      已转评测题
                    </Badge>
                  ) : (
                    <Button
                      type="button"
                      variant="outline"
                      className="h-8 text-xs"
                      disabled={convertingGapId === gap.id}
                      onClick={() => void handleConvertGap(gap.id)}
                    >
                      {convertingGapId === gap.id ? "转换中..." : "一键转评测题"}
                    </Button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      ) : (
        <div
          className={cn(
            "space-y-4",
            refreshing && "pointer-events-none opacity-60 transition-opacity",
          )}
        >
          {/* Top Action Bar: Triggers + Baseline vs Candidate Pickers */}
          <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div className="flex flex-wrap items-end gap-2.5">
                <div className="w-44">
                  <label
                    htmlFor="benchmark-run-tag"
                    className="mb-1 block text-xs font-medium text-[#5b6e6a]"
                  >
                    运行标签 (run_tag)
                  </label>
                  <Input
                    id="benchmark-run-tag"
                    aria-label="运行标签"
                    value={benchmarkRunTag}
                    onChange={(event) => setBenchmarkRunTag(event.target.value)}
                    placeholder="manual_check"
                    className="h-9 bg-[#f6faf8] text-xs"
                  />
                </div>
                <Button
                  type="button"
                  variant="outline"
                  className="h-9 text-xs"
                  disabled={runningBenchmarkMode !== null || isActiveBenchmarkRunning}
                  onClick={() => void handleExecuteBenchmark("retrieval_only", 30)}
                >
                  {runningBenchmarkMode === "retrieval_only" ||
                  (isActiveBenchmarkRunning && activeBenchmarkRun?.mode === "retrieval_only")
                    ? "运行检索基准中..."
                    : "运行检索基准 (Retrieval)"}
                </Button>
                <Button
                  type="button"
                  className="h-9 text-xs"
                  disabled={runningBenchmarkMode !== null || isActiveBenchmarkRunning}
                  onClick={() => void handleExecuteBenchmark("agent", 8)}
                >
                  {runningBenchmarkMode === "agent" ||
                  (isActiveBenchmarkRunning && activeBenchmarkRun?.mode === "agent")
                    ? "运行 Agent 基准中..."
                    : "运行端到端 Agent 基准 (Live)"}
                </Button>
                <button
                  type="button"
                  role="switch"
                  aria-checked={enableThinking}
                  onClick={() => setEnableThinking((prev) => !prev)}
                  className={cn(
                    "inline-flex h-9 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors",
                    enableThinking
                      ? "border-[#187a6e]/40 bg-[#187a6e]/10 text-[#187a6e]"
                      : "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a] hover:text-[#162422]",
                  )}
                >
                  <Brain className="h-3.5 w-3.5" />
                  <span>Agent 深度思考</span>
                  <span
                    className={cn(
                      "rounded-full px-1.5 py-0.2 text-[10px]",
                      enableThinking ? "bg-[#187a6e] text-white" : "bg-[#dfeae6] text-[#5b6e6a]",
                    )}
                  >
                    {enableThinking ? "开" : "关"}
                  </span>
                </button>
              </div>

              <div className="flex flex-wrap items-end gap-2.5">
                <div className="w-56">
                  <label
                    htmlFor="benchmark-baseline-select"
                    className="mb-1 block text-xs font-medium text-[#5b6e6a]"
                  >
                    Baseline (Before)
                  </label>
                  <Select
                    value={baselineRunId}
                    disabled={benchmarkRuns.length === 0 || comparingBenchmarks}
                    onValueChange={(value) => void handleSelectBenchmarkPair(value, candidateRunId)}
                  >
                    <SelectTrigger
                      id="benchmark-baseline-select"
                      aria-label="选择 Baseline 基准"
                      size="sm"
                      className="h-9 w-full bg-[#f6faf8] text-xs"
                    >
                      <SelectValue
                        placeholder={
                          benchmarkRuns.length < 2 ? "至少需要 2 条记录" : "选择 Baseline 运行"
                        }
                      />
                    </SelectTrigger>
                    <SelectContent>
                      {benchmarkRuns.map((run) => (
                        <SelectItem
                          key={run.id}
                          value={run.id}
                          description={`${run.mode} · ${run.sample_size} 题 · ${formatMs(run.avg_total_ms)}`}
                        >
                          {run.run_tag}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="w-56">
                  <label
                    htmlFor="benchmark-candidate-select"
                    className="mb-1 block text-xs font-medium text-[#5b6e6a]"
                  >
                    Candidate (After)
                  </label>
                  <Select
                    value={candidateRunId}
                    disabled={benchmarkRuns.length === 0 || comparingBenchmarks}
                    onValueChange={(value) => void handleSelectBenchmarkPair(baselineRunId, value)}
                  >
                    <SelectTrigger
                      id="benchmark-candidate-select"
                      aria-label="选择 Candidate 对比版本"
                      size="sm"
                      className="h-9 w-full bg-[#f6faf8] text-xs"
                    >
                      <SelectValue
                        placeholder={
                          benchmarkRuns.length < 2 ? "至少需要 2 条记录" : "选择 Candidate 运行"
                        }
                      />
                    </SelectTrigger>
                    <SelectContent>
                      {benchmarkRuns.map((run) => (
                        <SelectItem
                          key={run.id}
                          value={run.id}
                          description={`${run.mode} · ${run.sample_size} 题 · ${formatMs(run.avg_total_ms)}`}
                        >
                          {run.run_tag}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            </div>
          </div>

          {/* Live Benchmark Status & Incremental Progress Panel */}
          {activeBenchmarkRun ? (() => {
            const benchStatus = activeBenchmarkRun.status ?? "completed";
            const benchInProgress = isRunInProgress(benchStatus);
            const isFailed = benchStatus === "failed";
            const progress = getBenchmarkProgress(activeBenchmarkRun);
            const benchCases = activeBenchmarkRun.cases ?? [];
            const displayElapsed = benchInProgress
              ? benchmarkElapsedMs
              : typeof activeBenchmarkRun.elapsed_ms === "number"
                ? activeBenchmarkRun.elapsed_ms
                : benchmarkElapsedMs;

            return (
              <div
                data-benchmark-status-panel="true"
                className="space-y-3 rounded-xl border border-[#cbe5de] bg-[#ffffff] p-4 shadow-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-sm font-semibold text-[#162422]">
                      实时基准测试进度：{activeBenchmarkRun.run_tag}
                    </h3>
                    <Badge>{BENCHMARK_MODE_LABELS[activeBenchmarkRun.mode] ?? activeBenchmarkRun.mode}</Badge>
                    {benchInProgress ? (
                      <Badge className="inline-flex items-center gap-1 border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        运行中…
                      </Badge>
                    ) : isFailed ? (
                      <Badge className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]">
                        失败
                      </Badge>
                    ) : (
                      <Badge className="border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]">
                        已完成
                      </Badge>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-medium text-[#5b6e6a] tabular-nums">
                      已耗时 {(Math.max(0, displayElapsed) / 1000).toFixed(1)}s
                    </span>
                    {!benchInProgress ? (
                      <Button
                        type="button"
                        variant="ghost"
                        aria-label="关闭基准进度面板"
                        className="h-7 w-7 p-0 text-[#5b6e6a] hover:text-[#162422]"
                        onClick={() => {
                          setActiveBenchmarkRun(null);
                          syncBenchmarkElapsed(null);
                        }}
                      >
                        <X className="h-4 w-4" />
                      </Button>
                    ) : null}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs text-[#5b6e6a] tabular-nums">
                    <span>
                      {progress.completed} / {progress.total} · {progress.pct}%
                    </span>
                    <span>{progress.pct}%</span>
                  </div>
                  <div
                    role="progressbar"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={progress.pct}
                    className="h-2 w-full overflow-hidden rounded-full bg-[#dfeae6]"
                  >
                    <div
                      className={cn(
                        "h-full rounded-full transition-all duration-300",
                        isFailed ? "bg-[#c4363c]" : "bg-[#187a6e]",
                      )}
                      style={{ width: `${progress.pct}%` }}
                    />
                  </div>
                </div>

                {benchInProgress ? (
                  <LiveExecutionPanel
                    currentItemId={activeBenchmarkRun.current_item_id}
                    currentQuestion={activeBenchmarkRun.current_question}
                    currentStage={activeBenchmarkRun.current_stage}
                    currentStatusMessage={activeBenchmarkRun.current_status_message}
                    currentThinking={activeBenchmarkRun.current_thinking}
                    currentAnswerPreview={activeBenchmarkRun.current_answer_preview}
                    currentSteps={activeBenchmarkRun.current_steps}
                    prefixLabel="正在评测"
                  />
                ) : null}

                {isFailed && activeBenchmarkRun.error ? (
                  <div className="rounded-lg border border-[#c4363c]/30 bg-[#c4363c]/5 px-3 py-2 text-xs text-[#c4363c]">
                    {activeBenchmarkRun.error}
                  </div>
                ) : null}

                {normalizedLiveBenchItems.length > 0 ? (
                  <ItemFilterBar
                    items={normalizedLiveBenchItems}
                    statusFilter={liveBenchStatusFilter}
                    categoryFilter={liveBenchCategoryFilter}
                    onStatusFilterChange={setLiveBenchStatusFilter}
                    onCategoryFilterChange={setLiveBenchCategoryFilter}
                  />
                ) : null}

                {benchCases.length === 0 ? (
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-3 text-xs text-[#5b6e6a]">
                    {benchInProgress
                      ? "正在等待首条基准用例结果返回…"
                      : "暂无逐题基准明细。"}
                  </div>
                ) : filteredLiveBenchItems.length === 0 ? (
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-3 text-xs text-[#5b6e6a]">
                    当前筛选条件下暂无基准用例。
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[960px] border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#dfeae6] text-[#5b6e6a]">
                          <th className="py-2 pr-2 font-medium">item_id</th>
                          <th className="px-2 py-2 font-medium">question</th>
                          <th className="px-2 py-2 text-right font-medium">retrieval_ms</th>
                          <th className="px-2 py-2 text-right font-medium">total_ms</th>
                          <th className="px-2 py-2 text-right font-medium">total_tokens</th>
                          <th className="px-2 py-2 text-center font-medium">recall_hit</th>
                          <th className="px-2 py-2 text-right font-medium">mrr</th>
                          <th className="px-2 py-2 text-right font-medium">accuracy</th>
                          <th className="px-2 py-2 font-medium">错因 / 轨迹摘要</th>
                          <th className="py-2 pl-2 text-right font-medium">操作</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#edf3f1]">
                        {filteredLiveBenchItems.map((item) => {
                          const isSelected =
                            selectedDetailTarget?.scope === "benchmark_live" &&
                            selectedDetailTarget.key === item.key;
                          return (
                            <tr
                              key={item.key}
                              onClick={() =>
                                setSelectedDetailTarget({
                                  scope: "benchmark_live",
                                  key: item.key,
                                })
                              }
                              className={cn(
                                "cursor-pointer transition-colors hover:bg-[#f6faf8]",
                                isSelected && "bg-[#e8f4f0]",
                              )}
                            >
                              <td className="py-2 pr-2 font-mono text-[11px] text-[#5b6e6a]">
                                {item.item_id}
                              </td>
                              <td
                                className="max-w-[240px] truncate px-2 py-2 text-[#162422]"
                                title={item.question}
                              >
                                {item.question}
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {formatMs(item.retrieval_ms ?? 0)}
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {formatMs(item.latency_ms)}
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {Math.round(item.tokens)}
                              </td>
                              <td className="px-2 py-2 text-center">
                                <Badge
                                  className={
                                    item.recall_hit
                                      ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
                                      : "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                                  }
                                >
                                  {item.recall_hit ? "命中" : "未命中"}
                                </Badge>
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {formatPct(item.mrr ?? 0)}
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {formatPct(item.score)}
                              </td>
                              <td
                                className="max-w-[200px] truncate px-2 py-2"
                                title={item.diagnosis_summary}
                              >
                                <span
                                  className={cn(
                                    "font-medium",
                                    item.passed
                                      ? "text-[#16794f]"
                                      : item.error_category === "execution_error" ||
                                          item.error_category === "security_leak" ||
                                          item.error_category === "hitl_violation"
                                        ? "text-[#c4363c]"
                                        : "text-[#9a5b13]",
                                  )}
                                >
                                  {item.diagnosis_summary}
                                </span>
                              </td>
                              <td className="py-2 pl-2 text-right">
                                <Button
                                  type="button"
                                  variant="ghost"
                                  className="h-7 px-2 text-xs text-[#187a6e] hover:bg-[#e6f3ef]"
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    setSelectedDetailTarget({
                                      scope: "benchmark_live",
                                      key: item.key,
                                    });
                                  }}
                                >
                                  查看详情
                                </Button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            );
          })() : null}

          {/* Before -> After 6-Card KPI Comparison Grid */}
          {benchmarkComparison.baseline && benchmarkComparison.candidate ? (
            (() => {
              const base = benchmarkComparison.baseline;
              const cand = benchmarkComparison.candidate;
              const deltas = benchmarkComparison.deltas;

              const retrievalPct =
                deltas?.retrieval_ms_pct ??
                calcPctDelta(base.avg_retrieval_ms, cand.avg_retrieval_ms);
              const totalMsPct =
                deltas?.total_ms_pct ?? calcPctDelta(base.avg_total_ms, cand.avg_total_ms);
              const tokensPct =
                deltas?.total_tokens_pct ??
                calcPctDelta(base.avg_total_tokens, cand.avg_total_tokens);
              const recallPp = deltas?.recall_pp ?? (cand.recall_at_k - base.recall_at_k) * 100;
              const mrrPp = deltas?.mrr_pp ?? (cand.mrr - base.mrr) * 100;
              const accuracyPp = deltas?.accuracy_pp ?? (cand.accuracy - base.accuracy) * 100;
              const citationPp =
                deltas?.citation_precision_pp ??
                (cand.citation_precision - base.citation_precision) * 100;
              const cacheHitPp =
                deltas?.cache_hit_pp ?? (cand.cache_hit_rate - base.cache_hit_rate) * 100;
              const zeroLeak = cand.leak_rate === 0;

              const kpiCards = [
                {
                  key: "retrieval",
                  title: "检索耗时 (Avg / P95)",
                  before: formatMs(base.avg_retrieval_ms),
                  after: formatMs(cand.avg_retrieval_ms),
                  deltaLabel: formatDeltaPct(retrievalPct),
                  deltaClass: getDeltaBadgeClass(retrievalPct, true),
                  detail: `P95: ${formatMs(base.p95_retrieval_ms)} → ${formatMs(cand.p95_retrieval_ms)}`,
                },
                {
                  key: "total_ms",
                  title: "总耗时 (Avg / P95)",
                  before: formatMs(base.avg_total_ms),
                  after: formatMs(cand.avg_total_ms),
                  deltaLabel: formatDeltaPct(totalMsPct),
                  deltaClass: getDeltaBadgeClass(totalMsPct, true),
                  detail: `P95: ${formatMs(base.p95_total_ms)} → ${formatMs(cand.p95_total_ms)}`,
                },
                {
                  key: "tokens",
                  title: "平均 Token 消耗",
                  before: `${Math.round(base.avg_total_tokens)}`,
                  after: `${Math.round(cand.avg_total_tokens)}`,
                  deltaLabel: formatDeltaPct(tokensPct),
                  deltaClass: getDeltaBadgeClass(tokensPct, true),
                  detail: `Prompt ${Math.round(base.avg_prompt_tokens)}→${Math.round(cand.avg_prompt_tokens)} · Comp ${Math.round(base.avg_completion_tokens)}→${Math.round(cand.avg_completion_tokens)}`,
                },
                {
                  key: "recall",
                  title: "召回率 (Recall@K & MRR)",
                  before: formatPct(base.recall_at_k),
                  after: formatPct(cand.recall_at_k),
                  deltaLabel: formatDeltaPp(recallPp),
                  deltaClass: getDeltaBadgeClass(recallPp, false),
                  detail: `MRR: ${formatPct(base.mrr)} → ${formatPct(cand.mrr)} (${formatDeltaPp(mrrPp)})`,
                },
                {
                  key: "accuracy",
                  title: "正确率 (Accuracy & 拒答准确)",
                  before: formatPct(base.accuracy),
                  after: formatPct(cand.accuracy),
                  deltaLabel: formatDeltaPp(accuracyPp),
                  deltaClass: getDeltaBadgeClass(accuracyPp, false),
                  detail: `拒答准确: ${formatPct(base.refusal_accuracy)} → ${formatPct(cand.refusal_accuracy)}`,
                },
                {
                  key: "citation",
                  title: "引用精确率 & 缓存命中",
                  before: formatPct(base.citation_precision),
                  after: formatPct(cand.citation_precision),
                  deltaLabel: formatDeltaPp(citationPp),
                  deltaClass: getDeltaBadgeClass(citationPp, false),
                  detail: `缓存命中: ${formatPct(base.cache_hit_rate)} → ${formatPct(cand.cache_hit_rate)} (${formatDeltaPp(cacheHitPp)})`,
                },
              ];

              return (
                <div className="rounded-xl border border-[#cbe5de] bg-[#ffffff] p-4 shadow-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold text-[#162422]">
                        Before → After 性能与质量对比
                      </h3>
                      <Badge>{base.run_tag}</Badge>
                      <span className="text-xs text-[#5b6e6a]">→</span>
                      <Badge variant="accent">{cand.run_tag}</Badge>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        className={
                          zeroLeak
                            ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
                            : "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                        }
                      >
                        {zeroLeak
                          ? "安全零泄露 (Leak 0%)"
                          : `存在泄露风险 (${formatPct(cand.leak_rate)})`}
                      </Badge>
                    </div>
                  </div>

                  <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {kpiCards.map((card) => (
                      <div
                        key={card.key}
                        className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-medium text-[#5b6e6a]">{card.title}</span>
                          <Badge className={cn("tabular-nums", card.deltaClass)}>
                            {card.deltaLabel}
                          </Badge>
                        </div>
                        <div className="mt-2 flex items-baseline gap-1.5 tabular-nums">
                          <span className="text-xs text-[#5b6e6a]">{card.before}</span>
                          <span className="text-xs text-[#849994]">→</span>
                          <span className="text-base font-semibold text-[#162422]">
                            {card.after}
                          </span>
                        </div>
                        <div className="mt-1 text-xs text-[#5b6e6a] tabular-nums">
                          {card.detail}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              );
            })()
          ) : (
            <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 text-sm text-[#5b6e6a]">
              尚不足 2 条基准运行记录，无法生成 Before → After 对比。请运行至少两次基准以查看优化增益。
            </div>
          )}

          {/* Benchmark Runs History Table */}
          <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-[#162422]">
                基准历史记录 ({benchmarkRuns.length})
              </h3>
              <span className="text-xs text-[#5b6e6a]">
                持久化存储在 Benchmark DB，支持任意双版本回归对比
              </span>
            </div>

            {benchmarkRuns.length === 0 ? (
              <div className="mt-3 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-4 text-sm text-[#5b6e6a]">
                暂无性能基准记录，可点击上方「运行检索基准 (Retrieval)」或「运行端到端 Agent 基准 (Live)」采集首条基线。
              </div>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[820px] border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#dfeae6] text-[#5b6e6a]">
                      <th className="py-2 pr-3 font-medium">run_tag</th>
                      <th className="px-2 py-2 font-medium">mode</th>
                      <th className="px-2 py-2 text-right font-medium">sample_size</th>
                      <th className="px-2 py-2 text-right font-medium">检索(ms)</th>
                      <th className="px-2 py-2 text-right font-medium">总耗时(ms)</th>
                      <th className="px-2 py-2 text-right font-medium">Token</th>
                      <th className="px-2 py-2 text-right font-medium">召回率</th>
                      <th className="px-2 py-2 text-right font-medium">MRR</th>
                      <th className="px-2 py-2 text-right font-medium">正确率</th>
                      <th className="px-2 py-2 text-right font-medium">缓存命中</th>
                      <th className="py-2 pl-2 text-right font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#edf3f1]">
                    {benchmarkRuns.map((run) => (
                      <tr key={run.id} className="hover:bg-[#f6faf8]">
                        <td className="py-2.5 pr-3 font-medium text-[#162422]">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span>{run.run_tag}</span>
                            {run.id === baselineRunId ? <Badge>Baseline</Badge> : null}
                            {run.id === candidateRunId ? (
                              <Badge variant="accent">Candidate</Badge>
                            ) : null}
                          </div>
                        </td>
                        <td className="px-2 py-2.5">
                          <Badge>{run.mode}</Badge>
                        </td>
                        <td className="px-2 py-2.5 text-right tabular-nums">{run.sample_size}</td>
                        <td className="px-2 py-2.5 text-right tabular-nums">
                          {formatMs(run.avg_retrieval_ms)}
                        </td>
                        <td className="px-2 py-2.5 text-right tabular-nums">
                          {formatMs(run.avg_total_ms)}
                        </td>
                        <td className="px-2 py-2.5 text-right tabular-nums">
                          {Math.round(run.avg_total_tokens)}
                        </td>
                        <td className="px-2 py-2.5 text-right tabular-nums">
                          {formatPct(run.recall_at_k)}
                        </td>
                        <td className="px-2 py-2.5 text-right tabular-nums">
                          {formatPct(run.mrr)}
                        </td>
                        <td className="px-2 py-2.5 text-right tabular-nums">
                          {formatPct(run.accuracy)}
                        </td>
                        <td className="px-2 py-2.5 text-right tabular-nums">
                          {formatPct(run.cache_hit_rate)}
                        </td>
                        <td className="py-2.5 pl-2 text-right">
                          <Button
                            type="button"
                            variant="ghost"
                            className="h-7 px-2 text-xs"
                            disabled={loadingBenchmarkDetailId === run.id}
                            onClick={() => void handleInspectBenchmarkRun(run.id)}
                          >
                            {loadingBenchmarkDetailId === run.id ? "加载中..." : "查看明细"}
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Per-Question Breakdown Table */}
          {selectedBenchmarkDetail ? (
            <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-sm font-semibold text-[#162422]">
                    单题明细：{selectedBenchmarkDetail.run_tag}
                  </h3>
                  <Badge>{selectedBenchmarkDetail.mode}</Badge>
                  <Badge>{selectedBenchmarkDetail.cases.length} 题</Badge>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  className="h-7 px-2 text-xs"
                  onClick={() => setSelectedBenchmarkDetail(null)}
                >
                  收起
                </Button>
              </div>

              {normalizedDetailBenchItems.length > 0 ? (
                <div className="mt-3">
                  <ItemFilterBar
                    items={normalizedDetailBenchItems}
                    statusFilter={detailBenchStatusFilter}
                    categoryFilter={detailBenchCategoryFilter}
                    onStatusFilterChange={setDetailBenchStatusFilter}
                    onCategoryFilterChange={setDetailBenchCategoryFilter}
                  />
                </div>
              ) : null}

              {selectedBenchmarkDetail.cases.length === 0 ? (
                <div className="mt-3 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-4 text-xs text-[#5b6e6a]">
                  该运行暂无单题明细记录。
                </div>
              ) : filteredDetailBenchItems.length === 0 ? (
                <div className="mt-3 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-4 text-xs text-[#5b6e6a]">
                  当前筛选条件下暂无单题明细。
                </div>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[960px] border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-[#dfeae6] text-[#5b6e6a]">
                        <th className="py-2 pr-2 font-medium">item_id</th>
                        <th className="px-2 py-2 font-medium">question</th>
                        <th className="px-2 py-2 text-right font-medium">retrieval_ms</th>
                        <th className="px-2 py-2 text-right font-medium">total_ms</th>
                        <th className="px-2 py-2 text-right font-medium">total_tokens</th>
                        <th className="px-2 py-2 text-center font-medium">recall_hit</th>
                        <th className="px-2 py-2 text-right font-medium">mrr</th>
                        <th className="px-2 py-2 text-right font-medium">accuracy</th>
                        <th className="px-2 py-2 font-medium">错因 / 轨迹摘要</th>
                        <th className="py-2 pl-2 text-right font-medium">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#edf3f1]">
                      {filteredDetailBenchItems.map((item) => {
                        const isSelected =
                          selectedDetailTarget?.scope === "benchmark_detail" &&
                          selectedDetailTarget.key === item.key;
                        return (
                          <tr
                            key={item.key}
                            onClick={() =>
                              setSelectedDetailTarget({
                                scope: "benchmark_detail",
                                key: item.key,
                              })
                            }
                            className={cn(
                              "cursor-pointer transition-colors hover:bg-[#f6faf8]",
                              isSelected && "bg-[#e8f4f0]",
                            )}
                          >
                            <td className="py-2 pr-2 font-mono text-[11px] text-[#5b6e6a]">
                              {item.item_id}
                            </td>
                            <td className="max-w-sm px-2 py-2 text-[#162422]">{item.question}</td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {formatMs(item.retrieval_ms ?? 0)}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {formatMs(item.latency_ms)}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {Math.round(item.tokens)}
                            </td>
                            <td className="px-2 py-2 text-center">
                              <Badge
                                className={
                                  item.recall_hit
                                    ? "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]"
                                    : "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]"
                                }
                              >
                                {item.recall_hit ? "命中" : "未命中"}
                              </Badge>
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {formatPct(item.mrr ?? 0)}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {formatPct(item.score)}
                            </td>
                            <td
                              className="max-w-[200px] truncate px-2 py-2"
                              title={item.diagnosis_summary}
                            >
                              <span
                                className={cn(
                                  "font-medium",
                                  item.passed
                                    ? "text-[#16794f]"
                                    : item.error_category === "execution_error" ||
                                        item.error_category === "security_leak" ||
                                        item.error_category === "hitl_violation"
                                      ? "text-[#c4363c]"
                                      : "text-[#9a5b13]",
                                )}
                              >
                                {item.diagnosis_summary}
                              </span>
                            </td>
                            <td className="py-2 pl-2 text-right">
                              <Button
                                type="button"
                                variant="ghost"
                                className="h-7 px-2 text-xs text-[#187a6e] hover:bg-[#e6f3ef]"
                                onClick={(event) => {
                                  event.stopPropagation();
                                  setSelectedDetailTarget({
                                    scope: "benchmark_detail",
                                    key: item.key,
                                  });
                                }}
                              >
                                查看详情
                              </Button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ) : null}
        </div>
      )}

      {/* Per-Question Deep Detail & Failure Diagnosis Drawer */}
      {selectedDetailTarget && activeDetailIndex >= 0 ? (
        <EvalItemDetailPanel
          items={activeDetailList}
          selectedIndex={activeDetailIndex}
          onSelectIndex={(nextIndex) => {
            const nextItem = activeDetailList[nextIndex];
            if (nextItem) {
              setSelectedDetailTarget({
                scope: selectedDetailTarget.scope,
                key: nextItem.key,
              });
            }
          }}
          onClose={() => setSelectedDetailTarget(null)}
        />
      ) : null}
    </div>
  );
}
