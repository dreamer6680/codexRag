import { describe, expect, it } from "vitest";
import {
  extractFrontmatter,
  formatPathEllipsis,
  formatTenantDisplay,
  formatUserDisplay,
} from "./display-format";

describe("formatTenantDisplay", () => {
  it("formats personal tenant with email name as 个人空间", () => {
    const res = formatTenantDisplay({
      name: "alice@example.com",
      slug: "personal-abc123",
      role: "tenant_admin",
    });

    expect(res).toEqual({
      primary: "个人空间",
      secondary: "alice@example.com",
      initials: "个",
      isPersonal: true,
      fullLabel: "个人空间 (alice@example.com)",
    });
  });

  it("formats Chinese organization tenant with first CJK initial", () => {
    const res = formatTenantDisplay({
      name: "知见研发中心",
      slug: "zhijian-rd",
    });

    expect(res).toEqual({
      primary: "知见研发中心",
      secondary: "zhijian-rd",
      initials: "知",
      isPersonal: false,
      fullLabel: "知见研发中心",
    });
  });

  it("formats multi-word English tenant with 2 uppercase initials", () => {
    const res = formatTenantDisplay({
      name: "Acme Knowledge Labs",
      slug: "acme-labs",
    });

    expect(res.primary).toBe("Acme Knowledge Labs");
    expect(res.initials).toBe("AK");
    expect(res.isPersonal).toBe(false);
    expect(res.fullLabel).toBe("Acme Knowledge Labs");
  });

  it("falls back to 未命名空间 when name is blank", () => {
    const res = formatTenantDisplay({ name: "   ", slug: "empty" });
    expect(res.primary).toBe("未命名空间");
    expect(res.secondary).toBe("empty");
    expect(res.initials).toBe("未");
    expect(res.fullLabel).toBe("");
  });
});

describe("formatUserDisplay", () => {
  it("uses displayName as primary and email as secondary", () => {
    const res = formatUserDisplay({
      displayName: "张伟",
      email: "zhangwei@example.com",
    });

    expect(res).toEqual({
      primary: "张伟",
      secondary: "zhangwei@example.com",
      initials: "张",
      fullLabel: "张伟 (zhangwei@example.com)",
    });
  });

  it("falls back to email local part when displayName is missing", () => {
    const longEmail =
      "very.long.enterprise.user.account.name.over.fifty.chars@sub.example.com";
    const res = formatUserDisplay({ displayName: null, email: longEmail });

    expect(res.primary).toBe(
      "very.long.enterprise.user.account.name.over.fifty.chars"
    );
    expect(res.secondary).toBe(longEmail);
    expect(res.initials).toBe("VL");
    expect(res.fullLabel).toBe(longEmail);
  });

  it("handles missing displayName and email gracefully", () => {
    const res = formatUserDisplay({});
    expect(res.primary).toBe("未知用户");
    expect(res.secondary).toBe("");
    expect(res.initials).toBe("未");
  });
});

describe("formatPathEllipsis", () => {
  it("keeps short paths intact", () => {
    expect(formatPathEllipsis("docs/guide/intro.md", 40)).toEqual({
      fileName: "intro.md",
      directory: "docs/guide",
      displayPath: "docs/guide/intro.md",
    });
  });

  it("collapses deep middle directories to first/…/last while preserving full fileName", () => {
    const res = formatPathEllipsis(
      "knowledge/department-a/sub-team/archive/2026/quarterly-report-final.md",
      40
    );

    expect(res.fileName).toBe("quarterly-report-final.md");
    expect(res.directory).toBe("knowledge/department-a/sub-team/archive/2026");
    expect(res.displayPath).toBe("knowledge/…/2026/quarterly-report-final.md");
  });

  it("handles bare filename without directory", () => {
    expect(formatPathEllipsis("README.md")).toEqual({
      fileName: "README.md",
      directory: "",
      displayPath: "README.md",
    });
  });
});

describe("extractFrontmatter", () => {
  it("parses scalar keys, inline arrays, and YAML list items with LF", () => {
    const md = [
      "---",
      'title: "架构设计"',
      "author: Alice",
      "keywords: [rag, search, 'vector db']",
      "tags:",
      "  - backend",
      "  - retrieval",
      "---",
      "",
      "# 正文标题",
      "正文内容。",
    ].join("\n");

    const res = extractFrontmatter(md);
    expect(res.hasFrontmatter).toBe(true);
    expect(res.metadata).toEqual({
      title: "架构设计",
      author: "Alice",
      keywords: ["rag", "search", "vector db"],
      tags: ["backend", "retrieval"],
    });
    expect(res.body).toBe("# 正文标题\n正文内容。");
  });

  it("supports CRLF line endings", () => {
    const md = "---\r\ntitle: Hello\r\n---\r\n\r\nBody line";
    const res = extractFrontmatter(md);
    expect(res.hasFrontmatter).toBe(true);
    expect(res.metadata).toEqual({ title: "Hello" });
    expect(res.body).toBe("Body line");
  });

  it("returns original markdown untouched when closing delimiter is missing", () => {
    const md = "---\ntitle: Broken\n# Heading without closing delimiter";
    const res = extractFrontmatter(md);
    expect(res).toEqual({
      metadata: {},
      body: md,
      hasFrontmatter: false,
    });
  });

  it("returns original markdown untouched when frontmatter contains invalid syntax", () => {
    const md = "---\nnot valid yaml line\n---\n# Body";
    const res = extractFrontmatter(md);
    expect(res).toEqual({
      metadata: {},
      body: md,
      hasFrontmatter: false,
    });
  });
});
