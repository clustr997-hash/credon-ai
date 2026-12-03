"use client";

import { useEffect, useRef, useState } from "react";
import { IconX } from "./icons";
import { renderPdfPages } from "@/lib/pdf";

export type PreviewTarget = {
  kind: "image" | "pdf" | "html";
  name: string;
  url?: string; // object URL for images; absolute file URL for html
  text?: string; // extracted PDF text
  /** Absolute share URL for an html build (defaults to `url`). */
  shareUrl?: string;
};

/** True for a built web page / game file that can be previewed and played. */
export function isHtmlFileName(name: string): boolean {
  return /\.html?$/i.test(name);
}

/** Inline preview URL for a workspace file's relative download URL:
 * GET /agent/file with inline=1 serves the file with its real content
 * type (text/html) instead of as an attachment. */
export function previewUrlForFile(downloadUrl: string): string {
  return downloadUrl.includes("?")
    ? `${downloadUrl}&inline=1`
    : `${downloadUrl}?inline=1`;
}

/** Absolute, shareable URL for a built file: the link itself IS the
 * playable thing (it opens the built page in any browser), so it can
 * never 404 while the workspace file exists. Anyone with the link can
 * open it — like a shared doc link, not a public page. */
export function shareUrlForFile(apiBase: string, downloadUrl: string): string {
  return `${apiBase}${previewUrlForFile(downloadUrl)}`;
}

async function copyString(text: string): Promise<boolean> {
  // Clipboard API first; textarea + execCommand fallback for older
  // browsers and non-secure contexts — same behaviour as the message
  // copy button.
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch {
      return false;
    }
  }
}

function HtmlPreview({ url, name }: { url: string; name: string }) {
  // Restart remounts the iframe (fresh game state) without reloading
  // the whole page.
  const [runId, setRunId] = useState(0);
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b px-3 py-2" style={{ borderColor: "var(--border)" }}>
        <span className="min-w-0 flex-1 truncate text-[12px]" style={{ color: "var(--text-dim)" }}>
          Playing {name} — tap inside the game to play. It runs sandboxed: it can&apos;t reach your chats or account.
        </span>
        <button
          onClick={() => setRunId((n) => n + 1)}
          className="shrink-0 rounded-lg border px-2.5 py-1 text-[12px] font-medium"
          style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
        >
          Restart
        </button>
      </div>
      {/* sandbox="allow-scripts" only: the built page's own scripts run,
        but it gets a unique origin — no access to Credon, no cookies,
        no storage. A built file that needs network or storage will say
        so by failing visibly, never by silently reaching your data. */}
      <iframe
        key={runId}
        src={url}
        title={name}
        sandbox="allow-scripts"
        className="min-h-[420px] w-full flex-1 border-0 bg-white"
      />
    </div>
  );
}

function PdfPages({ url, name }: { url: string; name: string }) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [state, setState] = useState<"loading" | "done" | "failed">("loading");
  const [progress, setProgress] = useState("");
  const [total, setTotal] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setState("loading");
    setProgress("");
    setTotal(0);
    if (hostRef.current) hostRef.current.innerHTML = "";
    renderPdfPages(
      { url },
      (canvas, pageNumber, numPages) => {
        if (cancelled) return;
        setTotal(numPages);
        setProgress(`Page ${pageNumber} of ${numPages}…`);
        hostRef.current?.appendChild(canvas);
      },
      20
    )
      .then(({ numPages }) => {
        if (cancelled) return;
        setTotal(numPages);
        setProgress("");
        setState("done");
      })
      .catch(() => {
        if (!cancelled) setState("failed");
      });
    return () => {
      cancelled = true;
    };
  }, [url]);

  if (state === "failed") {
    return (
      <div className="flex flex-col items-center justify-center gap-4 p-8 text-center">
        <div className="text-4xl" aria-hidden>
          📄
        </div>
        <p className="text-sm" style={{ color: "var(--text-dim)" }}>
          This PDF could not be rendered here. Download it to open it in your PDF app.
        </p>
        <a
          href={url}
          download={name}
          className="rounded-full bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white"
        >
          Download {name}
        </a>
      </div>
    );
  }
  return (
    <div className="min-h-[320px] p-4">
      {state === "loading" && (
        <p className="pb-3 text-center text-xs" style={{ color: "var(--text-faint)" }}>
          Rendering PDF{progress ? ` — ${progress}` : "…"}
        </p>
      )}
      {total > 20 && state === "done" && (
        <p className="pb-3 text-center text-xs" style={{ color: "var(--text-faint)" }}>
          Showing the first 20 of {total} pages — download for the rest.
        </p>
      )}
      <div ref={hostRef} />
    </div>
  );
}

export function PreviewModal({
  target,
  onClose,
}: {
  target: PreviewTarget | null;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<"file" | "text">("file");
  const [linkCopied, setLinkCopied] = useState(false);
  const [shared, setShared] = useState(false);

  useEffect(() => {
    if (target) {
      setTab(target.kind === "image" ? "file" : target.url ? "file" : "text");
      setLinkCopied(false);
      setShared(false);
    }
  }, [target]);

  if (!target) return null;

  const shareUrl = target.shareUrl ?? target.url ?? "";
  const isHtml = target.kind === "html";
  // Captured for the async share() below — narrowing on `target`
  // does not survive an await inside that closure.
  const targetName = target.name;

  async function copyLink() {
    if (!shareUrl) return;
    if (await copyString(shareUrl)) {
      setLinkCopied(true);
      setTimeout(() => setLinkCopied(false), 1600);
    }
  }

  async function share() {
    if (!shareUrl) return;
    // Native share sheet on phones (WhatsApp, etc.); clipboard fallback
    // on desktop — same pattern as the message share button.
    if (typeof navigator !== "undefined" && navigator.share) {
      try {
        await navigator.share({ title: targetName, url: shareUrl });
        return;
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
      }
    }
    if (await copyString(shareUrl)) {
      setShared(true);
      setTimeout(() => setShared(false), 1600);
    }
  }

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4 sm:p-8">
      <div className="anim-fade-in absolute inset-0 bg-black/70 backdrop-blur-sm" onClick={onClose} />
      <div className="anim-scale-in relative flex h-full max-h-[88dvh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border shadow-2xl" style={{ borderColor: "var(--border-strong)", background: "var(--surface)" }}>
        <header className="flex items-center gap-3 border-b px-4 py-3" style={{ borderColor: "var(--border)" }}>
          <span className="min-w-0 flex-1 truncate text-[14px] font-medium">{target.name}</span>
          {isHtml && shareUrl && (
            <>
              <button
                onClick={copyLink}
                className="shrink-0 rounded-lg border px-3 py-1.5 text-[12px] font-medium"
                style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
              >
                {linkCopied ? "Link copied" : "Copy link"}
              </button>
              <button
                onClick={share}
                className="shrink-0 rounded-lg px-3 py-1.5 text-[12px] font-medium text-white"
                style={{ background: "var(--accent)" }}
              >
                {shared ? "Link copied" : "Share"}
              </button>
              <a
                href={shareUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="shrink-0 rounded-lg border px-3 py-1.5 text-[12px] font-medium"
                style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
              >
                Open full screen
              </a>
            </>
          )}
          {target.url && !isHtml && (
            <a
              href={target.url}
              download={target.name}
              className="shrink-0 rounded-lg border px-3 py-1.5 text-[12px] font-medium"
              style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
            >
              Download
            </a>
          )}
          {target.kind === "pdf" && target.text && (
            <button
              onClick={() => setTab((t) => (t === "file" ? "text" : "file"))}
              className="rounded-lg border px-3 py-1.5 text-[12px] font-medium"
              style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
            >
              {tab === "file" ? "Read extracted text" : "View original"}
            </button>
          )}
          <button onClick={onClose} aria-label="Close preview" className="flex h-8 w-8 items-center justify-center rounded-lg hover:bg-white/[0.05]" style={{ color: "var(--text-dim)" }}>
            <IconX size={16} />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-auto bg-black/20">
          {tab === "file" ? (
            target.kind === "image" && target.url ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={target.url} alt={target.name} className="mx-auto max-h-full max-w-full object-contain" />
            ) : target.kind === "pdf" && target.url ? (
              // pdf.js renders the real pages. The old <iframe> with the
              // blob URL never renders on Android Chrome — it shows a
              // download/open placeholder with the blob's UUID instead.
              <PdfPages url={target.url} name={target.name} />
            ) : target.kind === "html" && target.url ? (
              // A built game/tool plays here, live, in a sandboxed
              // iframe fed by the file's inline URL (inline=1 serves
              // text/html instead of an attachment). No empty modal:
              // without a URL this kind never renders a player.
              <HtmlPreview url={target.url} name={target.name} />
            ) : (
              <p className="p-8 text-center text-[13px]" style={{ color: "var(--text-faint)" }}>
                Preview unavailable — the extracted text is what Credon reads.
              </p>
            )
          ) : (
            <pre className="p-5 font-mono text-[12.5px] leading-relaxed whitespace-pre-wrap" style={{ color: "var(--text-dim)" }}>
              {target.text?.slice(0, 12000) ||
                "Credon couldn't read any text from this file — it's probably a scanned or image-based file. Try a text-based PDF, or ask about the file and Credon will say what it can and can't read instead of guessing."}
            </pre>
          )}
        </div>
      </div>
    </div>
  );
}
