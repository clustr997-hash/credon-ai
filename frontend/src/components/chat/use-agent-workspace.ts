"use client";

import { useMemo } from "react";
import type { AgentState, AgentStep, Source, WorkspaceFile } from "@/lib/api";

/* ── useAgentWorkspace ──────────────────────────────────────────
   Pure derivation for the Agent Workspace. Everything here comes
   from the agent's real SSE state — the plan / step_start / step_done
   events workspace.tsx already folds into AgentState, the terminal
   lines the backend emits per step, the `file` events, and the
   sources the `done` event carries. Nothing is invented, simulated,
   or fetched from anywhere else. If a run produced nothing for a
   pane, that pane says so honestly instead of showing filler. */

export type StepOutcome = { ok: boolean; deferred: boolean; note: string };

export type StepView = AgentStep & {
  outcome?: StepOutcome;
  /** done | failed | waiting | running | pending — the marker wins over the raw status. */
  displayStatus: "done" | "failed" | "waiting" | "running" | "pending";
};

/** A browse step the plan drafted. `url` only arrives once the
 * backend's plan event carries it (agent.py plan payload) and
 * workspace.tsx keeps it on the step — until then it is "" and the
 * pane shows the step title only, never a guessed URL. */
export type PlannedVisit = { id: number; title: string; detail: string; url: string };

export type BrowserVisit = {
  url: string;
  /** attempted: the agent asked for the page; read: text came back; failed: it could not be read. */
  status: "attempted" | "read" | "failed";
  method?: string;
  chars?: number;
};

export type BrowserSearch = { query: string; fetched: string[] };

export type BrowserTrail = {
  plannedVisits: PlannedVisit[];
  plannedSearches: { id: number; title: string; query: string }[];
  visits: BrowserVisit[];
  searches: BrowserSearch[];
  /** True when the run planned or attempted any browsing at all. */
  hasActivity: boolean;
};

export type AgentWorkspaceData = {
  goal: string;
  steps: StepView[];
  doneCount: number;
  running: boolean;
  terminalLines: string[];
  browserTrail: BrowserTrail;
  files: WorkspaceFile[];
  sources: Source[];
};

/* ── Verified step outcomes ─────────────────────────────────────
   The backend emits one marker line per finished step into the
   terminal stream: "◇ step <id> outcome: ok|empty|deferred - <summary>".
   A step counts as done ONLY when its marker says it produced
   verifiable output (sources / a file / run output). A step that ran
   but produced nothing shows as failed, never as a green tick. A step
   the backend deliberately deferred (exam-prep write-files: the PDFs
   are generated from the final answer, after the steps) shows as
   WAITING — a clock, neutral styling, never a red ✗. The PDF step
   later re-emits the marker as ok (files landed) or empty (genuine
   PDF failure); the later marker wins.
   Runs streamed before this change have no markers; those fall back
   to the step status so old history still renders. */
const OUTCOME_RE = /^◇ step (\d+) outcome: (ok|empty|deferred) - (.*)$/;

export function parseStepOutcomes(terminal: string[]): Map<number, StepOutcome> {
  const outcomes = new Map<number, StepOutcome>();
  for (const line of terminal ?? []) {
    const m = line.match(OUTCOME_RE);
    if (m) outcomes.set(Number(m[1]), { ok: m[2] === "ok", deferred: m[2] === "deferred", note: m[3] });
  }
  return outcomes;
}

/* ── Browsing trail, from real terminal lines ───────────────────
   The backend logs its real browsing work into the terminal stream:
   `$ credon browse <url>` when a browse step opens a page (browse.py
   reads it as text via trafilatura / camoufox / requests — there is
   no live browser yet), followed by `✓ read via <method> (N chars)`
   or `✕ page could not be read`. Research steps log
   `$ credon research --query "..."` plus one `✓ fetched <title>`
   line per source retrieve_sources returned. This parser reads only
   those lines — it never invents a visit, a search, or a result. */
const BROWSE_CMD_RE = /^\$ credon browse (.+?)\s*$/;
const READ_VIA_RE = /^\s*✓ read via (\S+) \((\d+) chars\)/;
const BROWSE_FAIL_RE = /✕ page could not be read/;
const RESEARCH_CMD_RE = /^\$ credon research --query "(.*)"\s*$/;
const FETCHED_RE = /^\s*✓ fetched (.+?)\s*$/;

type StepWithMeta = AgentStep & { url?: string; search_query?: string };

export function parseBrowserTrail(steps: AgentStep[], terminal: string[]): BrowserTrail {
  const withMeta = (steps ?? []) as StepWithMeta[];
  const plannedVisits: PlannedVisit[] = withMeta
    .filter((s) => s.kind === "browse")
    .map((s) => ({ id: s.id, title: s.title, detail: s.detail ?? "", url: s.url ?? "" }));
  const plannedSearches = withMeta
    .filter((s) => s.kind === "research")
    .map((s) => ({ id: s.id, title: s.title, query: s.search_query ?? "" }));

  const visits: BrowserVisit[] = [];
  const searches: BrowserSearch[] = [];
  for (const line of terminal ?? []) {
    const browse = line.match(BROWSE_CMD_RE);
    if (browse) {
      visits.push({ url: browse[1].trim(), status: "attempted" });
      continue;
    }
    const read = line.match(READ_VIA_RE);
    if (read) {
      const last = [...visits].reverse().find((v) => v.status === "attempted");
      if (last) {
        last.status = "read";
        last.method = read[1];
        last.chars = Number(read[2]);
      }
      continue;
    }
    if (BROWSE_FAIL_RE.test(line)) {
      const last = [...visits].reverse().find((v) => v.status === "attempted");
      if (last) last.status = "failed";
      continue;
    }
    const research = line.match(RESEARCH_CMD_RE);
    if (research) {
      searches.push({ query: research[1], fetched: [] });
      continue;
    }
    const fetched = line.match(FETCHED_RE);
    if (fetched && searches.length > 0) {
      searches[searches.length - 1].fetched.push(fetched[1].trim());
    }
  }

  return {
    plannedVisits,
    plannedSearches,
    visits,
    searches,
    hasActivity:
      plannedVisits.length > 0 ||
      plannedSearches.length > 0 ||
      visits.length > 0 ||
      searches.length > 0,
  };
}

export function useAgentWorkspace(
  agent: AgentState,
  files: WorkspaceFile[] = [],
  sources: Source[] = [],
  /** True ONLY while this run's SSE stream is live (the message's
   * `streaming` flag). A step that still says "running" after the
   * stream ended was interrupted — the user hit Stop, the run paused
   * on an approval, or the page reloaded mid-run — and nothing is
   * progressing now. Without this flag a restored/interrupted run
   * would show a "working" pill and an "in progress…" step forever,
   * while the header avatar (correctly) said "Ready": two fake
   * states contradicting each other. So: a "running" step counts as
   * running only while live; once the stream is over it renders as
   * pending (never finished, nothing running now), never as a green
   * tick and never as still in progress. Verified outcome markers
   * still win over the raw status either way — a step the backend
   * verified as done stays done. */
  live: boolean
): AgentWorkspaceData {
  return useMemo(() => {
    const steps = agent?.steps ?? [];
    const terminalLines = agent?.activeTerminal ?? [];
    const outcomes = parseStepOutcomes(terminalLines);

    const stepViews: StepView[] = steps.map((s) => {
      const outcome = outcomes.get(s.id);
      let displayStatus: StepView["displayStatus"];
      if (outcome?.ok) displayStatus = "done";
      else if (outcome?.deferred) displayStatus = "waiting";
      else if (outcome) displayStatus = "failed";
      else if (s.status === "done") displayStatus = "done";
      else if (s.status === "running") displayStatus = live ? "running" : "pending";
      else displayStatus = "pending";
      return { ...s, outcome, displayStatus };
    });

    // The counter counts only steps the backend verified as productive.
    // With no markers (old runs) it falls back to the step status.
    const doneCount =
      outcomes.size > 0
        ? stepViews.filter((s) => s.displayStatus === "done").length
        : stepViews.filter((s) => s.status === "done").length;

    return {
      goal: agent?.goal ?? "",
      steps: stepViews,
      doneCount,
      running: live && stepViews.some((s) => s.displayStatus === "running"),
      terminalLines,
      browserTrail: parseBrowserTrail(steps, terminalLines),
      files,
      sources,
    };
  }, [agent, files, sources, live]);
}
