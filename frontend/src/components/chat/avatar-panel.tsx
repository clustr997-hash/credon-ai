"use client";

import { useEffect, useRef, useState } from "react";
import { CREDON_LOOKS, CredonAvatar, type CredonLook } from "@/components/credon-avatar";
import { ModalShell, SectionLabel } from "@/components/modals/shell";
import { getProviderStatus, type ProviderStatusEntry } from "@/lib/api";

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

const PROVIDER_DISPLAY_NAMES: Record<string, string> = {
  deepseek: "DeepSeek",
  groq: "Groq",
  gemini: "Gemini",
  openrouter: "OpenRouter",
  cerebras: "Cerebras",
};

/**
 * One plain-language line built from the real provider errors, e.g.
 * "DeepSeek is out of balance and the Groq key isn't working".
 * Providers with no key are skipped here — if every provider is
 * unconfigured, the line says so instead.
 */
function providerFailureLine(providers: ProviderStatusEntry[]): string {
  const bits: string[] = [];
  for (const p of providers) {
    if (p.ok) continue;
    const name = PROVIDER_DISPLAY_NAMES[p.name] ?? p.name;
    if (/insufficient balance/i.test(p.error)) bits.push(`${name} is out of balance`);
    else if (/401|unauthorized|auth/i.test(p.error)) bits.push(`the ${name} key isn't working`);
    else if (p.error === "missing_api_key") continue;
    else if (p.error) bits.push(`${name} can't generate right now`);
  }
  if (bits.length) return bits.join(" and ");
  return "No model key is set up yet";
}

type EngineState =
  | { kind: "loading" }
  | { kind: "ok" }
  | { kind: "down"; reason: string }
  | { kind: "unreachable" };

function formatStepTime(ts: number): string {
  return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

/**
 * AvatarPanel — what opens when you tap Credon's avatar (Muse-style).
 *
 * - Who Credon is + live status line, with the avatar in its current look
 *   (working scene when Credon is busy).
 * - "Right now": a live timeline of the current run's real stages
 *   (planning → searching → checking sources → thinking → writing →
 *   polishing), each with the time it started; completed steps stay
 *   visible with their times, and when idle the last run's steps stay
 *   under "Idle — ready when you are". Plus an honest engine status on
 *   its own line — never next to the stage line, so the two can't
 *   contradict: green "Engine online — can answer now" ONLY when a
 *   model provider can actually generate (checked live when the panel
 *   opens); otherwise the real reason and what fixes it. Never a stale
 *   green dot. A check that gets no answer in ~5s becomes a tappable
 *   "Couldn't reach engine — tap to retry" instead of spinning forever.
 * - "This session": what Credon actually did in this chat (answers given,
 *   files made by Agent mode).
 * - "Change Credon's look": 4 built-in looks, tap to apply — saved, and
 *   the new look shows up everywhere, including the working scene.
 * - A shortcut to scheduled tasks.
 *
 * Bottom-sheet on phones, centred card on desktop (via ModalShell).
 */
export function AvatarPanel({
  open,
  onClose,
  look,
  onSelectLook,
  status,
  working,
  activity,
  timeline,
  onOpenTasks,
}: {
  open: boolean;
  onClose: () => void;
  look: CredonLook;
  onSelectLook: (look: CredonLook) => void;
  status: string;
  working: boolean;
  activity: AvatarActivityItem[];
  timeline: ActivityStep[];
  onOpenTasks: () => void;
}) {
  /* Honest engine status: one live /health/providers check each time
   * the panel opens (the helper caches for 5 min and never polls).
   * Starts at "loading" on every open — never a stale green dot from
   * a previous session.
   * The engine state is its OWN line, separate from the stage line, so
   * it can never contradict it: "Idle" in the stage row and
   * "Checking engine…" in the engine row are two different facts.
   * Render's free tier cold-starts in 30–60s, so a check can hang far
   * longer than the panel is open: after ~5s of no answer the line
   * becomes "Couldn't reach engine — tap to retry" instead of spinning
   * forever. A late answer still updates the line (the check keeps
   * running in the background); tapping retry starts a fresh check.
   * Unreachable results are never cached by the helper, so retry
   * re-probes for real. */
  const [engine, setEngine] = useState<EngineState>({ kind: "loading" });
  const checkRunRef = useRef(0);

  function runEngineCheck() {
    const run = ++checkRunRef.current;
    setEngine({ kind: "loading" });
    const timer = setTimeout(() => {
      if (checkRunRef.current === run) setEngine({ kind: "unreachable" });
    }, 5000);
    void getProviderStatus().then((result) => {
      clearTimeout(timer);
      if (checkRunRef.current !== run) return;
      if (!result.reachable) setEngine({ kind: "unreachable" });
      else if (result.canGenerate) setEngine({ kind: "ok" });
      else setEngine({ kind: "down", reason: providerFailureLine(result.providers) });
    });
  }

  useEffect(() => {
    if (!open) return;
    runEngineCheck();
    return () => {
      // Panel closed: ignore any late answer from this check.
      checkRunRef.current++;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open ]);

  const activeStep = timeline.find((s) => s.state === "active");
  const engineLabel =
    engine.kind === "loading"
      ? "Checking engine…"
      : engine.kind === "ok"
        ? "Engine online — can answer now"
        : engine.kind === "unreachable"
          ? "Couldn't reach engine — tap to retry"
          : "Engine limited — no model key yet";
  const engineDot = engine.kind === "ok" ? "#4ade80" : engine.kind === "loading" ? "#9ca3af" : "#fbbf24";
  const engineTextColor =
    engine.kind === "ok" ? "rgba(74,222,128,0.9)" : engine.kind === "loading" ? "var(--text-dim)" : "rgba(251,191,36,0.9)";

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
        <CredonAvatar size={56} working={working} look={look} />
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
            The engine state lives in its own row below, so the two can
            never contradict each other (no more "Idle" next to a
            "Checking engine…" pill). */}
          <div className="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5" style={{ borderColor: "var(--border)" }}>
            <span className="text-[13px]" style={{ color: "var(--text)" }}>
              {working && activeStep ? activeStep.label : working ? status : "Idle — ready when you are"}
            </span>
          </div>

          {/* Engine row: its own line, exactly one state. Unreachable is
            a tappable retry — the whole row re-runs the check. */}
          {engine.kind === "unreachable" ? (
            <button
              type="button"
              onClick={runEngineCheck}
              className="flex w-full items-center gap-2 rounded-xl border px-3.5 py-2.5 text-left transition-colors hover:bg-white/[0.02]"
              style={{ borderColor: "var(--border)", color: engineTextColor }}
            >
              <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: engineDot }} />
              <span className="text-[12.5px] font-medium">{engineLabel}</span>
            </button>
          ) : (
            <div className="flex items-center gap-2 rounded-xl border px-3.5 py-2.5" style={{ borderColor: "var(--border)", color: engineTextColor }}>
              <span
                className={`h-1.5 w-1.5 shrink-0 rounded-full ${engine.kind === "loading" ? "animate-pulse" : ""}`}
                style={{ background: engineDot }}
              />
              <span className="text-[12.5px] font-medium">{engineLabel}</span>
            </div>
          )}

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

          {engine.kind === "down" && (
            <p className="rounded-xl border px-3.5 py-2.5 text-[12.5px] leading-relaxed" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
              {engine.reason} — answers use web search only until a key is added. Add a free Groq key or top up DeepSeek to
              bring full answers back; either is only a temporary engine for Credon.
            </p>
          )}
          {engine.kind === "unreachable" && (
            <p className="rounded-xl border px-3.5 py-2.5 text-[12.5px] leading-relaxed" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
              Couldn&rsquo;t reach the Credon backend, so the engine status is unknown right now — it may just be waking up
              (cold starts take up to a minute). Tap the engine line above to check again. Answers may use web search only
              until it&rsquo;s back.
            </p>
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

      <div className="mt-5">
        <SectionLabel>Change Credon&rsquo;s look</SectionLabel>
        <div className="grid grid-cols-4 gap-2">
          {CREDON_LOOKS.map((option) => {
            const selected = option.id === look;
            return (
              <button
                key={option.id}
                type="button"
                onClick={() => onSelectLook(option.id)}
                aria-pressed={selected}
                aria-label={`Credon look: ${option.label}`}
                className="flex min-h-[76px] flex-col items-center justify-center gap-1.5 rounded-xl border px-1 py-2.5 transition-colors"
                style={{
                  borderColor: selected ? "var(--accent)" : "var(--border)",
                  background: selected ? "var(--accent-softer)" : "transparent",
                }}
              >
                <CredonAvatar size={40} look={option.id} working={selected && working} />
                <span className="text-[11px] font-medium leading-none" style={{ color: selected ? "var(--accent-text)" : "var(--text-dim)" }}>
                  {option.label}
                </span>
              </button>
            );
          })}
        </div>
        <p className="mt-2 text-[11.5px] leading-relaxed" style={{ color: "var(--text-faint)" }}>
          Tip: you can also just type it in chat — try &ldquo;wear sunglasses&rdquo; or &ldquo;wear headphones&rdquo;.
        </p>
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
