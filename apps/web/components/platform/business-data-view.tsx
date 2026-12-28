"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton, TopProgressBar } from "@/components/ui/skeleton";
import {
  commitSamplePreview,
  createBusinessRow,
  deleteBusinessRow,
  generateSamplePreview,
  listBusinessRows,
  listBusinessSchemas,
  type BusinessEntityKey,
  type BusinessEntitySchema,
  type BusinessRow,
  type SamplePreviewResult,
} from "@/lib/platform-api";
import { cn } from "@/lib/utils";

const ENTITY_TABS: Array<{ key: BusinessEntityKey; label: string }> = [
  { key: "products", label: "商品" },
  { key: "customers", label: "客户" },
  { key: "orders", label: "订单" },
  { key: "inventory", label: "库存" },
  { key: "shipments", label: "物流单" },
  { key: "after_sales", label: "售后工单" },
  { key: "promotions", label: "促销活动" },
  { key: "reviews", label: "商品评价" },
  { key: "service_tickets", label: "协作工单" },
];

function statusToneClass(value: string): string {
  const normalized = value.toLowerCase();
  if (
    normalized.includes("active") ||
    normalized.includes("paid") ||
    normalized.includes("completed") ||
    normalized.includes("delivered") ||
    normalized.includes("approved") ||
    normalized.includes("正常") ||
    normalized.includes("已完成")
  ) {
    return "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]";
  }
  if (
    normalized.includes("pending") ||
    normalized.includes("processing") ||
    normalized.includes("warning") ||
    normalized.includes("待")
  ) {
    return "border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]";
  }
  if (
    normalized.includes("cancel") ||
    normalized.includes("refund") ||
    normalized.includes("reject") ||
    normalized.includes("error") ||
    normalized.includes("异常") ||
    normalized.includes("取消")
  ) {
    return "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]";
  }
  return "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a]";
}

export interface BusinessDataViewProps {
  tenantId: string;
}

export function BusinessDataView({ tenantId }: BusinessDataViewProps) {
  const [schemas, setSchemas] = React.useState<BusinessEntitySchema[]>([]);
  const [activeEntity, setActiveEntity] = React.useState<BusinessEntityKey>("products");
  const [rows, setRows] = React.useState<BusinessRow[]>([]);
  const [searchQuery, setSearchQuery] = React.useState("");
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const hasLoadedRef = React.useRef(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);

  // Inline delete confirmation
  const [confirmDeleteId, setConfirmDeleteId] = React.useState<string | null>(null);

  // Manual create form
  const [showCreateForm, setShowCreateForm] = React.useState(false);
  const [draftValues, setDraftValues] = React.useState<Record<string, string>>({});
  const [creating, setCreating] = React.useState(false);

  // AI sample preview panel
  const [sampleCount, setSampleCount] = React.useState(5);
  const [samplePrompt, setSamplePrompt] = React.useState("");
  const [generatingPreview, setGeneratingPreview] = React.useState(false);
  const [previewResult, setPreviewResult] = React.useState<SamplePreviewResult | null>(null);
  const [committingPreview, setCommittingPreview] = React.useState(false);

  const activeSchema = React.useMemo(
    () => schemas.find((item) => item.entity === activeEntity) ?? null,
    [schemas, activeEntity],
  );

  const loadSchemas = React.useCallback(async () => {
    try {
      const list = await listBusinessSchemas({ tenantId });
      setSchemas(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载业务表结构失败");
    }
  }, [tenantId]);

  const loadRows = React.useCallback(
    async (entity: BusinessEntityKey, q?: string) => {
      if (hasLoadedRef.current) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const result = await listBusinessRows(entity, { q: q?.trim() || undefined }, { tenantId });
        setRows(result.rows ?? []);
        hasLoadedRef.current = true;
      } catch (err) {
        setError(err instanceof Error ? err.message : "加载业务数据失败");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [tenantId],
  );

  React.useEffect(() => {
    void loadSchemas();
  }, [loadSchemas]);

  React.useEffect(() => {
    setPreviewResult(null);
    setConfirmDeleteId(null);
    setDraftValues({});
    void loadRows(activeEntity, searchQuery);
  }, [activeEntity, loadRows]); // eslint-disable-line react-hooks/exhaustive-deps

  function handleSearchSubmit(event: React.FormEvent) {
    event.preventDefault();
    void loadRows(activeEntity, searchQuery);
  }

  async function handleCreateRow(event: React.FormEvent) {
    event.preventDefault();
    if (!activeSchema) return;
    setCreating(true);
    setError(null);
    try {
      const payload: Record<string, unknown> = {};
      for (const field of activeSchema.fields) {
        const raw = draftValues[field.name];
        if (raw === undefined || raw === "") continue;
        if (field.type === "number") {
          payload[field.name] = Number(raw);
        } else if (field.type === "boolean") {
          payload[field.name] = raw === "true";
        } else {
          payload[field.name] = raw;
        }
      }
      const created = await createBusinessRow(activeEntity, payload, { tenantId });
      setRows((prev) => [created, ...prev]);
      setDraftValues({});
      setShowCreateForm(false);
      setNotice("已新增一条业务记录");
    } catch (err) {
      setError(err instanceof Error ? err.message : "新增记录失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleDeleteRow(rowId: string) {
    setError(null);
    try {
      await deleteBusinessRow(activeEntity, rowId, { tenantId });
      setRows((prev) => prev.filter((item) => item.id !== rowId));
      setConfirmDeleteId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除记录失败");
    }
  }

  async function handleGeneratePreview() {
    setGeneratingPreview(true);
    setError(null);
    setNotice(null);
    try {
      const count = Math.max(1, Math.min(50, Number(sampleCount) || 5));
      const result = await generateSamplePreview(
        activeEntity,
        { count, prompt: samplePrompt.trim() || undefined },
        { tenantId },
      );
      setPreviewResult(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "AI 造数预览失败");
    } finally {
      setGeneratingPreview(false);
    }
  }

  async function handleCommitPreview() {
    if (!previewResult) return;
    const validRows = previewResult.rows
      .filter((item) => !item.errors || item.errors.length === 0)
      .map((item) => item.row);
    if (validRows.length === 0) return;

    setCommittingPreview(true);
    setError(null);
    try {
      const result = await commitSamplePreview(activeEntity, { rows: validRows }, { tenantId });
      setPreviewResult(null);
      setNotice(`已批量写入 ${result.inserted} 条数据`);
      await loadRows(activeEntity, searchQuery);
    } catch (err) {
      setError(err instanceof Error ? err.message : "批量写入失败");
    } finally {
      setCommittingPreview(false);
    }
  }

  const displayFields = activeSchema?.fields ?? [];
  const skeletonColCount = Math.max(displayFields.length, 4);

  return (
    <div className="relative space-y-4 rounded-2xl bg-[#f2f7f5] p-5 text-[#162422]">
      <TopProgressBar active={refreshing} />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">业务数据中心</h2>
          <p className="text-xs text-[#5b6e6a]">
            9 大核心业务实体动态 Schema 管理、敏感字段脱敏与 AI 仿真造数
          </p>
        </div>
        <Button type="button" onClick={() => setShowCreateForm((prev) => !prev)}>
          {showCreateForm ? "收起新增表单" : "手动新增记录"}
        </Button>
      </div>

      {/* 9 Entity Tabs */}
      <div className="flex flex-wrap gap-1.5 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-1.5">
        {ENTITY_TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveEntity(tab.key)}
            className={cn(
              "rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
              activeEntity === tab.key
                ? "bg-[#187a6e] text-white"
                : "text-[#5b6e6a] hover:bg-[#f2f7f5] hover:text-[#162422]",
            )}
          >
            {tab.label}
          </button>
        ))}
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

      {/* Search bar */}
      <form
        onSubmit={handleSearchSubmit}
        className="flex flex-wrap items-center gap-2 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-3"
      >
        <input
          type="search"
          aria-label="搜索业务记录"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="输入关键词筛选当前实体数据..."
          className="h-9 flex-1 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
        />
        <Button type="submit" variant="outline">
          搜索
        </Button>
      </form>

      {/* Manual create form */}
      {showCreateForm && activeSchema ? (
        <form
          onSubmit={handleCreateRow}
          className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
        >
          <h3 className="text-sm font-semibold">新增 {activeSchema.label} 记录</h3>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {activeSchema.fields.map((field) => (
              <div key={field.name}>
                <label className="block text-xs text-[#5b6e6a]">
                  {field.label}
                  {field.required ? <span className="text-[#c4363c]"> *</span> : null}
                </label>
                <input
                  type={field.type === "number" ? "number" : "text"}
                  required={field.required}
                  value={draftValues[field.name] ?? ""}
                  onChange={(e) =>
                    setDraftValues((prev) => ({ ...prev, [field.name]: e.target.value }))
                  }
                  className="mt-1 h-9 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
                />
              </div>
            ))}
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={() => setShowCreateForm(false)}>
              取消
            </Button>
            <Button type="submit" disabled={creating}>
              {creating ? "提交中..." : "保存记录"}
            </Button>
          </div>
        </form>
      ) : null}

      {/* AI Sample Preview Panel */}
      <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <h3 className="text-sm font-semibold text-[#162422]">AI 造数预览面板</h3>
            <p className="text-xs text-[#5b6e6a]">
              按当前 Schema 生成仿真测试数据并校验字段约束
            </p>
          </div>
          <div className="flex flex-1 flex-wrap items-center justify-end gap-2">
            <label htmlFor="ai-sample-count" className="text-xs text-[#5b6e6a]">
              数量 (1-50)
            </label>
            <input
              id="ai-sample-count"
              type="number"
              min={1}
              max={50}
              value={sampleCount}
              onChange={(e) => setSampleCount(Number(e.target.value))}
              className="h-9 w-20 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-2.5 text-sm"
            />
            <input
              type="text"
              aria-label="造数提示词"
              value={samplePrompt}
              onChange={(e) => setSamplePrompt(e.target.value)}
              placeholder="可选：指定业务场景提示词"
              className="h-9 min-w-[200px] flex-1 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
            />
            <Button
              type="button"
              variant="outline"
              disabled={generatingPreview}
              onClick={() => void handleGeneratePreview()}
            >
              {generatingPreview ? "生成中..." : "生成预览"}
            </Button>
          </div>
        </div>

        {previewResult ? (
          <div className="mt-4 space-y-3 rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs">
                <Badge className="border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]">
                  通过校验：{previewResult.valid_count}
                </Badge>
                {previewResult.invalid_count > 0 ? (
                  <Badge className="border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]">
                    校验异常：{previewResult.invalid_count}
                  </Badge>
                ) : null}
              </div>
              <Button
                type="button"
                disabled={committingPreview || previewResult.valid_count === 0}
                onClick={() => void handleCommitPreview()}
              >
                {committingPreview ? "写入中..." : "确认批量写入"}
              </Button>
            </div>
            <div className="max-h-56 space-y-1.5 overflow-auto">
              {previewResult.rows.map((item, idx) => (
                <div
                  key={idx}
                  className={cn(
                    "rounded-lg border px-3 py-2 text-xs",
                    item.errors && item.errors.length > 0
                      ? "border-[#c4363c]/30 bg-[#c4363c]/5"
                      : "border-[#dfeae6] bg-[#ffffff]",
                  )}
                >
                  <div className="font-mono text-[11px] text-[#162422]">
                    {JSON.stringify(item.row)}
                  </div>
                  {item.errors && item.errors.length > 0 ? (
                    <div className="mt-1 text-[#c4363c]">
                      校验错误：{item.errors.join("；")}
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </div>

      {/* Data Table */}
      <div
        className={cn(
          "overflow-x-auto rounded-xl border border-[#dfeae6] bg-[#ffffff]",
          refreshing && "pointer-events-none opacity-60 transition-opacity",
        )}
      >
        {loading ? (
          <div
            role="status"
            aria-label="正在加载业务数据"
            className="w-full"
          >
            <div className="flex items-center gap-4 border-b border-[#dfeae6] bg-[#f6faf8] px-3.5 py-2.5">
              {Array.from({ length: skeletonColCount }).map((_, idx) => (
                <Skeleton key={idx} className="h-3.5 flex-1" />
              ))}
              <Skeleton className="h-3.5 w-12 shrink-0" />
            </div>
            <div className="divide-y divide-[#dfeae6]">
              {Array.from({ length: 6 }).map((_, rowIdx) => (
                <div key={rowIdx} className="flex items-center gap-4 px-3.5 py-3">
                  {Array.from({ length: skeletonColCount }).map((__, colIdx) => (
                    <Skeleton key={colIdx} className="h-4 flex-1" />
                  ))}
                  <Skeleton className="h-7 w-12 shrink-0" />
                </div>
              ))}
            </div>
          </div>
        ) : rows.length === 0 ? (
          <div className="p-6 text-sm text-[#5b6e6a]">当前实体暂无数据记录。</div>
        ) : (
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-[#dfeae6] bg-[#f6faf8] text-xs text-[#5b6e6a]">
                {displayFields.map((field) => (
                  <th key={field.name} className="px-3.5 py-2.5 font-medium">
                    <span>{field.label}</span>
                    {field.sensitive ? (
                      <Badge className="ml-1.5 border-[#9a5b13]/30 bg-[#9a5b13]/10 px-1.5 py-0 text-[10px] text-[#9a5b13]">
                        已脱敏
                      </Badge>
                    ) : null}
                  </th>
                ))}
                <th className="shrink-0 whitespace-nowrap px-3.5 py-2.5 text-right font-medium">
                  操作
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#dfeae6]">
              {rows.map((row) => (
                <tr key={row.id} className="hover:bg-[#f6faf8]/60">
                  {displayFields.map((field) => {
                    const value = row[field.name];
                    const strVal =
                      value === null || value === undefined ? "-" : String(value);
                    const isStatus = field.name.includes("status");
                    return (
                      <td key={field.name} className="px-3.5 py-2.5 text-xs text-[#162422]">
                        {isStatus && strVal !== "-" ? (
                          <Badge className={statusToneClass(strVal)}>{strVal}</Badge>
                        ) : (
                          <div className="max-w-[220px] truncate" title={strVal}>
                            {strVal}
                          </div>
                        )}
                      </td>
                    );
                  })}
                  <td className="shrink-0 whitespace-nowrap px-3.5 py-2.5 text-right">
                    {confirmDeleteId === row.id ? (
                      <div className="inline-flex items-center gap-1.5">
                        <Button
                          type="button"
                          variant="outline"
                          className="h-7 border-[#c4363c]/40 px-2 text-xs text-[#c4363c]"
                          onClick={() => void handleDeleteRow(row.id)}
                        >
                          确认删除
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          className="h-7 px-2 text-xs"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          取消
                        </Button>
                      </div>
                    ) : (
                      <Button
                        type="button"
                        variant="ghost"
                        className="h-7 px-2 text-xs text-[#c4363c]"
                        onClick={() => setConfirmDeleteId(row.id)}
                      >
                        删除
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
