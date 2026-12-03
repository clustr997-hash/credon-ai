"use client";

import { isValidElement, memo, useEffect, useRef, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import { IconCheck, IconCopy } from "./icons";

/* ── phone-readable tables ──
   globals.css gives .prose-credon tables `display: block` +
   `overflow-x: auto` and `white-space: nowrap` headers, so at phone
   width (~390px) a 3–4 column table overflows and its right columns
   are cut off with no hint that they exist (round-3 screenshots:
   Opus vs "GPT-6.2 Astra", EV impact, SpaceX "Significance" column).
   globals.css is outside this fix, so the override lives here, scoped
   under .credon-table-wrap with higher specificity than the global
   rules:
   - the table is a real table again (display: table, width 100%),
     inside a bordered scroll container;
   - cell text WRAPS (no nowrap, no min-widths forcing overflow), so
     most tables simply fit the phone width;
   - the header row stays bold on a surface background;
   - when a table is still wider than the phone (many columns / long
     unbreakable content), the container scrolls horizontally, the
     first column pins left so rows stay labelled, and a "Swipe for
     more →" pill appears until the user has scrolled to the end. */
const TABLE_CSS = `
.prose-credon .credon-table-wrap { position: relative; margin: 1em 0; border: 1px solid var(--border); border-radius: 12px; }
.prose-credon .credon-table-wrap .credon-table-scroll { overflow-x: auto; -webkit-overflow-scrolling: touch; border-radius: 12px; scrollbar-width: thin; }
.prose-credon .credon-table-wrap table { display: table; width: 100%; margin: 0; border-collapse: collapse; font-size: 0.875rem; }
.prose-credon .credon-table-wrap th, .prose-credon .credon-table-wrap td { white-space: normal; overflow-wrap: anywhere; padding: 0.55em 0.75em; vertical-align: top; text-align: left; }
.prose-credon .credon-table-wrap th { font-weight: 650; color: var(--text-dim); background: var(--surface); border-bottom: 1px solid var(--border-strong); }
.prose-credon .credon-table-wrap td { border-bottom: 1px solid var(--border); }
.prose-credon .credon-table-wrap tr:last-child td { border-bottom: none; }
.prose-credon .credon-table-wrap.is-scrollable th:first-child, .prose-credon .credon-table-wrap.is-scrollable td:first-child { position: sticky; left: 0; z-index: 1; }
.prose-credon .credon-table-wrap.is-scrollable th:first-child { z-index: 2; }
.prose-credon .credon-table-wrap.is-scrollable td:first-child { background: var(--surface); box-shadow: 1px 0 0 var(--border); }
.prose-credon .credon-table-wrap .credon-table-hint { position: absolute; top: 6px; right: 6px; z-index: 3; pointer-events: none; border-radius: 999px; padding: 2px 8px; font-size: 11px; font-weight: 600; color: var(--accent-text); background: var(--surface); border: 1px solid var(--border-strong); box-shadow: 0 2px 8px rgba(0,0,0,0.25); }
`;

let tableStylesInjected = false;

function useTableStyles() {
  useEffect(() => {
    if (typeof document === "undefined" || tableStylesInjected) return;
    const el = document.createElement("style");
    el.setAttribute("data-credon-table", "");
    el.textContent = TABLE_CSS;
    document.head.appendChild(el);
    tableStylesInjected = true;
  }, []);
}

function TableWrap({ children }: { children: ReactNode }) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [scrollable, setScrollable] = useState(false);
  const [atEnd, setAtEnd] = useState(false);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const update = () => {
      setScrollable(el.scrollWidth > el.clientWidth + 4);
      setAtEnd(el.scrollLeft + el.clientWidth >= el.scrollWidth - 4);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  function onScroll() {
    const el = scrollRef.current;
    if (!el) return;
    setAtEnd(el.scrollLeft + el.clientWidth >= el.scrollWidth - 4);
  }

  return (
    <div className={`credon-table-wrap${scrollable ? " is-scrollable" : ""}`}>
      <div ref={scrollRef} className="credon-table-scroll" onScroll={onScroll}>
        <table>{children}</table>
      </div>
      {scrollable && !atEnd && (
        <span className="credon-table-hint" aria-hidden>
          Swipe for more →
        </span>
      )}
    </div>
  );
}

function extractText(node: ReactNode): string {
  if (typeof node === "string") return node;
  if (typeof node === "number") return String(node);
  if (isValidElement(node)) {
    const props = node.props as { children?: ReactNode };
    return extractText(props.children);
  }
  if (Array.isArray(node)) return node.map(extractText).join("");
  return "";
}

function CodeBlock({ children, language }: { children: ReactNode; language: string }) {
  const [copied, setCopied] = useState(false);
  const raw = extractText(children);

  async function copy() {
    try {
      await navigator.clipboard.writeText(raw);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard unavailable */
    }
  }

  return (
    <div className="group/code my-3 overflow-hidden rounded-xl border border-white/[0.07] bg-[#0d0d10]" style={{ borderColor: "var(--border)" }}>
      <div className="flex items-center justify-between border-b px-3.5 py-1.5" style={{ borderColor: "var(--border)", background: "rgba(255,255,255,0.02)" }}>
        <span className="font-mono text-[11px] uppercase tracking-wider text-[var(--text-faint)]">
          {language || "code"}
        </span>
        <button
          onClick={copy}
          className="flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] text-[var(--text-dim)] transition-colors hover:bg-white/5 hover:text-[var(--text)]"
        >
          {copied ? <IconCheck size={12} /> : <IconCopy size={12} />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto p-4">
        <code className="font-mono !text-[13px] !leading-[1.6]">{children}</code>
      </pre>
    </div>
  );
}

export const Markdown = memo(function Markdown({ content }: { content: string }) {
  useTableStyles();
  return (
    <div className="prose-credon">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          table({ children }) {
            return <TableWrap>{children}</TableWrap>;
          },
          pre({ children }) {
            let language = "";
            const child = Array.isArray(children) ? children[0] : children;
            if (isValidElement(child)) {
              const cls = (child.props as { className?: string }).className || "";
              language = cls.replace("language-", "").split(" ")[0];
            }
            return <CodeBlock language={language}>{child}</CodeBlock>;
          },
          a({ href, children }) {
            return (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
});
