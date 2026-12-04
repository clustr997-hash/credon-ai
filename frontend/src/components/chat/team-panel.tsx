"use client";

/**
 * Team panel — the entry point for a Credon AI Team run.
 *
 * Five AI agents build + test a task together (Planner, Coder, Tester,
 * Reviewer, Judge) through POST /api/v1/team/run. The run itself is NOT
 * done here: tapping Run hands the composer's current text (or the
 * default study-streak-tracker task when the composer is empty) to the
 * workspace, which streams it exactly like an Agent run — the same
 * AgentState, the same AgentWorkspace panes, the same files.
 *
 * No new design language: the card reuses the Skills panel's flat
 * paper/ledger styling (rounded-2xl border, surface, accent-soft
 * glyph), and the compact variant is the same card as one slim row
 * above the composer in an ongoing chat.
 */

export type TeamRunResult = {
  ok: boolean;
  message: string;
};

export function TeamPanel({
  onRunTeam,
  running = false,
  lastResult = null,
  disabled = false,
  compact = false,
}: {
  onRunTeam: () => void;
  running?: boolean;
  lastResult?: TeamRunResult | null;
  disabled?: boolean;
  /** Slim one-row chip for an ongoing chat; the full card is for the empty state. */
  compact?: boolean;
}) {
  if (compact) {
    return (
      <div className="px-4 pb-2">
        <div
          className="flex items-center gap-2.5 rounded-xl border px-3 py-2 text-[13px]"
          style={{ borderColor: "var(--border)", background: "var(--surface)" }}
        >
          <span
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[13px]"
            style={{ background: "var(--accent-soft)", color: "var(--accent-text)" }}
          >
            ✦
          </span>
          <span className="min-w-0 flex-1 truncate" style={{ color: "var(--text)" }}>
            <span className="font-semibold">Team</span>
            <span style={{ color: "var(--text-faint)" }}>
              {" — five agents build + test it together"}
            </span>
          </span>
          {lastResult && !running && (
            <span className="hidden shrink-0 text-[12px] sm:inline" style={{ color: lastResult.ok ? "var(--text-dim)" : "#dc2626" }}>
              {lastResult.ok ? "✓ Finished" : "✕ Didn't finish"}
            </span>
          )}
          <button
            type="button"
            onClick={onRunTeam}
            disabled={disabled || running}
            className="shrink-0 rounded-lg px-2.5 py-1 text-[12.5px] font-semibold text-white disabled:opacity-40"
            style={{ background: "var(--accent)" }}
          >
            {running ? "Team running…" : "Run Team"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto mt-2.5 w-full max-w-2xl">
      <div className="overflow-hidden rounded-2xl border" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
        <div className="flex items-start gap-3 px-4 py-3.5">
          <span
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[15px]"
            style={{ background: "var(--accent-soft)", color: "var(--accent-text)" }}
          >
            ✦
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-[13.5px] font-semibold" style={{ color: "var(--text)" }}>
              Team
            </span>
            <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: "var(--text-dim)" }}>
              Five AI agents build + test it together — Planner, Coder, Tester, Reviewer, Judge
            </span>
            <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: "var(--text-dim)" }}>
              <span style={{ color: "var(--text-faint)" }}>In: </span>
              A task to build — typed in the composer, or the study streak tracker by default
            </span>
            <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: "var(--text-dim)" }}>
              <span style={{ color: "var(--text-faint)" }}>Out: </span>
              Working code + tests + test report + review + a Judge verdict scored 0–1
            </span>
          </span>
        </div>

        {running && (
          <div className="flex items-center gap-2 border-t px-4 py-2.5 text-[12px]" style={{ borderColor: "var(--border)", color: "var(--accent-text)" }}>
            <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-[var(--accent)] border-t-transparent" />
            Team running — progress shows in the chat. If no model is live, it will say so instead of faking output.
          </div>
        )}
        {lastResult && !running && (
          <div
            className="border-t px-4 py-2.5 text-[12px] leading-snug"
            style={{ borderColor: "var(--border)", color: lastResult.ok ? "var(--text-dim)" : "#dc2626" }}
          >
            {lastResult.ok ? "✓ " : "✕ "}
            {lastResult.message}
          </div>
        )}

        <div className="border-t px-4 py-3.5" style={{ borderColor: "var(--border)" }}>
          <button
            onClick={onRunTeam}
            disabled={disabled || running}
            className="min-h-11 w-full rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
            style={{ background: "var(--accent)", color: "#fff" }}
          >
            {running ? "Team running…" : "Run the Team"}
          </button>
          <p className="mt-2 text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
            Runs through the Team endpoint — it needs the Credon engine and a working model key to build and test
            the code, and will say so instead of faking files or a verdict if none is live. Leave the composer
            empty and the team builds the study streak tracker.
          </p>
        </div>
      </div>
    </div>
  );
}
