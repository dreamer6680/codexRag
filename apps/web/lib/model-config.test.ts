import { describe, expect, it } from "vitest";
import {
  CHANNEL_PRESETS,
  IDLE_PROBE,
  INITIAL_CHANNEL_FORM,
  INITIAL_MODEL_FORM,
  type CatalogModel,
  type ChannelDiscoveryResult,
  type ModelChannel,
  type ModelSettings,
  canSaveModelSettings,
  capabilityLabels,
  formatModelSize,
  formatProbeNotice,
  isModelInCatalog,
  normalizeDiscoveredModels,
  primaryCapability,
  resolveSelectedChannelId,
  toProbeState,
} from "./model-config";

describe("model-config", () => {
  it("provides presets for local Ollama, OpenAI, DeepSeek, and custom APIs", () => {
    expect(CHANNEL_PRESETS.map(preset => preset.id)).toEqual([
      "ollama",
      "openai",
      "deepseek",
      "custom",
    ]);
    const ollama = CHANNEL_PRESETS.find(preset => preset.id === "ollama");
    const deepseek = CHANNEL_PRESETS.find(preset => preset.id === "deepseek");
    expect(ollama).toMatchObject({
      label: "本地 Ollama",
      provider: "ollama",
      base_url: "http://localhost:11434",
    });
    expect(deepseek).toMatchObject({
      label: "DeepSeek",
      provider: "openai_compatible",
      base_url: "https://api.deepseek.com/v1",
    });
  });

  it("normalizes structured discovered models when present", () => {
    const result: ChannelDiscoveryResult = {
      models: ["qwen3:4b", "bge-m3:latest"],
      discovered: [
        {
          model_id: "qwen3:4b",
          size_bytes: 2_600_000_000,
          family: "qwen3",
          parameter_size: "4B",
          chat: true,
          embedding: false,
          rerank: false,
        },
        {
          model_id: "bge-m3:latest",
          size_bytes: 1_200_000_000,
          parameter_size: "567M",
          chat: false,
          embedding: true,
          rerank: false,
        },
      ],
      reachable: true,
      detail: "ok",
    };

    expect(normalizeDiscoveredModels(result)).toEqual([
      {
        model_id: "qwen3:4b",
        size_bytes: 2_600_000_000,
        family: "qwen3",
        parameter_size: "4B",
        chat: true,
        embedding: false,
        rerank: false,
      },
      {
        model_id: "bge-m3:latest",
        size_bytes: 1_200_000_000,
        family: undefined,
        parameter_size: "567M",
        chat: false,
        embedding: true,
        rerank: false,
      },
    ]);
  });

  it("falls back to capability guessing when discovered metadata is absent", () => {
    const result: ChannelDiscoveryResult = {
      models: ["qwen3:4b", "bge-m3:latest", "nomic-embed-text", "bge-reranker-v2"],
      reachable: true,
      detail: "ok",
    };

    expect(normalizeDiscoveredModels(result)).toEqual([
      { model_id: "qwen3:4b", chat: true, embedding: false, rerank: false },
      { model_id: "bge-m3:latest", chat: false, embedding: true, rerank: false },
      { model_id: "nomic-embed-text", chat: false, embedding: true, rerank: false },
      { model_id: "bge-reranker-v2", chat: false, embedding: false, rerank: true },
    ]);
  });

  it("maps discovery responses into ok and error probe states", () => {
    const okState = toProbeState({
      models: ["qwen3:4b"],
      reachable: true,
      latency_ms: 42.4,
      endpoint: "http://localhost:11434/api/tags",
      detail: "ok",
    });
    expect(okState).toEqual({
      status: "ok",
      latencyMs: 42,
      endpoint: "http://localhost:11434/api/tags",
      models: [{ model_id: "qwen3:4b", chat: true, embedding: false, rerank: false }],
    });
    expect(formatProbeNotice("本地 Ollama", okState)).toContain("42 ms");
    expect(formatProbeNotice("本地 Ollama", okState)).toContain("qwen3:4b");

    const errorState = toProbeState({
      models: [],
      reachable: false,
      latency_ms: 120,
      endpoint: "https://api.example.com/v1/models",
      status_code: 401,
      detail: "Invalid API key",
    });
    expect(errorState).toEqual({
      status: "error",
      latencyMs: 120,
      endpoint: "https://api.example.com/v1/models",
      statusCode: 401,
      detail: "Invalid API key",
    });
    expect(formatProbeNotice("OpenAI", errorState)).toContain("HTTP 401");
    expect(formatProbeNotice("OpenAI", errorState)).toContain("Invalid API key");
  });

  it("keeps a valid selected channel id and falls back when removed", () => {
    const channels: ModelChannel[] = [
      { id: "ch-1", name: "Ollama", provider: "ollama", base_url: "http://localhost:11434", api_key: "", enabled: true },
      { id: "ch-2", name: "OpenAI", provider: "openai_compatible", base_url: "https://api.openai.com/v1", api_key: "****1234", enabled: true },
    ];

    expect(resolveSelectedChannelId("ch-2", channels)).toBe("ch-2");
    expect(resolveSelectedChannelId("ch-deleted", channels)).toBe("ch-1");
    expect(resolveSelectedChannelId("", channels)).toBe("ch-1");
    expect(resolveSelectedChannelId("ch-1", [])).toBe("");
  });

  it("allows saving model settings in database mode or once any model is selected in env mode", () => {
    const baseSettings: ModelSettings = {
      source: "env",
      chat_model_id: null,
      fallback_chat_model_id: null,
      embedding_model_id: null,
      rerank_model_id: null,
      chat_label: "qwen3:4b",
      fallback_chat_label: "",
      embedding_label: "bge-m3",
      rerank_label: "",
    };

    expect(canSaveModelSettings(null, false)).toBe(false);
    expect(canSaveModelSettings(baseSettings, false)).toBe(false);
    expect(canSaveModelSettings({ ...baseSettings, chat_model_id: "m-1" }, false)).toBe(true);
    expect(canSaveModelSettings({ ...baseSettings, chat_model_id: "m-1" }, true)).toBe(false);
    expect(canSaveModelSettings({ ...baseSettings, source: "database" }, false)).toBe(true);
  });

  it("checks catalog membership by channel id and model id", () => {
    const catalog: CatalogModel[] = [
      {
        id: "m-1",
        channel_id: "ch-1",
        channel_name: "本地 Ollama",
        channel_provider: "ollama",
        model_id: "qwen3:4b",
        display_name: "qwen3:4b",
        chat: true,
        embedding: false,
        rerank: false,
        enabled: true,
        priority: 100,
      },
    ];

    expect(isModelInCatalog("ch-1", "qwen3:4b", catalog)).toBe(true);
    expect(isModelInCatalog("ch-2", "qwen3:4b", catalog)).toBe(false);
    expect(isModelInCatalog("ch-1", "bge-m3:latest", catalog)).toBe(false);
  });

  it("formats model sizes cleanly and returns empty string for missing or zero values", () => {
    expect(formatModelSize(null)).toBe("");
    expect(formatModelSize(undefined)).toBe("");
    expect(formatModelSize(0)).toBe("");
    expect(formatModelSize(Math.round(1.1 * 1024 ** 3))).toBe("1.1 GB");
    expect(formatModelSize(680 * 1024 ** 2)).toBe("680 MB");
  });

  it("derives capability labels and primary capability in chat -> embedding -> rerank order", () => {
    expect(capabilityLabels({ chat: true, embedding: false, rerank: false })).toEqual(["问答"]);
    expect(capabilityLabels({ chat: true, embedding: true, rerank: true })).toEqual(["问答", "向量", "重排"]);
    expect(capabilityLabels({ chat: false, embedding: false, rerank: false })).toEqual([]);

    expect(primaryCapability({ chat: true, embedding: true, rerank: false })).toBe("chat");
    expect(primaryCapability({ chat: false, embedding: true, rerank: true })).toBe("embedding");
    expect(primaryCapability({ chat: false, embedding: false, rerank: true })).toBe("rerank");
    expect(primaryCapability({ chat: false, embedding: false, rerank: false })).toBe("chat");
  });

  it("exports shared default probe and form states", () => {
    expect(IDLE_PROBE).toEqual({ status: "idle" });
    expect(INITIAL_CHANNEL_FORM).toEqual({
      name: "",
      provider: "ollama",
      base_url: "http://localhost:11434",
      api_key: "",
      test_model_id: "",
    });
    expect(INITIAL_MODEL_FORM).toEqual({
      channel_id: "",
      model_id: "",
      display_name: "",
      chat: true,
      embedding: false,
      rerank: false,
    });
  });
});
