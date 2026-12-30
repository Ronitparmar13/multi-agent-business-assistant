import type { ReactNode } from "react";

/**
 * Minimal, XSS-safe Markdown renderer (zero dangerouslySetInnerHTML).
 * Supports **bold**, *italic*, `inline code`, blockquotes, bullet/numbered lists, and paragraphs.
 */
function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let idx = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(<strong key={`${keyPrefix}-b-${idx}`}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code key={`${keyPrefix}-c-${idx}`} className="mono">
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      nodes.push(<em key={`${keyPrefix}-i-${idx}`}>{token.slice(1, -1)}</em>);
    }
    idx += 1;
    lastIndex = match.index + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

export function SafeMarkdown({ text }: { text: string }) {
  const cleaned = text.replace(/^\s*<\/?(?:REPLY|RESPONSE|MESSAGE|OUTPUT)\s*>\s*$/gim, "");
  const lines = cleaned.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let listItems: string[] = [];
  let listType: "ul" | "ol" | null = null;
  let blockIdx = 0;

  function flushList() {
    if (!listType || listItems.length === 0) return;
    const key = `list-${blockIdx++}`;
    const children = listItems.map((item, i) => (
      <li key={`${key}-${i}`}>{renderInline(item, `${key}-${i}`)}</li>
    ));
    blocks.push(
      listType === "ol" ? (
        <ol key={key} className="md-list">
          {children}
        </ol>
      ) : (
        <ul key={key} className="md-list">
          {children}
        </ul>
      )
    );
    listItems = [];
    listType = null;
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushList();
      continue;
    }
    const ulMatch = /^[-*•]\s+(.+)$/.exec(trimmed);
    if (ulMatch) {
      if (listType !== "ul") flushList();
      listType = "ul";
      listItems.push(ulMatch[1]);
      continue;
    }
    const olMatch = /^\d+\.\s+(.+)$/.exec(trimmed);
    if (olMatch) {
      if (listType !== "ol") flushList();
      listType = "ol";
      listItems.push(olMatch[1]);
      continue;
    }
    const quoteMatch = /^>\s+(.+)$/.exec(trimmed);
    if (quoteMatch) {
      flushList();
      const qKey = `q-${blockIdx++}`;
      blocks.push(
        <blockquote key={qKey} className="md-quote">
          {renderInline(quoteMatch[1], qKey)}
        </blockquote>
      );
      continue;
    }
    flushList();
    const key = `p-${blockIdx++}`;
    blocks.push(
      <p key={key} className="md-paragraph">
        {renderInline(trimmed, key)}
      </p>
    );
  }
  flushList();

  return <div className="md-body">{blocks}</div>;
}
