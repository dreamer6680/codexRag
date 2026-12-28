import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DocumentMarkdown } from "./document-markdown";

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
});
