import type { Metadata } from "next";
import { MetaPage } from "@/components/meta-page";

export const metadata: Metadata = {
  title: "Privacy policy",
  description:
    "What Credon stores about you, in plain language: sign-in data, guest chats, profile and memory, uploaded files, and feedback — and that Credon never sells your data.",
  alternates: { canonical: "/privacy" },
};

export default function PrivacyPage() {
  return (
    <MetaPage title="Privacy policy" updated="1 December 2026">
      <p>
        Credon AI is a small, free service built by one person. This policy explains, in plain
        language, what happens to your data. Nothing here is legal padding — if a line below
        doesn&apos;t match what the product actually does, that&apos;s a bug, not a loophole.
      </p>

      <h2>What Credon stores about you</h2>
      <ul className="list">
        <li>
          <strong>If you sign in:</strong> your email and display name, through Firebase
          Authentication. Your chats are saved to your account (Firestore / the Credon
          engine&apos;s store) so they show up in the sidebar on any device.
        </li>
        <li>
          <strong>If you use Credon as a guest:</strong> no account is created. A random
          anonymous id is kept in your browser (local storage) so your guest chats can load
          back. Guest chats live in your browser and on the engine only for the session.
        </li>
        <li>
          <strong>Your profile and memory:</strong> name, subjects and notes you save in
          Settings → Profile, and things Credon learns from your feedback, are stored in your
          browser and with your account.
        </li>
        <li>
          <strong>Uploaded files:</strong> PDFs and images you attach are sent to the Credon
          engine so their text can be read. Files you save to Knowledge &amp; PDFs are kept
          with your account; anything else is used for that chat only. Scanned or image-only
          files Credon can&apos;t read are not stored — you&apos;ll see an honest
          &ldquo;can&apos;t read this&rdquo; note instead.
        </li>
        <li>
          <strong>Feedback:</strong> 👍 / 👎 taps (and any reason you add) are sent to the
          engine to improve answers.
        </li>
        <li>
          <strong>Push notifications:</strong> only if you enable them — a notification token
          is stored so Credon can reach your device.
        </li>
      </ul>

      <h2>What is sent to other services</h2>
      <p>
        To generate answers, your messages (and the content of documents you explicitly
        attach) are sent to the model providers Credon routes to — currently a free-tier
        fallback chain of DeepSeek, Groq and Gemini — and your search queries go to web
        search providers (Serper / LangSearch) so answers can cite live sources. Provider
        API keys live only as server-side environment variables on the backend; they are
        never in your browser, never in your data, and never shared with you or anyone else.
      </p>
      <p>
        Your messages are processed by those providers to produce answers, under their own
        privacy policies. Credon does not sell your data to anyone, and does not share it
        with third parties beyond the providers needed to answer you.
      </p>

      <h2>What we never do</h2>
      <ul className="list">
        <li>Sell your data. Ever.</li>
        <li>Train third-party models on your private documents or chats.</li>
        <li>Read your uploads unless you attach them or ask Credon to use them.</li>
      </ul>

      <h2>Deleting your data</h2>
      <p>
        Delete any chat from the sidebar, forget individual memories in Settings → Memory,
        or sign out and clear your browser data to remove guest history. For full account
        deletion, contact the site operator through the <a href="/help">Help page</a> — there
        is no self-serve delete button yet, and that&apos;s on the list to add.
      </p>

      <h2>Running Credon yourself</h2>
      <p>
        The code is open source. If you run the Credon engine on your own machine, your chats,
        uploads and memories stay on that machine unless you configure a cloud store yourself.
      </p>

      <h2>Questions</h2>
      <p>
        Reach us via the <a href="/help">Help page</a>. See also the live{" "}
        <a href="/status">status page</a> for what the backend is actually doing right now.
      </p>
    </MetaPage>
  );
}
