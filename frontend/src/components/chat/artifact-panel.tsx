"use client";

import { useEffect, useRef, useState } from "react";
import type { Message, WorkspaceFile } from "@/lib/api";
import { API } from "@/lib/api";
import { exportPdf, exportPptx } from "@/lib/artifacts";
import { Markdown } from "./markdown";
import { IconCheck, IconCopy, IconDownload, IconFile, IconPencil, IconShare, IconX } from "./icons";
import {
  PreviewModal,
  isHtmlFileName,
  previewUrlForFile,
  shareUrlForFile,
  type PreviewTarget,
} from "./preview-modal";

type DownloadableFile = WorkspaceFile & { download_url?: string };
type MessageWithFiles = Message & { files?: WorkspaceFile[] };

/* Files the agent run attached to this answer (index.html for a build).
 * Same cast as message.tsx: messages without files simply show nothing. */
function builtHtmlFiles(message: Message): DownloadableFile[] {
  return ((message as MessageWithFiles).files ?? []).filter(
    (f) => isHtmlFileName(f.path) && typeof (f as DownloadableFile).download_url === "string",
  ) as DownloadableFile[];
}

async function copyString(text: string): Promise<boolean> {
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

/**
 * Credon Canvas — a side workspace for long answers, code and slide decks.
 * Editable: your edits are kept and can be re-sent to Credon as context.
 */
export function ArtifactPanel({
  message,
  onClose,
  onRefine,
  onNotify,
}: {
  message: Message | null;
  onClose: () => void;
  onRefine: (instruction: string, currentText: string) => void;
  onNotify: (msg: string) => void;
}) {
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const [editing, setEditing] = useState(false);
  const [refineInput, setRefineInput] = useState("");
  const [exporting, setExporting] = useState<string | null>(null);
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const [linkCopied, setLinkCopied] = useState<string | null>(null);
  const dirtyRef = useRef(false);

  useEffect(() => {
    if (message) {
      setText(message.text);
      setTitle(firstHeading(message.text) || "Untitled document");
      setEditing(false);
      dirtyRef.current = false;
    }
  }, [message]);

  if (!message) return null;

  const built = builtHtmlFiles(message);

  async function copyBuildLink(file: DownloadableFile) {
    const url = shareUrlForFile(API, file.download_url!);
    if (await copyString(url)) {
      setLinkCopied(file.path);
      setTimeout(() => setLinkCopied((p) => (p === file.path ? null : p)), 1600);
      onNotify("Link copied — anyone with it can play it");
    } else {
      onNotify("Couldn't copy the link — try again");
    }
  }

  async function shareBuild(file: DownloadableFile) {
    const url = shareUrlForFile(API, file.download_url!);
    if (typeof navigator !== "undefined" && navigator.share) {
      try {
        await navigator.share({ title: file.path.split("/").pop() || "Credon build", url });
        return;
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
      }
    }
    await copyBuildLink(file);
  }

  const hasSlides = /^##\s+Slide\s/im.test(text);

  async function doExport(kind: "pdf" | "pptx") {
    setExporting(kind);
    try {
      if (kind === "pdf") await exportPdf(title, text);
      else await exportPptx(title, text);
      onNotify(kind === "pdf" ? "PDF downloaded" : "PPTX downloaded");
    } catch {
      onNotify("Export failed — try again");
    }
    setExporting(null);
  }

  return (
    <>
    <aside
      className="fixed inset-0 z-[60] flex flex-col border-l lg:static lg:z-auto lg:w-[440px] lg:shrink-0 xl:w-[500px]"
      style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
    >
      {/* header */}
      <header className="flex items-center gap-2 border-b px-4 py-3" style={{ borderColor: "var(--border)" }}>
        <span className="flex h-7 w-7 items-center justify-center rounded-lg text-[13px]" style={{ background: "var(--accent-soft)", color: "var(--accent-text)" }}>
          <IconFile size={14} />
        </span>
        {editing ? (
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            className="min-w-0 flex-1 rounded-lg border bg-transparent px-2 py-1 text-[14px] font-semibold outline-none"
            style={{ borderColor: "var(--border)", color: "var(--text)" }}
          />
        ) : (
          <h2 className="min-w-0 flex-1 truncate text-[14px] font-semibold tracking-tight">{title}</h2>
        )}
        <button
          onClick={() => {
            if (editing) setEditing(false);
            else setEditing(true);
          }}
          title={editing ? "Done editing" : "Edit in canvas"}
          className="flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-white/[0.05]"
          style={{ color: editing ? "var(--accent-text)" : "var(--text-dim)" }}
        >
          {editing ? <IconCheck size={15} /> : <IconPencil size={15} />}
        </button>
        <button
          onClick={onClose}
          aria-label="Close workspace"
          className="flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-white/[0.05]"
          style={{ color: "var(--text-dim)" }}
        >
          <IconX size={16} />
        </button>
      </header>

      {/* body */}
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {editing ? (
          <textarea
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              dirtyRef.current = true;
            }}
            className="h-full min-h-[400px] w-full resize-none rounded-xl border p-4 font-mono text-[13px] leading-relaxed outline-none"
            style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text)" }}
          />
        ) : (
          <div className="mx-auto max-w-2xl rounded-xl border px-5 py-4" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
            <Markdown content={text} />
          </div>
        )}
        {/* Built app: when this answer's agent run produced an HTML
          build (index.html), it is previewable and playable here —
          not just downloadable. Play opens the sandboxed preview
          modal; the link opens the same playable page in any browser,
          so it is the share mechanism (no public hosting exists on
          this setup — the link works while the workspace file exists,
          and anyone with it can open it). */}
        {!editing && built.length > 0 && (
          <div className="mx-auto mt-3 max-w-2xl rounded-xl border px-5 py-4" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
            <p className="text-[13px] font-semibold">Built app — preview &amp; play</p>
            {built.map((file) => {
              const name = file.path.split("/").pop() || file.path;
              const playUrl = `${API}${previewUrlForFile(file.download_url!)}`;
              const shareUrl = shareUrlForFile(API, file.download_url!);
              const copied = linkCopied === file.path;
              return (
                <div key={file.path} className="mt-3">
                  <p className="truncate font-mono text-[12.5px]" style={{ color: "var(--text)" }}>
                    {name}
                  </p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button
                      onClick={() => setPreview({ kind: "html", name, url: playUrl, shareUrl })}
                      className="rounded-xl px-4 py-2 text-[13px] font-medium text-white"
                      style={{ background: "var(--accent)" }}
                    >
                      Preview &amp; play
                    </button>
                    <button
                      onClick={() => void copyBuildLink(file)}
                      className="flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-[13px] font-medium"
                      style={{ borderColor: "var(--border)", color: "var(--text)" }}
                    >
                      {copied ? <IconCheck size={14} /> : <IconCopy size={14} />}
                      {copied ? "Link copied" : "Copy link"}
                    </button>
                    <button
                      onClick={() => void shareBuild(file)}
                      className="flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-[13px] font-medium"
                      style={{ borderColor: "var(--border)", color: "var(--text)" }}
                    >
                      <IconShare size={14} />
                      Share
                    </button>
                    <a
                      href={shareUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="flex items-center rounded-xl border px-3.5 py-2 text-[13px] font-medium"
                      style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
                    >
                      Open in new tab
                    </a>
                  </div>
                </div>
              );
            })}
            <p className="mt-3 text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
              The share link opens the game in any browser — it is not a public page, and it stops working if the file is deleted.
            </p>
          </div>
        )}
      </div>

      {/* refine bar — the input is OPTIONAL extra instruction only:
        Refine is always enabled, and tapping it (or Enter) with an
        empty input refines immediately with the default instruction
        (workspace.tsx refineArtifact). The old disabled-until-typed
        behaviour left Swapnil stuck at "Refine this document" with no
        way forward unless he typed something. */}
      <div className="border-t p-3" style={{ borderColor: "var(--border)" }}>
        <div className="flex items-center gap-2">
          <input
            value={refineInput}
            onChange={(e) => setRefineInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                onRefine(refineInput.trim(), text);
                setRefineInput("");
              }
            }}
            placeholder="Tell Credon what to change (optional — Refine works without it)…"
            className="h-10 min-w-0 flex-1 rounded-xl border px-3.5 text-[13.5px] outline-none placeholder:text-[var(--text-faint)]"
            style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text)" }}
          />
          <button
            onClick={() => {
              onRefine(refineInput.trim(), text);
              setRefineInput("");
            }}
            className="h-10 shrink-0 rounded-xl px-4 text-[13px] font-medium text-white transition-transform hover:-translate-y-px"
            style={{ background: "var(--accent)" }}
          >
            Refine
          </button>
        </div>

        {/* exports */}
        <div className="mt-2.5 flex gap-2">
          <button
            onClick={() => doExport("pdf")}
            disabled={exporting !== null}
            className="flex flex-1 items-center justify-center gap-2 rounded-xl border py-2.5 text-[13px] font-medium transition-all hover:-translate-y-px disabled:opacity-50"
            style={{ borderColor: "var(--border)", color: "var(--text)" }}
          >
            <IconDownload size={14} />
            {exporting === "pdf" ? "Building…" : "Export PDF"}
          </button>
          <button
            onClick={() => doExport("pptx")}
            disabled={exporting !== null}
            className="flex flex-1 items-center justify-center gap-2 rounded-xl py-2.5 text-[13px] font-medium text-white transition-all hover:-translate-y-px disabled:opacity-50"
            style={{ background: hasSlides ? "var(--accent)" : "var(--surface-3)", color: hasSlides ? "#fff" : "var(--text-dim)" }}
            title={hasSlides ? "Export as PowerPoint" : "Add '## Slide N:' sections for a structured deck"}
          >
            <IconDownload size={14} />
            {exporting === "pptx" ? "Building…" : "Export PPTX"}
          </button>
        </div>
      </div>
    </aside>
    <PreviewModal target={preview} onClose={() => setPreview(null)} />
    </>
  );
}

function firstHeading(md: string): string {
  const match = md.match(/^#\s+(.+)$/m) || md.match(/^##\s+(.+)$/m);
  return match ? match[1].replace(/[*_`]/g, "").slice(0, 60) : "";
}
