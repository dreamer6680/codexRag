import { describe, expect, it } from "vitest";
import {
  candidatesFromFileList,
  cleanPath,
  collectEntries,
  filterUploadCandidates,
  isSupportedUpload,
  splitUploads,
  type DirectoryEntryLike,
} from "./upload";

function fileEntry(path: string): DirectoryEntryLike {
  const name = path.split("/").pop() || path;
  return {
    isFile: true,
    isDirectory: false,
    name,
    fullPath: path,
    file: onSuccess => onSuccess(new File(["x"], name)),
  };
}

function dirEntry(name: string, children: DirectoryEntryLike[], pageSize = 100): DirectoryEntryLike {
  return {
    isFile: false,
    isDirectory: true,
    name,
    fullPath: `/${name}`,
    createReader: () => {
      let index = 0;
      return {
        readEntries: onSuccess => {
          onSuccess(children.slice(index, index + pageSize));
          index += pageSize;
        },
      };
    },
  };
}

describe("upload helpers", () => {
  it("accepts pdf, txt and markdown regardless of case", () => {
    expect(isSupportedUpload("report.pdf")).toBe(true);
    expect(isSupportedUpload("NOTES.MD")).toBe(true);
    expect(isSupportedUpload("readme.Txt")).toBe(true);
  });

  it("rejects other formats and missing extensions", () => {
    expect(isSupportedUpload("slides.pptx")).toBe(false);
    expect(isSupportedUpload("archive.pdf.zip")).toBe(false);
    expect(isSupportedUpload("README")).toBe(false);
  });

  it("separates a dropped batch into accepted and skipped files", () => {
    const files = [{ name: "a.pdf" }, { name: "b.docx" }, { name: "c.md" }];
    const { accepted, skipped } = splitUploads(files);

    expect(accepted.map(file => file.name)).toEqual(["a.pdf", "c.md"]);
    expect(skipped.map(file => file.name)).toEqual(["b.docx"]);
  });

  it("filters folder candidates by the real file name, not the folder path", () => {
    const candidates = [
      { file: new File(["x"], "a.md"), relativePath: "docs/a.md" },
      { file: new File(["x"], "photo.png"), relativePath: "images/photo.png" },
    ];
    const { accepted, skipped } = filterUploadCandidates(candidates);

    expect(accepted.map(item => item.relativePath)).toEqual(["docs/a.md"]);
    expect(skipped.map(item => item.relativePath)).toEqual(["images/photo.png"]);
  });

  it("normalises browser paths and drops traversal segments", () => {
    expect(cleanPath("/docs/./api//readme.md", "readme.md")).toBe("docs/api/readme.md");
    expect(cleanPath("/docs/../secret.md", "secret.md")).toBe("docs/secret.md");
    expect(cleanPath(undefined, "fallback.md")).toBe("fallback.md");
  });

  it("recursively expands a dropped folder and skips hidden or dependency directories", async () => {
    const tree = dirEntry("docs", [
      fileEntry("/docs/readme.md"),
      dirEntry("api", [fileEntry("/docs/api/reference.txt"), fileEntry("/docs/api/logo.png")]),
      dirEntry(".git", [fileEntry("/docs/.git/config.md")]),
      dirEntry("node_modules", [fileEntry("/docs/node_modules/readme.md")]),
    ]);

    const candidates = await collectEntries([tree]);

    expect(candidates.map(item => item.relativePath)).toEqual([
      "docs/readme.md",
      "docs/api/reference.txt",
      "docs/api/logo.png",
    ]);
  });

  it("keeps reading while a directory reader returns pages", async () => {
    const tree = dirEntry(
      "docs",
      [fileEntry("/docs/1.md"), fileEntry("/docs/2.md"), fileEntry("/docs/3.md")],
      2,
    );

    const candidates = await collectEntries([tree]);

    expect(candidates.map(item => item.relativePath)).toEqual([
      "docs/1.md",
      "docs/2.md",
      "docs/3.md",
    ]);
  });

  it("builds candidates from a file list using webkitRelativePath", () => {
    const files = [new File(["x"], "a.md"), new File(["x"], "b.pdf")];
    Object.defineProperty(files[1], "webkitRelativePath", { value: "docs/b.pdf" });

    const candidates = candidatesFromFileList(files);

    expect(candidates.map(item => item.relativePath)).toEqual(["a.md", "docs/b.pdf"]);
  });
});
