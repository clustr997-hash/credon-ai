"use client";

import { CREDON_LOOKS, CredonAvatar, type CredonLook } from "@/components/credon-avatar";
import { ModalShell, SectionLabel } from "@/components/modals/shell";

export type AvatarActivityItem = {
  label: string;
  detail?: string;
};

/**
 * AvatarPanel — what opens when you tap Credon's avatar (Muse-style).
 *
 * - Who Credon is + live status line, with the avatar in its current look
 *   (working scene when Credon is busy).
 * - "Right now": the real current stage, and whether the Credon engine
 *   is reachable — only real state, never invented activity.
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
  engineOnline,
  onOpenTasks,
}: {
  open: boolean;
  onClose: () => void;
  look: CredonLook;
  onSelectLook: (look: CredonLook) => void;
  status: string;
  working: boolean;
  activity: AvatarActivityItem[];
  engineOnline: boolean;
  onOpenTasks: () => void;
}) {
  return (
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
          <div className="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5" style={{ borderColor: "var(--border)" }}>
            <span className="text-[13px]" style={{ color: "var(--text)" }}>
              {working ? status : "Idle — ready when you are"}
            </span>
            <span
              className="flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium"
              style={{ background: "var(--surface-2)", color: engineOnline ? "rgba(74,222,128,0.9)" : "rgba(251,191,36,0.9)" }}
            >
              <span className="h-1.5 w-1.5 rounded-full" style={{ background: engineOnline ? "#4ade80" : "#fbbf24" }} />
              {engineOnline ? "Engine online" : "Engine waking up"}
            </span>
          </div>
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
  );
}
