"use client";

import { Fragment, type FormEvent, useEffect, useRef, useState } from "react";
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
import {
  INITIAL_MODEL_FORM,
  type CatalogModel,
  type ChannelProbeState,
  type ModelCapability,
  type ModelChannel,
  type ModelFormState,
  resolveSelectedChannelId,
} from "@/lib/model-config";
import { cn } from "@/lib/utils";

const CAPABILITIES: ReadonlyArray<{ key: ModelCapability; label: string }> = [
  { key: "chat", label: "问答" },
  { key: "embedding", label: "向量" },
  { key: "rerank", label: "重排" },
];

type ModelCatalogCardProps = {
  channels: ModelChannel[];
  models: CatalogModel[];
  modelProbes: Record<string, ChannelProbeState>;
  busy: boolean;
  onToggleCapability: (model: CatalogModel, capability: ModelCapability, enabled: boolean) => void;
  onTestModel: (model: CatalogModel) => void;
  onDeleteModel: (model: CatalogModel) => void;
  onCreateModel: (payload: ModelFormState) => Promise<boolean>;
};

const FIELD_CLASS =
  "h-9 rounded-lg border-[#d7e5e0] bg-white text-sm text-[#162422] placeholder:text-[#8fa39f] focus-visible:border-[#187a6e] focus-visible:ring-[#187a6e]/20";

function ModelProbeBadge({ probe }: { probe?: ChannelProbeState }) {
  if (!probe || probe.status === "idle") return null;
  if (probe.status === "testing") {
    return (
      <Badge className="rounded-full border-[#dfeae6] bg-[#f2f7f5] px-2.5 py-0.5 text-xs font-medium text-[#526662]">
        测试中…
      </Badge>
    );
  }
  if (probe.status === "ok") {
    return (
      <Badge className="rounded-full border-[#c4e8d5] bg-[#eaf8f0] px-2.5 py-0.5 text-xs font-medium tabular-nums text-[#156944]">
        已连通 · {probe.latencyMs} ms
      </Badge>
    );
  }
  return (
    <Badge className="rounded-full border-[#f3ced0] bg-[#fdf1f1] px-2.5 py-0.5 text-xs font-medium text-[#b42c33]">
      失败
    </Badge>
  );
}

export function ModelCatalogCard({
  channels,
  models,
  modelProbes,
  busy,
  onToggleCapability,
  onTestModel,
  onDeleteModel,
  onCreateModel,
}: ModelCatalogCardProps) {
  const [form, setForm] = useState<ModelFormState>(INITIAL_MODEL_FORM);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const cancelDeleteRef = useRef<HTMLButtonElement | null>(null);
  const selectedChannelId = resolveSelectedChannelId(form.channel_id, channels);
  const hasAnyFormCapability = form.chat || form.embedding || form.rerank;

  useEffect(() => {
    if (confirmDeleteId) cancelDeleteRef.current?.focus();
  }, [confirmDeleteId]);

  useEffect(() => {
    if (form.channel_id !== selectedChannelId) {
      setForm(current => ({ ...current, channel_id: selectedChannelId }));
    }
  }, [form.channel_id, selectedChannelId]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!selectedChannelId || !form.model_id.trim() || !hasAnyFormCapability) return;
    const created = await onCreateModel({ ...form, channel_id: selectedChannelId });
    if (created) {
      setForm({ ...INITIAL_MODEL_FORM, channel_id: selectedChannelId });
    }
  }

  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <h2 className="text-[15px] font-semibold text-[#162422]">模型目录</h2>
          <span className="inline-flex items-center rounded-full border border-[#dfeae6] bg-[#f4f8f6] px-2 py-0.5 text-xs font-medium tabular-nums text-[#5b6e6a]">
            {models.length}
          </span>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-[#dfeae6] bg-white">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[820px] text-left text-sm">
            <thead className="border-b border-[#e5eeeb] text-xs font-normal text-[#60736f]">
              <tr>
                <th className="px-4 py-2.5 font-normal">模型 ID</th>
                <th className="px-4 py-2.5 font-normal">显示名</th>
                <th className="px-4 py-2.5 font-normal">渠道</th>
                <th className="px-4 py-2.5 font-normal">用途</th>
                <th className="px-4 py-2.5 text-right font-normal">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#edf3f1]">
              {models.map(model => {
                const probe = modelProbes[model.id];
                return (
                  <Fragment key={model.id}>
                    <tr className="transition-colors hover:bg-[#f8fbfa]">
                      <td className="px-4 py-3.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-medium text-[#162422]">
                            {model.model_id}
                          </span>
                          <ModelProbeBadge probe={probe} />
                        </div>
                      </td>
                      <td className="px-4 py-3.5 text-[#162422]">
                        {model.display_name || <span className="text-[#8fa39f]">—</span>}
                      </td>
                      <td className="px-4 py-3.5 text-[#5b6e6a]">{model.channel_name}</td>
                      <td className="px-4 py-3.5">
                        <div className="flex flex-wrap gap-2">
                          {CAPABILITIES.map(({ key, label }) => {
                            const active = model[key];
                            const enabledCount = [model.chat, model.embedding, model.rerank].filter(
                              Boolean,
                            ).length;
                            const isLastEnabled = active && enabledCount <= 1;
                            return (
                              <label
                                key={key}
                                title={isLastEnabled ? "至少保留一项用途" : undefined}
                                className={cn(
                                  "inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors",
                                  active
                                    ? "border-[#b9ddd4] bg-[#e6f4f1] font-medium text-[#135c53]"
                                    : "border-[#e2ece9] bg-white text-[#60736f] hover:border-[#c7dcd6] hover:text-[#162422]",
                                  (busy || isLastEnabled) && "cursor-not-allowed opacity-60",
                                )}
                              >
                                <input
                                  type="checkbox"
                                  className="h-3.5 w-3.5 accent-[#187a6e]"
                                  checked={active}
                                  disabled={busy || isLastEnabled}
                                  onChange={event => {
                                    if (!event.target.checked && isLastEnabled) return;
                                    onToggleCapability(model, key, event.target.checked);
                                  }}
                                />
                                {label}
                              </label>
                            );
                          })}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 text-right">
                        {confirmDeleteId === model.id ? (
                          <div
                            className="inline-flex items-center justify-end gap-1.5"
                            onKeyDown={event => {
                              if (event.key === "Escape") setConfirmDeleteId(null);
                            }}
                          >
                            <span className="text-xs font-medium text-[#b42c33]">确认删除？</span>
                            <Button
                              variant="ghost"
                              className="h-7 rounded-md bg-[#c4363c] px-2 text-xs font-medium text-white hover:bg-[#a92a30] hover:text-white"
                              disabled={busy}
                              onClick={() => {
                                setConfirmDeleteId(null);
                                onDeleteModel(model);
                              }}
                            >
                              确认删除
                            </Button>
                            <Button
                              ref={cancelDeleteRef}
                              variant="ghost"
                              className="h-7 rounded-md px-2 text-xs font-normal text-[#465b57] hover:bg-[#edf5f2] hover:text-[#162422]"
                              disabled={busy}
                              onClick={() => setConfirmDeleteId(null)}
                            >
                              取消
                            </Button>
                          </div>
                        ) : (
                          <div className="flex justify-end gap-0.5">
                            <Button
                              variant="ghost"
                              className="h-7 rounded-md px-2 text-xs font-normal text-[#465b57] hover:bg-[#edf5f2] hover:text-[#162422]"
                              disabled={busy || probe?.status === "testing"}
                              onClick={() => onTestModel(model)}
                            >
                              测试
                            </Button>
                            <Button
                              variant="ghost"
                              className="h-7 rounded-md px-2 text-xs font-normal text-[#5b6e6a] hover:bg-[#fdf1f1] hover:text-[#b42c33]"
                              disabled={busy}
                              onClick={() => setConfirmDeleteId(model.id)}
                            >
                              删除
                            </Button>
                          </div>
                        )}
                      </td>
                    </tr>

                    {probe?.status === "error" && (
                      <tr className="bg-[#fdf6f6]">
                        <td colSpan={5} className="px-4 py-2.5 text-xs text-[#9c252b]">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-medium">测试失败</span>
                            {probe.statusCode && (
                              <Badge className="rounded-full border-[#f3ced0] bg-white px-2 py-0.5 text-[11px] tabular-nums text-[#b42c33]">
                                HTTP {probe.statusCode}
                              </Badge>
                            )}
                            {probe.endpoint && (
                              <span className="font-mono text-[#b42c33]">{probe.endpoint}</span>
                            )}
                            <span className="text-[#9c252b]/90">{probe.detail}</span>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
              {!models.length && (
                <tr>
                  <td colSpan={5} className="px-4 py-10 text-center text-sm text-[#5b6e6a]">
                    模型目录为空。点击渠道的「测试连通性」或「同步模型」自动发现，或在下面手动添加。
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <form
          onSubmit={event => void handleSubmit(event)}
          className="space-y-3 border-t border-[#e5eeeb] bg-[#f6faf8] p-4"
        >
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[1.1fr,1.4fr,1.1fr,auto]">
            <Select
              value={selectedChannelId}
              disabled={!channels.length}
              onValueChange={next => setForm(current => ({ ...current, channel_id: next }))}
            >
              <SelectTrigger aria-label="所属渠道">
                <SelectValue placeholder="暂无渠道" />
              </SelectTrigger>
              <SelectContent>
                {channels.map(channel => (
                  <SelectItem key={channel.id} value={channel.id}>
                    {channel.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Input
              value={form.model_id}
              aria-label="模型 ID"
              onChange={event => setForm(current => ({ ...current, model_id: event.target.value }))}
              placeholder="模型 ID，例如 qwen3:4b、bge-m3 或 deepseek-chat"
              className={cn(FIELD_CLASS, "font-mono text-xs")}
            />
            <Input
              value={form.display_name}
              aria-label="显示名"
              onChange={event =>
                setForm(current => ({ ...current, display_name: event.target.value }))
              }
              placeholder="显示名（可选）"
              className={FIELD_CLASS}
            />
            <Button
              type="submit"
              className="h-9 rounded-lg bg-[#187a6e] px-4 text-sm font-medium text-white hover:bg-[#13665c] focus-visible:ring-[#187a6e]/30"
              disabled={busy || !selectedChannelId || !form.model_id.trim() || !hasAnyFormCapability}
            >
              添加模型
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-4 text-xs text-[#526662]">
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                className="h-3.5 w-3.5 accent-[#187a6e]"
                checked={form.chat}
                onChange={event => setForm(current => ({ ...current, chat: event.target.checked }))}
              />
              问答
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                className="h-3.5 w-3.5 accent-[#187a6e]"
                checked={form.embedding}
                onChange={event =>
                  setForm(current => ({ ...current, embedding: event.target.checked }))
                }
              />
              同时作为向量模型
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5">
              <input
                type="checkbox"
                className="h-3.5 w-3.5 accent-[#187a6e]"
                checked={form.rerank}
                onChange={event =>
                  setForm(current => ({ ...current, rerank: event.target.checked }))
                }
              />
              同时作为重排模型
            </label>
            {!hasAnyFormCapability && (
              <span className="text-[#b42c33]">请至少选择一项模型用途</span>
            )}
          </div>
        </form>
      </div>
    </section>
  );
}
