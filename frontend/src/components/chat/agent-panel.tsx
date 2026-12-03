"use client";

import { useEffect, useRef, useState } from "react";
import type { AgentState, ScheduledJob, Source, WorkspaceFile } from "@/lib/api";
import { API } from "@/lib/api";
import { IconClock, IconX } from "./icons";
import { AgentWorkspace } from "./agent-workspace";

export { AgentWorkspace } from "./agent-workspace";

/* ── AgentPanel is now a thin host ───────────────────────────────
   The workspace itself lives in agent-workspace.tsx (Plan / Terminal
   / Browser / Files panes, driven by useAgentWorkspace). This file
   keeps the two pieces that belong to the panel chrome and must keep
   working at the existing mount point (message.tsx renders
   <AgentPanel agent streaming files /> for every agent message):
   the §5 approval / denial / clarification cards, and the schedule
   dialog. Nothing about the agent run flow changes. */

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
    <div className="anim-scale-in mb-3 space-y-2.5 overflow-hidden rounded-2xl border px-4 py-3" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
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
  sources = [],
  onSchedule,
}: {
  agent: AgentState;
  streaming: boolean;
  files?: WorkspaceFile[];
  reportText?: string;
  /** Sources from the run's `done` event — feeds the Browser pane's
   * "Sources this run used" list. Optional: without it the pane still
   * shows the real search/page trail from the terminal lines. Pass
   * message.sources at the mount point to enable it. */
  sources?: Source[];
  onSchedule?: () => void;
}) {
  if (!agent) return null;
  return (
    <>
      {/* Approval cards sit above the workspace so an ASK is never
        buried under a tab. They render only when the run emitted a
        tool event for one. */}
      <ApprovalCards agent={agent} />
      <AgentWorkspace
        agent={agent}
        streaming={streaming}
        files={files}
        sources={sources}
        reportText={reportText}
        onSchedule={onSchedule}
      />
    </>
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
