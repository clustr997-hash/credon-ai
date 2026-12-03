import type { Metadata } from "next";
import { MetaPage } from "@/components/meta-page";

export const metadata: Metadata = {
  title: "Changelog",
  description:
    "What shipped in Credon, release by release — every entry is a real change from the project history, from the one-model rewrite to distillation training data and upload fixes.",
  alternates: { canonical: "/changelog" },
};

/* Every entry below is a real commit in this repo (git log) — dates are
 * commit dates, wording is the commit subject. Nothing invented. */

const RELEASES = [
  {
    date: "3 December 2026",
    tag: "Phone-test rounds 2 & 3, and Credon's own model starts training",
    items: [
      "Agent workspace: a visible Plan / Terminal / Browser / Files panel, workspace above the answer",
      "Tables scroll on phones with a sticky first column instead of cutting off the right columns",
      "Refine works directly from the document instead of asking for another prompt",
      "Streaming fix: the finished answer no longer collapses to a single dot",
      "Avatar reacts to what Credon is doing (thinking, working, celebrating, sorry) with ten looks to pick from",
      "Home suggestions are pinned to what you actually asked about",
      "Anti-hallucination guard: invented models and fake scores are stripped from answers",
      "Credon's own model: bake-off picked Granite 4.2 8B, and the QLoRA fine-tune notebook is training on Kaggle",
    ],
  },
  {
    date: "2 December 2026",
    tag: "Credon sees, reads and builds for real",
    items: [
      "Vision: Credon can read pictures and images inside PDFs",
      "Real document PDFs: cheat-sheets and quizzes generate as files, not chat-history dumps",
      "Skills audit: every Skills card traced to a real route or agent job",
      "Summarising grounds on the attached document itself instead of web-searching for a summariser",
      "Agent steps that are deliberately deferred no longer render as failures",
      "Live Activity: the avatar status follows the real engine state instead of sitting on “Ready”",
    ],
  },
  {
    date: "1 December 2026",
    tag: "Credon learns to be its own model",
    items: [
      "Distillation batch 2: training data grows 50 → 100 examples, eval set 20 → 50 questions, zero train/eval overlap",
      "Colab QLoRA pilot notebook: Qwen3-8B fine-tune on a free T4 GPU, 3 epochs, adapter saved to Drive",
      "Distillation pilot batch 1: first 50 teacher-written examples (concepts, study plans, cited research, Hinglish) + 20-question blind eval set",
      "Upload fix: attachments get real previews, text-less files get an honest “can’t read this” note instead of a guess",
      "Message actions always visible on touch devices — Copy · Share · Read aloud · Regenerate · 👍 · 👎",
      "Official Credon logo mark replaces the smiley-face avatar everywhere",
      "Free-tier model fallback chain: DeepSeek → Groq (gpt-oss-20b) → Gemini (2.5-flash), failing fast on 401/402",
      "Self-questions answered properly (“What do you do” no longer goes to web search) and source titles are real everywhere",
      "Health check now tests real model generation, not just key validity — a dead balance shows as down",
      "PDF and chat typography: Inter font, real hierarchy, clickable citations, no garbled glyphs",
    ],
  },
  {
    date: "30 November 2026",
    tag: "One model, correct answers",
    items: [
      "One real model: the model list is now exactly one “credon” instead of a renamed-provider menu",
      "Exam-prep PDF fix: agent uses a fast model with a longer timeout and honest failure instead of echoing its work log",
      "“Can’t reach any model” on cold start fixed",
      "Agent mode fixed for exam prep (cheat-sheet PDF + quiz)",
      "Credon avatar like Muse: working scene, live status line, tap for activity, changeable look",
      "Answer quality: coherent sources, real citations, honest follow-ups instead of repeating the previous answer",
    ],
  },
  {
    date: "September 2026",
    tag: "Persistent Cognitive Loop",
    items: [
      "Persistent Cognitive Loop v0.1 with live observability",
    ],
  },
  {
    date: "August 2026",
    tag: "The workspace release",
    items: [
      "Credon product shell redesign",
      "Capability-gated agent architecture and tools",
      "Sources tagged by type — knowledge vs web",
      "Public Credon model family exposed in chat",
    ],
  },
  {
    date: "July 2026",
    tag: "Seeing uploads",
    items: [
      "Image vision context for uploads",
    ],
  },
];

export default function ChangelogPage() {
  return (
    <MetaPage title="Changelog">
      <p className="!mt-0 text-[15px] leading-relaxed text-stone-600">
        What actually shipped, in the order it shipped. No version numbers — this is a
        personal project, and dates are the honest record.
      </p>
      {RELEASES.map((release) => (
        <section key={release.date} className="rounded-2xl border border-stone-900/[0.07] bg-white p-6 shadow-sm">
          <div className="flex flex-wrap items-baseline gap-3">
            <h2 className="!mt-0 text-xl font-semibold">{release.tag}</h2>
            <span className="text-[13px] text-stone-400">{release.date}</span>
          </div>
          <ul className="list mt-4">
            {release.items.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      ))}
    </MetaPage>
  );
}
