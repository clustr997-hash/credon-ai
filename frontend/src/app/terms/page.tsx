import type { Metadata } from "next";
import { MetaPage } from "@/components/meta-page";

export const metadata: Metadata = {
  title: "Terms of use",
  description:
    "Terms for using Credon AI: a free personal project with no paid tier and no uptime guarantee — acceptable use, AI output, agent mode and the code sandbox, and availability.",
  alternates: { canonical: "/terms" },
};

export default function TermsPage() {
  return (
    <MetaPage title="Terms of use" updated="1 December 2026">
      <p>Short version: use Credon honestly and it will be genuinely useful. Full version below.</p>
      <h2>1. The service</h2>
      <p>
        Credon AI provides an AI-assisted workspace: chat, research with web sources, document
        reading, exam prep, agentic code execution in a sandbox, and document exports. The core
        service is provided free of charge. Credon is a personal project, not a company product —
        there is no paid tier and no uptime guarantee.
      </p>
      <h2>2. Acceptable use</h2>
      <ul className="list">
        <li>Don&apos;t use Credon for illegal, harmful, or deceptive activity.</li>
        <li>Don&apos;t attempt to abuse, overload, or reverse the model providers Credon routes to.</li>
        <li>Don&apos;t submit malware to the code sandbox or attempt to escape it.</li>
        <li>Academic work: follow your institution&apos;s AI policy. Credon is a learning tool, not a cheating tool.</li>
      </ul>
      <h2>3. AI output</h2>
      <p>
        Answers are generated and can be wrong — sometimes confidently wrong. Verify important
        information — medical, legal, financial, or academic — before acting on it. Credon shows
        sources so you can check its work, and it will say so when it
        can&apos;t verify something instead of guessing. Nothing Credon says is professional advice.
      </p>
      <h2>4. Agent mode &amp; sandbox</h2>
      <p>
        Agent mode executes model-written Python in an isolated, timeout-bounded sandbox on the
        Credon engine, with network and filesystem restrictions. While we work hard to keep it
        safe, you run it at your own discretion. Agent jobs only run while the engine is up — on
        the free tier it can take up to a minute to wake.
      </p>
      <h2>5. Availability</h2>
      <p>
        Credon relies on free-tier model providers. Routes fail over automatically, but providers
        run out of balance or reject keys — when that happens, answers may be limited or delayed,
        and Credon will tell you instead of pretending otherwise. Check{" "}
        <a href="/status">status</a> for live health.
      </p>
      <h2>6. Your content</h2>
      <p>
        What you write and upload stays yours. Credon uses it only to answer you and, if you
        give feedback, to improve. Don&apos;t upload anything you don&apos;t have the right to
        share, and don&apos;t paste secrets or passwords into chat.
      </p>
      <h2>7. Changes</h2>
      <p>
        These terms may change; material updates appear in the <a href="/changelog">changelog</a>.
        Continued use means acceptance.
      </p>
    </MetaPage>
  );
}
