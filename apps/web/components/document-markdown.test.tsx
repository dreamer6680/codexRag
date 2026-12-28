import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DocumentMarkdown, extractHeadings } from "./document-markdown";

describe("DocumentMarkdown", () => {
  it("renders document structure instead of showing Markdown markers", () => {
    const html = renderToStaticMarkup(
      <DocumentMarkdown
        markdown={"# 标题\n\n- 条目\n\n> 引用\n\n| 列 | 值 |\n| --- | --- |\n| A | **B** |"}
      />,
    );

    expect(html).toContain("<h1");
    expect(html).toContain("<ul");
    expect(html).toContain("<blockquote");
    expect(html).toContain("<table");
    expect(html).toContain("<strong>B</strong>");
    expect(html).not.toContain("# 标题");
  });

  it("renders safe inline links and keeps dangerous schemes as text", () => {
    const html = renderToStaticMarkup(
      <DocumentMarkdown markdown={"[官网](https://example.com) · [脚本](javascript:alert(1)) · *强调*"} />,
    );

    expect(html).toContain('href="https://example.com"');
    expect(html).toContain('rel="noopener noreferrer"');
    expect(html).toContain("<em>强调</em>");
    expect(html).toContain("脚本");
    expect(html).not.toContain("javascript:");
  });

  it("rejects backslash and control-character protocol-relative link bypasses", () => {
    const html = renderToStaticMarkup(
      <DocumentMarkdown
        markdown={"[A](/\\evil.com) · [B](/\t/evil.com) · [C](/docs/ok)"}
      />,
    );

    expect(html).toContain("A");
    expect(html).toContain("B");
    expect(html).not.toContain("evil.com");
    expect(html).toContain('href="/docs/ok"');
  });

  it("keeps soft line breaks inside one paragraph", () => {
    const html = renderToStaticMarkup(<DocumentMarkdown markdown={"第一行\n第二行"} />);

    expect(html.match(/<p/g)).toHaveLength(1);
    expect(html).toContain("<br/>");
    expect(html).toContain("第一行");
    expect(html).toContain("第二行");
  });

  it("escapes document HTML instead of injecting it", () => {
    const html = renderToStaticMarkup(
      <DocumentMarkdown markdown={'<img src=x onerror="alert(1)">'} />,
    );

    expect(html).toContain("&lt;img");
    expect(html).not.toContain("<img");
  });

  it("supports h5/h6 headings and merges consecutive blockquotes", () => {
    const html = renderToStaticMarkup(
      <DocumentMarkdown markdown={"##### 五级\n\n###### 六级\n\n> 第一行\n> 第二行"} />,
    );

    expect(html).toContain("<h5");
    expect(html).toContain("<h6");
    expect(html.match(/<blockquote/g)).toHaveLength(1);
    expect(html).toContain("第一行");
    expect(html).toContain("第二行");
    expect(html).toContain("<br/>");
    expect(html).not.toContain("amber-");
  });

  it("preserves escaped pipes and pipes inside inline code in table rows", () => {
    const html = renderToStaticMarkup(
      <DocumentMarkdown
        markdown={"| 表达式 | 说明 |\n| --- | --- |\n| `a | b` | x \\| y |"}
      />,
    );

    expect(html).toContain(">a | b</code>");
    expect(html).toContain("x | y");
    expect(html.match(/<td/g)).toHaveLength(2);
  });

  it("strips YAML frontmatter by default and renders it when hideFrontmatter is false", () => {
    const md = [
      "---",
      "doc_id: rule-001",
      "group: 门店规范",
      "keywords: [生鲜, 退换货]",
      "---",
      "",
      "# 超市运营规范",
      "",
      "生鲜商品支持当日退换。",
    ].join("\n");

    const defaultHtml = renderToStaticMarkup(<DocumentMarkdown markdown={md} />);
    expect(defaultHtml).not.toContain("doc_id: rule-001");
    expect(defaultHtml).not.toContain("group: 门店规范");
    expect(defaultHtml).toContain("超市运营规范");
    expect(defaultHtml).toContain("生鲜商品支持当日退换。");

    const rawHtml = renderToStaticMarkup(
      <DocumentMarkdown markdown={md} hideFrontmatter={false} />,
    );
    expect(rawHtml).toContain("doc_id: rule-001");
  });

  it("extracts H1–H3 headings matching rendered doc-h-* IDs and skips code fences", () => {
    const md = [
      "---",
      "title: 测试文档",
      "---",
      "",
      "# 第一章 **概览**",
      "",
      "```bash",
      "# code comment is not a heading",
      "```",
      "",
      "## 第二节 `核心流程`",
      "",
      "### 子项说明",
      "",
      "#### 四级不进大纲",
    ].join("\n");

    const headings = extractHeadings(md);
    expect(headings).toEqual([
      { id: "doc-h-0", level: 1, text: "第一章 概览" },
      { id: "doc-h-1", level: 2, text: "第二节 核心流程" },
      { id: "doc-h-2", level: 3, text: "子项说明" },
    ]);

    const html = renderToStaticMarkup(<DocumentMarkdown markdown={md} />);
    expect(html).toContain('id="doc-h-0"');
    expect(html).toContain('id="doc-h-1"');
    expect(html).toContain('id="doc-h-2"');
    expect(html).not.toContain('id="doc-h-3"');
  });

  it("highlights matching chunk passage with forest-teal accent and pill label", () => {
    const md = [
      "# 售后服务说明",
      "",
      "普通商品在签收后七日内保持包装完好可申请退货。",
      "",
      "生鲜与冷藏商品需在签收后二十四小时内拍照联系客服办理退款。",
    ].join("\n");

    const html = renderToStaticMarkup(
      <DocumentMarkdown
        markdown={md}
        highlightText="生鲜与冷藏商品需在签收后二十四小时内拍照联系客服办理退款。"
        highlightedChunkLabel="Chunk #02"
      />,
    );

    expect(html).toContain('data-highlighted-chunk="true"');
    expect(html).toContain("border-[#187a6e]");
    expect(html).toContain("bg-[#edf7f4]");
    expect(html).toContain("Chunk #02");
  });
});
