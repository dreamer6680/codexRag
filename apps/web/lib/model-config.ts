export type ChannelProvider = "ollama" | "openai_compatible";
export type ModelCapability = "chat" | "embedding" | "rerank";

export type ModelChannel = {
  id: string;
  name: string;
  provider: ChannelProvider;
  base_url: string;
  api_key: string;
  enabled: boolean;
};

export type CatalogModel = {
  id: string;
  channel_id: string;
  channel_name: string;
  channel_provider: string;
  model_id: string;
  display_name: string;
  chat: boolean;
  embedding: boolean;
  rerank: boolean;
  enabled: boolean;
  channel_enabled?: boolean;
  priority: number;
};

export type ModelSettings = {
  source: "env" | "database";
  chat_model_id: string | null;
  fallback_chat_model_id: string | null;
  embedding_model_id: string | null;
  rerank_model_id: string | null;
  chat_label: string;
  fallback_chat_label: string;
  embedding_label: string;
  rerank_label: string;
};

export type DiscoveredModel = {
  model_id: string;
  size_bytes?: number | null;
  family?: string;
  parameter_size?: string;
  chat: boolean;
  embedding: boolean;
  rerank: boolean;
};

export type ChannelDiscoveryResult = {
  models: string[];
  discovered?: DiscoveredModel[];
  reachable: boolean;
  latency_ms?: number;
  endpoint?: string;
  status_code?: number | null;
  detail: string;
};

export type ChannelFormState = {
  name: string;
  provider: ChannelProvider;
  base_url: string;
  api_key: string;
  test_model_id?: string;
};

export type ModelFormState = {
  channel_id: string;
  model_id: string;
  display_name: string;
  chat: boolean;
  embedding: boolean;
  rerank: boolean;
};

export type ChannelPreset = {
  id: "ollama" | "openai" | "deepseek" | "custom";
  label: string;
  name: string;
  provider: ChannelProvider;
  base_url: string;
  apiKeyPlaceholder: string;
};

export type ChannelProbeState =
  | { status: "idle" }
  | { status: "testing" }
  | { status: "ok"; latencyMs: number; endpoint: string; models: DiscoveredModel[] }
  | { status: "error"; latencyMs: number; endpoint: string; statusCode: number | null; detail: string };

export const IDLE_PROBE: ChannelProbeState = { status: "idle" };

export const INITIAL_CHANNEL_FORM: ChannelFormState = {
  name: "",
  provider: "ollama",
  base_url: "http://localhost:11434",
  api_key: "",
  test_model_id: "",
};

export const INITIAL_MODEL_FORM: ModelFormState = {
  channel_id: "",
  model_id: "",
  display_name: "",
  chat: true,
  embedding: false,
  rerank: false,
};

export const CHANNEL_PRESETS: readonly ChannelPreset[] = [
  {
    id: "ollama",
    label: "本地 Ollama",
    name: "本地 Ollama",
    provider: "ollama",
    base_url: "http://localhost:11434",
    apiKeyPlaceholder: "本地 Ollama 通常无需填写",
  },
  {
    id: "openai",
    label: "OpenAI",
    name: "OpenAI",
    provider: "openai_compatible",
    base_url: "https://api.openai.com/v1",
    apiKeyPlaceholder: "sk-...",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    name: "DeepSeek",
    provider: "openai_compatible",
    base_url: "https://api.deepseek.com/v1",
    apiKeyPlaceholder: "sk-...",
  },
  {
    id: "custom",
    label: "自定义 API",
    name: "",
    provider: "openai_compatible",
    base_url: "",
    apiKeyPlaceholder: "API Key（可选，本地兼容网关可留空）",
  },
];

function guessModelCapabilities(modelId: string): Pick<DiscoveredModel, "chat" | "embedding" | "rerank"> {
  const lowered = modelId.toLowerCase();
  if (lowered.includes("rerank")) {
    return { chat: false, embedding: false, rerank: true };
  }
  if (lowered.includes("embed") || lowered.includes("bge-m3")) {
    return { chat: false, embedding: true, rerank: false };
  }
  return { chat: true, embedding: false, rerank: false };
}

export function normalizeDiscoveredModels(result: ChannelDiscoveryResult): DiscoveredModel[] {
  if (Array.isArray(result.discovered) && result.discovered.length > 0) {
    return result.discovered.map(item => ({
      model_id: item.model_id,
      size_bytes: item.size_bytes ?? null,
      family: item.family,
      parameter_size: item.parameter_size,
      chat: Boolean(item.chat),
      embedding: Boolean(item.embedding),
      rerank: Boolean(item.rerank),
    }));
  }

  return (result.models || []).map(modelId => ({
    model_id: modelId,
    ...guessModelCapabilities(modelId),
  }));
}

export function toProbeState(result: ChannelDiscoveryResult): ChannelProbeState {
  const latencyMs =
    typeof result.latency_ms === "number" && Number.isFinite(result.latency_ms)
      ? Math.max(0, Math.round(result.latency_ms))
      : 0;
  const endpoint = result.endpoint || "";

  if (result.reachable) {
    return {
      status: "ok",
      latencyMs,
      endpoint,
      models: normalizeDiscoveredModels(result),
    };
  }

  return {
    status: "error",
    latencyMs,
    endpoint,
    statusCode: typeof result.status_code === "number" ? result.status_code : null,
    detail: result.detail || "连接失败",
  };
}

export function resolveSelectedChannelId(currentId: string, channels: ModelChannel[]): string {
  if (currentId && channels.some(channel => channel.id === currentId)) {
    return currentId;
  }
  return channels[0]?.id ?? "";
}

export function canSaveModelSettings(settings: ModelSettings | null, busy: boolean): boolean {
  return (
    !busy &&
    settings !== null &&
    (settings.source === "database" ||
      Boolean(
        settings.chat_model_id ||
          settings.fallback_chat_model_id ||
          settings.embedding_model_id ||
          settings.rerank_model_id,
      ))
  );
}

export function isModelInCatalog(channelId: string, modelId: string, models: CatalogModel[]): boolean {
  return models.some(model => model.channel_id === channelId && model.model_id === modelId);
}

export function formatModelSize(sizeBytes?: number | null): string {
  if (!sizeBytes || !Number.isFinite(sizeBytes) || sizeBytes <= 0) {
    return "";
  }
  const gigabyte = 1024 ** 3;
  const megabyte = 1024 ** 2;
  const kilobyte = 1024;
  if (sizeBytes >= gigabyte) {
    return `${(sizeBytes / gigabyte).toFixed(1)} GB`;
  }
  if (sizeBytes >= megabyte) {
    return `${Math.round(sizeBytes / megabyte)} MB`;
  }
  if (sizeBytes >= kilobyte) {
    return `${Math.round(sizeBytes / kilobyte)} KB`;
  }
  return `${Math.round(sizeBytes)} B`;
}

export function capabilityLabels(model: Pick<DiscoveredModel, "chat" | "embedding" | "rerank">): string[] {
  const labels: string[] = [];
  if (model.chat) labels.push("问答");
  if (model.embedding) labels.push("向量");
  if (model.rerank) labels.push("重排");
  return labels;
}

export function primaryCapability(
  model: Pick<DiscoveredModel, "chat" | "embedding" | "rerank">,
): ModelCapability {
  if (model.chat) return "chat";
  if (model.embedding) return "embedding";
  if (model.rerank) return "rerank";
  return "chat";
}

export function formatProbeNotice(label: string, state: ChannelProbeState): string {
  const target = label.trim() || "未命名渠道";
  if (state.status === "ok") {
    const names = state.models.slice(0, 6).map(model => model.model_id).join("、");
    const suffix = state.models.length > 6 ? " 等" : "";
    const timing = state.latencyMs > 0 ? `（${state.latencyMs} ms）` : "";
    const preview = names ? `：${names}${suffix}` : "";
    return `「${target}」已连通${timing}，发现 ${state.models.length} 个模型${preview}`;
  }
  if (state.status === "error") {
    const code = state.statusCode ? `（HTTP ${state.statusCode}）` : "";
    return `「${target}」连接失败${code}：${state.detail}`;
  }
  if (state.status === "testing") {
    return `正在测试「${target}」连通性…`;
  }
  return "";
}
