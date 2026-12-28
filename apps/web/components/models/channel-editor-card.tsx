"use client";

import { type FormEvent, useState } from "react";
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
import { cn } from "@/lib/utils";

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

const FIELD_CLASS =
  "h-9 rounded-lg border-[#d7e5e0] bg-white text-sm text-[#162422] placeholder:text-[#8fa39f] focus-visible:border-[#187a6e] focus-visible:ring-[#187a6e]/20";

function urlOriginChanged(prevUrl: string, nextUrl: string): boolean {
  const prevTrimmed = prevUrl.trim();
  const nextTrimmed = nextUrl.trim();
  if (prevTrimmed === nextTrimmed) return false;
  if (!prevTrimmed || !nextTrimmed) return true;
  try {
    const prevOrigin = new URL(prevTrimmed).origin;
    const nextOrigin = new URL(nextTrimmed).origin;
    if (prevOrigin === "null" || nextOrigin === "null") {
      return prevTrimmed !== nextTrimmed;
    }
    return prevOrigin !== nextOrigin;
  } catch {
    return true;
  }
}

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
  const [selectedPresetId, setSelectedPresetId] = useState<ChannelPreset["id"]>(() => {
    if (!editingChannel) return "ollama";
    return (
      CHANNEL_PRESETS.find(
        preset =>
          preset.provider === editingChannel.provider &&
          preset.base_url === editingChannel.base_url,
      )?.id ?? "custom"
    );
  });
  const [draftProbe, setDraftProbe] = useState<ChannelProbeState>(IDLE_PROBE);

  function updateForm(patch: Partial<ChannelFormState>) {
    setForm(current => ({ ...current, ...patch }));
    setDraftProbe(IDLE_PROBE);
  }

  function applyPreset(preset: ChannelPreset) {
    setSelectedPresetId(preset.id);
    setForm(current => {
      const originChanged = urlOriginChanged(current.base_url, preset.base_url);
      const providerChanged = current.provider !== preset.provider;
      return {
        name: editingChannel ? current.name || preset.name : preset.name,
        provider: preset.provider,
        base_url: preset.base_url,
        api_key: originChanged || providerChanged ? "" : current.api_key,
        test_model_id: "",
      };
    });
    setDraftProbe(IDLE_PROBE);
  }

  async function handleTest() {
    const baseUrl = form.base_url.trim();
    if (!baseUrl) return;
    const testModelId = form.test_model_id?.trim() || "";
    const canReuseChannelKey =
      editingChannel !== null &&
      form.provider === editingChannel.provider &&
      !urlOriginChanged(editingChannel.base_url, baseUrl);
    const payload: ChannelTestPayload = {
      provider: form.provider,
      base_url: baseUrl,
      api_key: form.api_key,
      channel_id: canReuseChannelKey ? editingChannel.id : null,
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
    <section className="rounded-xl border border-[#e3edea] bg-[#f6faf8] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-[15px] font-semibold text-[#162422]">
            {editingChannel ? "编辑渠道" : "添加新渠道"}
          </h2>
          {editingChannel ? (
            <div className="flex items-center gap-2 text-xs text-[#145e55]">
              <span className="rounded-full border border-[#c7e4dc] bg-[#e6f4f1] px-2.5 py-0.5 font-medium">
                正在编辑渠道「{editingChannel.name}」
              </span>
              <Button
                type="button"
                variant="ghost"
                className="h-7 rounded-md px-2 text-xs text-[#5b6e6a] hover:bg-[#edf5f2] hover:text-[#162422]"
                onClick={onCancelEdit}
              >
                取消编辑
              </Button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              {CHANNEL_PRESETS.map(preset => {
                const active = selectedPresetId === preset.id;
                return (
                  <button
                    key={preset.id}
                    type="button"
                    aria-pressed={active}
                    disabled={busy}
                    onClick={() => applyPreset(preset)}
                    className={cn(
                      "rounded-full border px-3 py-1 text-xs transition-colors disabled:pointer-events-none disabled:opacity-50",
                      active
                        ? "border-[#187a6e] bg-[#e6f4f1] font-medium text-[#135c53]"
                        : "border-[#d7e5e0] bg-white text-[#526662] hover:border-[#b7d6cc] hover:text-[#162422]",
                    )}
                  >
                    {preset.label}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {editingChannel && (
          <div className="flex flex-wrap items-center gap-1.5">
            {CHANNEL_PRESETS.map(preset => {
              const active = selectedPresetId === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  aria-pressed={active}
                  disabled={busy}
                  onClick={() => applyPreset(preset)}
                  className={cn(
                    "rounded-full border px-2.5 py-1 text-xs transition-colors disabled:pointer-events-none disabled:opacity-50",
                    active
                      ? "border-[#187a6e] bg-[#e6f4f1] font-medium text-[#135c53]"
                      : "border-[#d7e5e0] bg-white text-[#526662] hover:border-[#b7d6cc] hover:text-[#162422]",
                  )}
                >
                  {preset.label}
                </button>
              );
            })}
          </div>
        )}
      </div>

      <form onSubmit={event => void handleSubmit(event)} className="mt-4 space-y-3.5">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Input
            value={form.name}
            aria-label="渠道名称"
            onChange={event => updateForm({ name: event.target.value })}
            placeholder="渠道名称"
            maxLength={80}
            className={FIELD_CLASS}
          />
          <Select
            value={form.provider}
            onValueChange={next => {
              const provider = next as ChannelProvider;
              setSelectedPresetId(provider === "ollama" ? "ollama" : "openai");
              const nextBaseUrl = editingChannel
                ? form.base_url
                : provider === "ollama"
                  ? "http://localhost:11434"
                  : "https://api.openai.com/v1";
              const shouldClearKey =
                provider !== form.provider || urlOriginChanged(form.base_url, nextBaseUrl);
              updateForm({
                provider,
                base_url: nextBaseUrl,
                api_key: shouldClearKey ? "" : form.api_key,
              });
            }}
          >
            <SelectTrigger aria-label="协议类型">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="ollama">本地 Ollama</SelectItem>
              <SelectItem value="openai_compatible">OpenAI 兼容接口</SelectItem>
            </SelectContent>
          </Select>
          <Input
            value={form.base_url}
            aria-label="接口地址"
            onChange={event => {
              const nextBaseUrl = event.target.value;
              const originChanged = urlOriginChanged(form.base_url, nextBaseUrl);
              updateForm({
                base_url: nextBaseUrl,
                ...(originChanged ? { api_key: "" } : {}),
              });
            }}
            placeholder="http://localhost:11434 或 https://…/v1"
            className={cn(FIELD_CLASS, "font-mono text-xs")}
          />
          <Input
            type="password"
            autoComplete="new-password"
            value={form.api_key}
            aria-label="API 密钥"
            onChange={event => updateForm({ api_key: event.target.value })}
            placeholder={apiKeyPlaceholder}
            className={cn(FIELD_CLASS, "font-mono text-xs")}
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-[240px] flex-1">
            <Input
              value={form.test_model_id ?? ""}
              onChange={event => updateForm({ test_model_id: event.target.value })}
              placeholder="测试模型 ID（可选，留空则拉取模型列表）"
              aria-label="测试模型 ID"
              className={cn(FIELD_CLASS, "font-mono text-xs")}
            />
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              className="h-9 rounded-lg border-[#c7e4dc] bg-white px-3.5 text-sm font-medium text-[#145e55] hover:border-[#a7d5c8] hover:bg-[#e6f4f1]"
              disabled={busy || draftProbe.status === "testing" || !form.base_url.trim()}
              onClick={() => void handleTest()}
            >
              测试连通性
            </Button>
            <Button
              type="submit"
              className="h-9 rounded-lg bg-[#187a6e] px-4 text-sm font-medium text-white hover:bg-[#13665c] focus-visible:ring-[#187a6e]/30"
              disabled={busy || !form.name.trim() || !form.base_url.trim()}
            >
              {editingChannel ? "保存修改" : "添加渠道"}
            </Button>
          </div>
        </div>
      </form>

      {draftProbe.status !== "idle" && (
        <div className="mt-3.5">
          {draftProbe.status === "testing" && (
            <div className="rounded-lg border border-[#dfeae6] bg-white px-3.5 py-2.5 text-xs text-[#526662]">
              正在测试连通性…
            </div>
          )}
          {draftProbe.status === "ok" && (
            <div className="rounded-lg border border-[#c4e8d5] bg-[#eaf8f0] px-3.5 py-3 text-xs text-[#156944]">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium tabular-nums">已连通 · {draftProbe.latencyMs} ms</span>
                {draftProbe.endpoint && (
                  <span className="font-mono text-[#156944]/85">{draftProbe.endpoint}</span>
                )}
                <span className="tabular-nums text-[#156944]/90">
                  发现 {draftProbe.models.length} 个模型
                </span>
              </div>
              {draftProbe.models.length > 0 ? (
                <div className="mt-2.5 flex flex-wrap gap-1.5">
                  {draftProbe.models.slice(0, 10).map(item => {
                    const sizeLabel = formatModelSize(item.size_bytes);
                    return (
                      <Badge
                        key={item.model_id}
                        className="rounded-full border-[#c4e8d5] bg-white px-2.5 py-0.5 font-mono text-[11px] tabular-nums text-[#156944]"
                      >
                        {item.model_id}
                        {item.parameter_size ? ` · ${item.parameter_size}` : ""}
                        {sizeLabel ? ` · ${sizeLabel}` : ""}
                      </Badge>
                    );
                  })}
                  {draftProbe.models.length > 10 && (
                    <span className="self-center tabular-nums text-[#156944]/80">
                      等 {draftProbe.models.length} 个
                    </span>
                  )}
                </div>
              ) : (
                <p className="mt-1.5 text-[#156944]/85">服务已连通，但暂未返回可用模型列表。</p>
              )}
            </div>
          )}
          {draftProbe.status === "error" && (
            <div className="rounded-lg border border-[#f3ced0] bg-[#fdf1f1] px-3.5 py-3 text-xs text-[#9c252b]">
              <div className="flex flex-wrap items-center gap-2 font-medium">
                <span>连接失败</span>
                {draftProbe.statusCode && (
                  <Badge className="rounded-full border-[#f3ced0] bg-white px-2 py-0.5 text-[11px] tabular-nums text-[#b42c33]">
                    HTTP {draftProbe.statusCode}
                  </Badge>
                )}
                {draftProbe.latencyMs > 0 && (
                  <span className="tabular-nums text-[#b42c33]">{draftProbe.latencyMs} ms</span>
                )}
                {draftProbe.endpoint && (
                  <span className="font-mono text-[#b42c33]">{draftProbe.endpoint}</span>
                )}
              </div>
              <p className="mt-1 text-[#9c252b]/90">{draftProbe.detail}</p>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
