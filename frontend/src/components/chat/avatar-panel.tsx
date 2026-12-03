"use client";

import { useEffect, useRef, useState } from "react";
import { CREDON_LOOKS } from "@/components/credon-avatar-registry";
import type { CredonLook, CredonState } from "@/components/credon-avatar-registry";
import { CredonAvatar, LOOK_CHANGED_EVENT, loadCredonLook, saveCredonLook } from "@/components/credon-avatar";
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

/** "3s" / "1m 05s" — how long a step took (done steps) or has been
 * running (the active step, ticking live while the job runs). */
function formatStepDuration(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

/**
 * AvatarPanel — what opens when you tap Credon's avatar (Muse-style).
 *
 * - Who Credon is + live status line, with the avatar in its current
 *   look (ten looks in the registry; working scene when Credon is
 *   busy — laptop, typing arms, eyes down at the screen — thought
 *   bubble while thinking, Zzz while the net is off, hops + sparkles
 *   when a job completes). The status line shows the same live stage
 *   as the header — the workspace passes one `status` string, there
 *   is no second copy.
 * - "Look": ONE large preview of the current look plus labelled
 *   switch buttons (a 2-column wrap of buttons for the ten looks —
 *   the list comes from the registry, this panel never hardcodes a
 *   look) — the switch saves and every CredonAvatar on screen
 *   follows. NEVER a row of avatar thumbnails: no grid of previews,
 *   no matter how small. The 4-avatar row at the top of the chat must
 *   never come back.
 * - "Right now": a LIVE timeline of the current run's real stages
 *   (planning → searching → checking sources → thinking → writing →
 *   polishing). Steps stream in as the job runs — the workspace feeds
 *   this panel from the same stage state the SSE stream updates, so a
 *   step appears the moment its stage starts, not after the run
 *   finishes. While a job runs the panel ticks once a second: the
 *   active step shows a live "LIVE" badge and its elapsed time
 *   counting up, completed steps show how long they took, and the
 *   active row scrolls itself into view. When idle the last run's
 *   steps stay under the same status string the header shows
 *   ("Ready" when truly idle, "Waiting for you…" when an agent run
 *   is paused on an approval — never a hardcoded idle line).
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
  avatarState,
  activity,
  timeline,
  onOpenTasks,
}: {
  open: boolean;
  onClose: () => void;
  status: string;
  working: boolean;
  /** The registry state (thinking / working / sleeping / …) resolved
   * by the workspace — drives the avatar's animation. Defaults to
   * working/idle from `working` when the workspace doesn't pass it. */
  avatarState?: CredonState;
  activity: AvatarActivityItem[];
  timeline: ActivityStep[];
  onOpenTasks: () => void;
}) {
  const activeStep = timeline.find((s) => s.state === "active");

  /* Live clock: while a job runs this ticks once a second so the
   * active step's elapsed time counts up visibly — the panel is a
   * live working scene, not a static list of timestamps. The interval
   * only exists while `working` is true, and the panel only mounts
   * while open (ModalShell returns null when closed), so there is no
   * background timer when nobody is watching. */
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!working) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [working]);

  /* Keep the active step in view as new steps stream in. */
  const activeRowRef = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (activeStep) activeRowRef.current?.scrollIntoView({ block: "nearest" });
  }, [activeStep, timeline.length]);


  /* Current look, kept in sync with the stored value — the panel's
   * preview and the header/panel/message avatars all render from this
   * one value, so a switch here (or from a chat look command) updates
   * everywhere at once. */
  const [look, setLook] = useState<CredonLook>("cap");
  useEffect(() => {
    const update = () => setLook(loadCredonLook());
    update();
    window.addEventListener(LOOK_CHANGED_EVENT, update);
    window.addEventListener("storage", update);
    return () => {
      window.removeEventListener(LOOK_CHANGED_EVENT, update);
      window.removeEventListener("storage", update);
    };
  }, []);
  const lookLabel = CREDON_LOOKS.find((l) => l.id === look)?.label ?? "Cap";
  const lookHint = CREDON_LOOKS.find((l) => l.id === look)?.hint ?? "";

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
        <CredonAvatar size={56} state={avatarState ?? (working ? "working" : "idle")} />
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

      {/* Look — ONE large preview of the current look, plus labelled
          switch buttons (2-column wrap for the ten looks from the
          registry). No thumbnails, no grid of previews: the picker
          shows a single avatar at a time. Switching saves immediately
          and every CredonAvatar on screen follows. */}
      <div className="mt-5">
        <SectionLabel>Look</SectionLabel>
        <div className="flex items-center gap-4 rounded-xl border px-3.5 py-3" style={{ borderColor: "var(--border)" }}>
          <CredonAvatar size={72} look={look} />
          <div className="min-w-0 flex-1">
            <p className="text-[13px]" style={{ color: "var(--text)" }}>
              {lookLabel}
            </p>
            <p className="mt-0.5 text-[12px]" style={{ color: "var(--text-faint)" }}>
              {lookHint || "Pick how Credon looks — it changes everywhere."}
            </p>
            <div className="mt-2.5 grid grid-cols-2 gap-2">
              {CREDON_LOOKS.map((l) => (
                <button
                  key={l.id}
                  type="button"
                  onClick={() => saveCredonLook(l.id)}
                  aria-pressed={look === l.id}
                  className="min-h-[44px] rounded-lg border px-3 text-[13px] font-medium transition-colors"
                  style={
                    look === l.id
                      ? { borderColor: "var(--accent)", color: "var(--accent-text)", background: "color-mix(in srgb, var(--accent) 12%, transparent)" }
                      : { borderColor: "var(--border)", color: "var(--text-dim)" }
                  }
                >
                  {l.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>

      <div className="mt-5">
        <SectionLabel>Right now</SectionLabel>
        <div className="space-y-2">
          {/* Stage row: what Credon is doing right now — nothing else.
            The text comes from the same `status` string the header
            shows, and the timeline below comes from the same stage
            state, so the panel can never contradict the header. While
            a job runs a LIVE badge and a ticking "running for Xs"
            counter make it visibly live, not a frozen list. */}
          <div className="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5" style={{ borderColor: "var(--border)" }}>
            <span className="text-[13px]" style={{ color: "var(--text)" }}>
              {working && activeStep ? activeStep.label : status}
            </span>
            {working && (
              <span className="flex shrink-0 items-center gap-1.5 text-[11.5px] font-medium" style={{ color: "var(--accent-text)" }}>
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--accent)]" />
                LIVE
                {activeStep && (
                  <span className="tabular-nums" style={{ color: "var(--text-faint)" }}>
                    {formatStepDuration(now - activeStep.startedAt)}
                  </span>
                )}
              </span>
            )}
          </div>

          {timeline.length > 0 && (
            <ul className="rounded-xl border px-3.5 py-1" style={{ borderColor: "var(--border)" }}>
              {timeline.map((step) => (
                <li
                  key={`${step.id}-${step.startedAt}`}
                  ref={step.state === "active" ? activeRowRef : undefined}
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
                    {step.state === "active"
                      ? ` — ${formatStepDuration(now - step.startedAt)}`
                      : step.endedAt
                        ? ` · ${formatStepDuration(step.endedAt - step.startedAt)}`
                        : ""}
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
