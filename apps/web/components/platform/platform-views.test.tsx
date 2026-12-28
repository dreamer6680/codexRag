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

    const liveToggle = findButton(container, "真实 LLM 评测 (Live · 抽样 5 题)");
    await act(async () => {
      liveToggle.click();
    });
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
});
