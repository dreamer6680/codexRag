"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton, TopProgressBar } from "@/components/ui/skeleton";
import {
  convertGapToEval,
  getEvalDataset,
  listEvalDatasets,
  listEvalRuns,
  listInspectionGaps,
  reviewEvalItem,
  runEvaluation,
  runInspectionScan,
  seedSandbox,
  type EvalDatasetDetail,
  type EvalDatasetSummary,
  type EvalRunRecord,
  type InspectionGap,
  type InspectionRootCause,
} from "@/lib/platform-api";
import { cn } from "@/lib/utils";

type EvalTab = "datasets" | "runs" | "inspection";
type EvalExecutionMode = "simulated" | "live";

const LIVE_SAMPLE_LIMIT = 5;

function getLeakCount(run: EvalRunRecord): number {
  return run.security_leak_count ?? run.leak_count ?? 0;
}

function isSafetyGatePassed(run: EvalRunRecord): boolean {
  const passed = run.security_gate_passed ?? run.safety_gate_passed ?? true;
  return passed && getLeakCount(run) === 0;
}

function findPipelineVsAgentComparison(runs: EvalRunRecord[]): {
  datasetId: string;
  datasetName: string;
  pipeline: EvalRunRecord;
  agent: EvalRunRecord;
} | null {
  const byDataset = new Map<string, { pipeline?: EvalRunRecord; agent?: EvalRunRecord }>();
  for (const run of runs) {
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
  const [gaps, setGaps] = React.useState<InspectionGap[]>([]);

  const [seeding, setSeeding] = React.useState(false);
  const [scanning, setScanning] = React.useState(false);
  const [runningEvalKey, setRunningEvalKey] = React.useState<string | null>(null);
  const [convertingGapId, setConvertingGapId] = React.useState<string | null>(null);

  const loadAll = React.useCallback(async () => {
    if (hasLoadedRef.current) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const [datasetList, runList, gapList] = await Promise.all([
        listEvalDatasets({ tenantId }),
        listEvalRuns({ tenantId }),
        listInspectionGaps({ tenantId }),
      ]);
      setDatasets(datasetList);
      setRuns(runList);
      setGaps(gapList);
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
            }
          : {
              dataset_id: datasetId,
              mode,
              execution_mode: "simulated" as const,
            };
      const created = await runEvaluation(payload, { tenantId });
      setRuns((prev) => [created, ...prev]);
      setActiveTab("runs");
    } catch (err) {
      setError(err instanceof Error ? err.message : "运行评测失败");
    } finally {
      setRunningEvalKey(null);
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

  return (
    <div className="relative space-y-4 rounded-2xl bg-[#f2f7f5] p-5 text-[#162422]">
      <TopProgressBar
        active={refreshing || seeding || scanning || runningEvalKey !== null}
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
                  const pAcc = Math.round(comparison.pipeline.accuracy_score * 100);
                  const aAcc = Math.round(comparison.agent.accuracy_score * 100);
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
              return (
                <div
                  key={run.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
                >
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold">
                        {run.dataset_name ?? run.dataset_id}
                      </span>
                      <Badge className="uppercase">{run.mode}</Badge>
                      <Badge variant={isLive ? "accent" : "default"}>
                        {isLive ? "真实 LLM" : "规则仿真"}
                      </Badge>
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
                    <div className="mt-1.5 flex flex-wrap gap-4 text-xs text-[#5b6e6a]">
                      <span>准确率：{Math.round(run.accuracy_score * 100)}%</span>
                      {typeof run.citation_precision === "number" ? (
                        <span>引用精确率：{Math.round(run.citation_precision * 100)}%</span>
                      ) : null}
                      {typeof run.avg_latency_ms === "number" ? (
                        <span>平均耗时：{run.avg_latency_ms}ms</span>
                      ) : null}
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>
      ) : (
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
      )}
    </div>
  );
}
