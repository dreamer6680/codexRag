"use client";

import { Fragment } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  type CatalogModel,
  type ChannelProbeState,
  type DiscoveredModel,
  type ModelChannel,
  capabilityLabels,
  formatModelSize,
  isModelInCatalog,
} from "@/lib/model-config";

type ChannelListCardProps = {
  channels: ModelChannel[];
  models: CatalogModel[];
  channelProbes: Record<string, ChannelProbeState>;
  busy: boolean;
  onProbe: (channel: ModelChannel) => void;
  onSync: (channel: ModelChannel) => void;
  onEdit: (channel: ModelChannel) => void;
  onToggleEnabled: (channel: ModelChannel) => void;
  onDelete: (channel: ModelChannel) => void;
  onAddDiscoveredModel: (channel: ModelChannel, discovered: DiscoveredModel) => void;
  onDismissProbe: (channelId: string) => void;
};

function ChannelProbeBadge({ probe }: { probe?: ChannelProbeState }) {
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

export function ChannelListCard({
  channels,
  models,
  channelProbes,
  busy,
  onProbe,
  onSync,
  onEdit,
  onToggleEnabled,
  onDelete,
  onAddDiscoveredModel,
  onDismissProbe,
}: ChannelListCardProps) {
  return (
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
              return (
                <Fragment key={channel.id}>
                  <tr className="border-t">
                    <td className="px-5 py-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{channel.name}</span>
                        {!channel.enabled && <span className="text-xs text-zinc-400">（已停用）</span>}
                        <ChannelProbeBadge probe={probe} />
                      </div>
                    </td>
                    <td className="px-5 py-3 text-zinc-500">
                      {channel.provider === "ollama" ? "本地 Ollama" : "OpenAI 兼容"}
                    </td>
                    <td className="px-5 py-3 font-mono text-xs text-zinc-500">{channel.base_url}</td>
                    <td className="px-5 py-3 font-mono text-xs text-zinc-500">
                      {channel.api_key || "—"}
                    </td>
                    <td className="px-5 py-3 text-right">
                      <div className="flex justify-end gap-1">
                        <Button variant="ghost" disabled={busy} onClick={() => onProbe(channel)}>
                          测试连通性
                        </Button>
                        <Button variant="ghost" disabled={busy} onClick={() => onSync(channel)}>
                          同步模型
                        </Button>
                        <Button variant="ghost" disabled={busy} onClick={() => onEdit(channel)}>
                          编辑
                        </Button>
                        <Button variant="ghost" disabled={busy} onClick={() => onToggleEnabled(channel)}>
                          {channel.enabled ? "停用" : "启用"}
                        </Button>
                        <Button variant="ghost" disabled={busy} onClick={() => onDelete(channel)}>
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
                                {probe.statusCode && (
                                  <Badge className="border-rose-200 bg-white text-rose-700">
                                    HTTP {probe.statusCode}
                                  </Badge>
                                )}
                                {probe.latencyMs > 0 && (
                                  <span className="font-mono text-rose-600">{probe.latencyMs} ms</span>
                                )}
                                {probe.endpoint && (
                                  <span className="font-mono text-rose-600">{probe.endpoint}</span>
                                )}
                              </div>
                              <p>{probe.detail}</p>
                            </div>
                            <Button
                              type="button"
                              variant="ghost"
                              className="h-7 px-2 text-xs text-rose-700"
                              onClick={() => onDismissProbe(channel.id)}
                            >
                              收起
                            </Button>
                          </div>
                        ) : (
                          <div className="rounded-md border border-emerald-200 bg-white p-3">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2 text-xs">
                                <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">
                                  已连通 · {probe.latencyMs} ms
                                </Badge>
                                {probe.endpoint && (
                                  <span className="font-mono text-zinc-500">{probe.endpoint}</span>
                                )}
                                <span className="text-zinc-500">发现 {probe.models.length} 个模型</span>
                              </div>
                              <div className="flex items-center gap-2">
                                {probe.models.length > 0 && (
                                  <Button
                                    type="button"
                                    variant="outline"
                                    className="h-7 px-2.5 text-xs"
                                    disabled={busy}
                                    onClick={() => onSync(channel)}
                                  >
                                    一键同步全部
                                  </Button>
                                )}
                                <Button
                                  type="button"
                                  variant="ghost"
                                  className="h-7 px-2 text-xs"
                                  onClick={() => onDismissProbe(channel.id)}
                                >
                                  收起
                                </Button>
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
                                    <div
                                      key={item.model_id}
                                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs"
                                    >
                                      <div className="flex flex-wrap items-center gap-2">
                                        <span className="font-mono font-medium text-zinc-900">
                                          {item.model_id}
                                        </span>
                                        {item.parameter_size && (
                                          <Badge className="border-zinc-200 bg-zinc-50 text-zinc-600">
                                            {item.parameter_size}
                                          </Badge>
                                        )}
                                        {sizeLabel && (
                                          <Badge className="border-zinc-200 bg-zinc-50 text-zinc-600">
                                            {sizeLabel}
                                          </Badge>
                                        )}
                                        {capabilityLabels(item).map(label => (
                                          <Badge
                                            key={label}
                                            className="border-blue-200 bg-blue-50 text-blue-700"
                                          >
                                            {label}
                                          </Badge>
                                        ))}
                                      </div>
                                      {exists ? (
                                        <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">
                                          已加入
                                        </Badge>
                                      ) : (
                                        <Button
                                          type="button"
                                          variant="outline"
                                          className="h-7 px-2.5 text-xs"
                                          disabled={busy}
                                          onClick={() => onAddDiscoveredModel(channel, item)}
                                        >
                                          加入模型
                                        </Button>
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
                </Fragment>
              );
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
    </Card>
  );
}
