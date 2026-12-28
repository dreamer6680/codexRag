import React, { type ReactNode } from "react";

export function DocumentMarkdown({ markdown }: { markdown: string }) {
  const nodes = renderBlocks(markdown);

  if (!nodes.length) {
    return <p className="text-sm text-[var(--muted)]">暂无 Markdown 内容。</p>;
  }

  return <div className="space-y-4 text-sm leading-7">{nodes}</div>;
}

function renderBlocks(markdown: string): ReactNode[] {
  const lines = markdown.split(/\r?\n/);
  const nodes: ReactNode[] = [];
  const paragraph: string[] = [];
  let index = 0;

  // Consecutive plain lines are one paragraph; soft line breaks stay visible.
  const flushParagraph = () => {
    if (!paragraph.length) return;
    const content = paragraph.splice(0).map((line, lineIndex) => <React.Fragment key={lineIndex}>
      {lineIndex > 0 && <br />}
      {inlineMarkdown(line)}
    </React.Fragment>);
    nodes.push(<p key={nodes.length} className="whitespace-pre-wrap text-[var(--text)]">{content}</p>);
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
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].startsWith("```")) {
        code.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      nodes.push(
        <pre key={nodes.length} className="overflow-auto rounded-md bg-[#162422] p-4 text-xs leading-6 text-[#edf7f4]">
          <code>{code.join("\n")}</code>
        </pre>,
      );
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
      nodes.push(renderTable(tableLines, nodes.length));
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flushParagraph();
      const content = inlineMarkdown(heading[2]);
      const key = nodes.length;
      const level = heading[1].length;
      if (level === 1) nodes.push(<h1 key={key} className="text-2xl font-semibold tracking-tight text-[var(--text)]">{content}</h1>);
      else if (level === 2) nodes.push(<h2 key={key} className="text-xl font-semibold tracking-tight text-[var(--text)]">{content}</h2>);
      else if (level === 3) nodes.push(<h3 key={key} className="text-base font-semibold text-[var(--text)]">{content}</h3>);
      else if (level === 4) nodes.push(<h4 key={key} className="text-sm font-semibold text-[var(--text)]">{content}</h4>);
      else if (level === 5) nodes.push(<h5 key={key} className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">{content}</h5>);
      else nodes.push(<h6 key={key} className="text-xs font-medium text-[var(--muted)]">{content}</h6>);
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
      nodes.push(
        <ul key={nodes.length} className="list-disc space-y-1 pl-5 text-[var(--text)]">
          {items.map((item, itemIndex) => <li key={itemIndex}>{inlineMarkdown(item)}</li>)}
        </ul>,
      );
      continue;
    }

    if (/^\d+\.\s+/.test(line)) {
      flushParagraph();
      const items: string[] = [];
      while (index < lines.length && /^\d+\.\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\d+\.\s+/, ""));
        index += 1;
      }
      nodes.push(
        <ol key={nodes.length} className="list-decimal space-y-1 pl-5 text-[var(--text)]">
          {items.map((item, itemIndex) => <li key={itemIndex}>{inlineMarkdown(item)}</li>)}
        </ol>,
      );
      continue;
    }

    if (line.startsWith(">")) {
      flushParagraph();
      const quoteLines: string[] = [];
      while (index < lines.length && lines[index].startsWith(">")) {
        quoteLines.push(lines[index].replace(/^>\s?/, ""));
        index += 1;
      }
      nodes.push(
        <blockquote
          key={nodes.length}
          className="rounded-r-md border-l-2 border-[var(--accent)] bg-[var(--raised)] px-4 py-2 text-[var(--text)]"
        >
          {quoteLines.map((quoteLine, quoteIndex) => (
            <React.Fragment key={quoteIndex}>
              {quoteIndex > 0 && <br />}
              {inlineMarkdown(quoteLine)}
            </React.Fragment>
          ))}
        </blockquote>,
      );
      continue;
    }

    if (/^---+$/.test(line.trim())) {
      flushParagraph();
      nodes.push(<hr key={nodes.length} className="border-[var(--border)]" />);
      index += 1;
      continue;
    }

    paragraph.push(line);
    index += 1;
  }

  flushParagraph();
  return nodes;
}

function isTableHeader(line: string, separator?: string) {
  if (!separator || !line.includes("|")) return false;
  const cells = splitTableRow(separator);
  return cells.length > 0 && cells.every(cell => /^\s*:?-{3,}:?\s*$/.test(cell));
}

function renderTable(lines: string[], key: number) {
  const rows = lines.map(splitTableRow);
  const [head, ...body] = rows;

  return (
    <div key={key} className="overflow-x-auto rounded-md border border-[var(--border)]">
      <table className="w-full text-left text-sm">
        <thead className="bg-[var(--raised)]">
          <tr>{head.map((cell, cellIndex) => <th key={cellIndex} className="border-b border-[var(--border)] px-3 py-2 font-medium text-[var(--text)]">{inlineMarkdown(cell)}</th>)}</tr>
        </thead>
        <tbody>
          {body.map((row, rowIndex) => (
            <tr key={rowIndex} className="border-b border-[var(--rule)] last:border-0">
              {row.map((cell, cellIndex) => <td key={cellIndex} className="px-3 py-2 text-[var(--text)]">{inlineMarkdown(cell)}</td>)}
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
  return text.split(INLINE_PATTERN).filter(Boolean).map((part, index) => {
    if (part.startsWith("`") && part.endsWith("`")) {
      return <code key={index} className="rounded bg-[var(--active)] px-1 py-0.5 font-mono text-xs text-[var(--text)]">{part.slice(1, -1)}</code>;
    }
    if (part.startsWith("[") && part.endsWith(")")) {
      const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      if (link) {
        const href = safeHref(link[2]);
        return href
          ? <a key={index} href={href} target="_blank" rel="noopener noreferrer" className="text-[var(--accent)] underline decoration-[var(--accent)]/40 underline-offset-2 hover:text-[var(--accent-hover)]">{link[1]}</a>
          : <span key={index}>{link[1]}</span>;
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
