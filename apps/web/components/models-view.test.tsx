// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ModelsView } from "./models-view";

const channels = [{
  id: "ch-1", name: "本地 Ollama", provider: "ollama" as const,
  base_url: "http://localhost:11434", api_key: "****abcd", enabled: true,
}];

const models = [{
  id: "m-1", channel_id: "ch-1", channel_name: "本地 Ollama", channel_provider: "ollama",
  model_id: "qwen3:4b", display_name: "问答模型", chat: true, embedding: false,
  rerank: false, enabled: true, priority: 100,
}];

function setNativeInputValue(element: HTMLInputElement | HTMLSelectElement, value: string) {
  const prototype = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(prototype, "value");
  descriptor?.set?.call(element, value);
  element.dispatchEvent(new Event("input", { bubbles: true }));
  element.dispatchEvent(new Event("change", { bubbles: true }));
}

function findButton(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(item => item.textContent?.trim() === label);
  if (!button) throw new Error(`Button "${label}" not found`);
  return button;
}

function mockApi(
  source: "env" | "database",
  customHandler?: (url: string, init?: RequestInit) => Response | Promise<Response> | null,
) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const custom = customHandler ? await customHandler(url, init) : null;
    if (custom) return custom;

    const payload = url.includes("/api/model-channels")
      ? { channels }
      : url.includes("/api/models")
        ? { models }
        : {
            source,
            chat_model_id: source === "database" ? "m-1" : null,
            fallback_chat_model_id: null,
            embedding_model_id: null,
            rerank_model_id: null,
            chat_label: "qwen3:4b",
            fallback_chat_label: "gemma3",
            embedding_label: "bge-m3",
            rerank_label: "",
          };
    return new Response(JSON.stringify(payload), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("ModelsView", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    if (!HTMLElement.prototype.hasPointerCapture) {
      HTMLElement.prototype.hasPointerCapture = () => false;
    }
    if (!HTMLElement.prototype.releasePointerCapture) {
      HTMLElement.prototype.releasePointerCapture = () => undefined;
    }
    if (!HTMLElement.prototype.scrollIntoView) {
      HTMLElement.prototype.scrollIntoView = () => undefined;
    }
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
    vi.unstubAllGlobals();
  });

  it("shows env defaults and offers to import them into the database", async () => {
    mockApi("env");
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    expect(container.textContent).toContain("仍在使用 .env 默认值");
    expect(container.textContent).toContain("从 .env 导入为可编辑配置");
    expect(container.textContent).toContain("本地 Ollama");
    expect(container.textContent).toContain("qwen3:4b");
    act(() => root.unmount());
  });

  it("marks saved database configuration as active", async () => {
    mockApi("database");
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    expect(container.textContent).toContain("数据库配置生效中");
    expect(container.querySelector('button[role="combobox"][aria-label="问答模型"]')?.getAttribute("disabled")).toBeNull();
    act(() => root.unmount());
  });

  it("tests connectivity for an unsaved channel draft and renders inline latency and Ollama models", async () => {
    const fetchMock = mockApi("database", (url, init) => {
      if (url === "/api/model-channels/test" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            reachable: true,
            latency_ms: 37,
            endpoint: "http://localhost:11434/api/tags",
            models: ["qwen3:4b", "bge-m3:latest"],
            discovered: [
              {
                model_id: "qwen3:4b",
                size_bytes: Math.round(2.5 * 1024 ** 3),
                parameter_size: "4B",
                chat: true,
                embedding: false,
                rerank: false,
              },
              {
                model_id: "bge-m3:latest",
                size_bytes: Math.round(1.1 * 1024 ** 3),
                parameter_size: "567M",
                chat: false,
                embedding: true,
                rerank: false,
              },
            ],
            detail: "ok",
          }),
          { status: 200 },
        );
      }
      return null;
    });
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const channelForm = container.querySelectorAll("form")[0];
    const testButton = findButton(channelForm, "测试连通性");
    await act(async () => {
      testButton.click();
    });

    const testCall = fetchMock.mock.calls.find(([url]) => url === "/api/model-channels/test");
    expect(testCall).toBeDefined();
    expect(JSON.parse(String(testCall?.[1]?.body))).toEqual({
      provider: "ollama",
      base_url: "http://localhost:11434",
      api_key: "",
      channel_id: null,
    });
    expect(container.textContent).toContain("已连通 · 37 ms");
    expect(container.textContent).toContain("qwen3:4b");
    expect(container.textContent).toContain("bge-m3:latest");
    act(() => root.unmount());
  });

  it("edits an existing channel and sends PATCH /api/model-channels/ch-1", async () => {
    const fetchMock = mockApi("database", (url, init) => {
      if (url === "/api/model-channels/ch-1" && init?.method === "PATCH") {
        return new Response(JSON.stringify({ id: "ch-1" }), { status: 200 });
      }
      return null;
    });
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const tableBody = container.querySelector("tbody");
    if (!tableBody) throw new Error("tbody not found");
    await act(async () => {
      findButton(tableBody, "编辑").click();
    });

    expect(container.textContent).toContain("正在编辑渠道「本地 Ollama」");

    const channelForm = container.querySelectorAll("form")[0];
    const nameInput = channelForm.querySelector('input[placeholder="渠道名称"]') as HTMLInputElement;
    const urlInput = channelForm.querySelector('input[placeholder*="localhost:11434"]') as HTMLInputElement;

    await act(async () => {
      setNativeInputValue(nameInput, "公司内网 Ollama");
      setNativeInputValue(urlInput, "http://10.0.0.8:11434");
    });

    await act(async () => {
      findButton(channelForm, "保存修改").click();
    });

    const patchCall = fetchMock.mock.calls.find(
      ([url, init]) => url === "/api/model-channels/ch-1" && init?.method === "PATCH",
    );
    expect(patchCall).toBeDefined();
    expect(JSON.parse(String(patchCall?.[1]?.body))).toEqual({
      name: "公司内网 Ollama",
      provider: "ollama",
      base_url: "http://10.0.0.8:11434",
      api_key: "",
    });
    act(() => root.unmount());
  });

  it("discovers models on a saved Ollama channel and imports a selected embedding model", async () => {
    const fetchMock = mockApi("database", (url, init) => {
      if (url === "/api/model-channels/ch-1/discover" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            reachable: true,
            latency_ms: 19,
            endpoint: "http://localhost:11434/api/tags",
            models: ["qwen3:4b", "bge-m3:latest"],
            discovered: [
              {
                model_id: "qwen3:4b",
                size_bytes: Math.round(2.5 * 1024 ** 3),
                parameter_size: "4B",
                chat: true,
                embedding: false,
                rerank: false,
              },
              {
                model_id: "bge-m3:latest",
                size_bytes: Math.round(1.1 * 1024 ** 3),
                parameter_size: "567M",
                chat: false,
                embedding: true,
                rerank: false,
              },
            ],
            detail: "ok",
          }),
          { status: 200 },
        );
      }
      if (url === "/api/models" && init?.method === "POST") {
        return new Response(JSON.stringify({ id: "m-2" }), { status: 201 });
      }
      return null;
    });
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const channelTbody = container.querySelectorAll("tbody")[0];
    await act(async () => {
      findButton(channelTbody, "测试连通性").click();
    });

    expect(channelTbody.textContent).toContain("已连通 · 19 ms · 2 个模型");
    expect(channelTbody.textContent).toContain("bge-m3:latest");
    expect(channelTbody.textContent).toContain("已加入");

    await act(async () => {
      findButton(channelTbody, "加入模型").click();
    });

    const postModelCall = fetchMock.mock.calls.find(
      ([url, init]) => url === "/api/models" && init?.method === "POST",
    );
    expect(postModelCall).toBeDefined();
    expect(JSON.parse(String(postModelCall?.[1]?.body))).toEqual({
      channel_id: "ch-1",
      model_id: "bge-m3:latest",
      display_name: "bge-m3:latest",
      chat: false,
      embedding: true,
      rerank: false,
    });
    act(() => root.unmount());
  });

  it("auto-saves active model selection in env mode and shows 已自动保存 status", async () => {
    const fetchMock = mockApi("env", (url, init) => {
      if (url === "/api/model-settings" && init?.method === "PATCH") {
        return new Response(
          JSON.stringify({
            source: "database",
            chat_model_id: "m-1",
            fallback_chat_model_id: null,
            embedding_model_id: null,
            rerank_model_id: null,
            chat_label: "qwen3:4b",
            fallback_chat_label: "",
            embedding_label: "",
            rerank_label: "",
          }),
          { status: 200 },
        );
      }
      return null;
    });
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    expect(Array.from(container.querySelectorAll("button")).find(b => b.textContent?.trim() === "保存选择")).toBeUndefined();
    expect(container.querySelector('[role="status"]')?.textContent).toBe("已自动保存");

    const chatTrigger = container.querySelector('button[role="combobox"][aria-label="问答模型"]') as HTMLButtonElement;
    await act(async () => {
      chatTrigger.focus();
      chatTrigger.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    const option = Array.from(document.body.querySelectorAll('[role="option"]')).find(item =>
      item.textContent?.includes("问答模型"),
    ) as HTMLElement | undefined;
    if (!option) throw new Error("Select option for 问答模型 not found");
    await act(async () => {
      option.click();
    });

    const patchSettingsCall = fetchMock.mock.calls.find(
      ([url, init]) => url === "/api/model-settings" && init?.method === "PATCH",
    );
    expect(patchSettingsCall).toBeDefined();
    expect(JSON.parse(String(patchSettingsCall?.[1]?.body))).toEqual({
      chat_model_id: "m-1",
      fallback_chat_model_id: null,
      embedding_model_id: null,
      rerank_model_id: null,
    });
    expect(container.querySelector('[role="status"]')?.textContent).toBe("已自动保存");
    act(() => root.unmount());
  });

  it("tests an individual catalog model and renders inline latency on success and diagnostics on failure", async () => {
    let attempt = 0;
    const fetchMock = mockApi("database", (url, init) => {
      if (url === "/api/model-channels/test" && init?.method === "POST") {
        attempt += 1;
        if (attempt === 1) {
          return new Response(
            JSON.stringify({
              reachable: true,
              latency_ms: 84,
              endpoint: "http://localhost:11434/api/chat",
              models: ["qwen3:4b"],
              detail: "ok",
            }),
            { status: 200 },
          );
        }
        return new Response(
          JSON.stringify({
            reachable: false,
            latency_ms: 15,
            endpoint: "http://localhost:11434/api/chat",
            status_code: 404,
            models: [],
            detail: "model 'qwen3:4b' not found, try running `ollama pull qwen3:4b`",
          }),
          { status: 200 },
        );
      }
      return null;
    });
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const modelTbody = container.querySelectorAll("tbody")[1];
    const testButton = findButton(modelTbody, "测试");

    await act(async () => {
      testButton.click();
    });

    const testCall = fetchMock.mock.calls.find(([url]) => url === "/api/model-channels/test");
    expect(testCall).toBeDefined();
    expect(JSON.parse(String(testCall?.[1]?.body))).toEqual({
      channel_id: "ch-1",
      provider: "ollama",
      base_url: "http://localhost:11434",
      model_id: "qwen3:4b",
      capability: "chat",
    });
    expect(modelTbody.textContent).toContain("已连通 · 84 ms");

    await act(async () => {
      findButton(modelTbody, "测试").click();
    });

    expect(modelTbody.textContent).toContain("失败");
    expect(modelTbody.textContent).toContain("HTTP 404");
    expect(modelTbody.textContent).toContain("ollama pull qwen3:4b");
    act(() => root.unmount());
  });

  it("sends optional test model_id when testing a channel draft", async () => {
    const fetchMock = mockApi("database", (url, init) => {
      if (url === "/api/model-channels/test" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            reachable: true,
            latency_ms: 112,
            endpoint: "https://relay.example.com/v1/chat/completions",
            models: ["deepseek-chat"],
            detail: "ok",
          }),
          { status: 200 },
        );
      }
      return null;
    });
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const channelForm = container.querySelectorAll("form")[0];
    const urlInput = channelForm.querySelector('input[placeholder*="localhost:11434"]') as HTMLInputElement;
    const testModelInput = channelForm.querySelector('input[aria-label="测试模型 ID"]') as HTMLInputElement;

    await act(async () => {
      setNativeInputValue(urlInput, "https://relay.example.com/v1");
      setNativeInputValue(testModelInput, "deepseek-chat");
    });

    await act(async () => {
      findButton(channelForm, "测试连通性").click();
    });

    const testCall = fetchMock.mock.calls.find(([url]) => url === "/api/model-channels/test");
    expect(testCall).toBeDefined();
    expect(JSON.parse(String(testCall?.[1]?.body))).toEqual({
      provider: "ollama",
      base_url: "https://relay.example.com/v1",
      api_key: "",
      channel_id: null,
      model_id: "deepseek-chat",
    });
    expect(container.textContent).toContain("已连通 · 112 ms");
    expect(container.textContent).toContain("deepseek-chat");
    act(() => root.unmount());
  });

  it("shows an error state with retry button when initial load fails", async () => {
    let shouldFail = true;
    mockApi("database", () => {
      if (shouldFail) {
        return new Response(JSON.stringify({ detail: "后端不可达" }), { status: 503 });
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const alert = container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain("后端不可达");

    shouldFail = false;
    await act(async () => {
      findButton(container, "重试").click();
    });

    expect(container.querySelector('[role="alert"]')).toBeNull();
    expect(container.textContent).toContain("数据库配置生效中");
    act(() => root.unmount());
  });

  it("requires inline confirmation before deleting a channel and masks API key input", async () => {
    const fetchMock = mockApi("database", (url, init) => {
      if (url === "/api/model-channels/ch-1" && init?.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      return null;
    });

    const root = createRoot(container);
    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const apiKeyInput = container.querySelector<HTMLInputElement>('input[aria-label="API 密钥"]');
    expect(apiKeyInput?.type).toBe("password");
    expect(apiKeyInput?.autocomplete).toBe("new-password");

    const channelTbody = container.querySelectorAll("tbody")[0];
    await act(async () => {
      findButton(channelTbody, "删除").click();
    });
    expect(
      fetchMock.mock.calls.filter(([url, init]) => url === "/api/model-channels/ch-1" && init?.method === "DELETE"),
    ).toHaveLength(0);

    await act(async () => {
      findButton(channelTbody, "确认删除").click();
    });
    expect(
      fetchMock.mock.calls.filter(([url, init]) => url === "/api/model-channels/ch-1" && init?.method === "DELETE"),
    ).toHaveLength(1);
    act(() => root.unmount());
  });

  it("clears api_key on origin change and omits channel_id when testing a changed origin", async () => {
    const fetchMock = mockApi("database", (url, init) => {
      if (url === "/api/model-channels/test" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            reachable: true,
            latency_ms: 10,
            endpoint: "https://localhost:11434/api/tags",
            models: [],
            detail: "ok",
          }),
          { status: 200 },
        );
      }
      return null;
    });
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    const tableBody = container.querySelector("tbody")!;
    await act(async () => {
      findButton(tableBody, "编辑").click();
    });

    const channelForm = container.querySelectorAll("form")[0];
    const urlInput = channelForm.querySelector('input[aria-label="接口地址"]') as HTMLInputElement;
    const keyInput = channelForm.querySelector('input[aria-label="API 密钥"]') as HTMLInputElement;

    await act(async () => {
      setNativeInputValue(keyInput, "secret-token");
    });
    expect(keyInput.value).toBe("secret-token");

    // Scheme change alone (same host) must clear key and omit channel_id on test
    await act(async () => {
      setNativeInputValue(urlInput, "https://localhost:11434");
    });
    expect(keyInput.value).toBe("");

    await act(async () => {
      findButton(channelForm, "测试连通性").click();
    });

    const testCall = fetchMock.mock.calls.find(([url]) => url === "/api/model-channels/test");
    expect(JSON.parse(String(testCall?.[1]?.body))).toEqual({
      provider: "ollama",
      base_url: "https://localhost:11434",
      api_key: "",
      channel_id: null,
    });
    act(() => root.unmount());
  });

  it("renders geometric Models Skeleton while initial configuration is loading", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    const root = createRoot(container);

    await act(async () => {
      root.render(<ModelsView onNotice={() => undefined} />);
    });

    expect(container.querySelector('[role="status"][aria-label="正在加载模型配置"]')).toBeTruthy();
    act(() => root.unmount());
  });
});
