// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { KnowledgeBaseFilter } from "./knowledge-base-filter";

const bases = [
  { id: "kb-1", name: "产品资料", document_count: 3 },
  { id: "kb-2", name: "项目接口", document_count: 1 },
];

describe("KnowledgeBaseFilter", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => container.remove());

  it("summarises unrestricted access when nothing is selected", () => {
    const root = createRoot(container);
    act(() => root.render(
      <KnowledgeBaseFilter bases={bases} selected={[]} saving={false} onChange={() => undefined} />,
    ));

    expect(container.textContent).toContain("可访问全部 2 个知识库");
    expect(container.textContent).toContain("产品资料");
    act(() => root.unmount());
  });

  it("selects an individual knowledge base", () => {
    const selected: string[][] = [];
    const root = createRoot(container);
    act(() => root.render(
      <KnowledgeBaseFilter bases={bases} selected={[]} saving={false} onChange={ids => selected.push(ids)} />,
    ));

    const checkbox = container.querySelectorAll("input[type=checkbox]")[0] as HTMLInputElement;
    act(() => checkbox.click());

    expect(selected).toEqual([["kb-1"]]);
    act(() => root.unmount());
  });

  it("clears the grant when switching back to all bases", () => {
    const selected: string[][] = [];
    const root = createRoot(container);
    act(() => root.render(
      <KnowledgeBaseFilter bases={bases} selected={["kb-1"]} saving={false} onChange={ids => selected.push(ids)} />,
    ));

    expect(container.textContent).toContain("可访问 1/2 个知识库");
    const radio = container.querySelector("input[type=radio]") as HTMLInputElement;
    act(() => radio.click());

    expect(selected).toEqual([[]]);
    act(() => root.unmount());
  });
});
