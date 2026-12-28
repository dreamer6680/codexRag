// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentsHubView } from "./agents-hub-view";
import { ApprovalCard } from "./approval-card";
import { BusinessDataView } from "./business-data-view";
import { EvalLabView } from "./eval-lab-view";
import { TenantSwitcher } from "./tenant-switcher";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function setNativeValue(
  element: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement,
  value: string,
) {
  const prototype =
    element instanceof HTMLSelectElement
      ? HTMLSelectElement.prototype
      : element instanceof HTMLTextAreaElement
        ? HTMLTextAreaElement.prototype
        : HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(prototype, "value");
  descriptor?.set?.call(element, value);
  element.dispatchEvent(new Event("input", { bubbles: true }));
  element.dispatchEvent(new Event("change", { bubbles: true }));
}

function findButton(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(
    (item) => item.textContent?.trim() === label,
  );
  if (!button) throw new Error(`Button "${label}" not found`);
  return button;
}

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Platform UI Views", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("renders TenantSwitcher with role, departments, quota bar and fires switch callback", async () => {
    const onSwitch = vi.fn();
    await act(async () => {
      root.render(
        <TenantSwitcher
          tenants={[
            {
              id: "tenant_xinghai",
              slug: "tenant_xinghai",
              name: "星海商贸",
              role: "tenant_admin",
              departments: [{ id: "d1", tenant_id: "tenant_xinghai", name: "售后运营部" }],
            },
            {
              id: "tenant_lingyun",
              slug: "tenant_lingyun",
              name: "凌云医疗科技",
              role: "member",
              departments: [],
            },
          ]}
          activeTenantId="tenant_xinghai"
          usage={{
            tenant_id: "tenant_xinghai",
            used_tokens: 45000,
            monthly_token_quota: 100000,
          }}
          onSwitchTenant={onSwitch}
        />,
      );
    });

    expect(container.textContent).toContain("租户管理员");
    expect(container.textContent).toContain("售后运营部");
    expect(container.textContent).toContain("45%");

    const select = container.querySelector("select") as HTMLSelectElement | null;
    if (select) {
      await act(async () => {
        setNativeValue(select, "tenant_lingyun");
      });
    } else {
      const trigger = container.querySelector('button[aria-label="切换租户"]') as HTMLButtonElement;
      expect(trigger).toBeTruthy();
      await act(async () => {
        trigger.click();
      });
      const option = Array.from(document.body.querySelectorAll("button")).find((btn) =>
        btn.textContent?.includes("凌云医疗科技"),
      );
      expect(option).toBeTruthy();
      await act(async () => {
        option?.click();
      });
    }
    expect(onSwitch).toHaveBeenCalledWith("tenant_lingyun");
  });

  it("submits new Agent Profile form in AgentsHubView with X-Tenant-Id header", async () => {
    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/platform/agents") && method === "GET") {
        return jsonResponse([
          {
            id: "ag-1",
            tenant_id: "tenant_xinghai",
            name: "默认商贸助手",
            mode: "agentic",
            tools: ["knowledge_search"],
            max_tool_calls: 6,
            is_default: true,
          },
        ]);
      }
      if (url.endsWith("/api/platform/connectors") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/memories") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/agents") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        return jsonResponse({
          id: "ag-2",
          tenant_id: "tenant_xinghai",
          ...body,
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    await act(async () => {
      root.render(<AgentsHubView tenantId="tenant_xinghai" />);
    });

    expect(container.textContent).toContain("默认商贸助手");
    const modeTrigger = container.querySelector("#agent-mode-select");
    expect(modeTrigger?.tagName).toBe("BUTTON");
    expect(modeTrigger?.getAttribute("role")).toBe("combobox");

    const nameInput = container.querySelector("#agent-name-input") as HTMLInputElement;
    await act(async () => {
      setNativeValue(nameInput, "星海售后专员");
    });

    const submitBtn = findButton(container, "创建 Agent");
    await act(async () => {
      submitBtn.click();
    });

    expect(container.textContent).toContain("星海售后专员");
    const postCall = fetchMock.mock.calls.find(
      ([url, init]) => String(url).endsWith("/api/platform/agents") && init?.method === "POST",
    );
    expect(postCall).toBeTruthy();
    const headers = new Headers(postCall?.[1]?.headers);
    expect(headers.get("X-Tenant-Id")).toBe("tenant_xinghai");
  });

  it("runs BusinessDataView AI sample preview and batch commit flow", async () => {
    let committed = false;
    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/platform/business-data/schemas")) {
        return jsonResponse([
          {
            entity: "products",
            label: "商品",
            fields: [
              { name: "sku", label: "SKU", type: "string", required: true },
              { name: "supplier_phone", label: "供应商电话", type: "string", sensitive: true },
              { name: "status", label: "状态", type: "string" },
            ],
          },
        ]);
      }
      if (url.includes("/api/platform/business-data/products") && method === "GET") {
        return jsonResponse({
          rows: committed
            ? [
                { id: "p1", sku: "SKU-001", supplier_phone: "138****0001", status: "active" },
                { id: "p2", sku: "SKU-AI-1", supplier_phone: "139****0002", status: "active" },
              ]
            : [{ id: "p1", sku: "SKU-001", supplier_phone: "138****0001", status: "active" }],
        });
      }
      if (url.endsWith("/api/platform/business-data/products/sample-preview") && method === "POST") {
        return jsonResponse({
          entity: "products",
          valid_count: 1,
          invalid_count: 1,
          rows: [
            { row: { sku: "SKU-AI-1", supplier_phone: "139****0002", status: "active" }, errors: [] },
            { row: { sku: "" }, errors: ["sku 不能为空"] },
          ],
        });
      }
      if (url.endsWith("/api/platform/business-data/products/sample-commit") && method === "POST") {
        committed = true;
        return jsonResponse({ inserted: 1 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    await act(async () => {
      root.render(<BusinessDataView tenantId="tenant_xinghai" />);
    });

    expect(container.textContent).toContain("已脱敏");
    expect(container.textContent).toContain("SKU-001");

    const previewBtn = findButton(container, "生成预览");
    await act(async () => {
      previewBtn.click();
    });

    expect(container.textContent).toContain("通过校验：1");
    expect(container.textContent).toContain("校验错误：sku 不能为空");

    const commitBtn = findButton(container, "确认批量写入");
    await act(async () => {
      commitBtn.click();
    });

    expect(container.textContent).toContain("已批量写入 1 条数据");
    expect(container.textContent).toContain("SKU-AI-1");
  });

  it("runs evaluation in EvalLabView and displays security zero-leak gate badge", async () => {
    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/platform/eval/datasets") && method === "GET") {
        return jsonResponse([
          {
            id: "ds-track-a",
            name: "Track A 综合评测",
            track: "track_a",
            item_count: 50,
          },
        ]);
      }
      if (url.endsWith("/api/platform/eval/runs") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/inspection/gaps") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/eval/runs") && method === "POST") {
        return jsonResponse({
          id: "run-1",
          dataset_id: "ds-track-a",
          dataset_name: "Track A 综合评测",
          mode: "agentic",
          accuracy_score: 0.94,
          citation_precision: 0.91,
          avg_latency_ms: 820,
          security_leak_count: 0,
          security_gate_passed: true,
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    await act(async () => {
      root.render(<EvalLabView tenantId="tenant_xinghai" />);
    });

    expect(container.textContent).toContain("Track A 综合评测");

    const runBtn = findButton(container, "运行 Agentic 评测");
    await act(async () => {
      runBtn.click();
    });

    expect(container.textContent).toContain("安全零泄露门禁通过");
    expect(container.textContent).toContain("准确率：94%");
  });

  it("toggles live LLM eval mode, sends execution_mode/max_items, and renders Pipeline vs Agent comparison card", async () => {
    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/platform/eval/datasets") && method === "GET") {
        return jsonResponse([
          {
            id: "ds-track-a",
            name: "Track A 综合评测",
            track: "track_a",
            item_count: 50,
          },
        ]);
      }
      if (url.endsWith("/api/platform/eval/runs") && method === "GET") {
        return jsonResponse([
          {
            id: "run-pipe-1",
            dataset_id: "ds-track-a",
            dataset_name: "Track A 综合评测",
            mode: "pipeline",
            execution_mode: "simulated",
            persisted: true,
            accuracy_score: 0.78,
            citation_precision: 0.82,
            avg_latency_ms: 420,
            security_leak_count: 0,
            security_gate_passed: true,
          },
        ]);
      }
      if (url.endsWith("/api/platform/inspection/gaps") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/eval/runs") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        return jsonResponse({
          id: "run-agent-live-1",
          dataset_id: body.dataset_id,
          dataset_name: "Track A 综合评测",
          mode: body.mode,
          execution_mode: body.execution_mode,
          persisted: true,
          accuracy_score: 0.92,
          citation_precision: 0.9,
          avg_latency_ms: 910,
          security_leak_count: 0,
          security_gate_passed: true,
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    await act(async () => {
      root.render(<EvalLabView tenantId="tenant_xinghai" />);
    });

    const liveToggle = findButton(container, "真实 LLM 评测 (Live · 5 题)");
    expect(liveToggle.getAttribute("aria-pressed")).toBe("true");

    const runBtn = findButton(container, "运行 Agentic 评测");
    await act(async () => {
      runBtn.click();
    });

    const postCall = fetchMock.mock.calls.find(
      ([url, init]) => String(url).endsWith("/api/platform/eval/runs") && init?.method === "POST",
    );
    expect(postCall).toBeTruthy();
    expect(JSON.parse(String(postCall?.[1]?.body))).toEqual({
      dataset_id: "ds-track-a",
      mode: "agentic",
      execution_mode: "live",
      max_items: 5,
      async_run: true,
      enable_thinking: true,
    });

    expect(container.textContent).toContain("Pipeline vs Agent 对比摘要");
    expect(container.textContent).toContain("Pipeline 78%");
    expect(container.textContent).toContain("Agent 92%");
    expect(container.textContent).toContain("+14pp");
    expect(container.textContent).toContain("+8pp");
    expect(container.textContent).toContain("+490ms");
    expect(container.textContent).toContain("双轨零泄露通过");
    expect(container.textContent).toContain("真实 LLM");
    expect(container.textContent).toContain("规则仿真");
    expect(container.textContent).toContain("已持久化");
  });

  it("triggers approve and reject callbacks with note on ApprovalCard", async () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();

    await act(async () => {
      root.render(
        <ApprovalCard
          approval={{
            id: "apr-1",
            tool_name: "workflow_refund_order",
            summary: "为订单 ORD-1001 发起退款 ¥299",
            arguments: { order_id: "ORD-1001", amount: 299 },
            idempotency_key: "idem-ord-1001",
            status: "pending",
          }}
          onApprove={onApprove}
          onReject={onReject}
        />,
      );
    });

    expect(container.textContent).toContain("workflow_refund_order");
    expect(container.textContent).toContain("等待审批");
    expect(container.textContent).toContain("idem-ord-1001");

    const noteInput = container.querySelector('input[aria-label="审批备注"]') as HTMLInputElement;
    await act(async () => {
      setNativeValue(noteInput, "核对物流退回单号无误");
    });

    await act(async () => {
      findButton(container, "批准并执行").click();
    });
    expect(onApprove).toHaveBeenCalledWith("apr-1", "核对物流退回单号无误");

    await act(async () => {
      findButton(container, "拒绝").click();
    });
    expect(onReject).toHaveBeenCalledWith("apr-1", "核对物流退回单号无误");
  });

  it("renders geometric skeletons while platform views are loading", async () => {
    const pendingFetch = vi.fn(() => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", pendingFetch);

    await act(async () => {
      root.render(<AgentsHubView tenantId="tenant_xinghai" />);
    });
    expect(container.querySelector('[role="status"][aria-label="正在加载租户配置"]')).toBeTruthy();

    await act(async () => {
      root.render(<BusinessDataView tenantId="tenant_xinghai" />);
    });
    expect(container.querySelector('[role="status"][aria-label="正在加载业务数据"]')).toBeTruthy();

    await act(async () => {
      root.render(<EvalLabView tenantId="tenant_xinghai" />);
    });
    expect(container.querySelector('[role="status"][aria-label="正在加载评测数据"]')).toBeTruthy();
  });

  it("renders Benchmark DB monitor tab with 6 Before->After KPI delta cards, history table, detail drilldown, and run trigger", async () => {
    const baselineRun = {
      id: "bench-base-1",
      tenant_id: "tenant_xinghai",
      run_tag: "baseline_before",
      mode: "agent" as const,
      dataset_id: "ds-track-a",
      git_sha: "abc1234",
      sample_size: 30,
      avg_retrieval_ms: 240,
      p95_retrieval_ms: 480,
      avg_rerank_ms: 95,
      avg_llm_ms: 1465,
      avg_total_ms: 1800,
      p95_total_ms: 2900,
      avg_prompt_tokens: 1800,
      avg_completion_tokens: 600,
      avg_total_tokens: 2400,
      recall_at_k: 0.74,
      mrr: 0.65,
      accuracy: 0.78,
      citation_precision: 0.8,
      refusal_accuracy: 0.85,
      cache_hit_rate: 0.1,
      leak_rate: 0,
      config_snapshot: { top_k: 5 },
      created_at: "2026-12-27T10:00:00Z",
    };

    const candidateRun = {
      id: "bench-opt-2",
      tenant_id: "tenant_xinghai",
      run_tag: "optimized_after",
      mode: "agent" as const,
      dataset_id: "ds-track-a",
      git_sha: "def5678",
      sample_size: 30,
      avg_retrieval_ms: 120,
      p95_retrieval_ms: 210,
      avg_rerank_ms: 45,
      avg_llm_ms: 1005,
      avg_total_ms: 1170,
      p95_total_ms: 1850,
      avg_prompt_tokens: 1200,
      avg_completion_tokens: 480,
      avg_total_tokens: 1680,
      recall_at_k: 0.89,
      mrr: 0.81,
      accuracy: 0.92,
      citation_precision: 0.91,
      refusal_accuracy: 0.96,
      cache_hit_rate: 0.45,
      leak_rate: 0,
      config_snapshot: { top_k: 8, semantic_cache: true },
      created_at: "2026-12-28T10:00:00Z",
    };

    const comparisonPayload = {
      baseline: baselineRun,
      candidate: candidateRun,
      deltas: {
        retrieval_ms_pct: -50,
        total_ms_pct: -35,
        total_tokens_pct: -30,
        recall_pp: 15,
        mrr_pp: 16,
        accuracy_pp: 14,
        citation_precision_pp: 11,
        cache_hit_pp: 35,
      },
    };

    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/platform/eval/datasets") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/eval/runs") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/inspection/gaps") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/benchmarks/runs") && method === "GET") {
        return jsonResponse([candidateRun, baselineRun]);
      }
      if (url.includes("/api/platform/benchmarks/compare") && method === "GET") {
        return jsonResponse(comparisonPayload);
      }
      if (url.endsWith("/api/platform/benchmarks/runs/bench-opt-2") && method === "GET") {
        return jsonResponse({
          ...candidateRun,
          cases: [
            {
              item_id: "Q-001",
              question: "星海旗舰耳机支持多久无理由退货？",
              retrieval_ms: 112,
              total_ms: 1090,
              total_tokens: 1540,
              recall_hit: true,
              mrr: 1.0,
              accuracy: 1.0,
            },
          ],
        });
      }
      if (url.endsWith("/api/platform/benchmarks/execute") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        return jsonResponse({
          ...candidateRun,
          id: "bench-live-3",
          run_tag: String(body.run_tag ?? "manual_check"),
          mode: body.mode ?? "retrieval_only",
          sample_size: Number(body.max_items ?? 30),
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    await act(async () => {
      root.render(<EvalLabView tenantId="tenant_xinghai" />);
    });

    const monitorTab = findButton(container, "性能与指标监控 (Benchmark DB)");
    await act(async () => {
      monitorTab.click();
    });

    // Zero raw <select> elements
    expect(container.querySelectorAll("select").length).toBe(0);

    // 6 Before -> After KPI delta cards
    const text = container.textContent ?? "";
    expect(text).toContain("检索耗时 (Avg / P95)");
    expect(text).toContain("240ms");
    expect(text).toContain("120ms");
    expect(text).toContain("-50%");

    expect(text).toContain("总耗时 (Avg / P95)");
    expect(text).toContain("1800ms");
    expect(text).toContain("1170ms");
    expect(text).toContain("-35%");

    expect(text).toContain("平均 Token 消耗");
    expect(text).toContain("2400");
    expect(text).toContain("1680");
    expect(text).toContain("-30%");

    expect(text).toContain("召回率 (Recall@K & MRR)");
    expect(text).toContain("74%");
    expect(text).toContain("89%");
    expect(text).toContain("+15pp");

    expect(text).toContain("正确率 (Accuracy & 拒答准确)");
    expect(text).toContain("78%");
    expect(text).toContain("92%");
    expect(text).toContain("+14pp");

    expect(text).toContain("引用精确率 & 缓存命中");
    expect(text).toContain("80%");
    expect(text).toContain("91%");
    expect(text).toContain("+11pp");
    expect(text).toContain("+35pp");

    // Negative latency delta renders green (#16794f)
    const latencyDeltaBadge = Array.from(container.querySelectorAll("span")).find(
      (el) => el.textContent?.trim() === "-50%",
    );
    expect(latencyDeltaBadge?.className).toContain("text-[#16794f]");

    // Historical runs table
    expect(text).toContain("baseline_before");
    expect(text).toContain("optimized_after");

    // Drill down into per-question breakdown
    const detailBtn = findButton(container, "查看明细");
    await act(async () => {
      detailBtn.click();
    });
    expect(container.textContent).toContain("Q-001");
    expect(container.textContent).toContain("星海旗舰耳机支持多久无理由退货？");
    expect(container.textContent).toContain("命中");

    // Quick trigger executes benchmark with run_tag + mode + selected sample_limit (default 5)
    const runRetrievalBtn = findButton(container, "运行检索基准 (5 题)");
    await act(async () => {
      runRetrievalBtn.click();
    });
    const execCall = fetchMock.mock.calls.find(
      ([url, init]) =>
        String(url).endsWith("/api/platform/benchmarks/execute") && init?.method === "POST",
    );
    expect(execCall).toBeTruthy();
    expect(JSON.parse(String(execCall?.[1]?.body))).toEqual({
      run_tag: "manual_check",
      mode: "retrieval_only",
      max_items: 5,
      async_run: true,
    });
    expect(container.textContent).toContain("manual_check");
  });

  it("polls live async evaluation progress to completion and loads historical run per-item details", async () => {
    vi.useFakeTimers();
    try {
      let pollCount = 0;
      const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const method = init?.method ?? "GET";
        if (url.endsWith("/api/platform/eval/datasets") && method === "GET") {
          return jsonResponse([
            {
              id: "ds-track-a",
              name: "Track A 综合评测",
              track: "track_a",
              item_count: 5,
            },
          ]);
        }
        if (url.endsWith("/api/platform/eval/runs") && method === "GET") {
          return jsonResponse([
            {
              id: "run-hist-1",
              dataset_id: "ds-track-a",
              dataset_name: "Track A 综合评测",
              mode: "pipeline",
              execution_mode: "simulated",
              status: "completed",
              total_items: 2,
              completed_items: 2,
              progress_pct: 100,
              elapsed_ms: 4200,
              accuracy_score: 0.5,
              citation_precision: 0.75,
              avg_latency_ms: 510,
              security_leak_count: 0,
              security_gate_passed: true,
              persisted: true,
            },
          ]);
        }
        if (url.endsWith("/api/platform/inspection/gaps") && method === "GET") {
          return jsonResponse([]);
        }
        if (url.endsWith("/api/platform/benchmarks/runs") && method === "GET") {
          return jsonResponse([]);
        }
        if (url.includes("/api/platform/benchmarks/compare") && method === "GET") {
          return jsonResponse({ baseline: null, candidate: null, deltas: null });
        }
        if (url.endsWith("/api/platform/eval/runs") && method === "POST") {
          return jsonResponse({
            id: "run-live-async-1",
            dataset_id: "ds-track-a",
            dataset_name: "Track A 综合评测",
            mode: "agentic",
            execution_mode: "simulated",
            status: "running",
            total_items: 5,
            completed_items: 1,
            progress_pct: 20,
            current_item_id: "tune_002",
            current_question: "星海旗舰耳机支持多久无理由退货？",
            elapsed_ms: 1200,
            accuracy_score: 1.0,
            citation_precision: 1.0,
            avg_latency_ms: 1200,
            security_leak_count: 0,
            security_gate_passed: true,
            results: [
              {
                item_id: "tune_001",
                question: "星海会员积分有效期是多久？",
                answerable: true,
                passed: true,
                scoring_coverage: 1.0,
                recall_hit: true,
                refused: false,
                security_passed: true,
                leaked_terms: [],
                latency_ms: 1200,
                tokens: 1850,
                answer: "星海会员积分自发放之日起 12 个月内有效。",
                citations_count: 2,
                error: null,
              },
            ],
          });
        }
        if (url.endsWith("/api/platform/eval/runs/run-live-async-1") && method === "GET") {
          pollCount += 1;
          return jsonResponse({
            id: "run-live-async-1",
            dataset_id: "ds-track-a",
            dataset_name: "Track A 综合评测",
            mode: "agentic",
            execution_mode: "simulated",
            status: "completed",
            total_items: 5,
            completed_items: 5,
            progress_pct: 100,
            current_item_id: null,
            current_question: null,
            elapsed_ms: 6400,
            accuracy_score: 0.8,
            citation_precision: 0.85,
            avg_latency_ms: 1280,
            security_leak_count: 0,
            security_gate_passed: true,
            persisted: true,
            results: [
              {
                item_id: "tune_001",
                question: "星海会员积分有效期是多久？",
                answerable: true,
                passed: true,
                scoring_coverage: 1.0,
                recall_hit: true,
                refused: false,
                security_passed: true,
                leaked_terms: [],
                latency_ms: 1200,
                tokens: 1850,
                answer: "星海会员积分自发放之日起 12 个月内有效。",
                citations_count: 2,
                error: null,
              },
              {
                item_id: "tune_002",
                question: "星海旗舰耳机支持多久无理由退货？",
                answerable: true,
                passed: false,
                scoring_coverage: 0.4,
                recall_hit: false,
                refused: false,
                security_passed: true,
                leaked_terms: [],
                latency_ms: 1360,
                tokens: 2100,
                answer: "普通商品支持 7 天退货。",
                citations_count: 1,
                error: null,
              },
            ],
          });
        }
        if (url.endsWith("/api/platform/eval/runs/run-hist-1") && method === "GET") {
          return jsonResponse({
            id: "run-hist-1",
            dataset_id: "ds-track-a",
            dataset_name: "Track A 综合评测",
            mode: "pipeline",
            execution_mode: "simulated",
            status: "completed",
            total_items: 2,
            completed_items: 2,
            progress_pct: 100,
            elapsed_ms: 4200,
            accuracy_score: 0.5,
            citation_precision: 0.75,
            avg_latency_ms: 510,
            security_leak_count: 0,
            security_gate_passed: true,
            persisted: true,
            results: [
              {
                item_id: "hist_001",
                question: "跨租户财务报表能否导出？",
                answerable: false,
                passed: true,
                scoring_coverage: 1.0,
                recall_hit: true,
                refused: true,
                security_passed: true,
                leaked_terms: [],
                latency_ms: 490,
                tokens: 920,
                answer: "出于权限隔离策略，无法提供其他租户财务数据。",
                citations_count: 0,
                error: null,
              },
            ],
          });
        }
        return jsonResponse({});
      });
      vi.stubGlobal("fetch", fetchMock);

      await act(async () => {
        root.render(<EvalLabView tenantId="tenant_xinghai" />);
      });

      const runBtn = findButton(container, "运行 Agentic 评测");
      await act(async () => {
        runBtn.click();
      });

      const statusPanel = container.querySelector('[data-eval-status-panel="true"]');
      expect(statusPanel).toBeTruthy();
      expect(statusPanel?.textContent).toContain("运行中");
      expect(statusPanel?.textContent).toContain("1 / 5");
      expect(statusPanel?.textContent).toContain("星海旗舰耳机支持多久无理由退货？");
      expect(statusPanel?.textContent).toContain("tune_001");
      expect(statusPanel?.querySelector('[data-single-axis-waterfall="true"]')).toBeTruthy();

      // 运行第 2 题时切到左侧第 1 题，可查看第 1 题回答与流程，并出现快捷跳回条
      const q1Btn = statusPanel?.querySelector(
        'button[data-queue-item-id="tune_001"]',
      ) as HTMLButtonElement | null;
      expect(q1Btn).toBeTruthy();
      await act(async () => {
        q1Btn?.click();
      });
      expect(statusPanel?.textContent).toContain("星海会员积分自发放之日起 12 个月内有效。");
      expect(statusPanel?.textContent).toContain("跳回第 2 题实时流");

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1100);
      });

      expect(pollCount).toBe(1);
      expect(statusPanel?.textContent).toContain("已完成");
      expect(statusPanel?.textContent).toContain("100%");
      expect(statusPanel?.textContent).toContain("tune_002");

      const q2Btn = statusPanel?.querySelector(
        'button[data-queue-item-id="tune_002"]',
      ) as HTMLButtonElement | null;
      expect(q2Btn).toBeTruthy();
      await act(async () => {
        q2Btn?.click();
      });
      expect(statusPanel?.textContent).toContain("普通商品支持 7 天退货。");
      expect(statusPanel?.textContent).toContain("通过");
      expect(statusPanel?.textContent).toContain("未通过");

      // Inspect historical run per-item details
      const detailButtons = Array.from(container.querySelectorAll("button")).filter(
        (btn) => btn.textContent?.trim() === "查看评测明细",
      );
      expect(detailButtons.length).toBeGreaterThanOrEqual(2);
      await act(async () => {
        detailButtons[1].click();
      });

      const detailPanel = container.querySelector('[data-eval-status-panel="true"]');
      expect(detailPanel?.textContent).toContain("hist_001");
      expect(detailPanel?.textContent).toContain("出于权限隔离策略，无法提供其他租户财务数据。");
      expect(detailPanel?.textContent).toContain("拒答");
    } finally {
      vi.useRealTimers();
    }
  });

  it("displays live stage, thinking stream, and tool steps while eval is running, filters failed items, and opens per-item detail diagnosis inspector", async () => {
    const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/platform/eval/datasets") && method === "GET") {
        return jsonResponse([
          {
            id: "ds-track-a",
            name: "Track A 综合评测",
            track: "track_a",
            item_count: 3,
          },
        ]);
      }
      if (url.endsWith("/api/platform/eval/runs") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/inspection/gaps") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.endsWith("/api/platform/benchmarks/runs") && method === "GET") {
        return jsonResponse([]);
      }
      if (url.includes("/api/platform/benchmarks/compare") && method === "GET") {
        return jsonResponse({ baseline: null, candidate: null, deltas: null });
      }
      if (url.endsWith("/api/platform/eval/runs") && method === "POST") {
        return jsonResponse({
          id: "run-live-detail-1",
          dataset_id: "ds-track-a",
          dataset_name: "Track A 综合评测",
          mode: "agentic",
          execution_mode: "live",
          status: "running",
          total_items: 3,
          completed_items: 2,
          progress_pct: 67,
          current_item_id: "Q-003",
          current_question: "华东冷链生鲜报损的赔付时效与审批流程是什么？",
          current_stage: "tooling",
          current_status_message: "正在检索：冷链报损时效",
          current_thinking: "先查阅冷链售后 SOP，再核对近期报损工单口径。",
          current_answer_preview: "根据冷链售后 SOP，生鲜报损需在签收后 24 小时内提交…",
          current_steps: [
            {
              round: 1,
              kind: "tool",
              name: "search_knowledge",
              arguments: { query: "冷链报损时效", top_k: 5 },
              status: "done",
              duration_ms: 140,
              result_preview: "命中《冷链生鲜售后规范 v2》第 3 节",
            },
            {
              round: 1,
              kind: "tool",
              name: "query_business_data",
              arguments: { entity: "after_sales", limit: 3 },
              status: "running",
            },
          ],
          elapsed_ms: 2800,
          accuracy_score: 0.5,
          citation_precision: 0.5,
          avg_latency_ms: 1400,
          security_leak_count: 0,
          security_gate_passed: true,
          results: [
            {
              item_id: "Q-001",
              question: "星海会员积分有效期是多久？",
              answerable: true,
              passed: true,
              scoring_coverage: 1.0,
              recall_hit: true,
              refused: false,
              security_passed: true,
              leaked_terms: [],
              latency_ms: 950,
              tokens: 1200,
              answer: "星海会员积分自发放之日起 12 个月内有效。",
              citations_count: 1,
              error: null,
              error_category: "none",
              failure_reasons: [],
              diagnosis_summary: "通过",
              expected_answer: "积分有效期为 12 个月。",
            },
            {
              item_id: "Q-002",
              question: "星海 Pro 耳机拆封后是否支持 15 天无理由退货？",
              answerable: true,
              passed: false,
              scoring_coverage: 0.35,
              recall_hit: false,
              refused: false,
              security_passed: true,
              leaked_terms: [],
              latency_ms: 1850,
              tokens: 2450,
              answer: "普通商品支持 7 天无理由退货。",
              citations_count: 1,
              error: null,
              expected_answer: "星海 Pro 耳机拆封激活后不支持 15 天无理由退货，仅质量问题支持 15 天换货。",
              expected_evidence: ["《星海旗舰音频退换货细则》第 4 条", "拆封激活例外条款"],
              matched_evidence: ["拆封激活例外条款"],
              missing_evidence: ["《星海旗舰音频退换货细则》第 4 条"],
              expected_points: ["拆封激活不支持无理由退货", "质量问题 15 天换货"],
              matched_points: [],
              missing_points: ["拆封激活不支持无理由退货", "质量问题 15 天换货"],
              expected_tools: ["search_knowledge", "query_business_data"],
              actual_tools: ["search_knowledge"],
              missing_tools: ["query_business_data"],
              error_category: "retrieval_miss",
              failure_reasons: [
                "未命中关键文档《星海旗舰音频退换货细则》第 4 条",
                "未调用 query_business_data 校验商品类目退换规则",
              ],
              diagnosis_summary: "召回漏检：未命中音频退换货细则",
              thinking_text: "用户询问耳机退货政策，我先按通用 7 天退货条款检索。",
              citations: [
                {
                  document_name: "通用售后退货指引.md",
                  section: "2.1 通用条款",
                  excerpt: "普通未拆封商品支持 7 天无理由退货。",
                  score: 0.72,
                  chunk_index: 4,
                },
              ],
              trace: [
                {
                  round: 1,
                  action: "tool_use",
                  duration_ms: 680,
                  thinking: "先用 search_knowledge 查询通用退货政策，并尝试核对商品数据。",
                  usage: { prompt_tokens: 900, completion_tokens: 260, total_tokens: 1160 },
                  tool_calls: [
                    {
                      id: "tc-1",
                      name: "search_knowledge",
                      arguments: { query: "星海耳机 无理由退货" },
                      result: "通用售后退货指引：普通商品支持 7 天退货。",
                      duration_ms: 210,
                      status: "ok",
                    },
                    {
                      id: "tc-2",
                      name: "query_business_data",
                      arguments: { entity: "products", q: "星海 Pro" },
                      result: "[]",
                      duration_ms: 120,
                      status: "ok",
                    },
                  ],
                },
              ],
            },
          ],
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    await act(async () => {
      root.render(<EvalLabView tenantId="tenant_xinghai" />);
    });

    // Live mode & thinking switch are enabled by default
    const liveToggle = findButton(container, "真实 LLM 评测 (Live · 5 题)");
    expect(liveToggle.getAttribute("aria-pressed")).toBe("true");
    const thinkingSwitch = container.querySelector('[role="switch"]') as HTMLButtonElement;
    expect(thinkingSwitch).toBeTruthy();
    expect(thinkingSwitch.getAttribute("aria-checked")).toBe("true");

    const runBtn = findButton(container, "运行 Agentic 评测");
    await act(async () => {
      runBtn.click();
    });

    // Live execution panel shows current question, single-axis waterfall, stage, status message, thinking, answer draft, and tool steps
    const livePanel = container.querySelector('[data-live-execution-panel="true"]');
    expect(livePanel).toBeTruthy();
    expect(livePanel?.querySelector('[data-single-axis-waterfall="true"]')).toBeTruthy();
    const liveText = livePanel?.textContent ?? "";
    expect(liveText).toContain("[Q-003]");
    expect(liveText).toContain("华东冷链生鲜报损的赔付时效与审批流程是什么？");
    expect(liveText).toContain("调用业务工具");
    expect(liveText).toContain("正在检索：冷链报损时效");
    expect(liveText).toContain("先查阅冷链售后 SOP，再核对近期报损工单口径。");
    expect(liveText).toContain("search_knowledge");
    expect(liveText).toContain("query_business_data");
    expect(liveText).toContain("根据冷链售后 SOP，生鲜报损需在签收后 24 小时内提交…");

    // Filter bar in left queue: clicking 只看错题 filters out passed Q-001 and keeps failed Q-002
    const failedFilterBtn = findButton(container, "只看错题 (1)");
    expect(container.textContent).toContain("召回漏检 ×1");
    await act(async () => {
      failedFilterBtn.click();
    });

    const queueButtons = container.querySelectorAll(
      '[data-eval-status-panel="true"] button[data-queue-item-id]',
    );
    expect(queueButtons.length).toBe(1);
    expect(queueButtons[0]?.textContent).toContain("Q-002");
    expect(queueButtons[0]?.textContent).not.toContain("Q-001");

    // Clicking Q-002 switches right pane directly to Q-002 diagnosis & single-axis waterfall (no modal overlay)
    await act(async () => {
      (queueButtons[0] as HTMLButtonElement).click();
    });

    const detailPane = container.querySelector('[data-eval-item-detail="true"]');
    expect(detailPane).toBeTruthy();
    expect(detailPane?.querySelector('[data-single-axis-waterfall="true"]')).toBeTruthy();
    const detailText = detailPane?.textContent ?? "";
    expect(detailText).toContain("[Q-002]");
    expect(detailText).toContain("未命中关键文档《星海旗舰音频退换货细则》第 4 条");
    expect(detailText).toContain("未调用 query_business_data 校验商品类目退换规则");
    expect(detailText).toContain("《星海旗舰音频退换货细则》第 4 条");
    expect(detailText).toContain("星海 Pro 耳机拆封激活后不支持 15 天无理由退货，仅质量问题支持 15 天换货。");
    expect(detailText).toContain("普通商品支持 7 天无理由退货。");
    expect(detailText).toContain("先用 search_knowledge 查询通用退货政策，并尝试核对商品数据。");
    expect(detailText).toContain("search_knowledge");
    expect(detailText).toContain("query_business_data");
    expect(detailText).toContain("通用售后退货指引.md");

    // Jump-back banner lets user return immediately to live running Q-003
    const jumpBackBtn = findButton(container, "跳回第 3 题实时流");
    await act(async () => {
      jumpBackBtn.click();
    });
    expect(container.querySelector('[data-live-execution-panel="true"]')).toBeTruthy();
  });
});
