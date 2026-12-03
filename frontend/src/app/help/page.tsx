import type { Metadata } from "next";
import { MetaPage } from "@/components/meta-page";

export const metadata: Metadata = {
  title: "Help & FAQ",
  description:
    "How Credon works: guest use without an account, Skills for exam prep and research, Agent mode, reading PDFs and images, Tasks, exports, and what to do when an answer fails.",
  alternates: { canonical: "/help" },
};

const FAQS: { q: string; a: React.ReactNode }[] = [
  {
    q: "What is Credon, in one line?",
    a: (
      <p>
        One AI model that turns a question into finished, checked work — research with sources,
        exam prep, document reading, and small jobs done end to end. See{" "}
        <a href="/about">About Credon</a> for the honest state of what it is and isn&apos;t yet.
      </p>
    ),
  },
  {
    q: "Do I need an account?",
    a: (
      <p>
        No — you can try Credon as a guest straight from the home page, no signup. Guest chats
        live in your browser. Create a free account to save chats to your account so they show
        up in the sidebar on any device.
      </p>
    ),
  },
  {
    q: "How do I get the best answers?",
    a: (
      <p>
        Ask one clear question at a time and say what the answer is for — an exam, a thesis, a
        decision. Credon checks the live web and shows sources so you can check its work. If an
        answer looks wrong, tap <strong>Regenerate</strong> or ask a follow-up —
        Credon will try again rather than repeat itself.
      </p>
    ),
  },
  {
    q: "What are Skills?",
    a: (
      <>
        Named jobs on the empty chat screen, each with a finished output — not just chat.{" "}
        <strong>Exam prep</strong> takes your topic (and notes, if you paste them) and returns a
        cheat-sheet PDF plus a 10-question quiz. <strong>Research report</strong> writes a sourced
        report with a list of what it could not verify. <strong>Build a small tool</strong> writes
        working code as files and shows you it running. <strong>Answer Refinery</strong> takes
        answers you pasted in from other AIs, critiques each one, and tailors them into one best
        answer scored 0–1 against what you actually wanted. If no model is available, a skill
        says so plainly instead of faking the result.
      </>
    ),
  },
  {
    q: "What can Agent mode do?",
    a: (
      <p>
        Flip to <strong>Agent</strong> and give it a goal instead of a question. Credon drafts a
        plan, searches the web, writes files, runs Python in a sandbox, and delivers a report —
        streamed live in the Plan / Terminal / Files / Report panel. You can reply with
        follow-ups like <em>“now change the chart to a bar chart”</em> and it iterates.
      </p>
    ),
  },
  {
    q: "Why does Agent mode say the engine is waking up?",
    a: (
      <p>
        Agent jobs need the Credon engine (backend), which runs on a free tier that sleeps when
        idle. The first request can take up to a minute while it wakes — Credon retries once
        automatically. If it still fails, wait a moment and tap <strong>Regenerate</strong>, or
        check the <a href="/status">status page</a> to see if the engine is actually up.
      </p>
    ),
  },
  {
    q: "How does exam prep work?",
    a: (
      <p>
        Type <code>/studyplan</code>, <code>/flashcards</code> or <code>/quiz</code> followed by
        your subject — for example <code>/studyplan DBMS unit 3, exam in 6 days</code>. Credon
        builds a day-by-day plan, generates flashcards, or quizzes you and tracks the topics
        you get wrong. <code>/summarize</code> condenses long text or an attached document.
      </p>
    ),
  },
  {
    q: "How do I read PDFs and images?",
    a: (
      <p>
        Tap the <strong>+</strong> button in the chat box and attach a file, or open{" "}
        <strong>Knowledge &amp; PDFs</strong> in the sidebar to keep a permanent library.
        Text-based PDFs are read and can be quoted back; images get a short description of
        what&apos;s in them. Scanned or image-only PDFs Credon can&apos;t read are marked
        honestly instead of guessed at — try a text-based PDF in that case.
      </p>
    ),
  },
  {
    q: "What are Tasks and the Export center?",
    a: (
      <p>
        In the sidebar, <strong>Tasks</strong> saves checklists Credon pulls out of its answers,
        and <strong>Export center</strong> turns chats into files. Long answers also get an{" "}
        <strong>Open in workspace</strong> button, where you can export a clean PDF or
        PowerPoint deck.
      </p>
    ),
  },
  {
    q: "What is the avatar at the top, and what are looks?",
    a: (
      <p>
        The Credon mark at the top of the chat is a live avatar: it shows what Credon is doing
        right now (thinking, searching, writing) instead of a plain spinner. Tap it to open the
        Activity panel — what&apos;s running, upcoming, and anything waiting on you. Under{" "}
        <strong>Change Credon&apos;s look</strong> you can pick one of ten built-in looks; the
        choice is saved and shows up everywhere.
      </p>
    ),
  },
  {
    q: "What does the message row under each answer do?",
    a: (
      <p>
        Every answer has <strong>Copy</strong>, <strong>Share</strong>, <strong>Read aloud</strong>,{" "}
        <strong>Regenerate</strong>, 👍 and 👎. Share opens your device&apos;s share sheet (or
        copies the answer if sharing isn&apos;t available). 👍 / 👎 tells Credon what worked —
        it learns from that feedback.
      </p>
    ),
  },
  {
    q: "My answer failed or looks wrong. What do I do?",
    a: (
      <p>
        First tap <strong>Regenerate</strong> — the engine may have been waking up. If answers
        keep failing, open the <a href="/status">status page</a>: if every model provider shows
        down (for example DeepSeek out of balance), no retry will fix it until the operator
        adds a key or a top-up. If you&apos;re offline, Credon will say so at the top of the
        chat and save your draft locally until you&apos;re back.
      </p>
    ),
  },
  {
    q: "Is my data private?",
    a: (
      <p>
        Your profile, prompts and guest chats stay on your device. Signed-in chats are saved to
        your account so they sync. Messages you send are processed by the model providers to
        generate answers. We never sell data. See the{" "}
        <a href="/privacy">privacy policy</a>.
      </p>
    ),
  },
  {
    q: "Keyboard shortcuts?",
    a: (
      <p>
        <strong>⌘K / Ctrl+K</strong> new chat · <strong>/</strong> commands in the composer ·{" "}
        <strong>Enter</strong> send · <strong>Shift+Enter</strong> newline · <strong>Esc</strong>{" "}
        close menus.
      </p>
    ),
  },
];

/* FAQ structured data. Plain-text answers, kept faithful to the visible
 * answers above. The avatar answer omits the look count on purpose so the
 * count lives in exactly one place (the visible answer above). */
const FAQ_JSON_LD = {
  "@context": "https://schema.org",
  "@type": "FAQPage",
  mainEntity: [
    {
      "@type": "Question",
      name: "What is Credon, in one line?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "One AI model that turns a question into finished, checked work — research with sources, exam prep, document reading, and small jobs done end to end.",
      },
    },
    {
      "@type": "Question",
      name: "Do I need an account?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "No — you can try Credon as a guest straight from the home page, no signup. Guest chats live in your browser. Create a free account to save chats to your account so they show up in the sidebar on any device.",
      },
    },
    {
      "@type": "Question",
      name: "How do I get the best answers?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Ask one clear question at a time and say what the answer is for — an exam, a thesis, a decision. Credon checks the live web and shows sources so you can check its work. If an answer looks wrong, tap Regenerate or ask a follow-up.",
      },
    },
    {
      "@type": "Question",
      name: "What are Skills?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Named jobs on the empty chat screen, each with a finished output — not just chat. Exam prep returns a cheat-sheet PDF plus a 10-question quiz. Research report writes a sourced report with a list of what it could not verify. Build a small tool writes working code as files and shows it running. Answer Refinery takes answers pasted in from other AIs, critiques each one, and tailors them into one best answer scored 0–1 against what you actually wanted.",
      },
    },
    {
      "@type": "Question",
      name: "What can Agent mode do?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Flip to Agent and give it a goal instead of a question. Credon drafts a plan, searches the web, writes files, runs Python in a sandbox, and delivers a report — streamed live in the Plan / Terminal / Files / Report panel.",
      },
    },
    {
      "@type": "Question",
      name: "Why does Agent mode say the engine is waking up?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Agent jobs need the Credon engine (backend), which runs on a free tier that sleeps when idle. The first request can take up to a minute while it wakes — Credon retries once automatically.",
      },
    },
    {
      "@type": "Question",
      name: "How does exam prep work?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Type /studyplan, /flashcards or /quiz followed by your subject — for example /studyplan DBMS unit 3, exam in 6 days. Credon builds a day-by-day plan, generates flashcards, or quizzes you and tracks the topics you get wrong. /summarize condenses long text or an attached document.",
      },
    },
    {
      "@type": "Question",
      name: "How do I read PDFs and images?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Tap the + button in the chat box and attach a file, or open Knowledge & PDFs in the sidebar to keep a permanent library. Text-based PDFs are read and can be quoted back; images get a short description of what is in them. Scanned or image-only PDFs Credon cannot read are marked honestly instead of guessed at.",
      },
    },
    {
      "@type": "Question",
      name: "What are Tasks and the Export center?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "In the sidebar, Tasks saves checklists Credon pulls out of its answers, and Export center turns chats into files. Long answers also get an Open in workspace button, where you can export a clean PDF or PowerPoint deck.",
      },
    },
    {
      "@type": "Question",
      name: "What is the avatar at the top, and what are looks?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "The Credon mark at the top of the chat is a live avatar: it shows what Credon is doing right now (thinking, searching, writing) instead of a plain spinner. Tap it to open the Activity panel. Under Change Credon's look you can pick a built-in look; the choice is saved and shows up everywhere.",
      },
    },
    {
      "@type": "Question",
      name: "What does the message row under each answer do?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Every answer has Copy, Share, Read aloud, Regenerate, thumbs up and thumbs down. Share opens your device's share sheet (or copies the answer if sharing is not available). Thumbs up / thumbs down tells Credon what worked — it learns from that feedback.",
      },
    },
    {
      "@type": "Question",
      name: "My answer failed or looks wrong. What do I do?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "First tap Regenerate — the engine may have been waking up. If answers keep failing, open the status page: if every model provider shows down (for example DeepSeek out of balance), no retry will fix it until the operator adds a key or a top-up.",
      },
    },
    {
      "@type": "Question",
      name: "Is my data private?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Your profile, prompts and guest chats stay on your device. Signed-in chats are saved to your account so they sync. Messages you send are processed by the model providers to generate answers. Credon never sells data. See the privacy policy.",
      },
    },
    {
      "@type": "Question",
      name: "Keyboard shortcuts?",
      acceptedAnswer: {
        "@type": "Answer",
        text: "Ctrl+K (or Cmd+K) for a new chat, / for commands in the composer, Enter to send, Shift+Enter for a newline, Esc to close menus.",
      },
    },
  ],
};

export default function HelpPage() {
  return (
    <MetaPage title="Help & FAQ">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(FAQ_JSON_LD) }}
      />
      <div className="space-y-4">
        {FAQS.map((faq) => (
          <details key={faq.q} className="group rounded-2xl border border-stone-900/[0.07] bg-white p-5 shadow-sm [&_code]:rounded [&_code]:bg-stone-100 [&_code]:px-1.5 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[13px]">
            <summary className="cursor-pointer list-none text-[15.5px] font-semibold marker:hidden">
              <span className="mr-2 text-[#b4552e] transition-transform group-open:rotate-90 inline-block">›</span>
              {faq.q}
            </summary>
            <div className="mt-3 space-y-3 border-t border-stone-900/[0.06] pt-3 text-[14.5px] leading-relaxed text-stone-600">
              {faq.a}
            </div>
          </details>
        ))}
      </div>
      <p className="mt-8 text-[13.5px] text-stone-500">
        Still stuck? Check the <a href="/status">status page</a> first — most failures right now
        are a provider being down, and that page says so plainly.
      </p>
    </MetaPage>
  );
}
