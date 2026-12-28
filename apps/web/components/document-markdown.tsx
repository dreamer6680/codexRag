import React, { type ReactNode } from "react";
import { extractFrontmatter } from "@/lib/display-format";

export interface DocumentHeading {
  id: string;
  level: number;
  text: string;
}

export interface DocumentMarkdownProps {
  markdown: string;
  hideFrontmatter?: boolean;
  highlightText?: string | null;
  highlightedChunkLabel?: string | null;
}

interface ParsedBlock {
  key: number;
  plainText: string;
  node: ReactNode;
}

function stripInlineSyntax(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*\n]+)\*/g, "$1")
    .trim();
}

export function extractHeadings(markdown: string): DocumentHeading[] {
  const body = extractFrontmatter(markdown).body;
  const lines = body.split(/\r?\n/);
  const headings: DocumentHeading[] = [];
  let inCodeBlock = false;
  let headingIndex = 0;

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (line.startsWith("```")) {
      inCodeBlock = !inCodeBlock;
      continue;
    }
    if (inCodeBlock) continue;

    const match = line.match(/^(#{1,3})\s+(.*)$/);
    if (match) {
      const text = stripInlineSyntax(match[2]);
      if (text) {
        headings.push({
          id: `doc-h-${headingIndex}`,
          level: match[1].length,
          text,
        });
        headingIndex += 1;
      }
    }
  }

  return headings;
}

function normalizeForMatch(text: string): string {
  return text
    .replace(/```[^\n]*\n?/g, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^>\s?/gm, "")
    .replace(/^[-*]\s+/gm, "")
    .replace(/^\d+\.\s+/gm, "")
    .replace(/[`*|]/g, "")
    .replace(/\s+/g, "")
    .toLowerCase();
}

function findHighlightedRange(
  blocks: ParsedBlock[],
  highlightText?: string | null,
): [number, number] | null {
  if (!highlightText) return null;
  const normHighlight = normalizeForMatch(highlightText);
  if (!normHighlight) return null;

  const normBlocks = blocks.map((block) => normalizeForMatch(block.plainText));
  const prefix40 = normHighlight.slice(0, 40);

  const directMatched = normBlocks.map((normBlock) => {
    if (!normBlock) return false;
    if (normBlock === normHighlight) return true;
    if (normHighlight.length >= 2 && normBlock.includes(normHighlight)) return true;
    if (normBlock.length >= 4 && normHighlight.includes(normBlock)) return true;
    if (prefix40.length >= 8 && normBlock.includes(prefix40)) return true;
    return false;
  });

  let matchedFlags = directMatched;

  if (!directMatched.some(Boolean) && normHighlight.length >= 8) {
    const probeLen = Math.min(20, Math.max(8, Math.floor(normHighlight.length / 2)));
    const headProbe = normHighlight.slice(0, probeLen);
    const tailProbe = normHighlight.slice(-probeLen);
    matchedFlags = normBlocks.map((normBlock) => {
      if (!normBlock) return false;
      return normBlock.includes(headProbe) || normBlock.includes(tailProbe);
    });
  }

  // Pick the best contiguous matched run (longest total matched character length; earliest on tie).
  let bestStart = -1;
  let bestEnd = -1;
  let bestScore = 0;

  let runStart = -1;
  let runScore = 0;
  for (let i = 0; i <= matchedFlags.length; i += 1) {
    if (i < matchedFlags.length && matchedFlags[i]) {
      if (runStart === -1) runStart = i;
      runScore += normBlocks[i].length;
    } else if (runStart !== -1) {
      if (runScore > bestScore) {
        bestStart = runStart;
        bestEnd = i - 1;
        bestScore = runScore;
      }
      runStart = -1;
      runScore = 0;
    }
  }

  return bestStart !== -1 ? [bestStart, bestEnd] : null;
}

export function DocumentMarkdown({
  markdown,
  hideFrontmatter = true,
  highlightText,
  highlightedChunkLabel,
}: DocumentMarkdownProps) {
  const source = hideFrontmatter ? extractFrontmatter(markdown).body : markdown;
  const blocks = parseBlocks(source);

  if (!blocks.length) {
    return <p className="text-sm text-[var(--muted)]">暂无 Markdown 内容。</p>;
  }

  const highlightRange = findHighlightedRange(blocks, highlightText);

  if (!highlightRange) {
    return (
      <div className="space-y-4 text-sm leading-7 text-[#162422]">
        {blocks.map((block) => block.node)}
      </div>
    );
  }

  const [startIdx, endIdx] = highlightRange;
  const cleanLabel = highlightedChunkLabel?.replace(/^[●•]\s*/, "").trim();

  return (
    <div className="space-y-4 text-sm leading-7 text-[#162422]">
      {blocks.slice(0, startIdx).map((block) => block.node)}
      <div
        data-highlighted-chunk="true"
        className="-mx-4 space-y-3 rounded-r-xl border-l-[3px] border-[#187a6e] bg-[#edf7f4] px-4 py-3 transition-colors"
      >
        {cleanLabel ? (
          <div className="inline-flex items-center gap-1.5 rounded-full border border-[#c3e2da] bg-white/90 px-2.5 py-0.5 font-mono text-[11px] font-medium text-[#124d46]">
            <span className="h-1.5 w-1.5 rounded-full bg-[#187a6e]" aria-hidden="true" />
            <span>{cleanLabel}</span>
          </div>
        ) : null}
        {blocks.slice(startIdx, endIdx + 1).map((block) => block.node)}
      </div>
      {blocks.slice(endIdx + 1).map((block) => block.node)}
    </div>
  );
}

function parseBlocks(markdown: string): ParsedBlock[] {
  const lines = markdown.split(/\r?\n/);
  const blocks: ParsedBlock[] = [];
  const paragraph: string[] = [];
  let index = 0;
  let headingIndex = 0;

  // Consecutive plain lines are one paragraph; soft line breaks stay visible.
  const flushParagraph = () => {
    if (!paragraph.length) return;
    const rawLines = paragraph.splice(0);
    const key = blocks.length;
    const content = rawLines.map((line, lineIndex) => (
      <React.Fragment key={lineIndex}>
        {lineIndex > 0 && <br />}
        {inlineMarkdown(line)}
      </React.Fragment>
    ));
    blocks.push({
      key,
      plainText: rawLines.join("\n"),
      node: (
        <p key={key} className="whitespace-pre-wrap leading-7 text-[#162422]">
          {content}
        </p>
      ),
    });
  };

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      flushParagraph();
      index += 1;
      continue;
    }

    if (line.startsWith("```")) {
      flushParagraph();
      const language = line.slice(3).trim();
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].startsWith("```")) {
        code.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      const codeText = code.join("\n");
      const key = blocks.length;
      blocks.push({
        key,
        plainText: codeText,
        node: (
          <div
            key={key}
            className="overflow-hidden rounded-xl border border-[#1d3431] bg-[#10201e] text-[#edf7f4]"
          >
            {language ? (
              <div className="flex items-center justify-between border-b border-white/10 bg-white/[0.04] px-3.5 py-1.5">
                <span className="font-mono text-[11px] uppercase tracking-wider text-[#9ad5c8]">
                  {language}
                </span>
              </div>
            ) : null}
            <pre className="overflow-x-auto p-4 font-mono text-xs leading-6 text-[#edf7f4]">
              <code>{codeText}</code>
            </pre>
          </div>
        ),
      });
      continue;
    }

    if (isTableHeader(line, lines[index + 1])) {
      flushParagraph();
      const tableLines = [line];
      index += 2;
      while (index < lines.length && lines[index].includes("|") && lines[index].trim()) {
        tableLines.push(lines[index]);
        index += 1;
      }
      const key = blocks.length;
      blocks.push({
        key,
        plainText: tableLines.join("\n"),
        node: renderTable(tableLines, key),
      });
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flushParagraph();
      const rawText = heading[2];
      const content = inlineMarkdown(rawText);
      const key = blocks.length;
      const level = heading[1].length;
      let headingId: string | undefined;
      if (level <= 3 && stripInlineSyntax(rawText)) {
        headingId = `doc-h-${headingIndex}`;
        headingIndex += 1;
      }

      let node: ReactNode;
      if (level === 1) {
        node = (
          <h1
            key={key}
            id={headingId}
            className="scroll-mt-6 pt-2 text-2xl font-semibold tracking-tight text-[#162422] first:pt-0"
          >
            {content}
          </h1>
        );
      } else if (level === 2) {
        node = (
          <h2
            key={key}
            id={headingId}
            className="scroll-mt-6 border-b border-[#ebf2ef] pb-1.5 pt-3 text-xl font-semibold tracking-tight text-[#162422] first:pt-0"
          >
            {content}
          </h2>
        );
      } else if (level === 3) {
        node = (
          <h3
            key={key}
            id={headingId}
            className="scroll-mt-6 pt-2 text-base font-semibold text-[#162422] first:pt-0"
          >
            {content}
          </h3>
        );
      } else if (level === 4) {
        node = (
          <h4 key={key} className="pt-1 text-sm font-semibold text-[#162422]">
            {content}
          </h4>
        );
      } else if (level === 5) {
        node = (
          <h5
            key={key}
            className="text-xs font-semibold uppercase tracking-wide text-[#5b6e6a]"
          >
            {content}
          </h5>
        );
      } else {
        node = (
          <h6 key={key} className="text-xs font-medium text-[#5b6e6a]">
            {content}
          </h6>
        );
      }

      blocks.push({ key, plainText: rawText, node });
      index += 1;
      continue;
    }

    if (/^[-*]\s+/.test(line)) {
      flushParagraph();
      const items: string[] = [];
      while (index < lines.length && /^[-*]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^[-*]\s+/, ""));
        index += 1;
      }
      const key = blocks.length;
      blocks.push({
        key,
        plainText: items.join("\n"),
        node: (
          <ul key={key} className="list-disc space-y-1.5 pl-5 leading-7 text-[#162422]">
            {items.map((item, itemIndex) => (
              <li key={itemIndex}>{inlineMarkdown(item)}</li>
            ))}
          </ul>
        ),
      });
      continue;
    }

    if (/^\d+\.\s+/.test(line)) {
      flushParagraph();
      const items: string[] = [];
      while (index < lines.length && /^\d+\.\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\d+\.\s+/, ""));
        index += 1;
      }
      const key = blocks.length;
      blocks.push({
        key,
        plainText: items.join("\n"),
        node: (
          <ol key={key} className="list-decimal space-y-1.5 pl-5 leading-7 text-[#162422]">
            {items.map((item, itemIndex) => (
              <li key={itemIndex}>{inlineMarkdown(item)}</li>
            ))}
          </ol>
        ),
      });
      continue;
    }

    if (line.startsWith(">")) {
      flushParagraph();
      const quoteLines: string[] = [];
      while (index < lines.length && lines[index].startsWith(">")) {
        quoteLines.push(lines[index].replace(/^>\s?/, ""));
        index += 1;
      }
      const key = blocks.length;
      blocks.push({
        key,
        plainText: quoteLines.join("\n"),
        node: (
          <blockquote
            key={key}
            className="rounded-r-lg border-l-[3px] border-[#187a6e] bg-[#f6faf8] px-4 py-2.5 text-[#2d403d]"
          >
            {quoteLines.map((quoteLine, quoteIndex) => (
              <React.Fragment key={quoteIndex}>
                {quoteIndex > 0 && <br />}
                {inlineMarkdown(quoteLine)}
              </React.Fragment>
            ))}
          </blockquote>
        ),
      });
      continue;
    }

    if (/^---+$/.test(line.trim())) {
      flushParagraph();
      const key = blocks.length;
      blocks.push({
        key,
        plainText: "",
        node: <hr key={key} className="border-[#dfeae6]" />,
      });
      index += 1;
      continue;
    }

    paragraph.push(line);
    index += 1;
  }

  flushParagraph();
  return blocks;
}

function isTableHeader(line: string, separator?: string) {
  if (!separator || !line.includes("|")) return false;
  const cells = splitTableRow(separator);
  return cells.length > 0 && cells.every((cell) => /^\s*:?-{3,}:?\s*$/.test(cell));
}

function renderTable(lines: string[], key: number) {
  const rows = lines.map(splitTableRow);
  const [head, ...body] = rows;

  return (
    <div key={key} className="overflow-x-auto rounded-xl border border-[#dfeae6] bg-white">
      <table className="w-full text-left text-sm">
        <thead className="bg-[#f6faf8]">
          <tr>
            {head.map((cell, cellIndex) => (
              <th
                key={cellIndex}
                className="border-b border-[#dfeae6] px-3.5 py-2.5 text-xs font-semibold text-[#162422]"
              >
                {inlineMarkdown(cell)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {body.map((row, rowIndex) => (
            <tr
              key={rowIndex}
              className="border-b border-[#ebf2ef] last:border-0 even:bg-[#fafdfc]"
            >
              {row.map((cell, cellIndex) => (
                <td key={cellIndex} className="px-3.5 py-2.5 text-[#162422]">
                  {inlineMarkdown(cell)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim();
  const inner = trimmed.startsWith("|") ? trimmed.slice(1) : trimmed;
  const stripped = inner.endsWith("|") && !inner.endsWith("\\|") ? inner.slice(0, -1) : inner;

  const cells: string[] = [];
  let current = "";
  let inCode = false;

  for (let i = 0; i < stripped.length; i += 1) {
    const ch = stripped[i];
    if (ch === "\\" && i + 1 < stripped.length && stripped[i + 1] === "|" && !inCode) {
      current += "|";
      i += 1;
      continue;
    }
    if (ch === "`") {
      inCode = !inCode;
      current += ch;
      continue;
    }
    if (ch === "|" && !inCode) {
      cells.push(current.trim());
      current = "";
      continue;
    }
    current += ch;
  }
  cells.push(current.trim());
  return cells;
}

const INLINE_PATTERN = /(`[^`]+`|\[[^\]]+\]\([^)]+\)|\*\*[^*]+\*\*|\*[^*\n]+\*)/g;

// Only allow schemes that cannot execute script. Unsafe links keep their label
// as plain text instead of becoming an anchor.
function safeHref(value: string): string | null {
  const url = value.replace(/[\u0000-\u001f\u007f]/g, "").trim();
  if (!url) return null;
  if (/^(https?:\/\/|mailto:)/i.test(url)) return url;
  if (!/^[/\\]{2}/.test(url) && /^(\/|\.\/|\.\.\/|#)/.test(url)) return url;
  return null;
}

function inlineMarkdown(text: string): ReactNode[] {
  return text
    .split(INLINE_PATTERN)
    .filter(Boolean)
    .map((part, index) => {
      if (part.startsWith("`") && part.endsWith("`")) {
        return (
          <code
            key={index}
            className="rounded bg-[#e4f0ec] px-1.5 py-0.5 font-mono text-xs text-[#124d46]"
          >
            {part.slice(1, -1)}
          </code>
        );
      }
      if (part.startsWith("[") && part.endsWith(")")) {
        const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
        if (link) {
          const href = safeHref(link[2]);
          return href ? (
            <a
              key={index}
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-[#187a6e] underline decoration-[#187a6e]/40 underline-offset-2 hover:text-[#13665c]"
            >
              {link[1]}
            </a>
          ) : (
            <span key={index}>{link[1]}</span>
          );
        }
      }
      if (part.startsWith("**") && part.endsWith("**")) {
        return <strong key={index}>{part.slice(2, -2)}</strong>;
      }
      if (part.startsWith("*") && part.endsWith("*")) {
        return <em key={index}>{part.slice(1, -1)}</em>;
      }
      return <span key={index}>{part}</span>;
    });
}
