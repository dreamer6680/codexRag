"use client";

import * as React from "react";
import { Loader2, X } from "lucide-react";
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
  type BenchmarkComparison,
  type BenchmarkMode,
  type BenchmarkRunDetail,
  type BenchmarkRunRecord,
  type EvalDatasetDetail,
  type EvalDatasetSummary,
  type EvalRunItemResult,
  type EvalRunRecord,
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

export interface EvalLabViewProps {
  tenantId: string;
}

export function EvalLabView({ tenantId }: EvalLabViewProps) {
  const [activeTab, setActiveTab] = React.useState<EvalTab>("datasets");
  const [executionMode, setExecutionMode] = React.useState<EvalExecutionMode>("simulated");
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
      const created = await executeBenchmarkRun(
        { run_tag: trimmedTag, mode, max_items: maxItems, async_run: true },
        { tenantId },
      );
      setBenchmarkRuns((prev) => [created, ...prev.filter((r) => r.id !== created.id)]);
      if (isRunInProgress(created.status)) {
        const liveDetail: BenchmarkRunDetail = {
          ...created,
          cases: created.cases ?? [],
        };
        setActiveBenchmarkRun(liveDetail);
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
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载基准明细失败");
    } finally {
      setLoadingBenchmarkDetailId(null);
    }
  }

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

                {/* Current Question Callout */}
                {runInProgress && activeEvalRun.current_question ? (
                  <div className="rounded-lg border border-[#cbe5de] bg-[#f6faf8] px-3 py-2 text-xs text-[#162422]">
                    <span className="font-medium text-[#187a6e]">
                      正在评测 [{activeEvalRun.current_item_id ?? "-"}]：
                    </span>
                    <span>{activeEvalRun.current_question}</span>
                  </div>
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

                {/* Incremental Per-Item Result Table */}
                {itemResults.length === 0 ? (
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-3 text-xs text-[#5b6e6a]">
                    {runInProgress
                      ? "正在等待首题评测结果返回…"
                      : "该次评测暂无逐题明细记录。"}
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[820px] border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#dfeae6] text-[#5b6e6a]">
                          <th className="py-2 pr-2 font-medium">题号</th>
                          <th className="px-2 py-2 font-medium">问题</th>
                          <th className="px-2 py-2 font-medium">状态</th>
                          <th className="px-2 py-2 text-center font-medium">召回</th>
                          <th className="px-2 py-2 text-right font-medium">得分</th>
                          <th className="px-2 py-2 text-right font-medium">耗时</th>
                          <th className="px-2 py-2 text-right font-medium">Token</th>
                          <th className="py-2 pl-2 font-medium">回答预览</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#edf3f1]">
                        {itemResults.map((item, idx) => {
                          const statusMeta = getEvalItemStatusMeta(item);
                          const previewText = item.error
                            ? `错误：${item.error}`
                            : item.answer || "—";
                          return (
                            <tr
                              key={`${item.item_id}-${idx}`}
                              className="hover:bg-[#f6faf8]"
                            >
                              <td className="py-2 pr-2 font-mono text-[11px] text-[#5b6e6a]">
                                {item.item_id}
                              </td>
                              <td
                                className="max-w-[220px] truncate px-2 py-2 text-[#162422]"
                                title={item.question}
                              >
                                {item.question}
                              </td>
                              <td className="px-2 py-2">
                                <Badge
                                  className={statusMeta.className}
                                  title={item.error ?? undefined}
                                >
                                  {statusMeta.label}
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
                                {Math.round(item.scoring_coverage * 100)}%
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {formatMs(item.latency_ms)}
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums">
                                {Math.round(item.tokens)}
                              </td>
                              <td
                                className="max-w-[260px] truncate py-2 pl-2 text-[#5b6e6a]"
                                title={item.error ? item.error : item.answer}
                              >
                                {previewText}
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

                {benchInProgress && activeBenchmarkRun.current_question ? (
                  <div className="rounded-lg border border-[#cbe5de] bg-[#f6faf8] px-3 py-2 text-xs text-[#162422]">
                    <span className="font-medium text-[#187a6e]">
                      正在执行 [{activeBenchmarkRun.current_item_id ?? "-"}]：
                    </span>
                    <span>{activeBenchmarkRun.current_question}</span>
                  </div>
                ) : null}

                {isFailed && activeBenchmarkRun.error ? (
                  <div className="rounded-lg border border-[#c4363c]/30 bg-[#c4363c]/5 px-3 py-2 text-xs text-[#c4363c]">
                    {activeBenchmarkRun.error}
                  </div>
                ) : null}

                {benchCases.length === 0 ? (
                  <div className="rounded-lg border border-[#dfeae6] bg-[#f6faf8] px-3 py-3 text-xs text-[#5b6e6a]">
                    {benchInProgress
                      ? "正在等待首条基准用例结果返回…"
                      : "暂无逐题基准明细。"}
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[760px] border-collapse text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#dfeae6] text-[#5b6e6a]">
                          <th className="py-2 pr-2 font-medium">item_id</th>
                          <th className="px-2 py-2 font-medium">question</th>
                          <th className="px-2 py-2 text-right font-medium">retrieval_ms</th>
                          <th className="px-2 py-2 text-right font-medium">total_ms</th>
                          <th className="px-2 py-2 text-right font-medium">total_tokens</th>
                          <th className="px-2 py-2 text-center font-medium">recall_hit</th>
                          <th className="px-2 py-2 text-right font-medium">mrr</th>
                          <th className="py-2 pl-2 text-right font-medium">accuracy</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#edf3f1]">
                        {benchCases.map((item, idx) => (
                          <tr
                            key={item.id ?? `${item.item_id}-${idx}`}
                            className="hover:bg-[#f6faf8]"
                          >
                            <td className="py-2 pr-2 font-mono text-[11px] text-[#5b6e6a]">
                              {item.item_id}
                            </td>
                            <td
                              className="max-w-sm truncate px-2 py-2 text-[#162422]"
                              title={item.question}
                            >
                              {item.question}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {formatMs(item.retrieval_ms)}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {formatMs(item.total_ms)}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {Math.round(item.total_tokens)}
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
                              {formatPct(item.mrr)}
                            </td>
                            <td className="py-2 pl-2 text-right tabular-nums">
                              {formatPct(item.accuracy)}
                            </td>
                          </tr>
                        ))}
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

              {selectedBenchmarkDetail.cases.length === 0 ? (
                <div className="mt-3 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-4 text-xs text-[#5b6e6a]">
                  该运行暂无单题明细记录。
                </div>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[760px] border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-[#dfeae6] text-[#5b6e6a]">
                        <th className="py-2 pr-2 font-medium">item_id</th>
                        <th className="px-2 py-2 font-medium">question</th>
                        <th className="px-2 py-2 text-right font-medium">retrieval_ms</th>
                        <th className="px-2 py-2 text-right font-medium">total_ms</th>
                        <th className="px-2 py-2 text-right font-medium">total_tokens</th>
                        <th className="px-2 py-2 text-center font-medium">recall_hit</th>
                        <th className="px-2 py-2 text-right font-medium">mrr</th>
                        <th className="py-2 pl-2 text-right font-medium">accuracy</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#edf3f1]">
                      {selectedBenchmarkDetail.cases.map((item, idx) => (
                        <tr key={item.id ?? `${item.item_id}-${idx}`} className="hover:bg-[#f6faf8]">
                          <td className="py-2 pr-2 font-mono text-[11px] text-[#5b6e6a]">
                            {item.item_id}
                          </td>
                          <td className="max-w-sm px-2 py-2 text-[#162422]">{item.question}</td>
                          <td className="px-2 py-2 text-right tabular-nums">
                            {formatMs(item.retrieval_ms)}
                          </td>
                          <td className="px-2 py-2 text-right tabular-nums">
                            {formatMs(item.total_ms)}
                          </td>
                          <td className="px-2 py-2 text-right tabular-nums">
                            {Math.round(item.total_tokens)}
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
                            {formatPct(item.mrr)}
                          </td>
                          <td className="py-2 pl-2 text-right tabular-nums">
                            {formatPct(item.accuracy)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
