import type { Metadata } from "next";
import { MetaPage } from "@/components/meta-page";

export const metadata: Metadata = {
  title: "About Credon",
  description:
    "Credon is one person's own AI, built by Swapnil: an assistant that does finished work instead of just chatting — research with real sources, exam prep, document reading, and small jobs carried out end to end.",
  alternates: { canonical: "/about" },
};

export default function AboutPage() {
  return (
    <MetaPage title="About Credon" updated="1 December 2026">
      <p>
        Credon is one person&apos;s own AI — built by Swapnil, a third-year engineering student,
        because he wanted an assistant that does finished work instead of just chatting: research
        with real sources, exam prep with study plans and quizzes, documents read and explained,
        and small jobs carried out end to end.
      </p>

      <h2>One model, not a wrapper</h2>
      <p>
        Credon answers as a single model called <strong>credon</strong>. There is no menu of
        borrowed model names to pick from — one model, one voice, and it shows its sources so
        you can check its work.
      </p>
      <p>
        Honest status: Credon does not have its own trained model <em>yet</em>. Today it runs on
        a temporary engine — a free-tier fallback chain (DeepSeek, then Groq, then Gemini) with
        live web search — while its own model is being built. The live{" "}
        <a href="/status">status page</a> shows exactly which of those providers are up right
        now. When every provider is down, Credon says so instead of faking an answer.
      </p>

      <h2>Learning to be its own mind</h2>
      <p>
        The plan is for Credon to learn from its own training data, not just rent answers from
        other models. A first dataset of 500 teacher-written examples — concepts, study plans,
        cited research and Hinglish answers — is complete, with a 50-question blind test set
        that is never trained on. A bake-off on a free Kaggle GPU picked Granite 4.2 8B as the
        base model, and the first QLoRA fine-tune is running there now. When that model is
        ready, it takes over from the temporary engine.
      </p>

      <h2>What Credon is for</h2>
      <ul className="list">
        <li>
          <strong>Exam prep:</strong> study plans, flashcards and quizzes that track what you
          get wrong — start with <code>/studyplan</code>, <code>/flashcards</code> or{" "}
          <code>/quiz</code> in chat.
        </li>
        <li>
          <strong>Research:</strong> questions answered against the live web, with sources you
          can open.
        </li>
        <li>
          <strong>Agent jobs:</strong> give it a goal and it plans, searches, runs code in a
          sandbox and hands back a finished report.
        </li>
        <li>
          <strong>Your documents:</strong> attach PDFs and images; Credon reads the text and
          answers from it.
        </li>
      </ul>

      <h2>Free, and staying that way</h2>
      <p>
        Credon is free to use — no signup needed to try it, an account only to save your chats.
        It runs on free-tier providers, which is also its biggest limit: when a provider runs
        out of balance, answers get worse, and the only fix is a key or a top-up. That&apos;s
        stated plainly on the status page rather than hidden.
      </p>

      <h2>Where it&apos;s going</h2>
      <p>
        The goal is an AI that is the best at one thing — turning a question into finished,
        checked work — instead of another general chatbot. Progress is public: see the{" "}
        <a href="/changelog">changelog</a> for what actually shipped, and the{" "}
        <a href="/help">help page</a> for how to use what&apos;s there today.
      </p>
    </MetaPage>
  );
}
