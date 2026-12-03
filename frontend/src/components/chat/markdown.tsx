"use client";

import { cloneElement, Fragment, isValidElement, memo, useEffect, useRef, useState, type ReactNode } from "react";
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
     more →" pill appears until the user has scrolled to the end.
   Round 4 extends the same injected stylesheet to the other
   phone-width defects globals.css leaves open (it is not editable
   from this fix): images with no max-width overflow the bubble,
   deeply nested lists eat the width at 1.4em per level, table cells
   break words at arbitrary points (`overflow-wrap: anywhere`), and
   code blocks can force the message bubble wider than the screen
   when a flex ancestor sizes them by their longest line. */
const MARKDOWN_CSS = `
.prose-credon { min-width: 0; }
.prose-credon h1, .prose-credon h2, .prose-credon h3, .prose-credon h4 { overflow-wrap: break-word; }
.prose-credon blockquote { overflow-wrap: break-word; }
.prose-credon code:not(pre code) { overflow-wrap: anywhere; }
.prose-credon .katex-display { max-width: 100%; }
/* Images: nothing in globals.css constrains them, so a Markdown
   image renders at its natural size and spills out of the bubble
   (and the page) at phone width. */
.prose-credon img { max-width: 100%; height: auto; display: block; margin: 0.75em auto; border-radius: 10px; }
/* Nested lists: 1.4em per level (globals.css) leaves ~300px of text
   at three levels deep on a 360px screen; nested levels indent less. */
.prose-credon ul ul, .prose-credon ol ol, .prose-credon ul ol, .prose-credon ol ul { padding-left: 1.1em; margin: 0.3em 0; }
.prose-credon .credon-table-wrap { max-width: 100%; }
.prose-credon .credon-table-wrap { position: relative; margin: 1em 0; border: 1px solid var(--border); border-radius: 12px; }
.prose-credon .credon-table-wrap .credon-table-scroll { overflow-x: auto; -webkit-overflow-scrolling: touch; border-radius: 12px; scrollbar-width: thin; }
.prose-credon .credon-table-wrap table { display: table; width: 100%; margin: 0; border-collapse: collapse; font-size: 0.875rem; }
/* break-word, not anywhere: a word breaks only when it would
   otherwise overflow its cell — "anywhere" split ordinary words
   mid-word in narrow columns ("bench-mark"). Long tokens (URLs,
   identifiers) still break, because they are longer than the cell. */
.prose-credon .credon-table-wrap th, .prose-credon .credon-table-wrap td { white-space: normal; overflow-wrap: break-word; padding: 0.55em 0.75em; vertical-align: top; text-align: left; }
.prose-credon .credon-table-wrap th { font-weight: 650; color: var(--text-dim); background: var(--surface); border-bottom: 1px solid var(--border-strong); }
.prose-credon .credon-table-wrap td { border-bottom: 1px solid var(--border); }
.prose-credon .credon-table-wrap tr:last-child td { border-bottom: none; }
.prose-credon .credon-table-wrap.is-scrollable th:first-child, .prose-credon .credon-table-wrap.is-scrollable td:first-child { position: sticky; left: 0; z-index: 1; }
.prose-credon .credon-table-wrap.is-scrollable th:first-child { z-index: 2; }
.prose-credon .credon-table-wrap.is-scrollable td:first-child { background: var(--surface); box-shadow: 1px 0 0 var(--border); }
.prose-credon .credon-table-wrap .credon-table-hint { position: absolute; top: 6px; right: 6px; z-index: 3; pointer-events: none; border-radius: 999px; padding: 2px 8px; font-size: 11px; font-weight: 600; color: var(--accent-text); background: var(--surface); border: 1px solid var(--border-strong); box-shadow: 0 2px 8px rgba(0,0,0,0.25); }
`;

let markdownStylesInjected = false;

function useMarkdownStyles() {
  useEffect(() => {
    if (typeof document === "undefined" || markdownStylesInjected) return;
    const el = document.createElement("style");
    el.setAttribute("data-credon-markdown", "");
    el.textContent = MARKDOWN_CSS;
    document.head.appendChild(el);
    markdownStylesInjected = true;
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

/* ── literal "<br>" in table cells / paragraphs ───────────────────
   Verified against this repo's react-markdown + remark-gfm (no
   rehype-raw): a model-written `<br>` inside a table cell — or a
   paragraph — renders as LITERAL escaped text ("GPT-derived<br>from
   DeepSeek" in the live 3 Dec test). remark-gfm leaves raw HTML in
   table cells as plain text, and react-markdown without rehype-raw
   never turns it into an element. A `br` component override cannot
   help: no <br> element is ever produced. So the cell/paragraph
   renderers split the literal text themselves and interleave real
   <br/> elements. Also matches the escaped form (&lt;br&gt;) in case
   an upstream sanitiser escaped it first. Deliberately NOT rehype-raw:
   that would let model output inject arbitrary HTML. */
const LITERAL_BR_RE = /<br\s*\/?>|&lt;br\s*\/?&gt;/gi;

function splitLiteralBreaks(node: ReactNode): ReactNode {
  if (typeof node === "string") {
    const parts = node.split(LITERAL_BR_RE);
    if (parts.length === 1) return node;
    const out: ReactNode[] = [];
    parts.forEach((part, i) => {
      if (i > 0) out.push(<br key={`br-${i}`} />);
      if (part) out.push(part);
    });
    return out;
  }
  if (Array.isArray(node)) {
    return node.map((child, i) => (
      <Fragment key={i}>{splitLiteralBreaks(child)}</Fragment>
    ));
  }
  if (isValidElement(node)) {
    const props = node.props as { children?: ReactNode };
    if (props.children === undefined || props.children === null) return node;
    return cloneElement(node, {}, splitLiteralBreaks(props.children));
  }
  return node;
}

function CodeBlock({ children, language }: { children: ReactNode; language: string }) {
  const [copied, setCopied] = useState(false);
  const raw = extractText(children);

  // An empty fenced block (a fence the model just opened, or an empty
  // one) renders as a bare dark box with a "code" header — nothing.
  if (!raw.trim()) return null;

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
    // min-w-0 / max-w-full: inside the message row's flex layout a
    // <pre> with a long unbroken line sizes its ancestors by that
    // line and pushes the bubble wider than the phone screen; the
    // inner <pre> still scrolls horizontally, the bubble does not grow.
    <div className="group/code my-3 min-w-0 max-w-full overflow-hidden rounded-xl border border-white/[0.07] bg-[#0d0d10]" style={{ borderColor: "var(--border)" }}>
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
      <pre className="max-w-full overflow-x-auto p-4 [tab-size:2]">
        <code className="font-mono !text-[13px] !leading-[1.6]">{children}</code>
      </pre>
    </div>
  );
}

export const Markdown = memo(function Markdown({ content }: { content: string }) {
  useMarkdownStyles();
  return (
    <div className="prose-credon">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          table({ children }) {
            return <TableWrap>{children}</TableWrap>;
          },
          td({ children }) {
            return <td>{splitLiteralBreaks(children)}</td>;
          },
          th({ children }) {
            return <th>{splitLiteralBreaks(children)}</th>;
          },
          p({ children }) {
            return <p>{splitLiteralBreaks(children)}</p>;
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
