"use client";

import { useEffect, useRef, useState } from "react";
import type { AgentState, Source, WorkspaceFile } from "@/lib/api";
import { API } from "@/lib/api";
import { useAgentWorkspace, type StepView } from "./use-agent-workspace";
import { isHtmlFileName } from "./preview-modal";
import {
  IconChevronDown,
  IconChevronRight,
  IconClock,
  IconDownload,
  IconFolder,
  IconGlobe,
  IconList,
  IconTerminalSquare,
} from "./icons";

const KIND_LABEL: Record<string, string> = {
  research: "Research",
  browse: "Browse",
  reason: "Reasoning",
  code: "Code",
};

type Tab = "plan" | "terminal" | "browser" | "files";

type DownloadableFile = WorkspaceFile & { download_url?: string };

function downloadHref(file: WorkspaceFile): string | null {
  const url = (file as DownloadableFile).download_url;
  return url ? `${API}${url}` : null;
}

function formatSize(size: number): string {
  return size > 1024 ? `${(size / 1024).toFixed(1)}kb` : `${size}b`;
}

/* ── Agent Workspace ────────────────────────────────────────────
   Devin-style view of one agent run, phone-first: four panes as
   tabs at ~390px, side-by-side (2×2) on wide screens. Every pane is
   fed ONLY by the real agent SSE state — plan / step_start /
   step_done / file / done events, folded into AgentState by
   workspace.tsx — via useAgentWorkspace. No mocked, simulated, or
   placeholder activity is ever presented as real work: a pane with
   nothing real to show says so. */

export function AgentWorkspace({
  agent,
  streaming,
  files = [],
  sources = [],
  reportText = "",
  onSchedule,
  onPreviewFile,
}: {
  agent: AgentState;
  streaming: boolean;
  files?: WorkspaceFile[];
  sources?: Source[];
  reportText?: string;
  onSchedule?: () => void;
  /** Open a built HTML file (game / tool) in the preview modal. */
  onPreviewFile?: (file: WorkspaceFile) => void;
}) {
  const [open, setOpen] = useState(true);
  const [tab, setTab] = useState<Tab>("plan");
  const termRef = useRef<HTMLDivElement>(null);

  /* `streaming` is this run's live flag: the hook only reports a step
   * as running (and the header pill below only shows "working") while
   * the SSE stream is actually live — a restored or interrupted run
   * never shows a fake "working" pill. */
  const ws = useAgentWorkspace(agent, files, sources, streaming);
  const { steps, doneCount, running, terminalLines, browserTrail } = ws;

  useEffect(() => {
    termRef.current?.scrollTo({ top: termRef.current.scrollHeight });
  }, [terminalLines.length, tab]);

  useEffect(() => {
    if (files.length > 0 && tab === "plan" && !streaming) setTab("files");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [files.length]);

  if (!agent) return null;

  const tabs: { id: Tab; label: string; icon: React.ReactNode; badge?: number }[] = [
    { id: "plan", label: "Plan", icon: <IconList size={13} />, badge: steps.length },
    { id: "terminal", label: "Terminal", icon: <IconTerminalSquare size={13} /> },
    { id: "browser", label: "Browser", icon: <IconGlobe size={13} />, badge: browserTrail.visits.length + browserTrail.searches.length || undefined },
    { id: "files", label: "Files", icon: <IconFolder size={13} />, badge: files.length },
  ];

  /* Mobile shows the active tab only; md+ shows all four panes in a
   * 2×2 grid and the tab bar goes away. `min-w-0` on every pane: a
   * grid item's default min-width is its content, so without it one
   * long unbreakable token (a URL, a file path) forces its pane wider
   * than the card and the card's `overflow-hidden` clips the excess
   * mid-word with no scroll affordance. With min-w-0 the pane shrinks
   * to the column and the content inside wraps/scrolls instead. */
  const paneVisibility = (id: Tab) => (tab === id ? "block min-w-0" : "hidden min-w-0 md:block");

  return (
    <div className="anim-scale-in mb-3 overflow-hidden rounded-2xl border" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
      {/* header */}
      <div className="flex items-center gap-2.5 px-4 py-3">
        <button onClick={() => setOpen((v) => !v)} className="flex min-w-0 flex-1 items-center gap-2.5 text-left">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg text-[12px]" style={{ background: "var(--accent-soft)", color: "var(--accent-text)" }}>
            ◈
          </span>
          <span className="truncate text-[13px] font-medium">Credon Agent</span>
          <span className="rounded-full px-2 py-0.5 font-mono text-[11px]" style={{ background: "var(--surface-2)", color: "var(--text-dim)" }}>
            {doneCount}/{steps.length}
          </span>
          {/* The "working" pill is live-only: `running` is already
            gated on the run's SSE stream being live (useAgentWorkspace),
            so a restored or interrupted run never shows a fake
            "working" while nothing moves. */}
          {running && (
            <span className="flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px]" style={{ background: "var(--accent-softer)", color: "var(--accent-text)" }}>
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--accent)]" />
              working
            </span>
          )}
          <span className="ml-auto text-[var(--text-faint)]">
            {open ? <IconChevronDown size={15} /> : <IconChevronRight size={15} />}
          </span>
        </button>
        {onSchedule && (
          <button
            onClick={onSchedule}
            title="Schedule this goal to run later"
            className="flex h-7 w-7 items-center justify-center rounded-lg transition-colors hover:bg-white/[0.05]"
            style={{ color: "var(--text-faint)" }}
          >
            <IconClock size={14} />
          </button>
        )}
      </div>

      {open && (
        <>
          {/* tab bar — phone only; wide screens show all panes at once */}
          <div className="flex gap-1 border-t px-3 pt-2 md:hidden" style={{ borderColor: "var(--border)" }}>
            {tabs.map((t) => (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className="flex items-center gap-1.5 rounded-t-lg border-b-2 px-2.5 py-1.5 text-[12px] font-medium transition-colors"
                style={{
                  borderColor: tab === t.id ? "var(--accent)" : "transparent",
                  color: tab === t.id ? "var(--text)" : "var(--text-faint)",
                }}
              >
                {t.icon}
                {t.label}
                {t.badge ? (
                  <span className="rounded-full px-1.5 text-[10px]" style={{ background: "var(--surface-3)", color: "var(--text-dim)" }}>
                    {t.badge}
                  </span>
                ) : null}
              </button>
            ))}
          </div>

          <div className="border-t p-3 md:grid md:grid-cols-2 md:gap-3" style={{ borderColor: "var(--border)" }}>
            {/* ── Plan ── */}
            <section className={paneVisibility("plan")} aria-label="Plan">
              <PaneTitle label="Plan" />
              {ws.goal && (
                <p className="mb-2 px-1 text-[12.5px] leading-snug whitespace-pre-wrap [overflow-wrap:anywhere]" style={{ color: "var(--text-dim)" }}>
                  <span className="font-mono text-[10.5px] uppercase tracking-wider" style={{ color: "var(--text-faint)" }}>Goal · </span>
                  {ws.goal}
                </p>
              )}
              {steps.length === 0 ? (
                <p className="py-6 text-center text-[12.5px]" style={{ color: "var(--text-faint)" }}>
                  {streaming ? "No plan yet — the agent is still drafting it." : "No plan was drafted for this run."}
                </p>
              ) : (
                <div className="space-y-0.5">
                  {steps.map((step, i) => (
                    <PlanStepRow key={step.id} step={step} index={i} />
                  ))}
                </div>
              )}
              {reportText && !streaming && (
                <details className="mt-3">
                  <summary className="cursor-pointer px-1 text-[12px] font-medium" style={{ color: "var(--text-dim)" }}>
                    Final report
                  </summary>
                  <p className="mt-2 max-h-48 overflow-y-auto rounded-xl border p-3 text-[13px] leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere]" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
                    {`${reportText.slice(0, 2400)}${reportText.length > 2400 ? "\n…" : ""}`}
                  </p>
                </details>
              )}
            </section>

            {/* ── Terminal ── */}
            <section className={paneVisibility("terminal")} aria-label="Terminal">
              <PaneTitle label="Terminal" />
              {/* Terminal lines wrap instead of clipping: the scroll
                box scrolls vertically (max-h-64) and horizontally as a
                fallback (overflow-x-auto), and every line gets
                overflow-wrap:anywhere inline — a long token with no
                spaces (URL, path, JSON blob) breaks mid-token rather
                than running off the edge. The .term-line class in
                globals.css only promises the deprecated
                `word-break: break-word`; the inline wrap here is what
                actually guarantees it in this pane, since globals.css
                belongs to another worker. */}
              <div className="overflow-hidden rounded-xl border" style={{ borderColor: "var(--border)", background: "#0a0a0c" }}>
                <div className="flex items-center justify-between border-b px-3 py-2" style={{ borderColor: "var(--border)" }}>
                  <span className="font-mono text-[10.5px] tracking-wide text-white/35">credon-agent · workspace</span>
                  <span className="font-mono text-[10px]" style={{ color: streaming ? "rgba(74,222,128,0.8)" : "rgba(255,255,255,0.25)" }}>
                    {streaming ? "● live" : "idle"}
                  </span>
                </div>
                <div ref={termRef} className="max-h-64 min-h-[120px] min-w-0 overflow-x-auto overflow-y-auto p-3">
                  {terminalLines.length === 0 && (
                    <div className="term-line" style={{ color: "rgba(255,255,255,0.25)", overflowWrap: "anywhere" }}>
                      {streaming ? "waiting for steps…" : "No terminal output was produced in this run."}
                    </div>
                  )}
                  {terminalLines.map((line, i) => (
                    <div
                      key={i}
                      className="term-line"
                      style={{
                        overflowWrap: "anywhere",
                        color: line.startsWith("✓") || line.startsWith("→")
                          ? "rgba(74,222,128,0.9)"
                          : line.startsWith("$") || line.startsWith("◇") || line.startsWith("[")
                            ? "rgba(240,149,108,0.85)"
                            : line.startsWith("stderr") || line.toLowerCase().includes("error") || line.startsWith("✕")
                              ? "rgba(248,113,113,0.85)"
                              : "rgba(255,255,255,0.62)",
                      }}
                    >
                      {line}
                    </div>
                  ))}
                  {streaming && <div className="term-line term-caret" style={{ color: "rgba(255,255,255,0.3)" }} />}
                </div>
              </div>
              <p className="mt-1.5 px-1 text-[11px] leading-snug" style={{ color: "var(--text-faint)" }}>
                Lines from the live run itself — the agent&apos;s step log, not a shell transcript. Nothing here is simulated; if no command ran, nothing is shown.
              </p>
            </section>

            {/* ── Browser ── */}
            <section className={paneVisibility("browser")} aria-label="Browser">
              <PaneTitle label="Browser" />
              <div className="rounded-xl border p-3" style={{ borderColor: "rgba(224,129,88,0.4)", background: "var(--surface-2)" }}>
                <p className="text-[12.5px] font-semibold" style={{ color: "var(--text)" }}>
                  No live browser view yet
                </p>
                <p className="mt-1 text-[12px] leading-snug" style={{ color: "var(--text-dim)" }}>
                  The Browser Service (Playwright + Chrome, Phase 0 on Browserbase&apos;s free tier) isn&apos;t built yet, so there is no browser window to show. The trail below is what this run really did on the web — searches run and pages read as text. A live browser view arrives with the Browser Service.
                </p>
              </div>
              <BrowserTrailView trail={browserTrail} sources={sources} streaming={streaming} />
            </section>

            {/* ── Files ── */}
            <section className={paneVisibility("files")} aria-label="Files">
              <PaneTitle label="Files" />
              <div className="space-y-1.5">
                {agent.filesChanged?.length ? (
                  <div className="rounded-xl border p-3 font-mono text-[11px] [overflow-wrap:anywhere]" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
                    Changed in this run: {agent.filesChanged.join(", ")}
                  </div>
                ) : null}
                {files.length === 0 && (
                  <p className="py-6 text-center text-[12.5px]" style={{ color: "var(--text-faint)" }}>
                    {streaming
                      ? "Files the agent writes will appear here — scripts, outputs, reports."
                      : "No files were written in this run."}
                  </p>
                )}
                {files.map((file) => {
                  const href = downloadHref(file);
                  return (
                    <div key={file.path} className="rounded-xl border" style={{ borderColor: "var(--border)" }}>
                      <div className="flex items-center gap-2.5 px-3.5 py-2.5 text-[13px]">
                        <IconFolder size={14} style={{ color: "var(--text-faint)" }} />
                        {/* The path WRAPS (overflow-wrap:anywhere breaks
                          at slashes first, mid-token only when a token
                          alone is wider than the pane) instead of
                          truncating: `truncate` used to cut long paths
                          off mid-word with an ellipsis and no way to
                          see the rest. `title` keeps the full path on
                          long-press / hover as well. */}
                        <span title={file.path} className="min-w-0 flex-1 font-mono text-[12.5px] [overflow-wrap:anywhere]" style={{ color: "var(--text)" }}>
                          {file.path}
                        </span>
                        <span className="shrink-0 font-mono text-[10.5px]" style={{ color: "var(--text-faint)" }}>
                          {formatSize(file.size)}
                        </span>
                        {/* Built HTML (game / tool) gets a Play button next
                         * to Download — it opens the file in the preview
                         * modal, where it actually runs and can be shared.
                         * The inline URL comes from the backend
                         * (preview_url) or is derived from the download
                         * URL (+inline=1). */}
                        {onPreviewFile && isHtmlFileName(file.path) && (file.preview_url || file.download_url) ? (
                          <button
                            onClick={() => onPreviewFile(file)}
                            className="flex shrink-0 items-center gap-1 rounded-lg px-2.5 py-1 text-[11.5px] font-medium"
                            style={{ background: "var(--accent-soft)", color: "var(--accent-text)" }}
                          >
                            ▶ Play
                          </button>
                        ) : null}
                        {href ? (
                          <a
                            href={href}
                            download={file.path.split("/").pop()}
                            className="flex shrink-0 items-center gap-1 rounded-lg px-2.5 py-1 text-[11.5px] font-medium text-white"
                            style={{ background: "var(--accent)" }}
                          >
                            <IconDownload size={12} />
                            Download
                          </a>
                        ) : (
                          <span className="shrink-0 text-[11px]" style={{ color: "var(--text-faint)" }}>
                            No download link
                          </span>
                        )}
                      </div>
                      <details className="group">
                        <summary className="cursor-pointer px-3.5 pb-2 text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                          Preview
                        </summary>
                        <pre className="max-h-48 overflow-auto border-t px-3.5 py-2.5 font-mono text-[11.5px] leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere]" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
                          {file.preview}
                        </pre>
                      </details>
                    </div>
                  );
                })}
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}

/** Pane heading — only needed on wide screens, where the tab bar is hidden. */
function PaneTitle({ label }: { label: string }) {
  return (
    <p className="mb-2 hidden px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em] md:block" style={{ color: "var(--text-faint)" }}>
      {label}
    </p>
  );
}

function PlanStepRow({ step, index }: { step: StepView; index: number }) {
  const outcome = step.outcome;
  const showDone = step.displayStatus === "done";
  const showFailed = step.displayStatus === "failed";
  const isWaiting = step.displayStatus === "waiting";
  const isRunning = step.displayStatus === "running";
  return (
    <div className="anim-fade-up flex items-start gap-3 rounded-lg px-2 py-1.5" style={{ animationDelay: `${index * 0.05}s` }}>
      <span
        className={`mt-[1px] flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full text-[10px] ${
          showDone ? "text-emerald-400" : showFailed ? "text-red-400" : isWaiting ? "" : isRunning ? "pulse-dot text-[var(--accent-text)]" : ""
        }`}
        style={{
          background: showDone ? "rgba(74,222,128,0.15)" : showFailed ? "rgba(248,113,113,0.15)" : isWaiting ? "var(--surface-2)" : isRunning ? "var(--accent-soft)" : "transparent",
          border: step.displayStatus === "pending" && !showFailed && !isWaiting ? "1px solid var(--border-strong)" : "none",
          color: isWaiting ? "var(--text-dim)" : undefined,
        }}
      >
        {showDone ? "✓" : showFailed ? "✕" : isWaiting ? <IconClock size={11} /> : isRunning ? "•" : ""}
      </span>
      <div className="min-w-0">
        <p className="text-[13.5px] leading-snug [overflow-wrap:anywhere]" style={{ color: step.displayStatus === "pending" ? "var(--text-faint)" : "var(--text)" }}>
          {step.title}
        </p>
        {step.displayStatus !== "pending" && (
          <p className="font-mono text-[10.5px] uppercase tracking-wider" style={{ color: "var(--text-faint)" }}>
            {KIND_LABEL[step.kind] ?? step.kind}
            {isRunning && !outcome && <span className="shimmer-text"> · in progress…</span>}
            {isWaiting && <span> · waiting</span>}
          </p>
        )}
        {outcome && (
          <p className="mt-0.5 text-[11.5px] leading-snug [overflow-wrap:anywhere]" style={{ color: showFailed ? "rgba(248,113,113,0.85)" : "var(--text-faint)" }}>
            {isWaiting ? `Waiting — ${outcome.note}` : showFailed ? `Empty — ${outcome.note}` : outcome.note}
          </p>
        )}
      </div>
    </div>
  );
}

function BrowserTrailView({
  trail,
  sources,
  streaming,
}: {
  trail: ReturnType<typeof useAgentWorkspace>["browserTrail"];
  sources: Source[];
  streaming: boolean;
}) {
  if (!trail.hasActivity && sources.length === 0) {
    return (
      <p className="py-6 text-center text-[12.5px]" style={{ color: "var(--text-faint)" }}>
        {streaming
          ? "No browsing yet in this run — searches and pages will be listed here as the agent does them."
          : "This run didn't browse — no searches, no pages read."}
      </p>
    );
  }
  return (
    <div className="mt-3 space-y-3">
      {trail.plannedVisits.length > 0 && (
        <div>
          <p className="mb-1.5 px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em]" style={{ color: "var(--text-faint)" }}>
            Planned pages
          </p>
          <ul className="space-y-1.5">
            {trail.plannedVisits.map((p) => (
              <li key={p.id} className="rounded-xl border px-3 py-2" style={{ borderColor: "var(--border)" }}>
                <p className="text-[13px]" style={{ color: "var(--text)" }}>{p.title}</p>
                {p.url ? (
                  <a href={p.url} target="_blank" rel="noreferrer" className="mt-0.5 block truncate font-mono text-[11.5px] underline" style={{ color: "var(--accent-text)" }}>
                    {p.url}
                  </a>
                ) : (
                  <p className="mt-0.5 text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                    URL shows here once the step runs.
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {trail.visits.length > 0 && (
        <div>
          <p className="mb-1.5 px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em]" style={{ color: "var(--text-faint)" }}>
            Pages read (as text — no live browser)
          </p>
          <ul className="space-y-1.5">
            {trail.visits.map((v, i) => (
              <li key={`${v.url}-${i}`} className="rounded-xl border px-3 py-2" style={{ borderColor: "var(--border)" }}>
                <a href={v.url} target="_blank" rel="noreferrer" className="block truncate font-mono text-[12px] underline" style={{ color: "var(--text)" }}>
                  {v.url}
                </a>
                <p className="mt-0.5 text-[11.5px]" style={{ color: v.status === "read" ? "rgba(74,222,128,0.85)" : v.status === "failed" ? "rgba(248,113,113,0.85)" : "var(--text-faint)" }}>
                  {v.status === "read"
                    ? `Read as text${v.method ? ` via ${v.method}` : ""}${v.chars ? ` · ${v.chars.toLocaleString()} chars` : ""}`
                    : v.status === "failed"
                      ? "Could not be read — the page may need the browser tool"
                      : "Requested…"}
                </p>
              </li>
            ))}
          </ul>
        </div>
      )}

      {trail.searches.length > 0 && (
        <div>
          <p className="mb-1.5 px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em]" style={{ color: "var(--text-faint)" }}>
            Searches run
          </p>
          <ul className="space-y-1.5">
            {trail.searches.map((s, i) => (
              <li key={`${s.query}-${i}`} className="rounded-xl border px-3 py-2" style={{ borderColor: "var(--border)" }}>
                <p className="text-[13px]" style={{ color: "var(--text)" }}>&ldquo;{s.query}&rdquo;</p>
                {s.fetched.length > 0 && (
                  <p className="mt-0.5 text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                    {s.fetched.length} source{s.fetched.length > 1 ? "s" : ""} fetched: {s.fetched.slice(0, 3).join(" · ")}
                    {s.fetched.length > 3 ? "…" : ""}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {trail.plannedSearches.length > 0 && trail.searches.length === 0 && (
        <div>
          <p className="mb-1.5 px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em]" style={{ color: "var(--text-faint)" }}>
            Planned searches
          </p>
          <ul className="space-y-1.5">
            {trail.plannedSearches.map((s) => (
              <li key={s.id} className="rounded-xl border px-3 py-2 text-[13px]" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
                {s.title}
                {s.query && <span className="block font-mono text-[11.5px]" style={{ color: "var(--text-faint)" }}>&ldquo;{s.query}&rdquo;</span>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {sources.length > 0 && (
        <div>
          <p className="mb-1.5 px-1 text-[10.5px] font-semibold uppercase tracking-[0.12em]" style={{ color: "var(--text-faint)" }}>
            Sources this run used
          </p>
          <ul className="space-y-1.5">
            {sources.map((s, i) => (
              <li key={`${s.url}-${i}`} className="rounded-xl border px-3 py-2" style={{ borderColor: "var(--border)" }}>
                <a href={s.url} target="_blank" rel="noreferrer" className="block text-[13px] leading-snug underline" style={{ color: "var(--text)" }}>
                  {s.title || s.url}
                </a>
                {s.snippet && (
                  <p className="mt-0.5 line-clamp-2 text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                    {s.snippet}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
