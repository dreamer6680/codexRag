"use client";

import { useEffect, useState } from "react";
import { ActiveModelsCard } from "@/components/models/active-models-card";
import {
  ChannelEditorCard,
  type ChannelDraftPayload,
  type ChannelTestPayload,
} from "@/components/models/channel-editor-card";
import { ChannelListCard } from "@/components/models/channel-list-card";
import { ModelCatalogCard } from "@/components/models/model-catalog-card";
import { Button } from "@/components/ui/button";
import { jsonRequest } from "@/lib/json-request";
import {
  IDLE_PROBE,
  type CatalogModel,
  type ChannelDiscoveryResult,
  type ChannelProbeState,
  type DiscoveredModel,
  type ModelCapability,
  type ModelChannel,
  type ModelFormState,
  type ModelSettings,
  formatProbeNotice,
  primaryCapability,
  toProbeState,
} from "@/lib/model-config";

function jsonInit(method: "POST" | "PATCH", payload: unknown): RequestInit {
  return { method, headers: { "content-type": "application/json" }, body: JSON.stringify(payload) };
}

export function ModelsView({ onNotice }: { onNotice: (message: string | null) => void }) {
  const [channels, setChannels] = useState<ModelChannel[]>([]);
  const [models, setModels] = useState<CatalogModel[]>([]);
  const [settings, setSettings] = useState<ModelSettings | null>(null);
  const [editingChannelId, setEditingChannelId] = useState<string | null>(null);
  const [channelProbes, setChannelProbes] = useState<Record<string, ChannelProbeState>>({});
  const [modelProbes, setModelProbes] = useState<Record<string, ChannelProbeState>>({});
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
    setChannels(channelPayload.channels || []);
    setModels(modelPayload.models || []);
    setSettings(settingsPayload);
  }

  useEffect(() => {
    void load().catch(error => onNotice(error instanceof Error ? error.message : "无法加载模型配置"));
  }, []);

  async function act(task: () => Promise<unknown>, done?: string): Promise<boolean> {
    setBusy(true);
    try {
      await task();
      await load();
      if (done) onNotice(done);
      return true;
    } catch (error) {
      onNotice(error instanceof Error ? error.message : "操作失败");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function executeProbe(
    label: string,
    fallbackEndpoint: string,
    fallbackError: string,
    request: () => Promise<ChannelDiscoveryResult>,
  ): Promise<ChannelProbeState> {
    setBusy(true);
    try {
      const probe = toProbeState(await request());
      onNotice(formatProbeNotice(label, probe));
      return probe;
    } catch (error) {
      const probe: ChannelProbeState = {
        status: "error",
        latencyMs: 0,
        endpoint: fallbackEndpoint,
        statusCode: null,
        detail: error instanceof Error ? error.message : fallbackError,
      };
      onNotice(formatProbeNotice(label, probe));
      return probe;
    } finally {
      setBusy(false);
    }
  }

  function saveChannel(payload: ChannelDraftPayload, targetId: string | null) {
    if (!targetId) {
      return act(
        () => jsonRequest("/api/model-channels", jsonInit("POST", payload)),
        "渠道已创建，可以继续同步模型",
      );
    }
    return act(async () => {
      await jsonRequest(`/api/model-channels/${targetId}`, jsonInit("PATCH", payload));
      setEditingChannelId(null);
      setChannelProbes(({ [targetId]: _, ...rest }) => rest);
    }, "渠道配置已更新");
  }

  function testDraftChannel(label: string, payload: ChannelTestPayload) {
    return executeProbe(label, payload.base_url, "连通性测试失败", () =>
      jsonRequest<ChannelDiscoveryResult>("/api/model-channels/test", jsonInit("POST", payload)),
    );
  }

  async function probeSavedChannel(channel: ModelChannel) {
    setChannelProbes(current => ({ ...current, [channel.id]: { status: "testing" } }));
    const probe = await executeProbe(channel.name, channel.base_url, "检测失败", () =>
      jsonRequest<ChannelDiscoveryResult>(`/api/model-channels/${channel.id}/discover`, { method: "POST" }),
    );
    setChannelProbes(current => ({ ...current, [channel.id]: probe }));
  }

  async function testCatalogModel(model: CatalogModel) {
    const channel = channels.find(item => item.id === model.channel_id);
    const label = model.display_name || model.model_id;
    if (!channel) {
      const probe: ChannelProbeState = {
        status: "error",
        latencyMs: 0,
        endpoint: "",
        statusCode: null,
        detail: "未找到该模型所属渠道",
      };
      setModelProbes(current => ({ ...current, [model.id]: probe }));
      onNotice(formatProbeNotice(label, probe));
      return;
    }

    setModelProbes(current => ({ ...current, [model.id]: { status: "testing" } }));
    const probe = await executeProbe(label, channel.base_url, "模型连通性测试失败", () =>
      jsonRequest<ChannelDiscoveryResult>(
        "/api/model-channels/test",
        jsonInit("POST", {
          channel_id: channel.id,
          provider: channel.provider,
          base_url: channel.base_url,
          model_id: model.model_id,
          capability: primaryCapability(model),
        }),
      ),
    );
    setModelProbes(current => ({ ...current, [model.id]: probe }));
  }

  function syncChannel(channel: ModelChannel) {
    void act(async () => {
      const result = await jsonRequest<{ models: CatalogModel[] }>(
        `/api/model-channels/${channel.id}/sync`,
        { method: "POST" },
      );
      onNotice(
        result.models.length
          ? `从「${channel.name}」新增了 ${result.models.length} 个模型`
          : `「${channel.name}」没有新模型，已有目录保持不变`,
      );
    });
  }

  function addDiscoveredModel(channel: ModelChannel, discovered: DiscoveredModel) {
    void act(
      () =>
        jsonRequest("/api/models", jsonInit("POST", {
          channel_id: channel.id,
          model_id: discovered.model_id,
          display_name: discovered.model_id,
          chat: discovered.chat,
          embedding: discovered.embedding,
          rerank: discovered.rerank,
        })),
      `已将模型「${discovered.model_id}」加入目录`,
    );
  }

  function deleteChannel(channel: ModelChannel) {
    void act(async () => {
      await jsonRequest(`/api/model-channels/${channel.id}`, { method: "DELETE" });
      if (editingChannelId === channel.id) setEditingChannelId(null);
      setChannelProbes(({ [channel.id]: _, ...rest }) => rest);
    });
  }

  function saveModelSettings() {
    if (!settings) return;
    void act(
      () =>
        jsonRequest("/api/model-settings", jsonInit("PATCH", {
          chat_model_id: settings.chat_model_id,
          fallback_chat_model_id: settings.fallback_chat_model_id,
          embedding_model_id: settings.embedding_model_id,
          rerank_model_id: settings.rerank_model_id,
        })),
      "模型选择已保存",
    );
  }

  if (!settings) {
    return <div className="py-16 text-center text-sm text-[#5b6e6a]">正在加载模型配置…</div>;
  }

  return (
    <div className="space-y-8 text-[#162422]">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-[#edf3f1] pb-5">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">API 与模型</h1>
          <p className="mt-1 text-sm text-[#5b6e6a]">
            管理自定义 API 渠道与本地 Ollama，测试连通性后即可切换生效模型。
          </p>
        </div>
        {settings.source === "env" && (
          <Button
            variant="outline"
            className="h-9 rounded-lg border-[#c7e4dc] bg-[#f3faf8] px-3.5 text-sm font-medium text-[#145e55] hover:border-[#a7d5c8] hover:bg-[#e6f4f1]"
            disabled={busy}
            onClick={() =>
              void act(
                () => jsonRequest("/api/model-settings/bootstrap", { method: "POST" }),
                "已把 .env 中的模型导入数据库，现在可以直接编辑",
              )
            }
          >
            从 .env 导入为可编辑配置
          </Button>
        )}
      </header>

      <ActiveModelsCard
        settings={settings}
        models={models}
        busy={busy}
        onChange={patch => setSettings(current => (current ? { ...current, ...patch } : current))}
        onSave={saveModelSettings}
      />

      <ChannelListCard
        channels={channels}
        models={models}
        channelProbes={channelProbes}
        busy={busy}
        onProbe={channel => void probeSavedChannel(channel)}
        onSync={syncChannel}
        onEdit={channel => setEditingChannelId(channel.id)}
        onToggleEnabled={channel =>
          void act(() =>
            jsonRequest(`/api/model-channels/${channel.id}`, jsonInit("PATCH", { enabled: !channel.enabled })),
          )
        }
        onDelete={deleteChannel}
        onAddDiscoveredModel={addDiscoveredModel}
        onDismissProbe={channelId =>
          setChannelProbes(current => ({ ...current, [channelId]: IDLE_PROBE }))
        }
      />

      <ChannelEditorCard
        key={editingChannel?.id ?? "new"}
        editingChannel={editingChannel}
        busy={busy}
        onCancelEdit={() => setEditingChannelId(null)}
        onTest={testDraftChannel}
        onSave={saveChannel}
      />

      <ModelCatalogCard
        channels={channels}
        models={models}
        modelProbes={modelProbes}
        busy={busy}
        onToggleCapability={(model, capability: ModelCapability, enabled) =>
          void act(() => jsonRequest(`/api/models/${model.id}`, jsonInit("PATCH", { [capability]: enabled })))
        }
        onTestModel={model => void testCatalogModel(model)}
        onDeleteModel={model =>
          void act(async () => {
            await jsonRequest(`/api/models/${model.id}`, { method: "DELETE" });
            setModelProbes(({ [model.id]: _, ...rest }) => rest);
          })
        }
        onCreateModel={(payload: ModelFormState) =>
          act(
            () => jsonRequest("/api/models", jsonInit("POST", payload)),
            "模型已加入目录，可直接设为当前使用",
          )
        }
      />
    </div>
  );
}
