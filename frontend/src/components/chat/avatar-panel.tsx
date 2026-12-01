"use client";

import { CredonAvatar } from "@/components/credon-avatar";
import { ModalShell, SectionLabel } from "@/components/modals/shell";

export type AvatarActivityItem = {
  label: string;
  detail?: string;
};

/**
 * One real step of a run, recorded by the workspace when the run's
 * `stage` actually changed. Only stages that really happened are ever
 * in this list — nothing is invented, and no future step is pre-listed.
 */
export type ActivityStep = {
  /** Stage id, e.g. "searching" — also the React key base. */
  id: string;
  label: string;
  state: "done" | "active" | "waiting";
  /** When this step started (Date.now()). */
  startedAt: number;
  /** When this step finished, if it has. */
  endedAt?: number;
};

function formatStepTime(ts: number): string {
  return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

/**
 * AvatarPanel — what opens when you tap Credon's avatar (Muse-style).
 *
 * - Who Credon is + live status line, with the avatar in its one look
 *   (the cap; working scene when Credon is busy). The status line shows
 *   the same live stage as the header — the workspace passes one
 *   `status` string, there is no second copy.
 * - "Right now": a live timeline of the current run's real stages
 *   (planning → searching → checking sources → thinking → writing →
 *   polishing), each with the time it started; completed steps stay
 *   visible with their times, and when idle the last run's steps stay
 *   under "Idle — ready when you are".
 * - "This session": what Credon actually did in this chat (questions
 *   asked, answers given, files made by Agent mode). It renders
 *   synchronously from state the workspace already has — no async gate
 *   — so the panel always has content; a fresh chat shows "Nothing yet"
 *   plus the session facts, never a blank sheet.
 * - No engine diagnostics anywhere in this panel: no provider names, no
 *   key/balance wording, no "engine limited" row. Engine state lives on
 *   /status only. This panel is about what Credon is doing for the user.
 * - A shortcut to scheduled tasks.
 *
 * Bottom-sheet on phones, centred card on desktop (via ModalShell).
 * ModalShell returns null when closed, so nothing in this panel mounts
 * — or paints — while the user is just chatting.
 */
export function AvatarPanel({
  open,
  onClose,
  status,
  working,
  activity,
  timeline,
  onOpenTasks,
}: {
  open: boolean;
  onClose: () => void;
  status: string;
  working: boolean;
  activity: AvatarActivityItem[];
  timeline: ActivityStep[];
  onOpenTasks: () => void;
}) {
  const activeStep = timeline.find((s) => s.state === "active");

  /* The sheet's backdrop lives in the shared ModalShell (bg-black/60 +
   * blur), which is too thin to hide the bright orange header avatar
   * behind it — it showed through as a blurred orange blob at the top
   * of the sheet. ModalShell is shared, so this panel adds its own
   * extra dimming layer underneath it (combined ~78% black) instead. */
  return (
    <>
      {open && <div className="fixed inset-0 z-[65] bg-black/45" aria-hidden="true" onClick={onClose} />}
    <ModalShell open={open} onClose={onClose} title="Credon" subtitle="One model — real answers, checked against live sources">
      <div className="flex items-center gap-3.5">
        <CredonAvatar size={56} working={working} />
        <div className="min-w-0">
          <p className="text-[15px] font-semibold tracking-tight" style={{ color: "var(--text)" }}>
            Credon
          </p>
          <p className="mt-0.5 flex items-center gap-1.5 text-[12.5px]" style={{ color: working ? "var(--accent-text)" : "var(--text-dim)" }}>
            <span
              className={`h-1.5 w-1.5 shrink-0 rounded-full ${working ? "animate-pulse bg-[var(--accent)]" : "bg-emerald-400"}`}
            />
            {status}
          </p>
          <p className="mt-1 text-[12px] leading-relaxed" style={{ color: "var(--text-faint)" }}>
            Give Credon a job — exam prep, research, or a small tool — and it hands back finished work.
          </p>
        </div>
      </div>

      <div className="mt-5">
        <SectionLabel>Right now</SectionLabel>
        <div className="space-y-2">
          {/* Stage row: what Credon is doing right now — nothing else.
            The text comes from the same `status` string the header
            shows, and the timeline below comes from the same stage
            state, so the panel can never contradict the header. */}
          <div className="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5" style={{ borderColor: "var(--border)" }}>
            <span className="text-[13px]" style={{ color: "var(--text)" }}>
              {working && activeStep ? activeStep.label : working ? status : "Idle — ready when you are"}
            </span>
          </div>

          {timeline.length > 0 && (
            <ul className="rounded-xl border px-3.5 py-1" style={{ borderColor: "var(--border)" }}>
              {timeline.map((step) => (
                <li
                  key={`${step.id}-${step.startedAt}`}
                  className="flex items-center justify-between gap-3 border-b py-2 last:border-b-0"
                  style={{ borderColor: "var(--border)" }}
                >
                  <span className="flex min-w-0 items-center gap-2 text-[13px]" style={{ color: step.state === "active" ? "var(--text)" : "var(--text-dim)" }}>
                    {step.state === "done" ? (
                      <span className="shrink-0 text-[12px]" style={{ color: "rgba(74,222,128,0.9)" }}>✓</span>
                    ) : (
                      <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-[var(--accent)]" />
                    )}
                    <span className="truncate">{step.label}</span>
                  </span>
                  <span className="shrink-0 text-[11.5px] tabular-nums" style={{ color: "var(--text-faint)" }}>
                    {formatStepTime(step.startedAt)}
                    {step.state === "active" ? " — now" : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <div className="mt-5">
        <SectionLabel>This session</SectionLabel>
        {activity.length === 0 ? (
          <p className="rounded-xl border px-3.5 py-2.5 text-[13px]" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
            Nothing yet — send Credon a message and it will show up here.
          </p>
        ) : (
          <ul className="space-y-2">
            {activity.map((item, i) => (
              <li
                key={`${item.label}-${i}`}
                className="flex items-start justify-between gap-3 rounded-xl border px-3.5 py-2.5"
                style={{ borderColor: "var(--border)" }}
              >
                <span className="text-[13px]" style={{ color: "var(--text)" }}>
                  {item.label}
                </span>
                {item.detail && (
                  <span className="shrink-0 text-right text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                    {item.detail}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      <button
        type="button"
        onClick={onOpenTasks}
        className="mt-5 flex w-full items-center justify-between rounded-xl border px-3.5 py-3 text-left transition-colors hover:bg-white/[0.02]"
        style={{ borderColor: "var(--border)" }}
      >
        <span>
          <span className="block text-[13.5px] font-medium" style={{ color: "var(--text)" }}>
            Scheduled tasks
          </span>
          <span className="mt-0.5 block text-[12px]" style={{ color: "var(--text-dim)" }}>
            See what Credon has lined up for you
          </span>
        </span>
        <span style={{ color: "var(--text-faint)" }}>→</span>
      </button>
    </ModalShell>
    </>
  );
}
