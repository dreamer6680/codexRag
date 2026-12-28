// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { KnowledgeBaseFilter } from "./knowledge-base-filter";

const bases = [
  { id: "kb-1", name: "产品资料", document_count: 3 },
  { id: "kb-2", name: "项目接口", document_count: 1 },
];

function findOption(text: string): HTMLElement {
  const options = Array.from(document.body.querySelectorAll<HTMLElement>("[cmdk-item]"));
  const match = options.find((el) => el.textContent?.includes(text));
  if (!match) {
    throw new Error(`Unable to find command option containing "${text}"`);
  }
  return match;
}

describe("KnowledgeBaseFilter", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    if (typeof globalThis.ResizeObserver === "undefined") {
      globalThis.ResizeObserver = class ResizeObserver {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
    if (!HTMLElement.prototype.scrollIntoView) {
      HTMLElement.prototype.scrollIntoView = () => undefined;
    }
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => container.remove());

  it("summarises unrestricted access when nothing is selected and opens popover", () => {
    const root = createRoot(container);
    act(() => root.render(
      <KnowledgeBaseFilter bases={bases} selected={[]} saving={false} onChange={() => undefined} />,
    ));

    expect(container.textContent).toContain("可访问全部 2 个知识库");
    const trigger = container.querySelector("button") as HTMLButtonElement;
    act(() => trigger.click());

    expect(document.body.textContent).toContain("产品资料");
    expect(document.body.textContent).toContain("项目接口");
    act(() => root.unmount());
  });

  it("selects an individual knowledge base", () => {
    const selected: string[][] = [];
    const root = createRoot(container);
    act(() => root.render(
      <KnowledgeBaseFilter bases={bases} selected={[]} saving={false} onChange={(ids) => selected.push(ids)} />,
    ));

    const trigger = container.querySelector("button") as HTMLButtonElement;
    act(() => trigger.click());
    act(() => findOption("产品资料").click());

    expect(selected).toEqual([["kb-1"]]);
    act(() => root.unmount());
  });

  it("clears the grant when switching back to all bases", () => {
    const selected: string[][] = [];
    const root = createRoot(container);
    act(() => root.render(
      <KnowledgeBaseFilter bases={bases} selected={["kb-1"]} saving={false} onChange={(ids) => selected.push(ids)} />,
    ));

    expect(container.textContent).toContain("可访问 1/2 个知识库");
    const trigger = container.querySelector("button") as HTMLButtonElement;
    act(() => trigger.click());
    act(() => findOption("全部可访问").click());

    expect(selected).toEqual([[]]);
    act(() => root.unmount());
  });

  it("shows search input when more than 5 knowledge bases exist and resets via footer button", () => {
    const manyBases = Array.from({ length: 6 }, (_, i) => ({
      id: `kb-${i + 1}`,
      name: `知识库 ${i + 1}`,
      document_count: i + 1,
    }));
    const selected: string[][] = [];
    const root = createRoot(container);
    act(() => root.render(
      <KnowledgeBaseFilter bases={manyBases} selected={["kb-1"]} saving={false} onChange={(ids) => selected.push(ids)} />,
    ));

    const trigger = container.querySelector("button") as HTMLButtonElement;
    act(() => trigger.click());

    expect(document.body.querySelector('input[placeholder="搜索知识库…"]')).not.toBeNull();

    const clearBtn = Array.from(document.body.querySelectorAll("button")).find((btn) =>
      btn.textContent?.includes("清除筛选"),
    );
    expect(clearBtn).toBeTruthy();
    act(() => clearBtn?.click());
    expect(selected).toEqual([[]]);
    act(() => root.unmount());
  });
});
