// @vitest-environment jsdom

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Provider } from "react-redux";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { makeStore } from "@/store";
import {
  DocumentDetailSkeleton,
  DocumentDetailView,
  type DocumentDetail,
} from "./document-detail-view";

const detail: DocumentDetail = {
  document_id: "doc-1",
  document_name: "规范.pdf",
  version: 1,
  content_type: "application/pdf",
  parser: "pdf-inspector",
  status: "ready",
  page_count: 8,
  pdf_type: "TextBased",
  chunk_count: 2,
  original_url: "/api/documents/doc-1/original",
  markdown: "# 解析标题\n\n正文",
  chunks: [
    { index: 4, text: "第一块", page: 2, section: "开头", char_start: 0, char_end: 3, confidence: 1 },
    { index: 9, text: "第二块", page: 7, section: "结尾", char_start: 4, char_end: 7, confidence: 0.9 },
  ],
};

describe("DocumentDetailView", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
  });

  function renderDetail() {
    act(() => root.render(<DocumentDetailView detail={detail} onBack={() => undefined} />));
  }

  function click(element: Element | null) {
    expect(element).not.toBeNull();
    act(() => element?.dispatchEvent(new MouseEvent("click", { bubbles: true })));
  }

  function modeButton(label: string) {
    return Array.from(container.querySelectorAll("button")).find(button => button.textContent === label) ?? null;
  }

  it("renders the chunk rail, parsed heading, and initial PDF page", () => {
    renderDetail();

    expect(container.querySelector('[aria-label="查看 Chunk 5"]')).not.toBeNull();
    expect(container.querySelector('[aria-label="查看 Chunk 10"]')).not.toBeNull();
    expect(container.querySelector('[aria-label="Markdown 解析内容"] h1')?.textContent).toBe("解析标题");
    expect(container.querySelector("iframe")?.getAttribute("src")).toBe("/api/documents/doc-1/original#page=2");
  });

  it("selects a sparse chunk index by array position and follows its PDF page", () => {
    renderDetail();

    click(container.querySelector('[aria-label="查看 Chunk 10"]'));
    click(modeButton("当前 Chunk"));

    expect(container.textContent).toContain("第二块");
    expect(container.querySelector("iframe")?.getAttribute("src")).toBe("/api/documents/doc-1/original#page=7");
  });

  it("switches between raw Markdown and rendered Markdown", () => {
    renderDetail();

    click(modeButton("原始 Markdown"));
    expect(container.querySelector('[aria-label="Markdown 解析内容"] pre')?.textContent).toContain("# 解析标题");
    expect(container.querySelector('[aria-label="Markdown 解析内容"] h1')).toBeNull();

    click(modeButton("渲染视图"));
    expect(container.querySelector('[aria-label="Markdown 解析内容"] h1')?.textContent).toBe("解析标题");
  });

  it("renders loading skeleton with accessible status role", () => {
    act(() =>
      root.render(
        <DocumentDetailView detail={null} loading onBack={() => undefined} />,
      ),
    );

    const status = container.querySelector('[role="status"]');
    expect(status?.getAttribute("aria-label")).toBe("正在加载文档详情");

    act(() => root.render(<DocumentDetailSkeleton />));
    expect(container.querySelector('[role="status"]')).not.toBeNull();
  });

  it("renders Markdown document without page_count noise, parses frontmatter strip with foldable keywords, and links chunk highlight + TOC", () => {
    const mdDetail: DocumentDetail = {
      document_id: "doc-md-1",
      document_name: "rules/guide/supermarket-operations-policy.md",
      version: 2,
      content_type: "text/markdown",
      parser: "plain-text",
      status: "ready",
      page_count: null,
      chunk_count: 2,
      original_url: "",
      markdown: [
        "---",
        "doc_id: guide-supermarket",
        "group: 门店运营",
        "updated: 2026-12-20",
        "keywords: [生鲜, 退换货, 冷链, 客服, 盘点, 验收, 排班, 巡检]",
        "---",
        "",
        "# 超市运营指南",
        "",
        "## 生鲜验收标准",
        "",
        "冷链生鲜到货后必须在三十分钟内完成测温入库。",
        "",
        "## 退换货处理",
        "",
        "顾客持小票在二十四小时内可办理生鲜无忧退换。",
      ].join("\n"),
      chunks: [
        {
          index: 0,
          text: "冷链生鲜到货后必须在三十分钟内完成测温入库。",
          section: "生鲜验收标准",
          char_start: 0,
          char_end: 22,
          confidence: 0.98,
        },
        {
          index: 1,
          text: "顾客持小票在二十四小时内可办理生鲜无忧退换。",
          section: "退换货处理",
          char_start: 23,
          char_end: 45,
          confidence: 0.72,
        },
      ],
    };

    const onAskInChat = vi.fn();
    act(() =>
      root.render(
        <DocumentDetailView
          detail={mdDetail}
          knowledgeBaseName="零售知识库"
          onBack={() => undefined}
          onAskInChat={onAskInChat}
        />,
      ),
    );

    // Compact header omits "未记录 页数" when page_count is null
    expect(container.textContent).not.toContain("未记录");
    expect(container.textContent).toContain("零售知识库");
    expect(container.textContent).toContain("v2 · plain-text · 2 分块");

    // Frontmatter metadata strip shows group/updated/doc_id and folds keywords beyond 6 into +2
    const metaStrip = container.querySelector('[aria-label="文档元信息"]');
    expect(metaStrip).not.toBeNull();
    expect(metaStrip?.textContent).toContain("门店运营");
    expect(metaStrip?.textContent).toContain("guide-supermarket");
    expect(metaStrip?.textContent).toContain("验收");
    expect(metaStrip?.textContent).not.toContain("巡检");

    const expandBtn = Array.from(metaStrip?.querySelectorAll("button") ?? []).find(
      (btn) => btn.textContent === "+2",
    );
    expect(expandBtn).toBeDefined();
    click(expandBtn ?? null);
    expect(metaStrip?.textContent).toContain("巡检");

    // Low OCR confidence badge appears for chunk 2 (0.72 < 0.85)
    expect(container.textContent).toContain("OCR 72%");

    // Clicking chunk 2 updates inline highlight in DocumentMarkdown
    click(container.querySelector('[aria-label="查看 Chunk 2"]'));
    const highlighted = container.querySelector('[data-highlighted-chunk="true"]');
    expect(highlighted?.textContent).toContain("顾客持小票在二十四小时内可办理生鲜无忧退换");
    expect(highlighted?.textContent).toContain("Chunk #02");

    // Live chunk filter narrows list
    const searchInput = container.querySelector<HTMLInputElement>(
      'input[aria-label="过滤分块内容"]',
    );
    expect(searchInput).not.toBeNull();
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(searchInput, "测温入库");
      searchInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(container.querySelector('[aria-label="查看 Chunk 1"]')).not.toBeNull();
    expect(container.querySelector('[aria-label="查看 Chunk 2"]')).toBeNull();

    // Switching to TOC tab displays extracted H1–H3 outline
    const tocTab = Array.from(container.querySelectorAll('[role="tab"]')).find((el) =>
      el.textContent?.includes("大纲"),
    );
    click(tocTab ?? null);
    const tocNav = container.querySelector('nav[aria-label="文档大纲"]');
    expect(tocNav?.textContent).toContain("超市运营指南");
    expect(tocNav?.textContent).toContain("生鲜验收标准");
    expect(tocNav?.textContent).toContain("退换货处理");

    // Switching to 源码对照 shows both raw source and rendered prose
    click(modeButton("源码对照"));
    expect(container.textContent).toContain("Markdown 源码");
    expect(container.querySelector('[aria-label="Markdown 解析内容"] h1')?.textContent).toBe(
      "超市运营指南",
    );

    // Ask in chat callback works
    const askButton = Array.from(container.querySelectorAll("button")).find((btn) =>
      btn.textContent?.includes("去问答引用"),
    );
    click(askButton ?? null);
    expect(onAskInChat).toHaveBeenCalledWith("doc-md-1");
  });

  it("syncs inspector open/tab preferences with Redux store when Provider is mounted", () => {
    const store = makeStore();
    act(() =>
      root.render(
        <Provider store={store}>
          <DocumentDetailView detail={detail} onBack={() => undefined} />
        </Provider>,
      ),
    );

    expect(store.getState().uiConfig.docDetail.inspectorOpen).toBe(true);
    expect(store.getState().uiConfig.docDetail.inspectorTab).toBe("chunks");

    const tocTab = Array.from(container.querySelectorAll('[role="tab"]')).find((el) =>
      el.textContent?.includes("大纲"),
    );
    click(tocTab ?? null);
    expect(store.getState().uiConfig.docDetail.inspectorTab).toBe("toc");

    const railToggle = Array.from(container.querySelectorAll("button")).find(
      (btn) => btn.textContent?.includes("分块/大纲") && btn.hasAttribute("aria-pressed"),
    );
    click(railToggle ?? null);
    expect(store.getState().uiConfig.docDetail.inspectorOpen).toBe(false);
    expect(container.querySelector('aside[aria-label="分块与大纲检查栏"]')).toBeNull();
  });

  it("switches PDF layout modes between split, pdf-only, and parsed-only", () => {
    renderDetail();

    expect(container.querySelector("iframe")).not.toBeNull();
    expect(container.querySelector('[aria-label="Markdown 解析内容"]')).not.toBeNull();

    click(modeButton("仅原文"));
    expect(container.querySelector("iframe")).not.toBeNull();
    expect(container.querySelector('[aria-label="Markdown 解析内容"]')).toBeNull();

    click(modeButton("仅解析"));
    expect(container.querySelector("iframe")).toBeNull();
    expect(container.querySelector('[aria-label="Markdown 解析内容"]')).not.toBeNull();

    click(modeButton("双栏对照"));
    expect(container.querySelector("iframe")).not.toBeNull();
    expect(container.querySelector('[aria-label="Markdown 解析内容"]')).not.toBeNull();
  });

  it("scrolls highlighted chunk into center view on chunk click and mounts ResizablePanelGroup when ResizeObserver exists", () => {
    const scrollIntoView = vi.fn();
    const origScrollIntoView = HTMLElement.prototype.scrollIntoView;

    class MockResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }

    HTMLElement.prototype.scrollIntoView = scrollIntoView;
    vi.stubGlobal("ResizeObserver", MockResizeObserver);

    try {
      const mdDetail: DocumentDetail = {
        document_id: "doc-scroll",
        document_name: "guide.md",
        version: 1,
        content_type: "text/markdown",
        parser: "plain-text",
        status: "ready",
        chunk_count: 2,
        original_url: "",
        markdown: "# 标题\n\n第一段说明文字。\n\n第二段关键检索内容。",
        chunks: [
          { index: 0, text: "第一段说明文字。", char_start: 0, char_end: 8 },
          { index: 1, text: "第二段关键检索内容。", char_start: 9, char_end: 19 },
        ],
      };

      act(() =>
        root.render(<DocumentDetailView detail={mdDetail} onBack={() => undefined} />),
      );

      // Resizable separator handle rendered when ResizeObserver is available
      expect(container.querySelector('[role="separator"]')).not.toBeNull();

      click(container.querySelector('[aria-label="查看 Chunk 2"]'));
      expect(scrollIntoView).toHaveBeenCalledWith({
        behavior: "smooth",
        block: "center",
      });
    } finally {
      HTMLElement.prototype.scrollIntoView = origScrollIntoView;
      vi.unstubAllGlobals();
    }
  });
});
