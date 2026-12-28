"use client";

import { Fragment, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
    return (
      <Badge className="rounded-full border-[#dfeae6] bg-[#f2f7f5] px-2.5 py-0.5 text-xs font-medium text-[#526662]">
        测试中…
      </Badge>
    );
  }
  if (probe.status === "ok") {
    return (
      <Badge className="rounded-full border-[#c4e8d5] bg-[#eaf8f0] px-2.5 py-0.5 text-xs font-medium tabular-nums text-[#156944]">
        已连通 · {probe.latencyMs} ms · {probe.models.length} 个模型
      </Badge>
    );
  }
  return (
    <Badge className="rounded-full border-[#f3ced0] bg-[#fdf1f1] px-2.5 py-0.5 text-xs font-medium text-[#b42c33]">
      连接失败
    </Badge>
  );
}

const ACTION_BTN_CLASS =
  "h-7 rounded-md px-2 text-xs font-normal text-[#465b57] hover:bg-[#edf5f2] hover:text-[#162422]";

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
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const cancelDeleteRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (confirmDeleteId) cancelDeleteRef.current?.focus();
  }, [confirmDeleteId]);

  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <h2 className="text-[15px] font-semibold text-[#162422]">API 渠道</h2>
          <span className="inline-flex items-center rounded-full border border-[#dfeae6] bg-[#f4f8f6] px-2 py-0.5 text-xs font-medium tabular-nums text-[#5b6e6a]">
            {channels.length}
          </span>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-[#dfeae6] bg-white">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[780px] text-left text-sm">
            <thead className="border-b border-[#e5eeeb] text-xs font-normal text-[#60736f]">
              <tr>
                <th className="px-4 py-2.5 font-normal">名称</th>
                <th className="px-4 py-2.5 font-normal">类型</th>
                <th className="px-4 py-2.5 font-normal">地址</th>
                <th className="px-4 py-2.5 font-normal">密钥</th>
                <th className="px-4 py-2.5 text-right font-normal">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#edf3f1]">
              {channels.map(channel => {
                const probe = channelProbes[channel.id];
                return (
                  <Fragment key={channel.id}>
                    <tr className="transition-colors hover:bg-[#f8fbfa]">
                      <td className="px-4 py-3.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-[#162422]">{channel.name}</span>
                          {!channel.enabled && (
                            <span className="inline-flex items-center rounded-full border border-[#dfeae6] bg-[#f2f7f5] px-2 py-0.5 text-[11px] text-[#6d807c]">
                              已停用
                            </span>
                          )}
                          <ChannelProbeBadge probe={probe} />
                        </div>
                      </td>
                      <td className="px-4 py-3.5">
                        {channel.provider === "ollama" ? (
                          <span className="inline-flex items-center rounded-full border border-[#c7e4dc] bg-[#e6f4f1] px-2.5 py-0.5 text-xs font-medium text-[#145e55]">
                            本地 Ollama
                          </span>
                        ) : (
                          <span className="inline-flex items-center rounded-full border border-[#dce6ea] bg-[#eef3f5] px-2.5 py-0.5 text-xs font-medium text-[#42555f]">
                            OpenAI 兼容
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3.5 font-mono text-xs text-[#5b6e6a]">
                        {channel.base_url}
                      </td>
                      <td className="px-4 py-3.5 font-mono text-xs text-[#6d807c]">
                        {channel.api_key || "—"}
                      </td>
                      <td className="px-4 py-3.5 text-right">
                        {confirmDeleteId === channel.id ? (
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
                                onDelete(channel);
                              }}
                            >
                              确认删除
                            </Button>
                            <Button
                              ref={cancelDeleteRef}
                              variant="ghost"
                              className={ACTION_BTN_CLASS}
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
                              className={ACTION_BTN_CLASS}
                              disabled={busy || probe?.status === "testing"}
                              onClick={() => onProbe(channel)}
                            >
                              测试连通性
                            </Button>
                            <Button
                              variant="ghost"
                              className={ACTION_BTN_CLASS}
                              disabled={busy}
                              onClick={() => onSync(channel)}
                            >
                              同步模型
                            </Button>
                            <Button
                              variant="ghost"
                              className={ACTION_BTN_CLASS}
                              disabled={busy}
                              onClick={() => onEdit(channel)}
                            >
                              编辑
                            </Button>
                            <Button
                              variant="ghost"
                              className={ACTION_BTN_CLASS}
                              disabled={busy}
                              onClick={() => onToggleEnabled(channel)}
                            >
                              {channel.enabled ? "停用" : "启用"}
                            </Button>
                            <Button
                              variant="ghost"
                              className="h-7 rounded-md px-2 text-xs font-normal text-[#5b6e6a] hover:bg-[#fdf1f1] hover:text-[#b42c33]"
                              disabled={busy}
                              onClick={() => setConfirmDeleteId(channel.id)}
                            >
                              删除
                            </Button>
                          </div>
                        )}
                      </td>
                    </tr>

                    {probe && (probe.status === "ok" || probe.status === "error") && (
                      <tr className="bg-[#f7fbf9]">
                        <td colSpan={5} className="px-4 py-3.5">
                          {probe.status === "error" ? (
                            <div className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-[#f3ced0] bg-[#fdf1f1] p-3.5 text-xs text-[#9c252b]">
                              <div className="space-y-1">
                                <div className="flex flex-wrap items-center gap-2 font-medium">
                                  <span>连接失败</span>
                                  {probe.statusCode && (
                                    <Badge className="rounded-full border-[#f3ced0] bg-white px-2 py-0.5 text-[11px] tabular-nums text-[#b42c33]">
                                      HTTP {probe.statusCode}
                                    </Badge>
                                  )}
                                  {probe.latencyMs > 0 && (
                                    <span className="tabular-nums text-[#b42c33]">
                                      {probe.latencyMs} ms
                                    </span>
                                  )}
                                  {probe.endpoint && (
                                    <span className="font-mono text-[#b42c33]">{probe.endpoint}</span>
                                  )}
                                </div>
                                <p className="text-[#9c252b]/90">{probe.detail}</p>
                              </div>
                              <Button
                                type="button"
                                variant="ghost"
                                className="h-7 rounded-md px-2 text-xs text-[#b42c33] hover:bg-[#fae2e3]"
                                onClick={() => onDismissProbe(channel.id)}
                              >
                                收起
                              </Button>
                            </div>
                          ) : (
                            <div className="rounded-lg border border-[#d7e8e2] bg-white p-3.5">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-2 text-xs">
                                  <Badge className="rounded-full border-[#c4e8d5] bg-[#eaf8f0] px-2.5 py-0.5 font-medium tabular-nums text-[#156944]">
                                    已连通 · {probe.latencyMs} ms
                                  </Badge>
                                  {probe.endpoint && (
                                    <span className="font-mono text-[#5b6e6a]">{probe.endpoint}</span>
                                  )}
                                  <span className="tabular-nums text-[#5b6e6a]">
                                    发现 {probe.models.length} 个模型
                                  </span>
                                </div>
                                <div className="flex items-center gap-1.5">
                                  {probe.models.length > 0 && (
                                    <Button
                                      type="button"
                                      variant="outline"
                                      className="h-7 rounded-md border-[#c7e4dc] bg-[#f3faf8] px-2.5 text-xs font-medium text-[#145e55] hover:border-[#a7d5c8] hover:bg-[#e6f4f1]"
                                      disabled={busy}
                                      onClick={() => onSync(channel)}
                                    >
                                      一键同步全部
                                    </Button>
                                  )}
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    className={ACTION_BTN_CLASS}
                                    onClick={() => onDismissProbe(channel.id)}
                                  >
                                    收起
                                  </Button>
                                </div>
                              </div>

                              {probe.models.length === 0 ? (
                                <p className="mt-3 text-xs text-[#5b6e6a]">
                                  该渠道可连通，但未返回可发现的模型；可先在 Ollama 拉取模型，或在下方手动添加。
                                </p>
                              ) : (
                                <div className="mt-3 divide-y divide-[#edf3f1] rounded-lg border border-[#e3edea] bg-[#fbfdfc]">
                                  {probe.models.map(item => {
                                    const exists = isModelInCatalog(channel.id, item.model_id, models);
                                    const sizeLabel = formatModelSize(item.size_bytes);
                                    return (
                                      <div
                                        key={item.model_id}
                                        className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs"
                                      >
                                        <div className="flex flex-wrap items-center gap-1.5">
                                          <span className="font-mono font-medium text-[#162422]">
                                            {item.model_id}
                                          </span>
                                          {item.parameter_size && (
                                            <Badge className="rounded-full border-[#dfeae6] bg-[#f2f7f5] px-2 py-0.5 text-[11px] tabular-nums text-[#526662]">
                                              {item.parameter_size}
                                            </Badge>
                                          )}
                                          {sizeLabel && (
                                            <Badge className="rounded-full border-[#dfeae6] bg-[#f2f7f5] px-2 py-0.5 text-[11px] tabular-nums text-[#526662]">
                                              {sizeLabel}
                                            </Badge>
                                          )}
                                          {capabilityLabels(item).map(label => (
                                            <Badge
                                              key={label}
                                              className="rounded-full border-[#c7e4dc] bg-[#e6f4f1] px-2 py-0.5 text-[11px] text-[#145e55]"
                                            >
                                              {label}
                                            </Badge>
                                          ))}
                                        </div>
                                        {exists ? (
                                          <Badge className="rounded-full border-[#c4e8d5] bg-[#eaf8f0] px-2.5 py-0.5 text-[11px] font-medium text-[#156944]">
                                            已加入
                                          </Badge>
                                        ) : (
                                          <Button
                                            type="button"
                                            variant="outline"
                                            className="h-7 rounded-md border-[#d7e5e0] bg-white px-2.5 text-xs font-medium text-[#145e55] hover:border-[#b7d6cc] hover:bg-[#edf6f3]"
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
                  <td colSpan={5} className="px-4 py-10 text-center text-sm text-[#5b6e6a]">
                    还没有渠道。可以先从 .env 导入，或在下方选择预设新建一个。
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
