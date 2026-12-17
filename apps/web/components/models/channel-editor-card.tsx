"use client";

import { type FormEvent, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  CHANNEL_PRESETS,
  IDLE_PROBE,
  INITIAL_CHANNEL_FORM,
  type ChannelFormState,
  type ChannelPreset,
  type ChannelProbeState,
  type ChannelProvider,
  type ModelChannel,
  formatModelSize,
} from "@/lib/model-config";

export type ChannelDraftPayload = {
  name: string;
  provider: ChannelProvider;
  base_url: string;
  api_key: string;
};

export type ChannelTestPayload = {
  provider: ChannelProvider;
  base_url: string;
  api_key: string;
  channel_id: string | null;
  model_id?: string;
};

type ChannelEditorCardProps = {
  editingChannel: ModelChannel | null;
  busy: boolean;
  onCancelEdit: () => void;
  onTest: (label: string, payload: ChannelTestPayload) => Promise<ChannelProbeState>;
  onSave: (payload: ChannelDraftPayload, editingChannelId: string | null) => Promise<boolean>;
};

function initialFormFor(channel: ModelChannel | null): ChannelFormState {
  if (!channel) return INITIAL_CHANNEL_FORM;
  return {
    name: channel.name,
    provider: channel.provider,
    base_url: channel.base_url,
    api_key: "",
    test_model_id: "",
  };
}

export function ChannelEditorCard({
  editingChannel,
  busy,
  onCancelEdit,
  onTest,
  onSave,
}: ChannelEditorCardProps) {
  const [form, setForm] = useState<ChannelFormState>(() => initialFormFor(editingChannel));
  const [selectedPresetId, setSelectedPresetId] = useState<ChannelPreset["id"]>("ollama");
  const [draftProbe, setDraftProbe] = useState<ChannelProbeState>(IDLE_PROBE);

  function updateForm(patch: Partial<ChannelFormState>) {
    setForm(current => ({ ...current, ...patch }));
    setDraftProbe(IDLE_PROBE);
  }

  function applyPreset(preset: ChannelPreset) {
    setSelectedPresetId(preset.id);
    setForm(current => ({
      name: editingChannel ? current.name || preset.name : preset.name,
      provider: preset.provider,
      base_url: preset.base_url,
      api_key: editingChannel ? current.api_key : "",
      test_model_id: "",
    }));
    setDraftProbe(IDLE_PROBE);
  }

  async function handleTest() {
    const baseUrl = form.base_url.trim();
    if (!baseUrl) return;
    const testModelId = form.test_model_id?.trim() || "";
    const payload: ChannelTestPayload = {
      provider: form.provider,
      base_url: baseUrl,
      api_key: form.api_key,
      channel_id: editingChannel?.id ?? null,
      ...(testModelId ? { model_id: testModelId } : {}),
    };
    setDraftProbe({ status: "testing" });
    setDraftProbe(await onTest(form.name.trim() || baseUrl, payload));
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const name = form.name.trim();
    const baseUrl = form.base_url.trim();
    if (!name || !baseUrl) return;
    const saved = await onSave(
      { name, provider: form.provider, base_url: baseUrl, api_key: form.api_key },
      editingChannel?.id ?? null,
    );
    if (saved && !editingChannel) {
      setForm(INITIAL_CHANNEL_FORM);
      setSelectedPresetId("ollama");
      setDraftProbe(IDLE_PROBE);
    }
  }

  const activePreset = CHANNEL_PRESETS.find(preset => preset.id === selectedPresetId);
  const apiKeyPlaceholder = editingChannel
    ? "留空则保留已保存的密钥"
    : activePreset && activePreset.provider === form.provider
      ? activePreset.apiKeyPlaceholder
      : form.provider === "ollama"
        ? "本地 Ollama 通常无需填写"
        : "API Key（可选，本地兼容网关可留空）";

  return (
    <Card className="mt-6 bg-zinc-50/60 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-zinc-500">快速预设</span>
          {CHANNEL_PRESETS.map(preset => (
            <Button
              key={preset.id}
              type="button"
              variant={!editingChannel && selectedPresetId === preset.id ? "default" : "outline"}
              className="h-7 px-2.5 text-xs"
              disabled={busy}
              onClick={() => applyPreset(preset)}
            >
              {preset.label}
            </Button>
          ))}
        </div>
        {editingChannel && (
          <div className="flex items-center gap-2 text-xs text-blue-700">
            <span>正在编辑渠道「{editingChannel.name}」</span>
            <Button type="button" variant="ghost" className="h-7 px-2 text-xs" onClick={onCancelEdit}>
              取消编辑
            </Button>
          </div>
        )}
      </div>

      <form onSubmit={event => void handleSubmit(event)} className="mt-3 space-y-3">
        <div className="grid gap-3 md:grid-cols-[1fr,1fr,1.6fr,1.4fr]">
          <Input
            value={form.name}
            onChange={event => updateForm({ name: event.target.value })}
            placeholder="渠道名称"
            maxLength={80}
          />
          <select
            value={form.provider}
            onChange={event => {
              const provider = event.target.value as ChannelProvider;
              updateForm({
                provider,
                base_url: editingChannel
                  ? form.base_url
                  : provider === "ollama"
                    ? "http://localhost:11434"
                    : "https://api.openai.com/v1",
              });
            }}
            className="rounded-md border bg-white px-2 py-2 text-sm"
            aria-label="协议类型"
          >
            <option value="ollama">本地 Ollama</option>
            <option value="openai_compatible">OpenAI 兼容接口</option>
          </select>
          <Input
            value={form.base_url}
            onChange={event => updateForm({ base_url: event.target.value })}
            placeholder="http://localhost:11434 或 https://…/v1"
          />
          <Input
            value={form.api_key}
            onChange={event => updateForm({ api_key: event.target.value })}
            placeholder={apiKeyPlaceholder}
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-[260px] flex-1">
            <Input
              value={form.test_model_id ?? ""}
              onChange={event => updateForm({ test_model_id: event.target.value })}
              placeholder="测试模型 ID（可选，留空则拉取模型列表）"
              aria-label="测试模型 ID"
            />
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={busy || draftProbe.status === "testing" || !form.base_url.trim()}
              onClick={() => void handleTest()}
            >
              测试连通性
            </Button>
            <Button
              type="submit"
              disabled={busy || !form.name.trim() || !form.base_url.trim()}
            >
              {editingChannel ? "保存修改" : "添加渠道"}
            </Button>
          </div>
        </div>
      </form>

      {draftProbe.status !== "idle" && (
        <div className="mt-3">
          {draftProbe.status === "testing" && (
            <div className="rounded-md border border-zinc-200 bg-white px-3 py-2 text-xs text-zinc-600">
              正在测试连通性…
            </div>
          )}
          {draftProbe.status === "ok" && (
            <div className="rounded-md border border-emerald-200 bg-emerald-50/70 px-3 py-2.5 text-xs text-emerald-900">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">已连通 · {draftProbe.latencyMs} ms</span>
                {draftProbe.endpoint && (
                  <span className="font-mono text-emerald-700">{draftProbe.endpoint}</span>
                )}
                <span>发现 {draftProbe.models.length} 个模型</span>
              </div>
              {draftProbe.models.length > 0 ? (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {draftProbe.models.slice(0, 10).map(item => {
                    const sizeLabel = formatModelSize(item.size_bytes);
                    return (
                      <Badge
                        key={item.model_id}
                        className="border-emerald-200 bg-white font-mono text-emerald-800"
                      >
                        {item.model_id}
                        {item.parameter_size ? ` · ${item.parameter_size}` : ""}
                        {sizeLabel ? ` · ${sizeLabel}` : ""}
                      </Badge>
                    );
                  })}
                  {draftProbe.models.length > 10 && (
                    <span className="self-center text-emerald-700">
                      等 {draftProbe.models.length} 个
                    </span>
                  )}
                </div>
              ) : (
                <p className="mt-1 text-emerald-700">服务已连通，但暂未返回可用模型列表。</p>
              )}
            </div>
          )}
          {draftProbe.status === "error" && (
            <div className="rounded-md border border-rose-200 bg-rose-50/70 px-3 py-2.5 text-xs text-rose-800">
              <div className="flex flex-wrap items-center gap-2 font-medium">
                <span>连接失败</span>
                {draftProbe.statusCode && (
                  <Badge className="border-rose-200 bg-white text-rose-700">
                    HTTP {draftProbe.statusCode}
                  </Badge>
                )}
                {draftProbe.latencyMs > 0 && (
                  <span className="font-mono text-rose-600">{draftProbe.latencyMs} ms</span>
                )}
                {draftProbe.endpoint && (
                  <span className="font-mono text-rose-600">{draftProbe.endpoint}</span>
                )}
              </div>
              <p className="mt-1">{draftProbe.detail}</p>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
