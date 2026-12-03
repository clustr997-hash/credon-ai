"use client";

import { useState } from "react";
import { getLiveApiBase } from "@/lib/api";

/**
 * Skills panel — Credon's capabilities as real, named skills with clear
 * entry points, not dead buttons.
 *
 * Wiring (coordinator): render <SkillsPanel onRunSkill={...} ... /> where
 * skills should be offered (e.g. the empty state / a Skills tab).
 *  - onRunSkill({ skill, goal, context }) is called for exam-prep,
 *    research, build-tool, expense-calculator, deep-research, code-review,
 *    test-writer and security-audit. Wire it to the existing agent run
 *    (POST /api/v1/agent/run, guest works with user_id only) — the
 *    goal strings are shaped so the agent's forced exam-prep plan and
 *    file writing kick in. The agent's own progress shows in chat;
 *    feed the outcome back via `runningSkill` / `lastResult` so the
 *    card shows the honest result (including "couldn't generate" when
 *    no model is live) instead of spinning forever. The code skills and
 *    deep-research NEED a working model key and say so on their cards.
 *  - The Refinery runs inside this panel: it POSTs to
 *    /api/v1/refinery/run and renders the critique + best answer inline.
 *    It works without a model (rules judge) and says so.
 *  - The CSV summariser also runs inside this panel: it POSTs the file
 *    text as document_context to POST /api/v1/chat (the csv-summarizer
 *    skill's real route — see backend/app/skills/csv-summarizer/SKILL.md)
 *    and renders the stats inline. It works without a model (pure
 *    stdlib stats) and says so. Its answers land in a per-user
 *    "csv-skill" chat session, not the current one.
 *  - The Documents card also runs inside this panel: reading a
 *    .docx/.pptx/.xlsx uploads it to POST /api/v1/documents/read and
 *    shows the extracted text; generating one POSTs structured content
 *    to POST /api/v1/documents/{docx,xlsx,pptx} and downloads the file.
 *    The chat composer only accepts PDF/images, so this card is the
 *    entry point for Word/Excel/Slides until the composer accepts them.
 *
 * In/Out contracts: every card's In:/Out: lines are copied from the same
 * skill's SKILL.md frontmatter (backend/app/skills/<name>/SKILL.md) —
 * one source of truth by hand. If you change a frontmatter inputs/outputs
 * line, change the matching string in SKILLS below, and vice versa.
 *
 * No new dependencies. Theme-aware via the app CSS variables.
 */

export type SkillId =
  | "exam-prep"
  | "research"
  | "build-tool"
  | "expense-calculator"
  | "refinery"
  | "deep-research"
  | "code-review"
  | "test-writer"
  | "security-audit"
  | "csv-summarizer"
  | "documents";

export type SkillRunRequest = {
  skill: SkillId;
  goal: string;
  /** Extra input for the agent (notes / pasted text), kept out of the goal line. */
  context: string;
};

export type SkillRunResult = {
  skill: SkillId;
  ok: boolean;
  message: string;
};

export type SkillsPanelProps = {
  onRunSkill: (req: SkillRunRequest) => void;
  runningSkill?: SkillId | null;
  lastResult?: SkillRunResult | null;
  userId: string;
  disabled?: boolean;
};

type RefineryResultItem = {
  source: string;
  score: number;
  breakdown: { intent_coverage: number; structure: number; evidence: number; length: number } | null;
  good: string[];
  flaws: string[];
  missing: string[];
  verdict: string;
};

type RefineryResponse = {
  ok: boolean;
  judging_mode: "rules" | "model";
  judging_note: string;
  results: RefineryResultItem[];
  synthesis: { text: string; score: number; verdict: string };
  contradictions: { claim: string; values: { source: string; value: string }[]; note?: string }[];
};

const SKILLS: {
  id: SkillId;
  title: string;
  glyph: string;
  input: string;
  output: string;
}[] = [
  {
    id: "exam-prep",
    title: "Exam prep",
    glyph: "✎",
    input: "Topic + your notes or PYQs (paste text)",
    output: "Cheat-sheet PDF + 10-question quiz PDF + weak topics to revise",
  },
  {
    id: "research",
    title: "Research report",
    glyph: "◉",
    input: "A topic or question",
    output: "Sourced report, with a couldn't-verify list for unconfirmed claims",
  },
  {
    id: "build-tool",
    title: "Build a small tool",
    glyph: "⌘",
    input: "Describe the tool you want",
    output: "Working code as files + a run report showing it works",
  },
  {
    id: "expense-calculator",
    title: "Expense calculator",
    glyph: "₹",
    input: "Monthly income + what you spend on",
    output: "A personal expense calculator as working files + a run report",
  },
  {
    id: "refinery",
    title: "Answer Refinery",
    glyph: "◆",
    input: "One question + your intent + 2–6 answers pasted from other AIs",
    output: "Critique of each answer, scores 0–1 vs your intent, one best answer",
  },
  {
    id: "deep-research",
    title: "Deep research",
    glyph: "◎",
    input: "A topic or question",
    output: "Cited synthesis, claim-by-claim sources + couldn't-verify list",
  },
  {
    id: "code-review",
    title: "Code review",
    glyph: "⌗",
    input: "Pasted code (+ language, optional)",
    output: "Bug list + security notes + concrete fixes",
  },
  {
    id: "test-writer",
    title: "Test writer",
    glyph: "✓",
    input: "Pasted code or a function to test",
    output: "Test files + a run report (pass/fail)",
  },
  {
    id: "security-audit",
    title: "Security audit",
    glyph: "⚿",
    input: "Pasted code (+ what it does, optional)",
    output: "Vulnerability list with severity + concrete fixes",
  },
  {
    id: "csv-summarizer",
    title: "CSV summariser",
    glyph: "▦",
    input: "An attached CSV file (its text)",
    output: "Row/column counts + per-column stats + a short summary",
  },
  {
    id: "documents",
    title: "Documents (Word / Excel / Slides)",
    glyph: "▤",
    input: "A .docx / .pptx / .xlsx to read, or text to turn into one",
    output: "The document text itself, or a downloaded file",
  },
];

function scoreColor(score: number): string {
  if (score >= 0.7) return "var(--accent)";
  if (score >= 0.4) return "#d97706";
  return "#dc2626";
}

export function SkillsPanel({ onRunSkill, runningSkill = null, lastResult = null, userId, disabled = false }: SkillsPanelProps) {
  const [openSkill, setOpenSkill] = useState<SkillId | null>(null);

  /* exam-prep / research / build-tool inputs */
  const [topic, setTopic] = useState("");
  const [notes, setNotes] = useState("");
  const [toolDesc, setToolDesc] = useState("");

  /* expense-calculator input */
  const [expenses, setExpenses] = useState("");

  /* code-review / test-writer / security-audit input (shared paste box —
   * one skill is open at a time, so one box is enough) */
  const [codeText, setCodeText] = useState("");

  /* csv-summarizer inputs + inline result (runs in-panel, not via agent) */
  const [csvFileName, setCsvFileName] = useState("");
  const [csvText, setCsvText] = useState("");
  const [csvRunning, setCsvRunning] = useState(false);
  const [csvError, setCsvError] = useState<string | null>(null);
  const [csvResult, setCsvResult] = useState<string | null>(null);

  /* documents inputs + inline results (runs in-panel, not via agent) */
  const [docFile, setDocFile] = useState<File | null>(null);
  const [docReadRunning, setDocReadRunning] = useState(false);
  const [docReadError, setDocReadError] = useState<string | null>(null);
  const [docReadResult, setDocReadResult] = useState<string | null>(null);
  const [docGenFormat, setDocGenFormat] = useState<"docx" | "xlsx" | "pptx">("docx");
  const [docGenTitle, setDocGenTitle] = useState("");
  const [docGenContent, setDocGenContent] = useState("");
  const [docGenRunning, setDocGenRunning] = useState(false);
  const [docGenError, setDocGenError] = useState<string | null>(null);

  /* refinery inputs */
  const [question, setQuestion] = useState("");
  const [intent, setIntent] = useState("");
  const [refAnswers, setRefAnswers] = useState<{ source: string; text: string }[]>([
    { source: "ChatGPT", text: "" },
    { source: "Claude", text: "" },
  ]);
  const [refRunning, setRefRunning] = useState(false);
  const [refError, setRefError] = useState<string | null>(null);
  const [refResult, setRefResult] = useState<RefineryResponse | null>(null);
  const [copied, setCopied] = useState(false);

  function runAgentSkill(skill: Exclude<SkillId, "refinery" | "csv-summarizer" | "documents">) {
    if (disabled) return;
    if (skill === "exam-prep") {
      if (!topic.trim()) return;
      onRunSkill({
        skill,
        goal: `Exam prep: ${topic.trim()}. Make a cheat-sheet (8-12 key points) and a 10-question quiz with answers, plus the weak topics to revise.`,
        context: notes.trim(),
      });
    } else if (skill === "research") {
      if (!topic.trim()) return;
      onRunSkill({
        skill,
        goal: `Research report: ${topic.trim()}. Write a sourced report with a clear couldn't-verify list for claims that could not be confirmed from sources.`,
        context: "",
      });
    } else if (skill === "deep-research") {
      if (!topic.trim()) return;
      onRunSkill({
        skill,
        goal: `Deep research: ${topic.trim()}. Research this in depth across several independent sources, compare what they agree and disagree on, cite every claim, and list what could not be verified.`,
        context: "",
      });
    } else if (skill === "code-review") {
      if (!codeText.trim()) return;
      onRunSkill({
        skill,
        goal: `Code review: review the code below for bugs, logic errors, and security issues, and give a concrete fix for each finding, ranked by impact. Review only — do not run the code.`,
        context: codeText.trim(),
      });
    } else if (skill === "test-writer") {
      if (!codeText.trim()) return;
      onRunSkill({
        skill,
        goal: `Write tests for the code below: unit tests covering the main paths and edge cases, as files in the workspace, run them, and give a short run report (pass/fail counts). If a test fails because the code is buggy, say so and point at the bug — do not quietly weaken the test.`,
        context: codeText.trim(),
      });
    } else if (skill === "security-audit") {
      if (!codeText.trim()) return;
      onRunSkill({
        skill,
        goal: `Security audit the code below: list vulnerabilities with severity (high/medium/low) and a concrete fix for each. Audit only — do not exploit anything and do not run attacks. Say plainly what the audit did not cover.`,
        context: codeText.trim(),
      });
    } else if (skill === "expense-calculator") {
      // Entry point, not a calculator: the Agent builds it as working
      // files and runs it with the user's numbers. Income/expenses ride
      // as context when given; without them the goal tells the agent to
      // ask one short question first instead of guessing numbers.
      onRunSkill({
        skill,
        goal: `Build me a personal expense calculator as working code files in the workspace, run it with my numbers, and give a short run report showing it works. Make it personal to me — a 19-year-old engineering student — with categories that fit student life (food, travel, phone/data, study material, fun) and a monthly budget view that shows where the money goes. If I haven't given my income and expenses, ask me one short question first — my monthly income and my top 3 spending categories — instead of guessing numbers.`,
        context: expenses.trim(),
      });
    } else {
      if (!toolDesc.trim()) return;
      onRunSkill({
        skill,
        goal: `Build a small tool: ${toolDesc.trim()}. Write the working code as files in the workspace, run it, and give a short run report showing what it does and that it works.`,
        context: "",
      });
    }
  }

  async function runCsvSkill() {
    // Real call, no model: the file text rides as document_context to
    // POST /api/v1/chat, and the backend's csv-summarizer branch answers
    // with real column stats from the file itself. Runs in the panel's
    // own "csv-skill" session so it never pollutes the current chat.
    if (!csvText.trim() || csvRunning) return;
    setCsvRunning(true);
    setCsvError(null);
    setCsvResult(null);
    try {
      const base = await getLiveApiBase();
      const res = await fetch(`${base}/api/v1/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_id: userId,
          session_id: "csv-skill",
          query: `Summarise this CSV file (${csvFileName || "data.csv"})`,
          language: "auto",
          use_web: false,
          deep_think: false,
          document_context: csvText.slice(0, 12000),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(data.detail || `CSV summary failed (${res.status})`));
      const answer = String(data.answer || "").trim();
      if (!answer) throw new Error("No summary came back — try again.");
      setCsvResult(answer);
    } catch (err) {
      // No model is involved here, so a failure means the engine is
      // unreachable or the file didn't parse — say which.
      setCsvError(
        err instanceof Error
          ? err.message
          : "The Credon engine couldn't be reached. Try again in a moment."
      );
    } finally {
      setCsvRunning(false);
    }
  }

  async function runDocRead() {
    // Real call, no model: the file goes to POST /api/v1/documents/read
    // and the extracted text comes back. The chat composer only accepts
    // PDF/images, so this card is the only way to read a Word/Excel/
    // Slides file — until the composer accepts them too.
    if (!docFile || docReadRunning) return;
    setDocReadRunning(true);
    setDocReadError(null);
    setDocReadResult(null);
    try {
      const base = await getLiveApiBase();
      const form = new FormData();
      form.append("file", docFile);
      const res = await fetch(`${base}/api/v1/documents/read`, { method: "POST", body: form });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(data.detail || `Couldn't read that file (${res.status})`));
      const text = String(data.text || "");
      if (!text.trim()) throw new Error("No readable text in that file — it may be empty or image-only.");
      const detail =
        data.format === "xlsx"
          ? `${(data.sheets || []).length} sheet(s)`
          : data.format === "pptx"
            ? `${(data.slides || []).length} slide(s)`
            : `${(data.paragraphs || []).length} paragraph(s)`;
      setDocReadResult(
        `${String(data.format || "").toUpperCase()} · ${data.filename || docFile.name} · ${data.char_count ?? text.length} characters · ${detail}\n\n${text.slice(0, 4000)}${text.length > 4000 ? "\n\n… (first 4,000 characters shown)" : ""}`
      );
    } catch (err) {
      setDocReadError(
        err instanceof Error ? err.message : "The Credon engine couldn't be reached. Try again in a moment."
      );
    } finally {
      setDocReadRunning(false);
    }
  }

  async function runDocGenerate() {
    // Real call, no model: structured content goes to the matching
    // generate endpoint and the file downloads straight from the
    // response. Content is NOT written by a model here — what you type
    // is what the file holds.
    if (!docGenContent.trim() || docGenRunning) return;
    setDocGenRunning(true);
    setDocGenError(null);
    try {
      const base = await getLiveApiBase();
      const title = docGenTitle.trim() || "Document";
      let body: Record<string, unknown>;
      if (docGenFormat === "docx") {
        body = { title, content: docGenContent };
      } else if (docGenFormat === "xlsx") {
        const lines = docGenContent.split("\n").map((l) => l.trim()).filter(Boolean);
        const rows = lines.map((l) => l.split(",").map((c) => c.trim()));
        body = { title, headers: rows[0] ?? [], rows: rows.slice(1) };
      } else {
        body = { title, slides: docGenContent };
      }
      const res = await fetch(`${base}/api/v1/documents/${docGenFormat}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(String(data.detail || `Couldn't make that file (${res.status})`));
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const fromHeader = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "")?.[1];
      a.download = fromHeader || `${title}.${docGenFormat}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (err) {
      setDocGenError(
        err instanceof Error ? err.message : "The Credon engine couldn't be reached. Try again in a moment."
      );
    } finally {
      setDocGenRunning(false);
    }
  }

  async function runRefinery() {
    const filled = refAnswers.filter((a) => a.text.trim().length >= 20);
    if (!question.trim() || filled.length < 2) return;
    setRefRunning(true);
    setRefError(null);
    setRefResult(null);
    try {
      const base = await getLiveApiBase();
      const res = await fetch(`${base}/api/v1/refinery/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          user_id: userId,
          question: question.trim(),
          intent: intent.trim(),
          answers: filled.map((a) => ({ source: a.source.trim() || "Pasted answer", text: a.text.trim() })),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(data.detail || `Refinery failed (${res.status})`));
      setRefResult(data as RefineryResponse);
    } catch (err) {
      // The route itself never fails for lack of a model (rules judge) —
      // a failure here means the engine is unreachable, so say that.
      setRefError(
        err instanceof Error
          ? err.message
          : "The Credon engine couldn't be reached. The Refinery needs the engine — try again in a moment."
      );
    } finally {
      setRefRunning(false);
    }
  }

  async function copySynthesis() {
    if (!refResult) return;
    try {
      await navigator.clipboard.writeText(refResult.synthesis.text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard unavailable — the text stays visible above */
    }
  }

  const running = runningSkill ?? (refRunning ? "refinery" : null);

  return (
    <div className="mx-auto w-full max-w-2xl">
      <div className="mb-3 flex items-baseline justify-between gap-2 px-1">
        <h2 className="text-[15px] font-semibold" style={{ color: "var(--text)" }}>
          Skills
        </h2>
        <span className="text-[11.5px]" style={{ color: "var(--text-faint)" }}>
          Real work, not buttons — each skill says what it needs and what it delivers.
        </span>
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2">
        {SKILLS.map((skill) => {
          const isOpen = openSkill === skill.id;
          const isRunning = running === skill.id;
          const result = lastResult && lastResult.skill === skill.id ? lastResult : null;
          return (
            <div
              key={skill.id}
              className="overflow-hidden rounded-2xl border"
              style={{ borderColor: "var(--border)", background: "var(--surface)" }}
            >
              <button
                onClick={() => setOpenSkill(isOpen ? null : skill.id)}
                className="flex w-full items-start gap-3 px-4 py-3.5 text-left"
                aria-expanded={isOpen}
              >
                <span
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[15px]"
                  style={{ background: "var(--accent-soft)", color: "var(--accent-text)" }}
                >
                  {skill.glyph}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[13.5px] font-semibold" style={{ color: "var(--text)" }}>
                    {skill.title}
                  </span>
                  <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: "var(--text-dim)" }}>
                    <span style={{ color: "var(--text-faint)" }}>In: </span>
                    {skill.input}
                  </span>
                  <span className="mt-0.5 block text-[12px] leading-snug" style={{ color: "var(--text-dim)" }}>
                    <span style={{ color: "var(--text-faint)" }}>Out: </span>
                    {skill.output}
                  </span>
                </span>
                <span className="mt-1 shrink-0 text-[13px]" style={{ color: "var(--text-faint)" }}>
                  {isOpen ? "▾" : "▸"}
                </span>
              </button>

              {isRunning && (
                <div className="flex items-center gap-2 border-t px-4 py-2.5 text-[12px]" style={{ borderColor: "var(--border)", color: "var(--accent-text)" }}>
                  <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-[var(--accent)] border-t-transparent" />
                  Working — progress shows in the chat. If no model is live, it will say so instead of faking output.
                </div>
              )}
              {result && !isRunning && (
                <div
                  className="border-t px-4 py-2.5 text-[12px] leading-snug"
                  style={{ borderColor: "var(--border)", color: result.ok ? "var(--text-dim)" : "#dc2626" }}
                >
                  {result.ok ? "✓ " : "✕ "}
                  {result.message}
                </div>
              )}

              {isOpen && (
                <div className="border-t px-4 py-3.5" style={{ borderColor: "var(--border)" }}>
                  {skill.id === "exam-prep" && (
                    <div className="flex flex-col gap-2">
                      <input
                        value={topic}
                        onChange={(e) => setTopic(e.target.value)}
                        placeholder="Topic — e.g. Machine Learning unit 3"
                        className="rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <textarea
                        value={notes}
                        onChange={(e) => setNotes(e.target.value)}
                        placeholder="Paste your notes or PYQs here (optional — Credon will research the topic without them)"
                        rows={4}
                        className="resize-y rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("exam-prep")}
                        disabled={disabled || isRunning || !topic.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Make cheat-sheet + quiz"}
                      </button>
                    </div>
                  )}

                  {skill.id === "research" && (
                    <div className="flex flex-col gap-2">
                      <input
                        value={topic}
                        onChange={(e) => setTopic(e.target.value)}
                        placeholder="Topic — e.g. How do transformers work in ML?"
                        className="rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("research")}
                        disabled={disabled || isRunning || !topic.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Write the report"}
                      </button>
                    </div>
                  )}

                  {skill.id === "build-tool" && (
                    <div className="flex flex-col gap-2">
                      <textarea
                        value={toolDesc}
                        onChange={(e) => setToolDesc(e.target.value)}
                        placeholder="Describe the tool — e.g. a tip calculator that splits a bill between friends"
                        rows={3}
                        className="resize-y rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("build-tool")}
                        disabled={disabled || isRunning || !toolDesc.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Build it"}
                      </button>
                    </div>
                  )}

                  {skill.id === "expense-calculator" && (
                    <div className="flex flex-col gap-2">
                      <textarea
                        value={expenses}
                        onChange={(e) => setExpenses(e.target.value)}
                        placeholder="Monthly income + what you spend on — e.g. ₹8,000/month; food ₹3,000, travel ₹800, phone ₹300… and what you want to track"
                        rows={3}
                        className="resize-y rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("expense-calculator")}
                        disabled={disabled || isRunning}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Build my expense calculator"}
                      </button>
                      <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                        Runs through Agent mode — it needs a working model key to build and run the code, and will say
                        so instead of faking it if none is live. Leave the box empty and Credon asks one short
                        question first instead of guessing your numbers.
                      </p>
                    </div>
                  )}

                  {skill.id === "refinery" && (
                    <div className="flex flex-col gap-2">
                      <input
                        value={question}
                        onChange={(e) => setQuestion(e.target.value)}
                        placeholder="The question you asked the other AIs"
                        className="rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <input
                        value={intent}
                        onChange={(e) => setIntent(e.target.value)}
                        placeholder="Your intent — what must a good answer deliver? (optional)"
                        className="rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      {refAnswers.map((ans, i) => (
                        <div key={i} className="flex flex-col gap-1.5 rounded-xl border p-2.5" style={{ borderColor: "var(--border)" }}>
                          <div className="flex items-center gap-2">
                            <input
                              value={ans.source}
                              onChange={(e) =>
                                setRefAnswers((prev) => prev.map((a, j) => (j === i ? { ...a, source: e.target.value } : a)))
                              }
                              placeholder="Source — e.g. ChatGPT"
                              className="w-32 rounded-md border px-2 py-1 text-[12px] font-medium outline-none"
                              style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                            />
                            {refAnswers.length > 2 && (
                              <button
                                onClick={() => setRefAnswers((prev) => prev.filter((_, j) => j !== i))}
                                className="ml-auto text-[12px]"
                                style={{ color: "var(--text-faint)" }}
                              >
                                Remove
                              </button>
                            )}
                          </div>
                          <textarea
                            value={ans.text}
                            onChange={(e) =>
                              setRefAnswers((prev) => prev.map((a, j) => (j === i ? { ...a, text: e.target.value } : a)))
                            }
                            placeholder="Paste that AI's full answer here"
                            rows={4}
                            className="resize-y rounded-lg border px-3 py-2 text-[13px] outline-none"
                            style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                          />
                        </div>
                      ))}
                      {refAnswers.length < 6 && (
                        <button
                          onClick={() => setRefAnswers((prev) => [...prev, { source: "", text: "" }])}
                          className="self-start text-[12.5px] font-medium"
                          style={{ color: "var(--accent-text)" }}
                        >
                          + Add another answer
                        </button>
                      )}
                      <button
                        onClick={() => void runRefinery()}
                        disabled={disabled || refRunning || !question.trim() || refAnswers.filter((a) => a.text.trim().length >= 20).length < 2}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {refRunning ? "Refining…" : "Refine the answers"}
                      </button>
                      <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                        Paste at least 2 answers (20+ characters each). Credon critiques each one against your intent and
                        builds one best answer. When a model is live it judges the meaning; otherwise it judges by clear
                        rules — either way the result says which one judged it.
                      </p>

                      {refError && (
                        <div className="rounded-lg px-3 py-2 text-[12.5px]" style={{ background: "var(--surface-2)", color: "#dc2626" }}>
                          {refError}
                        </div>
                      )}

                      {refResult && (
                        <div className="mt-1 flex flex-col gap-3">
                          <div className="rounded-lg px-3 py-2 text-[12px] leading-snug" style={{ background: "var(--surface-2)", color: "var(--text-dim)" }}>
                            <span className="font-medium" style={{ color: "var(--text)" }}>
                              {refResult.judging_mode === "model" ? "Judged by a working model" : "Judged by Credon's rules"}
                            </span>
                            {" — "}
                            {refResult.judging_note}
                          </div>

                          {refResult.results.map((r) => (
                            <div key={r.source} className="rounded-xl border p-3" style={{ borderColor: "var(--border)" }}>
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-[13px] font-semibold" style={{ color: "var(--text)" }}>
                                  {r.source}
                                </span>
                                <span className="text-[13px] font-bold" style={{ color: scoreColor(r.score) }}>
                                  {r.score.toFixed(2)} / 1
                                </span>
                              </div>
                              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full" style={{ background: "var(--surface-2)" }}>
                                <div className="h-full rounded-full" style={{ width: `${Math.round(r.score * 100)}%`, background: scoreColor(r.score) }} />
                              </div>
                              {r.breakdown && (
                                <p className="mt-1.5 text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                                  Coverage {r.breakdown.intent_coverage.toFixed(2)} · Structure {r.breakdown.structure.toFixed(2)} · Evidence{" "}
                                  {r.breakdown.evidence.toFixed(2)} · Length {r.breakdown.length.toFixed(2)}
                                </p>
                              )}
                              <p className="mt-1.5 text-[12.5px] leading-snug" style={{ color: "var(--text-dim)" }}>
                                {r.verdict}
                              </p>
                              {r.good.length > 0 && (
                                <ul className="mt-1.5 list-none space-y-0.5 text-[12.5px] leading-snug" style={{ color: "var(--text-dim)" }}>
                                  {r.good.map((g, k) => (
                                    <li key={k}>✓ {g}</li>
                                  ))}
                                </ul>
                              )}
                              {r.flaws.length > 0 && (
                                <ul className="mt-1.5 list-none space-y-0.5 text-[12.5px] leading-snug" style={{ color: "var(--text-dim)" }}>
                                  {r.flaws.map((f, k) => (
                                    <li key={k}>✕ {f}</li>
                                  ))}
                                </ul>
                              )}
                            </div>
                          ))}

                          {refResult.contradictions.length > 0 && (
                            <div className="rounded-xl border p-3" style={{ borderColor: "var(--border)" }}>
                              <p className="text-[13px] font-semibold" style={{ color: "var(--text)" }}>
                                Contradictions between answers
                              </p>
                              {refResult.contradictions.map((c, k) => (
                                <p key={k} className="mt-1 text-[12.5px] leading-snug" style={{ color: "var(--text-dim)" }}>
                                  {c.claim}: {c.values.map((v) => `${v.source} says ${v.value}`).join(" vs ")}.{" "}
                                  <span style={{ color: "var(--text-faint)" }}>{c.note ?? "Check the originals."}</span>
                                </p>
                              ))}
                            </div>
                          )}

                          <div className="rounded-xl border p-3" style={{ borderColor: "var(--accent)", background: "var(--accent-soft)" }}>
                            <div className="flex items-center justify-between gap-2">
                              <p className="text-[13px] font-semibold" style={{ color: "var(--text)" }}>
                                Best answer — {refResult.synthesis.score.toFixed(2)} / 1
                              </p>
                              <button onClick={() => void copySynthesis()} className="text-[12px] font-medium" style={{ color: "var(--accent-text)" }}>
                                {copied ? "Copied ✓" : "Copy"}
                              </button>
                            </div>
                            <p className="mt-1 text-[11.5px]" style={{ color: "var(--text-faint)" }}>
                              {refResult.synthesis.verdict}
                            </p>
                            <div className="mt-2 space-y-2 text-[13px] leading-relaxed" style={{ color: "var(--text)" }}>
                              {refResult.synthesis.text.split(/\n\n+/).map((para, k) => (
                                <p key={k}>{para}</p>
                              ))}
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {skill.id === "deep-research" && (
                    <div className="flex flex-col gap-2">
                      <input
                        value={topic}
                        onChange={(e) => setTopic(e.target.value)}
                        placeholder="Topic — e.g. How do LLMs actually learn from data?"
                        className="rounded-lg border px-3 py-2 text-[13px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("deep-research")}
                        disabled={disabled || isRunning || !topic.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Research in depth"}
                      </button>
                      <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                        Runs through Agent mode — it needs a working model key to compare sources and write the
                        synthesis, and will say so instead of faking it if none is live.
                      </p>
                    </div>
                  )}

                  {skill.id === "code-review" && (
                    <div className="flex flex-col gap-2">
                      <textarea
                        value={codeText}
                        onChange={(e) => setCodeText(e.target.value)}
                        placeholder="Paste your code here — e.g. a Python function that isn't working right"
                        rows={5}
                        className="resize-y rounded-lg border px-3 py-2 font-mono text-[12.5px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("code-review")}
                        disabled={disabled || isRunning || !codeText.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Review my code"}
                      </button>
                      <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                        Runs through Agent mode — it needs a working model key to read the code, and will say so
                        instead of faking a review if none is live. Your code is reviewed only, never run.
                      </p>
                    </div>
                  )}

                  {skill.id === "test-writer" && (
                    <div className="flex flex-col gap-2">
                      <textarea
                        value={codeText}
                        onChange={(e) => setCodeText(e.target.value)}
                        placeholder="Paste the code or function to test"
                        rows={5}
                        className="resize-y rounded-lg border px-3 py-2 font-mono text-[12.5px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("test-writer")}
                        disabled={disabled || isRunning || !codeText.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Write the tests"}
                      </button>
                      <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                        Runs through Agent mode — it needs a working model key to write and run the tests, and will
                        say so instead of faking test files or a run report if none is live.
                      </p>
                    </div>
                  )}

                  {skill.id === "security-audit" && (
                    <div className="flex flex-col gap-2">
                      <textarea
                        value={codeText}
                        onChange={(e) => setCodeText(e.target.value)}
                        placeholder="Paste the code to audit — and what it does, if that helps"
                        rows={5}
                        className="resize-y rounded-lg border px-3 py-2 font-mono text-[12.5px] outline-none"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      />
                      <button
                        onClick={() => runAgentSkill("security-audit")}
                        disabled={disabled || isRunning || !codeText.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {isRunning ? "Running…" : "Audit this code"}
                      </button>
                      <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                        Audit only — nothing is exploited and no attacks are run. Needs a working model key through
                        Agent mode, and will say so instead of faking an audit if none is live.
                      </p>
                    </div>
                  )}

                  {skill.id === "csv-summarizer" && (
                    <div className="flex flex-col gap-2">
                      <label
                        className="cursor-pointer flex min-h-11 items-center justify-center rounded-lg border px-3 py-2 text-center text-[13px] font-medium"
                        style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                      >
                        {csvFileName ? `📄 ${csvFileName}` : "Choose a CSV file…"}
                        <input
                          type="file"
                          accept=".csv,text/csv"
                          className="hidden"
                          onChange={(e) => {
                            const file = e.target.files?.[0];
                            if (!file) return;
                            setCsvFileName(file.name);
                            setCsvError(null);
                            setCsvResult(null);
                            void file
                              .text()
                              .then((t) => setCsvText(t))
                              .catch(() => setCsvError("Couldn't read that file in this browser."));
                          }}
                        />
                      </label>
                      <button
                        onClick={() => void runCsvSkill()}
                        disabled={disabled || csvRunning || !csvText.trim()}
                        className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                        style={{ background: "var(--accent)", color: "#fff" }}
                      >
                        {csvRunning ? "Summarising…" : "Summarise CSV"}
                      </button>
                      <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                        No model needed — Credon reads the file and computes real stats (rows, columns, ranges,
                        averages, most common values). Nothing is invented; a file that is not a table gets an honest
                        error instead of fake numbers.
                      </p>
                      {csvError && (
                        <div className="rounded-lg px-3 py-2 text-[12.5px]" style={{ background: "var(--surface-2)", color: "#dc2626" }}>
                          {csvError}
                        </div>
                      )}
                      {csvResult && (
                        <div
                          className="whitespace-pre-wrap rounded-xl border p-3 text-[12.5px] leading-relaxed"
                          style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                        >
                          {csvResult}
                        </div>
                      )}
                    </div>
                  )}

                  {skill.id === "documents" && (
                    <div className="flex flex-col gap-3">
                      <div className="flex flex-col gap-2">
                        <p className="text-[12.5px] font-semibold" style={{ color: "var(--text)" }}>
                          Read a document
                        </p>
                        <label
                          className="cursor-pointer flex min-h-11 items-center justify-center rounded-lg border px-3 py-2 text-center text-[13px] font-medium"
                          style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                        >
                          {docFile ? `📄 ${docFile.name}` : "Choose a .docx / .pptx / .xlsx file…"}
                          <input
                            type="file"
                            accept=".docx,.pptx,.xlsx,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/vnd.openxmlformats-officedocument.presentationml.presentation,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                            className="hidden"
                            onChange={(e) => {
                              const file = e.target.files?.[0];
                              if (!file) return;
                              setDocFile(file);
                              setDocReadError(null);
                              setDocReadResult(null);
                            }}
                          />
                        </label>
                        <button
                          onClick={() => void runDocRead()}
                          disabled={disabled || docReadRunning || !docFile}
                          className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                          style={{ background: "var(--accent)", color: "#fff" }}
                        >
                          {docReadRunning ? "Reading…" : "Read the document"}
                        </button>
                        {docReadError && (
                          <div className="rounded-lg px-3 py-2 text-[12.5px]" style={{ background: "var(--surface-2)", color: "#dc2626" }}>
                            {docReadError}
                          </div>
                        )}
                        {docReadResult && (
                          <div
                            className="whitespace-pre-wrap rounded-xl border p-3 text-[12.5px] leading-relaxed"
                            style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                          >
                            {docReadResult}
                          </div>
                        )}
                      </div>

                      <div className="flex flex-col gap-2 border-t pt-3" style={{ borderColor: "var(--border)" }}>
                        <p className="text-[12.5px] font-semibold" style={{ color: "var(--text)" }}>
                          Make a document
                        </p>
                        <div className="flex gap-2">
                          {(["docx", "xlsx", "pptx"] as const).map((fmt) => (
                            <button
                              key={fmt}
                              onClick={() => setDocGenFormat(fmt)}
                              className="rounded-lg border px-3 py-1.5 text-[12.5px] font-medium"
                              style={{
                                borderColor: docGenFormat === fmt ? "var(--accent)" : "var(--border)",
                                background: docGenFormat === fmt ? "var(--accent-soft)" : "var(--surface-2)",
                                color: "var(--text)",
                              }}
                            >
                              {fmt === "docx" ? "Word" : fmt === "xlsx" ? "Excel" : "Slides"}
                            </button>
                          ))}
                        </div>
                        <input
                          value={docGenTitle}
                          onChange={(e) => setDocGenTitle(e.target.value)}
                          placeholder="Title — e.g. DBMS Cheat Sheet"
                          className="rounded-lg border px-3 py-2 text-[13px] outline-none"
                          style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                        />
                        <textarea
                          value={docGenContent}
                          onChange={(e) => setDocGenContent(e.target.value)}
                          placeholder={
                            docGenFormat === "docx"
                              ? "Content — '# ' headings, '- ' bullets, '**bold**'. What you type is what the file holds."
                              : docGenFormat === "xlsx"
                                ? "One row per line, values separated by commas. First line = headers. e.g. Topic, Score\nNormalisation, 8\nJoins, 6"
                                : "Slides — '## ' starts a slide, '- ' bullets. e.g. ## Normalisation\n- 1NF: atomic values"
                          }
                          rows={5}
                          className="resize-y rounded-lg border px-3 py-2 text-[13px] outline-none"
                          style={{ borderColor: "var(--border)", background: "var(--surface-2)", color: "var(--text)" }}
                        />
                        <button
                          onClick={() => void runDocGenerate()}
                          disabled={disabled || docGenRunning || !docGenContent.trim()}
                          className="min-h-11 rounded-lg px-3 py-2 text-[13px] font-medium disabled:opacity-40"
                          style={{ background: "var(--accent)", color: "#fff" }}
                        >
                          {docGenRunning ? "Making…" : `Download .${docGenFormat}`}
                        </button>
                        <p className="text-[11.5px] leading-snug" style={{ color: "var(--text-faint)" }}>
                          No model needed — reading and making files is pure format work, so it works even with no
                          model live. The chat composer only accepts PDF/images, so this card is how Word, Excel and
                          Slides files get read or made for now.
                        </p>
                        {docGenError && (
                          <div className="rounded-lg px-3 py-2 text-[12.5px]" style={{ background: "var(--surface-2)", color: "#dc2626" }}>
                            {docGenError}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
