"use client";

import { useEffect, useRef, useState } from "react";
import type { AgentState, ScheduledJob, WorkspaceFile } from "@/lib/api";
import { API } from "@/lib/api";
import { IconCheck, IconChevronDown, IconChevronRight, IconClock, IconFolder, IconList, IconTerminalSquare, IconX } from "./icons";

const KIND_LABEL: Record<string, string> = {
  research: "Research",
  browse: "Browse",
  reason: "Reasoning",
  code: "Code",
};

/* ── Verified step outcomes ─────────────────────────────────────
   The backend emits one marker line per finished step into the
   terminal stream: "◇ step <id> outcome: ok|empty|deferred - <summary>".
   A step counts as done ONLY when its marker says it produced
   verifiable output (sources / a file / run output). A step that ran
   but produced nothing shows as empty, never as a green tick. A step
   the backend deliberately deferred (exam-prep write-files: the PDFs
   are generated from the final answer, after the steps) shows as
   WAITING — a clock, neutral styling, never a red ✗. The PDF step
   later re-emits the marker as ok (files landed) or empty (genuine
   PDF failure); the later marker wins.
   Runs streamed before this change have no markers; those fall back
   to the step status so old history still renders. */
const OUTCOME_RE = /^◇ step (\d+) outcome: (ok|empty|deferred) - (.*)$/;

type StepOutcome = { ok: boolean; deferred: boolean; note: string };

function parseStepOutcomes(terminal: string[]): Map<number, StepOutcome> {
  const outcomes = new Map<number, StepOutcome>();
  for (const line of terminal ?? []) {
    const m = line.match(OUTCOME_RE);
    if (m) outcomes.set(Number(m[1]), { ok: m[2] === "ok", deferred: m[2] === "deferred", note: m[3] });
  }
  return outcomes;
}

type Tab = "plan" | "tools" | "terminal" | "files" | "report";

/* ── file downloads ─────────────────────────────────────────────
   Every file info the agent emits carries `download_url`
   (GET /api/v1/agent/file?user_id&session_id&path=…), served as an
   attachment. The Files tab renders a real Download button from it —
   the file is never only a text preview, and never a bare URL in the
   answer. WorkspaceFile in lib/api.ts does not declare download_url
   yet (patch owed there); read it through this local extension so old
   runs without a URL simply show no button instead of breaking. */
type DownloadableFile = WorkspaceFile & { download_url?: string };

function downloadHref(file: WorkspaceFile): string | null {
  const url = (file as DownloadableFile).download_url;
  return url ? `${API}${url}` : null;
}

/* ── Approval cards (§5.5 rule 5) ───────────────────────────────────
   The executor never runs an ASK tool without a stored approval. When
   it hits one it emits a "tool" event (name approval_required /
   plan_approval / denied / options_request) carrying the approval id;
   workspace.tsx passes tool events through untouched, so this panel
   reads them from agent.toolEvents and renders the card. The full
   exact payload is fetched from GET /api/v1/agent/approvals/{id} —
   the event only carries a short preview. Approving binds to ONE exact
   tool call; after approval the user re-sends the goal and the
   executor consumes the approval. There is no resume callback into
   workspace.tsx yet — that is follow-up work, not a silent auto-run. */
type ApprovalEventData = {
  kind: "approval_required" | "plan_approval" | "denied" | "options_request";
  approval_id?: string;
  tool?: string;
  summary?: string;
  preview?: string;
  question?: string;
  options?: string[];
  reason?: string;
  steps?: { id: number; kind: string; title: string }[];
};

const APPROVAL_EVENT_NAMES = new Set([
  "approval_required",
  "plan_approval",
  "denied",
  "options_request",
]);

function parseApprovalEvents(agent: AgentState): ApprovalEventData[] {
  const out: ApprovalEventData[] = [];
  for (const evt of agent?.toolEvents ?? []) {
    if (!APPROVAL_EVENT_NAMES.has(evt.name)) continue;
    try {
      const parsed = JSON.parse(evt.output || "{}") as ApprovalEventData;
      if (parsed && typeof parsed.kind === "string") out.push(parsed);
    } catch {
      // A truncated/non-JSON event body is not an approval — ignore it.
    }
  }
  // One card per approval id (latest wins); denied/options have no id.
  const byId = new Map<string, ApprovalEventData>();
  const rest: ApprovalEventData[] = [];
  for (const e of out) {
    if (e.approval_id) byId.set(e.approval_id, e);
    else rest.push(e);
  }
  return [...byId.values(), ...rest];
}

function ApprovalCards({ agent }: { agent: AgentState }) {
  const events = parseApprovalEvents(agent);
  const [details, setDetails] = useState<Record<string, Record<string, unknown>>>({});
  const [decisions, setDecisions] = useState<Record<string, { status: string; note?: string }>>({});
  const [editing, setEditing] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [copied, setCopied] = useState<string | null>(null);
  const fetchedRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    for (const e of events) {
      const id = e.approval_id;
      if (!id || fetchedRef.current.has(id)) continue;
      fetchedRef.current.add(id);
      fetch(`${API}/api/v1/agent/approvals/${id}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (d?.approval) setDetails((prev) => ({ ...prev, [id]: d.approval }));
        })
        .catch(() => {});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agent?.toolEvents]);

  if (events.length === 0) return null;

  async function decide(id: string, decision: "approved" | "rejected", editedPayload?: Record<string, unknown>) {
    setBusy((prev) => ({ ...prev, [id]: true }));
    try {
      const res = await fetch(`${API}/api/v1/agent/approvals/${id}/decision`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision, edited_payload: editedPayload ?? undefined }),
      });
      if (res.ok) {
        const d = await res.json().catch(() => null);
        setDecisions((prev) => ({ ...prev, [id]: { status: decision } }));
        if (d?.approval) setDetails((prev) => ({ ...prev, [id]: d.approval }));
      } else {
        const d = await res.json().catch(() => null);
        setDecisions((prev) => ({ ...prev, [id]: { status: "error", note: String(d?.detail || res.status) } }));
      }
    } catch {
      setDecisions((prev) => ({ ...prev, [id]: { status: "error", note: "Could not reach the Credon engine" } }));
    }
    setBusy((prev) => ({ ...prev, [id]: false }));
  }

  function copyOption(text: string) {
    if (typeof navigator !== "undefined" && navigator.clipboard) {
      navigator.clipboard.writeText(text).catch(() => {});
    }
    setCopied(text);
    window.setTimeout(() => setCopied((c) => (c === text ? null : c)), 2000);
  }

  return (
    <div className="space-y-2.5 border-b px-4 py-3" style={{ borderColor: "var(--border)" }}>
      {events.map((e, i) => {
        const key = e.approval_id ?? `${e.kind}-${i}`;
        const detail = (e.approval_id ? details[e.approval_id] : undefined) ?? {};
        const payload = (detail.payload ?? {}) as Record<string, unknown>;
        const status = (detail.status as string | undefined) ?? "pending";
        const local = decisions[key] ?? (e.approval_id ? decisions[e.approval_id] : undefined);
        const decided = local?.status ?? (status !== "pending" ? status : undefined);
        const isBusy = e.approval_id ? !!busy[e.approval_id] : false;
        const editText = e.approval_id ? editing[e.approval_id] : undefined;
        const isEditing = editText !== undefined;

        if (e.kind === "denied") {
          return (
            <div key={key} className="rounded-xl border p-3" style={{ borderColor: "rgba(248,113,113,0.4)", background: "rgba(248,113,113,0.08)" }}>
              <p className="text-[13px] font-semibold" style={{ color: "rgba(248,113,113,0.95)" }}>
                Credon won&apos;t do that
              </p>
              <p className="mt-1 text-[12.5px] leading-snug" style={{ color: "var(--text-dim)" }}>
                {e.reason ?? "This action is denied by default."}
              </p>
            </div>
          );
        }

        if (e.kind === "options_request") {
          return (
            <div key={key} className="rounded-xl border p-3" style={{ borderColor: "var(--border)", background: "var(--surface-2)" }}>
              <p className="text-[13px] font-semibold" style={{ color: "var(--text)" }}>
                {e.question ?? "Credon needs one detail before starting"}
              </p>
              {(e.options ?? []).length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {(e.options ?? []).map((opt) => (
                    <button
                      key={opt}
                      onClick={() => copyOption(opt)}
                      className="rounded-full border px-2.5 py-1 text-[12px]"
                      style={{ borderColor: "var(--border-strong)", color: "var(--text-dim)" }}
                    >
                      {copied === opt ? "Copied — paste it in the chat" : opt}
                    </button>
                  ))}
                </div>
              )}
              <p className="mt-2 text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                Tap an option to copy it, then paste it in the chat. Credon asked once, before doing any work.
              </p>
            </div>
          );
        }

        const isPlan = e.kind === "plan_approval";
        const isRunCode = e.tool === "run_code";
        const title = isPlan
          ? "Approve this plan?"
          : isRunCode
            ? "Run this code?"
            : e.tool === "send" || e.tool === "share"
              ? `Send this${payload.recipient ? ` to ${String(payload.recipient)}` : ""}?`
              : "Approval needed";
        const exactText = isRunCode
          ? String(payload.code ?? e.preview ?? "")
          : String(payload.text ?? "");
        const shownText = isEditing
          ? editText!
          : isRunCode
            ? (exactText || e.preview || "").slice(0, 2000)
            : exactText;
        const approveLabel = isPlan ? "Approve plan" : isRunCode ? "Run preview" : "Send as shown";

        return (
          <div key={key} className="rounded-xl border p-3" style={{ borderColor: "rgba(224,129,88,0.5)", background: "var(--surface-2)" }}>
            <p className="text-[13px] font-semibold" style={{ color: "var(--text)" }}>
              {title}
            </p>
            {e.summary && !isPlan && !isRunCode && (
              <p className="mt-0.5 text-[12px]" style={{ color: "var(--text-faint)" }}>{e.summary}</p>
            )}
            {isPlan && (e.steps ?? []).length > 0 && (
              <ol className="mt-2 space-y-1">
                {(e.steps ?? []).map((s) => (
                  <li key={s.id} className="flex gap-2 text-[12.5px]" style={{ color: "var(--text-dim)" }}>
                    <span className="font-mono" style={{ color: "var(--text-faint)" }}>{s.id}.</span>
                    <span>{s.title}</span>
                  </li>
                ))}
              </ol>
            )}
            {!isPlan && shownText && (
              isEditing ? (
                <textarea
                  value={editText}
                  onChange={(ev) => e.approval_id && setEditing((prev) => ({ ...prev, [e.approval_id!]: ev.target.value }))}
                  rows={isRunCode ? 8 : 4}
                  className="mt-2 w-full rounded-lg border px-2.5 py-2 font-mono text-[12px] outline-none"
                  style={{ borderColor: "var(--border-strong)", background: "var(--surface)", color: "var(--text)" }}
                />
              ) : (
                <pre className="mt-2 max-h-48 overflow-auto rounded-lg border px-2.5 py-2 font-mono text-[12px] whitespace-pre-wrap" style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text-dim)" }}>
                  {shownText}
                </pre>
              )
            )}
            {isRunCode && !isEditing && (
              <p className="mt-1.5 text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                Preview only — the code runs sandboxed, with no shell or network access.
              </p>
            )}
            {decided ? (
              <p className="mt-2.5 text-[12.5px] font-medium" style={{ color: decided === "approved" ? "rgba(74,222,128,0.9)" : decided === "rejected" ? "rgba(248,113,113,0.9)" : "var(--text-dim)" }}>
                {decided === "approved"
                  ? "Approved — send the goal again and Credon will run it."
                  : decided === "rejected"
                    ? "Cancelled — nothing was sent or run."
                    : decided === "expired"
                      ? "This approval expired — send the goal again to ask for a fresh one."
                      : `Approval ${decided}${local?.note ? `: ${local.note}` : ""}.`}
              </p>
            ) : (
              <div className="mt-2.5 flex flex-wrap gap-2">
                {isEditing ? (
                  <>
                    <button
                      disabled={isBusy || !e.approval_id}
                      onClick={() => {
                        const edited = isRunCode
                          ? { ...(payload as Record<string, unknown>), code: editText }
                          : { ...(payload as Record<string, unknown>), text: editText };
                        e.approval_id && decide(e.approval_id, "approved", edited);
                      }}
                      className="h-9 rounded-xl px-3.5 text-[13px] font-medium text-white disabled:opacity-40"
                      style={{ background: "var(--accent)" }}
                    >
                      {isBusy ? "Saving…" : isPlan ? "Approve plan" : isRunCode ? "Run edited code" : "Send edited"}
                    </button>
                    <button
                      onClick={() => e.approval_id && setEditing((prev) => {
                        const next = { ...prev };
                        delete next[e.approval_id!];
                        return next;
                      })}
                      className="h-9 rounded-xl border px-3.5 text-[13px]"
                      style={{ borderColor: "var(--border-strong)", color: "var(--text-dim)" }}
                    >
                      Discard edit
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      disabled={isBusy || !e.approval_id}
                      onClick={() => e.approval_id && decide(e.approval_id, "approved")}
                      className="h-9 rounded-xl px-3.5 text-[13px] font-medium text-white disabled:opacity-40"
                      style={{ background: "var(--accent)" }}
                    >
                      {isBusy ? "Working…" : approveLabel}
                    </button>
                    {!isPlan && (
                      <button
                        disabled={!e.approval_id}
                        onClick={() => e.approval_id && setEditing((prev) => ({ ...prev, [e.approval_id!]: shownText }))}
                        className="h-9 rounded-xl border px-3.5 text-[13px]"
                        style={{ borderColor: "var(--border-strong)", color: "var(--text-dim)" }}
                      >
                        Edit
                      </button>
                    )}
                    <button
                      disabled={isBusy || !e.approval_id}
                      onClick={() => e.approval_id && decide(e.approval_id, "rejected")}
                      className="h-9 rounded-xl border px-3.5 text-[13px] disabled:opacity-40"
                      style={{ borderColor: "var(--border-strong)", color: "var(--text-dim)" }}
                    >
                      Cancel
                    </button>
                  </>
                )}
              </div>
            )}
            {local?.status === "error" && (
              <p className="mt-2 text-[12px]" style={{ color: "rgba(248,113,113,0.9)" }}>
                Could not save that decision{local.note ? `: ${local.note}` : ""} — try again.
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function AgentPanel({
  agent,
  streaming,
  files = [],
  reportText = "",
  onSchedule,
}: {
  agent: AgentState;
  streaming: boolean;
  files?: WorkspaceFile[];
  reportText?: string;
  onSchedule?: () => void;
}) {
  const [open, setOpen] = useState(true);
  const [tab, setTab] = useState<Tab>("plan");
  const termRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (tab === "terminal") termRef.current?.scrollTo({ top: termRef.current.scrollHeight });
  }, [agent?.activeTerminal?.length, tab]);

  useEffect(() => {
    if (files.length > 0 && tab === "plan" && !streaming) setTab("files");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [files.length]);

  useEffect(() => {
    if (reportText && !streaming) setTab("report");
  }, [reportText, streaming]);

  if (!agent) return null;

  const outcomes = parseStepOutcomes(agent.activeTerminal ?? []);
  // The counter counts only steps the backend verified as productive.
  // With no markers (old runs) it falls back to the step status.
  const doneCount =
    outcomes.size > 0
      ? agent.steps.filter((s) => outcomes.get(s.id)?.ok).length
      : agent.steps.filter((s) => s.status === "done").length;
  const running = agent.steps.some((s) => s.status === "running");
  const terminal = agent.activeTerminal ?? [];

  const tabs: { id: Tab; label: string; icon: React.ReactNode; badge?: number }[] = [
    { id: "plan", label: "Plan", icon: <IconList size={13} />, badge: agent.steps.length },
    { id: "tools", label: "Tools", icon: <IconTerminalSquare size={13} />, badge: agent.toolEvents?.length },
    { id: "terminal", label: "Terminal", icon: <IconTerminalSquare size={13} /> },
    { id: "files", label: "Files", icon: <IconFolder size={13} />, badge: files.length },
    { id: "report", label: "Report", icon: <IconCheck size={13} /> },
  ];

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
            {doneCount}/{agent.steps.length}
          </span>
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
          {/* approval / denial / clarification cards (§5) */}
          <ApprovalCards agent={agent} />

          {/* tab bar */}
          <div className="flex gap-1 border-t px-3 pt-2" style={{ borderColor: "var(--border)" }}>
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

          <div className="border-t p-4" style={{ borderColor: "var(--border)" }}>
            {tab === "plan" && (
              <div className="space-y-0.5">
                {agent.steps.map((step, i) => {
                  const outcome = outcomes.get(step.id);
                  const verifiedDone = outcome?.ok === true;
                  // Deferred is neither done nor empty: the step is waiting
                  // on a later stage by design. It must never render red.
                  const isDeferred = outcome?.deferred === true;
                  const verifiedEmpty = outcome?.ok === false && !isDeferred;
                  // With an outcome marker, the marker decides: a step the
                  // backend reported as empty never shows a green tick.
                  const showDone = outcome ? verifiedDone : step.status === "done";
                  return (
                    <div key={step.id} className="anim-fade-up flex items-start gap-3 rounded-lg px-2 py-1.5" style={{ animationDelay: `${i * 0.05}s` }}>
                      <span
                        className={`mt-[1px] flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full text-[10px] ${
                          showDone
                            ? "text-emerald-400"
                            : verifiedEmpty
                              ? "text-red-400"
                              : isDeferred
                                ? ""
                                : step.status === "running"
                                  ? "pulse-dot text-[var(--accent-text)]"
                                  : ""
                        }`}
                        style={{
                          background: showDone ? "rgba(74,222,128,0.15)" : verifiedEmpty ? "rgba(248,113,113,0.15)" : isDeferred ? "var(--surface-2)" : step.status === "running" ? "var(--accent-soft)" : "transparent",
                          border: step.status === "pending" && !verifiedEmpty && !isDeferred ? "1px solid var(--border-strong)" : "none",
                          color: isDeferred ? "var(--text-dim)" : undefined,
                        }}
                      >
                        {showDone ? "✓" : verifiedEmpty ? "✕" : isDeferred ? <IconClock size={11} /> : step.status === "running" ? "•" : ""}
                      </span>
                      <div className="min-w-0">
                        <p className="text-[13.5px] leading-snug" style={{ color: step.status === "pending" ? "var(--text-faint)" : "var(--text)" }}>
                          {step.title}
                        </p>
                        {step.status !== "pending" && (
                          <p className="font-mono text-[10.5px] uppercase tracking-wider" style={{ color: "var(--text-faint)" }}>
                            {KIND_LABEL[step.kind] ?? step.kind}
                            {step.status === "running" && !outcome && <span className="shimmer-text"> · in progress…</span>}
                            {isDeferred && <span> · waiting</span>}
                          </p>
                        )}
                        {outcome && (
                          <p className="mt-0.5 text-[11.5px] leading-snug" style={{ color: verifiedEmpty ? "rgba(248,113,113,0.85)" : "var(--text-faint)" }}>
                            {isDeferred ? `Waiting — ${outcome.note}` : verifiedEmpty ? `Empty — ${outcome.note}` : outcome.note}
                          </p>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {tab === "tools" && (
              <div className="space-y-3">
                <div className="rounded-xl border p-3" style={{ borderColor: "var(--border)", background: "var(--surface-2)" }}>
                  <p className="text-[12px] font-semibold" style={{ color: "var(--text)" }}>Server-authorized capabilities</p>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {Object.entries(agent.capabilities || {}).map(([name, enabled]) => (
                      <span key={name} className="rounded-full px-2 py-0.5 font-mono text-[10.5px]" style={{ background: enabled ? "rgba(74,222,128,0.14)" : "rgba(248,113,113,0.10)", color: enabled ? "rgba(74,222,128,0.9)" : "rgba(248,113,113,0.8)" }}>
                        {enabled ? "✓" : "×"} {name}
                      </span>
                    ))}
                  </div>
                  {!agent.unsafeEnabled && <p className="mt-2 text-[11.5px]" style={{ color: "var(--text-faint)" }}>Unsafe operations remain disabled until the authenticated owner enables them server-side.</p>}
                </div>
                {(agent.toolEvents || []).length === 0 ? (
                  <p className="py-6 text-center text-[12.5px]" style={{ color: "var(--text-faint)" }}>
                    {streaming ? "Tool calls will appear here as the agent runs." : "No tools were used in this run — nothing was produced here."}
                  </p>
                ) : (agent.toolEvents || []).map((evt, i) => (
                  <div key={`${evt.name}-${i}`} className="rounded-xl border p-3" style={{ borderColor: "var(--border)" }}>
                    <div className="flex items-center justify-between gap-3">
                      <span className="font-mono text-[12px]" style={{ color: "var(--text)" }}>{evt.name}</span>
                      <span className="rounded-full px-2 py-0.5 font-mono text-[10px]" style={{ background: "var(--surface-2)", color: evt.status === "ok" ? "rgba(74,222,128,0.9)" : "rgba(248,113,113,0.85)" }}>{evt.status}</span>
                    </div>
                    {evt.output && <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap font-mono text-[11px]" style={{ color: "var(--text-dim)" }}>{evt.output}</pre>}
                    {!!evt.files_changed?.length && <p className="mt-2 font-mono text-[10.5px]" style={{ color: "var(--text-faint)" }}>changed: {evt.files_changed.join(", ")}</p>}
                  </div>
                ))}
              </div>
            )}

            {tab === "terminal" && (
              <div className="overflow-hidden rounded-xl border" style={{ borderColor: "var(--border)", background: "#0a0a0c" }}>
                <div className="flex items-center justify-between border-b px-3 py-2" style={{ borderColor: "var(--border)" }}>
                  <span className="font-mono text-[10.5px] tracking-wide text-white/35">credon-agent · sandbox</span>
                  <span className="font-mono text-[10px]" style={{ color: streaming ? "rgba(74,222,128,0.8)" : "rgba(255,255,255,0.25)" }}>
                    {streaming ? "● live" : "idle"}
                  </span>
                </div>
                <div ref={termRef} className="max-h-64 min-h-[120px] overflow-y-auto p-3">
                  {terminal.length === 0 && (
                    <div className="term-line" style={{ color: "rgba(255,255,255,0.25)" }}>
                      {streaming ? "waiting for steps…" : "No terminal output was produced in this run."}
                    </div>
                  )}
                  {terminal.map((line, i) => (
                    <div
                      key={i}
                      className="term-line"
                      style={{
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
            )}

            {tab === "files" && (
              <div className="space-y-1.5">
                {agent.filesChanged?.length ? (
                  <div className="rounded-xl border p-3 font-mono text-[11px]" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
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
                        <span className="min-w-0 flex-1 truncate font-mono text-[12.5px]" style={{ color: "var(--text)" }}>
                          {file.path}
                        </span>
                        <span className="font-mono text-[10.5px]" style={{ color: "var(--text-faint)" }}>
                          {file.size > 1024 ? `${(file.size / 1024).toFixed(1)}kb` : `${file.size}b`}
                        </span>
                        {href && (
                          <a
                            href={href}
                            download={file.path.split("/").pop()}
                            className="shrink-0 rounded-lg px-2.5 py-1 text-[11.5px] font-medium text-white"
                            style={{ background: "var(--accent)" }}
                          >
                            Download
                          </a>
                        )}
                      </div>
                      <details className="group">
                        <summary className="cursor-pointer px-3.5 pb-2 text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                          Preview
                        </summary>
                        <pre className="max-h-48 overflow-auto border-t px-3.5 py-2.5 font-mono text-[11.5px] leading-relaxed whitespace-pre-wrap" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
                          {file.preview}
                        </pre>
                      </details>
                    </div>
                  );
                })}
              </div>
            )}

            {tab === "report" && (
              <div className="max-h-64 overflow-y-auto rounded-xl border p-3.5 text-[13px] leading-relaxed whitespace-pre-wrap" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
                {reportText
                  ? `${reportText.slice(0, 2400)}${reportText.length > 2400 ? "\n…" : ""}`
                  : streaming
                    ? "The final report will appear here when the run completes."
                    : "No report was produced in this run."}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

/* ── schedule dialog ── */
export function ScheduleDialog({
  open,
  onClose,
  goal,
  userId,
  onNotify,
}: {
  open: boolean;
  onClose: () => void;
  goal: string;
  userId: string;
  onNotify: (msg: string) => void;
}) {
  const [when, setWhen] = useState("");
  const [repeat, setRepeat] = useState<"once" | "daily">("once");
  const [jobs, setJobs] = useState<ScheduledJob[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open || !userId) return;
    const base = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
    fetch(`${base}/api/v1/schedule/${userId}`)
      .then((r) => r.json())
      .then((d) => setJobs(d.jobs || []))
      .catch(() => {});
  }, [open, userId]);

  if (!open) return null;

  async function schedule() {
    if (!when || !goal.trim()) return;
    setBusy(true);
    const base = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
    try {
      const res = await fetch(`${base}/api/v1/schedule`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId, goal, run_at: new Date(when).toISOString(), repeat }),
      });
      if (res.ok) {
        onNotify("Scheduled — Credon will run it and notify you");
        setWhen("");
        const d = await fetch(`${base}/api/v1/schedule/${userId}`).then((r) => r.json());
        setJobs(d.jobs || []);
      }
    } catch {
      onNotify("Could not reach the Credon engine to schedule");
    }
    setBusy(false);
  }

  return (
    <div className="fixed inset-0 z-[70] flex items-end justify-center sm:items-center sm:p-6">
      <div className="anim-fade-in absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <div
        className="modal-content anim-scale-in relative w-full overflow-hidden rounded-t-2xl border shadow-2xl sm:max-w-md sm:rounded-2xl"
        style={{ borderColor: "var(--border-strong)", background: "var(--surface)", boxShadow: "var(--shadow-pop)" }}
      >
        <header className="flex items-start justify-between border-b px-5 py-4" style={{ borderColor: "var(--border)" }}>
          <div>
            <h2 className="text-[15.5px] font-semibold tracking-tight">Schedule this goal</h2>
            <p className="mt-0.5 text-[12.5px]" style={{ color: "var(--text-dim)" }}>
              Credon runs it in the background and notifies you
            </p>
          </div>
          <button onClick={onClose} aria-label="Close" className="flex h-8 w-8 items-center justify-center rounded-lg hover:bg-white/[0.05]" style={{ color: "var(--text-dim)" }}>
            <IconX size={16} />
          </button>
        </header>
        <div className="space-y-3.5 p-5">
          <div className="rounded-xl border px-3.5 py-2.5 text-[13px]" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
            {goal.slice(0, 140)}
          </div>
          <label className="block">
            <span className="mb-1.5 block text-[12px] font-medium" style={{ color: "var(--text-dim)" }}>
              Run at
            </span>
            <input
              type="datetime-local"
              value={when}
              onChange={(e) => setWhen(e.target.value)}
              className="h-11 w-full rounded-xl border px-3.5 text-[14px] outline-none"
              style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
            />
          </label>
          <div className="flex gap-2">
            {(["once", "daily"] as const).map((r) => (
              <button
                key={r}
                onClick={() => setRepeat(r)}
                className="flex-1 rounded-xl border px-3 py-2 text-[13px] capitalize transition-all"
                style={{
                  borderColor: repeat === r ? "rgba(224,129,88,0.55)" : "var(--border)",
                  background: repeat === r ? "var(--accent-softer)" : "transparent",
                  color: repeat === r ? "var(--accent-text)" : "var(--text-dim)",
                }}
              >
                {r}
              </button>
            ))}
          </div>
          <button
            onClick={schedule}
            disabled={busy || !when}
            className="h-11 w-full rounded-xl text-[14px] font-medium text-white transition-transform hover:-translate-y-px disabled:opacity-40"
            style={{ background: "var(--accent)" }}
          >
            {busy ? "Scheduling…" : "Schedule"}
          </button>

          {jobs.length > 0 && (
            <div className="border-t pt-3" style={{ borderColor: "var(--border)" }}>
              <p className="mb-2 text-[10.5px] font-semibold uppercase tracking-[0.12em]" style={{ color: "var(--text-faint)" }}>
                Upcoming
              </p>
              <ul className="space-y-1.5">
                {jobs.filter((j) => j.status === "pending").slice(-4).map((job) => (
                  <li key={job.id} className="flex items-center gap-2.5 rounded-lg border px-3 py-2 text-[12.5px]" style={{ borderColor: "var(--border)" }}>
                    <IconClock size={13} style={{ color: "var(--accent-text)" }} />
                    <span className="min-w-0 flex-1 truncate" style={{ color: "var(--text-dim)" }}>{job.goal}</span>
                    <span className="font-mono text-[10.5px]" style={{ color: "var(--text-faint)" }}>
                      {new Date(job.run_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}
                    </span>
                    <button
                      onClick={async () => {
                        const base = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";
                        await fetch(`${base}/api/v1/schedule/${job.id}`, { method: "DELETE" });
                        setJobs((prev) => prev.filter((j) => j.id !== job.id));
                      }}
                      aria-label="Cancel job"
                      style={{ color: "var(--text-faint)" }}
                    >
                      <IconX size={12} />
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p className="text-[11.5px]" style={{ color: "var(--text-faint)" }}>
            Needs the Credon engine (backend) running — it executes due jobs on health checks.
          </p>
        </div>
      </div>
    </div>
  );
}
