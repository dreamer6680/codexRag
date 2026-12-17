"use client";

import { FormEvent, Fragment, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { jsonRequest } from "@/lib/json-request";
import {
  CHANNEL_PRESETS,
  type CatalogModel,
  type ChannelDiscoveryResult,
  type ChannelFormState,
  type ChannelPreset,
  type ChannelProbeState,
  type ChannelProvider,
  type DiscoveredModel,
  type ModelChannel,
  type ModelSettings,
  canSaveModelSettings,
  formatModelSize,
  formatProbeNotice,
  isModelInCatalog,
  resolveSelectedChannelId,
  toProbeState,
} from "@/lib/model-config";

const initialChannel: ChannelFormState = {
  name: "",
  provider: "ollama",
  base_url: "http://localhost:11434",
  api_key: "",
};

const initialModel = {
  channel_id: "",
  model_id: "",
  display_name: "",
  chat: true,
  embedding: false,
  rerank: false,
};

const idleProbe: ChannelProbeState = { status: "idle" };

function capabilityLabels(model: Pick<DiscoveredModel, "chat" | "embedding" | "rerank">): string[] {
  const labels: string[] = [];
  if (model.chat) labels.push("问答");
  if (model.embedding) labels.push("向量");
  if (model.rerank) labels.push("重排");
  return labels;
}

export function ModelsView({ onNotice }: { onNotice: (message: string | null) => void }) {
  const [channels, setChannels] = useState<ModelChannel[]>([]);
  const [models, setModels] = useState<CatalogModel[]>([]);
  const [settings, setSettings] = useState<ModelSettings | null>(null);
  const [channelForm, setChannelForm] = useState<ChannelFormState>(initialChannel);
  const [editingChannelId, setEditingChannelId] = useState<string | null>(null);
  const [selectedPresetId, setSelectedPresetId] = useState<ChannelPreset["id"]>("ollama");
  const [draftProbe, setDraftProbe] = useState<ChannelProbeState>(idleProbe);
  const [channelProbes, setChannelProbes] = useState<Record<string, ChannelProbeState>>({});
  const [modelForm, setModelForm] = useState(initialModel);
  const [busy, setBusy] = useState(false);

  const editingChannel = editingChannelId
    ? channels.find(channel => channel.id === editingChannelId) ?? null
    : null;

  async function load() {
    const [channelPayload, modelPayload, settingsPayload] = await Promise.all([
      jsonRequest<{ channels: ModelChannel[] }>("/api/model-channels"),
      jsonRequest<{ models: CatalogModel[] }>("/api/models"),
      jsonRequest<ModelSettings>("/api/model-settings"),
    ]);
    const nextChannels = channelPayload.channels || [];
    setChannels(nextChannels);
    setModels(modelPayload.models || []);
    setSettings(settingsPayload);
    setModelForm(current => ({
      ...current,
      channel_id: resolveSelectedChannelId(current.channel_id, nextChannels),
    }));
  }

  useEffect(() => {
    void load().catch(error => onNotice(error instanceof Error ? error.message : "无法加载模型配置"));
  }, []);

  async function act(task: () => Promise<void>, done?: string) {
    setBusy(true);
    try {
      await task();
      await load();
      if (done) onNotice(done);
    } catch (error) {
      onNotice(error instanceof Error ? error.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  function updateChannelForm(patch: Partial<ChannelFormState>) {
    setChannelForm(current => ({ ...current, ...patch }));
    setDraftProbe(idleProbe);
  }

  function applyPreset(preset: ChannelPreset) {
    setSelectedPresetId(preset.id);
    setChannelForm(current => ({
      name: editingChannelId ? current.name || preset.name : preset.name,
      provider: preset.provider,
      base_url: preset.base_url,
      api_key: editingChannelId ? current.api_key : "",
    }));
    setDraftProbe(idleProbe);
  }

  function startEditChannel(channel: ModelChannel) {
    setEditingChannelId(channel.id);
    setChannelForm({
      name: channel.name,
      provider: channel.provider,
      base_url: channel.base_url,
      api_key: "",
    });
    setDraftProbe(idleProbe);
  }

  function cancelEditChannel() {
    setEditingChannelId(null);
    setChannelForm(initialChannel);
    setSelectedPresetId("ollama");
    setDraftProbe(idleProbe);
  }

  function saveChannel(event: FormEvent) {
    event.preventDefault();
    const name = channelForm.name.trim();
    const baseUrl = channelForm.base_url.trim();
    if (!name || !baseUrl) return;

    if (editingChannelId) {
      const targetId = editingChannelId;
      void act(async () => {
        await jsonRequest(`/api/model-channels/${targetId}`, {
          method: "PATCH",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            name,
            provider: channelForm.provider,
            base_url: baseUrl,
            api_key: channelForm.api_key,
          }),
        });
        setEditingChannelId(null);
        setChannelForm(initialChannel);
        setSelectedPresetId("ollama");
        setDraftProbe(idleProbe);
        setChannelProbes(current => {
          const next = { ...current };
          delete next[targetId];
          return next;
        });
      }, "渠道配置已更新");
      return;
    }

    void act(async () => {
      await jsonRequest("/api/model-channels", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          name,
          provider: channelForm.provider,
          base_url: baseUrl,
          api_key: channelForm.api_key,
        }),
      });
      setChannelForm(initialChannel);
      setSelectedPresetId("ollama");
      setDraftProbe(idleProbe);
    }, "渠道已创建，可以继续同步模型");
  }

  async function testDraftChannel() {
    const baseUrl = channelForm.base_url.trim();
    if (!baseUrl) return;
    setDraftProbe({ status: "testing" });
    setBusy(true);
    try {
      const result = await jsonRequest<ChannelDiscoveryResult>("/api/model-channels/test", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          provider: channelForm.provider,
          base_url: baseUrl,
          api_key: channelForm.api_key,
          channel_id: editingChannelId,
        }),
      });
      const probe = toProbeState(result);
      setDraftProbe(probe);
      onNotice(formatProbeNotice(channelForm.name.trim() || baseUrl, probe));
    } catch (error) {
      const detail = error instanceof Error ? error.message : "连通性测试失败";
      const probe: ChannelProbeState = {
        status: "error",
        latencyMs: 0,
        endpoint: baseUrl,
        statusCode: null,
        detail,
      };
      setDraftProbe(probe);
      onNotice(formatProbeNotice(channelForm.name.trim() || baseUrl, probe));
    } finally {
      setBusy(false);
    }
  }

  async function probeSavedChannel(channel: ModelChannel) {
    setChannelProbes(current => ({ ...current, [channel.id]: { status: "testing" } }));
    setBusy(true);
    try {
      const result = await jsonRequest<ChannelDiscoveryResult>(
        `/api/model-channels/${channel.id}/discover`,
        { method: "POST" },
      );
      const probe = toProbeState(result);
      setChannelProbes(current => ({ ...current, [channel.id]: probe }));
      onNotice(formatProbeNotice(channel.name, probe));
    } catch (error) {
      const detail = error instanceof Error ? error.message : "检测失败";
      const probe: ChannelProbeState = {
        status: "error",
        latencyMs: 0,
        endpoint: channel.base_url,
        statusCode: null,
        detail,
      };
      setChannelProbes(current => ({ ...current, [channel.id]: probe }));
      onNotice(formatProbeNotice(channel.name, probe));
    } finally {
      setBusy(false);
    }
  }

  async function sync(channel: ModelChannel) {
    setBusy(true);
    try {
      const result = await jsonRequest<{ models: CatalogModel[] }>(
        `/api/model-channels/${channel.id}/sync`,
        { method: "POST" },
      );
      onNotice(
        result.models.length
          ? `从「${channel.name}」新增了 ${result.models.length} 个模型`
          : `「${channel.name}」没有新模型，已有目录保持不变`,
      );
      await load();
    } catch (error) {
      onNotice(error instanceof Error ? error.message : "同步失败");
    } finally {
      setBusy(false);
    }
  }

  function addDiscoveredModel(channel: ModelChannel, discovered: DiscoveredModel) {
    void act(async () => {
      await jsonRequest("/api/models", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          channel_id: channel.id,
          model_id: discovered.model_id,
          display_name: discovered.model_id,
          chat: discovered.chat,
          embedding: discovered.embedding,
          rerank: discovered.rerank,
        }),
      });
    }, `已将模型「${discovered.model_id}」加入目录`);
  }

  function deleteChannel(channel: ModelChannel) {
    void act(async () => {
      await jsonRequest(`/api/model-channels/${channel.id}`, { method: "DELETE" });
      if (editingChannelId === channel.id) {
        setEditingChannelId(null);
        setChannelForm(initialChannel);
        setDraftProbe(idleProbe);
      }
      setChannelProbes(current => {
        const next = { ...current };
        delete next[channel.id];
        return next;
      });
    });
  }

  function createModel(event: FormEvent) {
    event.preventDefault();
    if (!modelForm.channel_id || !modelForm.model_id.trim()) return;
    void act(async () => {
      await jsonRequest("/api/models", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(modelForm),
      });
      setModelForm({ ...initialModel, channel_id: modelForm.channel_id });
    }, "模型已加入目录，可直接设为当前使用");
  }

  function modelOptions(capability: "chat" | "embedding" | "rerank") {
    return models.filter(model => model.enabled && model[capability]);
  }

  function selector(
    label: string,
    key: "chat_model_id" | "fallback_chat_model_id" | "embedding_model_id" | "rerank_model_id",
    capability: "chat" | "embedding" | "rerank",
  ) {
    const options = modelOptions(capability);
    return <label className="block text-sm">
      <span className="font-medium">{label}</span>
      <select
        value={settings?.[key] || ""}
        disabled={busy || !options.length}
        onChange={event => setSettings(current => current ? { ...current, [key]: event.target.value || null } : current)}
        className="mt-2 w-full rounded-md border bg-white px-3 py-2 text-sm"
      >
        <option value="">不设置</option>
        {options.map(model => (
          <option key={model.id} value={model.id}>
            {model.channel_name} / {model.display_name || model.model_id}
          </option>
        ))}
      </select>
      <span className="mt-1 block truncate text-xs text-zinc-500">
        {options.length ? "选择后保存即可生效于新的问答" : "请先在下方添加并标记该用途的模型"}
      </span>
    </label>;
  }

  function renderProbeBadge(probe?: ChannelProbeState) {
    if (!probe || probe.status === "idle") return null;
    if (probe.status === "testing") {
      return <Badge className="border-zinc-200 bg-zinc-100 text-zinc-600">测试中…</Badge>;
    }
    if (probe.status === "ok") {
      return (
        <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">
          已连通 · {probe.latencyMs} ms · {probe.models.length} 个模型
        </Badge>
      );
    }
    return <Badge className="border-rose-200 bg-rose-50 text-rose-700">连接失败</Badge>;
  }

  const activePreset = CHANNEL_PRESETS.find(preset => preset.id === selectedPresetId);
  const apiKeyPlaceholder = editingChannelId
    ? "留空则保留已保存的密钥"
    : activePreset && activePreset.provider === channelForm.provider
      ? activePreset.apiKeyPlaceholder
      : channelForm.provider === "ollama"
        ? "本地 Ollama 通常无需填写"
        : "API Key（可选，本地兼容网关可留空）";

  if (!settings) return <div className="py-10 text-center text-sm text-zinc-500">正在加载模型配置…</div>;

  return <div>
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <p className="font-mono text-xs tracking-[.16em] text-blue-600">RUNTIME CONFIGURATION</p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight">API 与模型渠道</h1>
        <p className="mt-2 text-sm text-zinc-500">
          配置自定义 API 渠道与本地 Ollama 服务，支持保存前连通性测试、按需发现并加入模型，以及即时切换生效模型。
        </p>
      </div>
      {settings.source === "env" && <Button variant="outline" disabled={busy} onClick={() => void act(async () => {
        await jsonRequest("/api/model-settings/bootstrap", { method: "POST" });
      }, "已把 .env 中的模型导入数据库，现在可以直接编辑")}>从 .env 导入为可编辑配置</Button>}
    </div>

    <Card className="mt-6 p-5">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-medium">当前使用的模型</h2>
        <Badge className={settings.source === "database" ? "border-emerald-200 bg-emerald-50 text-emerald-700" : ""}>
          {settings.source === "database" ? "数据库配置生效中" : "仍在使用 .env 默认值"}
        </Badge>
      </div>
      <div className="mt-5 grid gap-4 md:grid-cols-2">
        {selector("问答模型", "chat_model_id", "chat")}
        {selector("备用问答模型", "fallback_chat_model_id", "chat")}
        {selector("向量模型", "embedding_model_id", "embedding")}
        {selector("重排模型（可选）", "rerank_model_id", "rerank")}
      </div>
      <div className="mt-5 flex flex-wrap items-center gap-3">
        <Button
          disabled={!canSaveModelSettings(settings, busy)}
          onClick={() => void act(async () => {
            await jsonRequest("/api/model-settings", {
              method: "PATCH",
              headers: { "content-type": "application/json" },
              body: JSON.stringify({
                chat_model_id: settings.chat_model_id,
                fallback_chat_model_id: settings.fallback_chat_model_id,
                embedding_model_id: settings.embedding_model_id,
                rerank_model_id: settings.rerank_model_id,
              }),
            });
          }, "模型选择已保存")}
        >保存选择</Button>
        <span className="text-xs text-zinc-500">
          切换向量模型后，已有向量仍使用旧维度，需要重新上传资料才能检索一致。
        </span>
      </div>
    </Card>

    <Card className="mt-6 overflow-hidden">
      <div className="border-b px-5 py-4 text-sm font-medium">
        API 渠道 <span className="text-zinc-500">{channels.length}</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[780px] text-left text-sm">
          <thead className="bg-zinc-50 text-xs text-zinc-500">
            <tr>
              <th className="px-5 py-3">名称</th>
              <th className="px-5 py-3">类型</th>
              <th className="px-5 py-3">地址</th>
              <th className="px-5 py-3">密钥</th>
              <th className="px-5 py-3" />
            </tr>
          </thead>
          <tbody>
            {channels.map(channel => {
              const probe = channelProbes[channel.id];
              return <Fragment key={channel.id}>
                <tr className="border-t">
                  <td className="px-5 py-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{channel.name}</span>
                      {!channel.enabled && <span className="text-xs text-zinc-400">（已停用）</span>}
                      {renderProbeBadge(probe)}
                    </div>
                  </td>
                  <td className="px-5 py-3 text-zinc-500">
                    {channel.provider === "ollama" ? "本地 Ollama" : "OpenAI 兼容"}
                  </td>
                  <td className="px-5 py-3 font-mono text-xs text-zinc-500">{channel.base_url}</td>
                  <td className="px-5 py-3 font-mono text-xs text-zinc-500">{channel.api_key || "—"}</td>
                  <td className="px-5 py-3 text-right">
                    <div className="flex justify-end gap-1">
                      <Button variant="ghost" disabled={busy} onClick={() => void probeSavedChannel(channel)}>
                        测试连通性
                      </Button>
                      <Button variant="ghost" disabled={busy} onClick={() => void sync(channel)}>
                        同步模型
                      </Button>
                      <Button variant="ghost" disabled={busy} onClick={() => startEditChannel(channel)}>
                        编辑
                      </Button>
                      <Button variant="ghost" disabled={busy} onClick={() => void act(async () => {
                        await jsonRequest(`/api/model-channels/${channel.id}`, {
                          method: "PATCH",
                          headers: { "content-type": "application/json" },
                          body: JSON.stringify({ enabled: !channel.enabled }),
                        });
                      })}>{channel.enabled ? "停用" : "启用"}</Button>
                      <Button variant="ghost" disabled={busy} onClick={() => deleteChannel(channel)}>
                        删除
                      </Button>
                    </div>
                  </td>
                </tr>

                {probe && (probe.status === "ok" || probe.status === "error") && (
                  <tr className="border-t bg-zinc-50/70">
                    <td colSpan={5} className="px-5 py-4">
                      {probe.status === "error" ? (
                        <div className="flex flex-wrap items-start justify-between gap-3 rounded-md border border-rose-200 bg-rose-50/70 p-3 text-xs text-rose-800">
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2 font-medium">
                              <span>连接失败</span>
                              {probe.statusCode && <Badge className="border-rose-200 bg-white text-rose-700">HTTP {probe.statusCode}</Badge>}
                              {probe.latencyMs > 0 && <span className="font-mono text-rose-600">{probe.latencyMs} ms</span>}
                              {probe.endpoint && <span className="font-mono text-rose-600">{probe.endpoint}</span>}
                            </div>
                            <p>{probe.detail}</p>
                          </div>
                          <Button
                            type="button"
                            variant="ghost"
                            className="h-7 px-2 text-xs text-rose-700"
                            onClick={() => setChannelProbes(current => ({ ...current, [channel.id]: idleProbe }))}
                          >收起</Button>
                        </div>
                      ) : (
                        <div className="rounded-md border border-emerald-200 bg-white p-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2 text-xs">
                              <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">
                                已连通 · {probe.latencyMs} ms
                              </Badge>
                              {probe.endpoint && <span className="font-mono text-zinc-500">{probe.endpoint}</span>}
                              <span className="text-zinc-500">发现 {probe.models.length} 个模型</span>
                            </div>
                            <div className="flex items-center gap-2">
                              {probe.models.length > 0 && (
                                <Button
                                  type="button"
                                  variant="outline"
                                  className="h-7 px-2.5 text-xs"
                                  disabled={busy}
                                  onClick={() => void sync(channel)}
                                >一键同步全部</Button>
                              )}
                              <Button
                                type="button"
                                variant="ghost"
                                className="h-7 px-2 text-xs"
                                onClick={() => setChannelProbes(current => ({ ...current, [channel.id]: idleProbe }))}
                              >收起</Button>
                            </div>
                          </div>

                          {probe.models.length === 0 ? (
                            <p className="mt-3 text-xs text-zinc-500">
                              该渠道可连通，但未返回可发现的模型；可先在 Ollama 拉取模型，或在下方手动添加。
                            </p>
                          ) : (
                            <div className="mt-3 divide-y rounded-md border">
                              {probe.models.map(item => {
                                const exists = isModelInCatalog(channel.id, item.model_id, models);
                                const sizeLabel = formatModelSize(item.size_bytes);
                                return (
                                  <div key={item.model_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs">
                                    <div className="flex flex-wrap items-center gap-2">
                                      <span className="font-mono font-medium text-zinc-900">{item.model_id}</span>
                                      {item.parameter_size && (
                                        <Badge className="border-zinc-200 bg-zinc-50 text-zinc-600">{item.parameter_size}</Badge>
                                      )}
                                      {sizeLabel && (
                                        <Badge className="border-zinc-200 bg-zinc-50 text-zinc-600">{sizeLabel}</Badge>
                                      )}
                                      {capabilityLabels(item).map(label => (
                                        <Badge key={label} className="border-blue-200 bg-blue-50 text-blue-700">{label}</Badge>
                                      ))}
                                    </div>
                                    {exists ? (
                                      <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">已加入</Badge>
                                    ) : (
                                      <Button
                                        type="button"
                                        variant="outline"
                                        className="h-7 px-2.5 text-xs"
                                        disabled={busy}
                                        onClick={() => addDiscoveredModel(channel, item)}
                                      >加入模型</Button>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                )}
              </Fragment>;
            })}
            {!channels.length && (
              <tr>
                <td colSpan={5} className="px-5 py-8 text-center text-sm text-zinc-500">
                  还没有渠道。可以先从 .env 导入，或在下方选择预设新建一个。
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="border-t bg-zinc-50/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-zinc-500">快速预设</span>
            {CHANNEL_PRESETS.map(preset => (
              <Button
                key={preset.id}
                type="button"
                variant={!editingChannelId && selectedPresetId === preset.id ? "default" : "outline"}
                className="h-7 px-2.5 text-xs"
                disabled={busy}
                onClick={() => applyPreset(preset)}
              >{preset.label}</Button>
            ))}
          </div>
          {editingChannel && (
            <div className="flex items-center gap-2 text-xs text-blue-700">
              <span>正在编辑渠道「{editingChannel.name}」</span>
              <Button type="button" variant="ghost" className="h-7 px-2 text-xs" onClick={cancelEditChannel}>
                取消编辑
              </Button>
            </div>
          )}
        </div>

        <form onSubmit={saveChannel} className="mt-3 grid gap-3 md:grid-cols-[1fr,1fr,1.6fr,1.4fr,auto]">
          <Input
            value={channelForm.name}
            onChange={event => updateChannelForm({ name: event.target.value })}
            placeholder="渠道名称"
            maxLength={80}
          />
          <select
            value={channelForm.provider}
            onChange={event => {
              const provider = event.target.value as ChannelProvider;
              updateChannelForm({
                provider,
                base_url: editingChannelId
                  ? channelForm.base_url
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
            value={channelForm.base_url}
            onChange={event => updateChannelForm({ base_url: event.target.value })}
            placeholder="http://localhost:11434 或 https://…/v1"
          />
          <Input
            value={channelForm.api_key}
            onChange={event => updateChannelForm({ api_key: event.target.value })}
            placeholder={apiKeyPlaceholder}
          />
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={busy || draftProbe.status === "testing" || !channelForm.base_url.trim()}
              onClick={() => void testDraftChannel()}
            >测试连通性</Button>
            <Button
              type="submit"
              disabled={busy || !channelForm.name.trim() || !channelForm.base_url.trim()}
            >{editingChannelId ? "保存修改" : "添加渠道"}</Button>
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
                  {draftProbe.endpoint && <span className="font-mono text-emerald-700">{draftProbe.endpoint}</span>}
                  <span>发现 {draftProbe.models.length} 个模型</span>
                </div>
                {draftProbe.models.length > 0 ? (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {draftProbe.models.slice(0, 10).map(item => {
                      const sizeLabel = formatModelSize(item.size_bytes);
                      return (
                        <Badge key={item.model_id} className="border-emerald-200 bg-white font-mono text-emerald-800">
                          {item.model_id}
                          {item.parameter_size ? ` · ${item.parameter_size}` : ""}
                          {sizeLabel ? ` · ${sizeLabel}` : ""}
                        </Badge>
                      );
                    })}
                    {draftProbe.models.length > 10 && (
                      <span className="self-center text-emerald-700">等 {draftProbe.models.length} 个</span>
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
                  {draftProbe.statusCode && <Badge className="border-rose-200 bg-white text-rose-700">HTTP {draftProbe.statusCode}</Badge>}
                  {draftProbe.latencyMs > 0 && <span className="font-mono text-rose-600">{draftProbe.latencyMs} ms</span>}
                  {draftProbe.endpoint && <span className="font-mono text-rose-600">{draftProbe.endpoint}</span>}
                </div>
                <p className="mt-1">{draftProbe.detail}</p>
              </div>
            )}
          </div>
        )}
      </div>
    </Card>

    <Card className="mt-6 overflow-hidden">
      <div className="border-b px-5 py-4 text-sm font-medium">模型目录 <span className="text-zinc-500">{models.length}</span></div>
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
            {models.map(model => <tr key={model.id} className="border-t">
              <td className="px-5 py-3 font-mono text-xs">{model.model_id}</td>
              <td className="px-5 py-3">{model.display_name || <span className="text-zinc-400">—</span>}</td>
              <td className="px-5 py-3 text-zinc-500">{model.channel_name}</td>
              <td className="px-5 py-3">
                <div className="flex gap-3 text-xs">
                  {(["chat", "embedding", "rerank"] as const).map(capability => <label key={capability} className="flex cursor-pointer items-center gap-1">
                    <input
                      type="checkbox"
                      checked={model[capability]}
                      disabled={busy}
                      onChange={event => void act(async () => {
                        await jsonRequest(`/api/models/${model.id}`, {
                          method: "PATCH",
                          headers: { "content-type": "application/json" },
                          body: JSON.stringify({ [capability]: event.target.checked }),
                        });
                      })}
                    />
                    {capability === "chat" ? "问答" : capability === "embedding" ? "向量" : "重排"}
                  </label>)}
                </div>
              </td>
              <td className="px-5 py-3 text-right">
                <Button variant="ghost" disabled={busy} onClick={() => void act(async () => {
                  await jsonRequest(`/api/models/${model.id}`, { method: "DELETE" });
                })}>删除</Button>
              </td>
            </tr>)}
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
      <form onSubmit={createModel} className="grid gap-3 border-t bg-zinc-50/60 p-4 md:grid-cols-[1.3fr,1.3fr,1fr,auto,auto]">
        <select
          value={modelForm.channel_id}
          onChange={event => setModelForm({ ...modelForm, channel_id: event.target.value })}
          className="rounded-md border bg-white px-2 py-2 text-sm"
          aria-label="所属渠道"
        >
          {channels.map(channel => <option key={channel.id} value={channel.id}>{channel.name}</option>)}
        </select>
        <Input
          value={modelForm.model_id}
          onChange={event => setModelForm({ ...modelForm, model_id: event.target.value })}
          placeholder="模型 ID，例如 qwen3:4b、bge-m3 或 deepseek-chat"
        />
        <Input
          value={modelForm.display_name}
          onChange={event => setModelForm({ ...modelForm, display_name: event.target.value })}
          placeholder="显示名（可选）"
        />
        <label className="flex items-center gap-1 text-sm">
          <input
            type="checkbox"
            checked={modelForm.chat}
            onChange={event => setModelForm({ ...modelForm, chat: event.target.checked })}
          />
          问答
        </label>
        <Button type="submit" disabled={busy || !modelForm.channel_id || !modelForm.model_id.trim()}>添加模型</Button>
      </form>
      <div className="flex flex-wrap gap-3 border-t px-4 py-3 text-xs text-zinc-500">
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={modelForm.embedding}
            onChange={event => setModelForm({ ...modelForm, embedding: event.target.checked })}
          />
          同时作为向量模型
        </label>
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={modelForm.rerank}
            onChange={event => setModelForm({ ...modelForm, rerank: event.target.checked })}
          />
          同时作为重排模型
        </label>
      </div>
    </Card>
  </div>;
}
