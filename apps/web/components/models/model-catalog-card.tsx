"use client";

import { Fragment, type FormEvent, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  INITIAL_MODEL_FORM,
  type CatalogModel,
  type ChannelProbeState,
  type ModelCapability,
  type ModelChannel,
  type ModelFormState,
  resolveSelectedChannelId,
} from "@/lib/model-config";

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

function ModelProbeBadge({ probe }: { probe?: ChannelProbeState }) {
  if (!probe || probe.status === "idle") return null;
  if (probe.status === "testing") {
    return <Badge className="border-zinc-200 bg-zinc-100 text-zinc-600">测试中…</Badge>;
  }
  if (probe.status === "ok") {
    return (
      <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">
        已连通 · {probe.latencyMs} ms
      </Badge>
    );
  }
  return <Badge className="border-rose-200 bg-rose-50 text-rose-700">失败</Badge>;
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
  const selectedChannelId = resolveSelectedChannelId(form.channel_id, channels);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!selectedChannelId || !form.model_id.trim()) return;
    const created = await onCreateModel({ ...form, channel_id: selectedChannelId });
    if (created) {
      setForm({ ...INITIAL_MODEL_FORM, channel_id: selectedChannelId });
    }
  }

  return (
    <Card className="mt-6 overflow-hidden">
      <div className="border-b px-5 py-4 text-sm font-medium">
        模型目录 <span className="text-zinc-500">{models.length}</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[820px] text-left text-sm">
          <thead className="bg-zinc-50 text-xs text-zinc-500">
            <tr>
              <th className="px-5 py-3">模型 ID</th>
              <th className="px-5 py-3">显示名</th>
              <th className="px-5 py-3">渠道</th>
              <th className="px-5 py-3">用途</th>
              <th className="px-5 py-3" />
            </tr>
          </thead>
          <tbody>
            {models.map(model => {
              const probe = modelProbes[model.id];
              return (
                <Fragment key={model.id}>
                  <tr className="border-t">
                    <td className="px-5 py-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs">{model.model_id}</span>
                        <ModelProbeBadge probe={probe} />
                      </div>
                    </td>
                    <td className="px-5 py-3">
                      {model.display_name || <span className="text-zinc-400">—</span>}
                    </td>
                    <td className="px-5 py-3 text-zinc-500">{model.channel_name}</td>
                    <td className="px-5 py-3">
                      <div className="flex gap-3 text-xs">
                        {CAPABILITIES.map(({ key, label }) => (
                          <label key={key} className="flex cursor-pointer items-center gap-1">
                            <input
                              type="checkbox"
                              checked={model[key]}
                              disabled={busy}
                              onChange={event => onToggleCapability(model, key, event.target.checked)}
                            />
                            {label}
                          </label>
                        ))}
                      </div>
                    </td>
                    <td className="px-5 py-3 text-right">
                      <div className="flex justify-end gap-1">
                        <Button
                          variant="ghost"
                          disabled={busy || probe?.status === "testing"}
                          onClick={() => onTestModel(model)}
                        >
                          测试
                        </Button>
                        <Button variant="ghost" disabled={busy} onClick={() => onDeleteModel(model)}>
                          删除
                        </Button>
                      </div>
                    </td>
                  </tr>

                  {probe?.status === "error" && (
                    <tr className="border-t bg-rose-50/50">
                      <td colSpan={5} className="px-5 py-2.5 text-xs text-rose-800">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">测试失败</span>
                          {probe.statusCode && (
                            <Badge className="border-rose-200 bg-white text-rose-700">
                              HTTP {probe.statusCode}
                            </Badge>
                          )}
                          {probe.endpoint && (
                            <span className="font-mono text-rose-600">{probe.endpoint}</span>
                          )}
                          <span>{probe.detail}</span>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
            {!models.length && (
              <tr>
                <td colSpan={5} className="px-5 py-8 text-center text-sm text-zinc-500">
                  模型目录为空。点击渠道的「测试连通性」或「同步模型」自动发现，或在下面手动添加。
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <form
        onSubmit={event => void handleSubmit(event)}
        className="grid gap-3 border-t bg-zinc-50/60 p-4 md:grid-cols-[1.3fr,1.3fr,1fr,auto,auto]"
      >
        <select
          value={selectedChannelId}
          onChange={event => setForm(current => ({ ...current, channel_id: event.target.value }))}
          className="rounded-md border bg-white px-2 py-2 text-sm"
          aria-label="所属渠道"
        >
          {channels.map(channel => (
            <option key={channel.id} value={channel.id}>
              {channel.name}
            </option>
          ))}
        </select>
        <Input
          value={form.model_id}
          onChange={event => setForm(current => ({ ...current, model_id: event.target.value }))}
          placeholder="模型 ID，例如 qwen3:4b、bge-m3 或 deepseek-chat"
        />
        <Input
          value={form.display_name}
          onChange={event => setForm(current => ({ ...current, display_name: event.target.value }))}
          placeholder="显示名（可选）"
        />
        <label className="flex items-center gap-1 text-sm">
          <input
            type="checkbox"
            checked={form.chat}
            onChange={event => setForm(current => ({ ...current, chat: event.target.checked }))}
          />
          问答
        </label>
        <Button type="submit" disabled={busy || !selectedChannelId || !form.model_id.trim()}>
          添加模型
        </Button>
      </form>

      <div className="flex flex-wrap gap-3 border-t px-4 py-3 text-xs text-zinc-500">
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={form.embedding}
            onChange={event => setForm(current => ({ ...current, embedding: event.target.checked }))}
          />
          同时作为向量模型
        </label>
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={form.rerank}
            onChange={event => setForm(current => ({ ...current, rerank: event.target.checked }))}
          />
          同时作为重排模型
        </label>
      </div>
    </Card>
  );
}
