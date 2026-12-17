"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  type CatalogModel,
  type ModelCapability,
  type ModelSettings,
  canSaveModelSettings,
} from "@/lib/model-config";

type SettingsSlotKey =
  | "chat_model_id"
  | "fallback_chat_model_id"
  | "embedding_model_id"
  | "rerank_model_id";

const ACTIVE_MODEL_SLOTS: ReadonlyArray<{
  label: string;
  key: SettingsSlotKey;
  capability: ModelCapability;
}> = [
  { label: "问答模型", key: "chat_model_id", capability: "chat" },
  { label: "备用问答模型", key: "fallback_chat_model_id", capability: "chat" },
  { label: "向量模型", key: "embedding_model_id", capability: "embedding" },
  { label: "重排模型（可选）", key: "rerank_model_id", capability: "rerank" },
];

type ActiveModelsCardProps = {
  settings: ModelSettings;
  models: CatalogModel[];
  busy: boolean;
  onChange: (patch: Partial<ModelSettings>) => void;
  onSave: () => void;
};

export function ActiveModelsCard({
  settings,
  models,
  busy,
  onChange,
  onSave,
}: ActiveModelsCardProps) {
  return (
    <Card className="mt-6 p-5">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-medium">当前使用的模型</h2>
        <Badge
          className={
            settings.source === "database"
              ? "border-emerald-200 bg-emerald-50 text-emerald-700"
              : ""
          }
        >
          {settings.source === "database" ? "数据库配置生效中" : "仍在使用 .env 默认值"}
        </Badge>
      </div>

      <div className="mt-5 grid gap-4 md:grid-cols-2">
        {ACTIVE_MODEL_SLOTS.map(({ label, key, capability }) => {
          const options = models.filter(model => model.enabled && model[capability]);
          return (
            <label key={key} className="block text-sm">
              <span className="font-medium">{label}</span>
              <select
                value={settings[key] || ""}
                disabled={busy || !options.length}
                onChange={event => onChange({ [key]: event.target.value || null })}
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
            </label>
          );
        })}
      </div>

      <div className="mt-5 flex flex-wrap items-center gap-3">
        <Button disabled={!canSaveModelSettings(settings, busy)} onClick={onSave}>
          保存选择
        </Button>
        <span className="text-xs text-zinc-500">
          切换向量模型后，已有向量仍使用旧维度，需要重新上传资料才能检索一致。
        </span>
      </div>
    </Card>
  );
}
