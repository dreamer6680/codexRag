"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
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
    <section className="rounded-xl border border-[#e3edea] bg-[#f6faf8] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-[15px] font-semibold text-[#162422]">当前生效模型</h2>
          <Badge
            className={
              settings.source === "database"
                ? "rounded-full border-[#c4e8d5] bg-[#eaf8f0] px-2.5 py-0.5 text-xs font-medium text-[#156944]"
                : "rounded-full border-[#dfeae6] bg-[#f2f7f5] px-2.5 py-0.5 text-xs font-medium text-[#526662]"
            }
          >
            {settings.source === "database" ? "数据库配置生效中" : "仍在使用 .env 默认值"}
          </Badge>
        </div>

        <Button
          className="h-8 rounded-lg bg-[#187a6e] px-3.5 text-xs font-medium text-white hover:bg-[#13665c] focus-visible:ring-[#187a6e]/30"
          disabled={!canSaveModelSettings(settings, busy)}
          onClick={onSave}
        >
          保存选择
        </Button>
      </div>

      <div className="mt-4 grid gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
        {ACTIVE_MODEL_SLOTS.map(({ label, key, capability }) => {
          const options = models.filter(model => model.enabled && model[capability]);
          const value = settings[key] || "__none__";
          return (
            <div key={key} className="block">
              <span className="block text-xs font-medium text-[#4a5e5a]">{label}</span>
              <div className="mt-1.5">
                <Select
                  value={value}
                  disabled={busy || !options.length}
                  onValueChange={next => onChange({ [key]: next === "__none__" ? null : next })}
                >
                  <SelectTrigger aria-label={label}>
                    <SelectValue placeholder={options.length ? "不设置" : "暂无可用模型"} />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">{options.length ? "不设置" : "暂无可用模型"}</SelectItem>
                    {options.map(model => (
                      <SelectItem key={model.id} value={model.id}>
                        {model.channel_name} / {model.display_name || model.model_id}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          );
        })}
      </div>

      <p className="mt-3.5 text-xs text-[#60736f]">
        切换向量模型后，已有文档向量仍为旧维度，需重新上传资料以保持检索一致。
      </p>
    </section>
  );
}
