"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { onAuthStateChanged } from "firebase/auth";
import { firebaseAuth } from "@/lib/firebase-client";
import { CredonMark } from "@/components/logo";
import { CredonAvatar } from "@/components/credon-avatar";

/* ═══════════════════════════════════════════════════════════
   Credon landing — editorial / index system.
   One paper colour, one ink, one ember accent. One left edge
   (max-w-6xl, same padding everywhere). Hairlines instead of
   cards, numbers instead of icon tiles, square buttons instead
   of pills, flat colour instead of gradients. Type does the
   work: Instrument Serif display, Inter body, JetBrains Mono
   for labels and numbers.
   ═══════════════════════════════════════════════════════════ */

/* ── scroll reveal ── */
function useReveal<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setShown(true);
          io.disconnect();
        }
      },
      { threshold: 0.15 }
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);
  return { ref, shown };
}

function Reveal({
  children,
  className = "",
  delay = "",
}: {
  children: React.ReactNode;
  className?: string;
  delay?: string;
}) {
  const { ref, shown } = useReveal<HTMLDivElement>();
  return (
    <div ref={ref} className={`${shown ? `anim-fade-up ${delay}` : "opacity-0"} ${className}`}>
      {children}
    </div>
  );
}

/* Section eyebrow — the one repeated mark on the page:
   a short ember rule, a mono index, a mono label. */
function Eyebrow({ index, label }: { index: string; label: string }) {
  return (
    <p className="flex items-center gap-3 font-mono text-[12px] font-medium uppercase tracking-[0.16em] text-ember-deep">
      <span aria-hidden className="h-px w-8 bg-ember" />
      <span>
        {index} — {label}
      </span>
    </p>
  );
}

const NAV_LINKS = [
  { label: "How it works", href: "#how" },
  { label: "Jobs", href: "#capabilities" },
  { label: "Agent", href: "#agent" },
  { label: "Engine", href: "#models" },
];

const JOBS: {
  title: string;
  line: string;
  sample: string;
}[] = [
  {
    title: "Exam prep",
    line: "Notes and past papers in, a study plan, cheat sheet and quiz out — built around what you get wrong.",
    sample: "Make a 7-day study plan for DBMS unit 1",
  },
  {
    title: "Research with live sources",
    line: "Credon searches the live web and links every claim, so you can check the source yourself.",
    sample: "Explain how transformers work, with sources",
  },
  {
    title: "Documents",
    line: "Attach a PDF and ask about it — Credon answers from the file's own text, not from a guess.",
    sample: "Summarise this PDF and quiz me on it",
  },
  {
    title: "Agent jobs",
    line: "Give it a goal and it plans the work, writes the code as files, and shows you every step. Code runs only after you approve it — once, with a timeout, not in a sandbox.",
    sample: "Build a small expense calculator for me",
  },
  {
    title: "Answer Refinery",
    line: "Paste answers from other AIs and Credon scores them against what you actually asked for, then blends the best parts.",
    sample: "Compare these two answers and blend the best",
  },
  {
    title: "Skills",
    line: "Focused tools for student jobs — exam prep, PDFs, research, code review — each one does a finished job.",
    sample: "Review my code and point out the bugs",
  },
];

const TRY_PROMPTS = [
  "Explain transformers simply",
  "Make a 7-day DBMS study plan",
  "Quiz me on operating systems",
];

const HOW_STEPS = [
  {
    n: "01",
    title: "You ask",
    line: "Type a question or attach a PDF. No signup needed to try.",
  },
  {
    n: "02",
    title: "Credon checks",
    line: "It searches the live web, reads your file, and plans the work before answering.",
  },
  {
    n: "03",
    title: "Finished work back",
    line: "An answer with sources, a plan, or a cheat sheet — or an honest “I can't reach a model right now” instead of a made-up answer.",
  },
];

const AGENT_STEPS = ["Plan", "Research", "Code", "Report"];

const AGENT_POINTS = [
  "Plans multi-step workflows before touching anything",
  "Runs approved Python once, with a timeout — a locked-down execution sandbox lands with the Browser Service, not before",
  "Streams every step live — nothing hidden",
  "Synthesizes a final report with sources",
];

/* Fallback chain — roles only, never a hardcoded "live" badge: which
 * provider is actually answering changes as free-tier balances run out,
 * and the live /status page is the only honest source for that. */
const PROVIDERS = [
  { name: "DeepSeek", role: "First in line — the temporary engine" },
  { name: "Groq", role: "Fallback if DeepSeek is unreachable" },
  { name: "Gemini", role: "Fallback if Groq is unreachable" },
];

export default function LandingPage() {
  const router = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);
  const [heroQuery, setHeroQuery] = useState("");
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState("");

  /* Is this browser signed in? Firebase restores auth async from
   * storage, so currentUser can be null on first paint even for a
   * signed-in user — wait briefly for a user to appear before calling
   * it signed-out. A slow restore still falls back to guest, but the
   * draft below is never auto-sent, so the worst case is "opens with
   * the prompt in the composer", not "sent as a guest". */
  function waitForSignedIn(timeoutMs = 1500): Promise<boolean> {
    // Local const so TS narrows the nullable import inside the closure.
    const auth = firebaseAuth;
    if (!auth) return Promise.resolve(false);
    if (auth.currentUser) return Promise.resolve(true);
    return new Promise((resolve) => {
      let done = false;
      const finish = (value: boolean) => {
        if (done) return;
        done = true;
        resolve(value);
      };
      const unsub = onAuthStateChanged(auth, (user) => {
        if (user) {
          unsub();
          finish(true);
        }
        // A null callback is not proof of signed-out (restore may still
        // be in flight) — keep waiting for the timeout.
      });
      window.setTimeout(() => {
        unsub();
        finish(false);
      }, timeoutMs);
    });
  }

  async function launch(query: string, skill?: string) {
    if (!query.trim() || launching) return;
    setLaunching(true);
    setLaunchError("");
    // Signed-in users must NOT be marked as guests: the old code set
    // credon-guest=1 unconditionally, so /app booted a guest session
    // (and auto-sent the prompt as that guest) even in a browser where
    // the user was signed in. And nothing is ever auto-sent any more:
    // the prompt is stored as a DRAFT that /app puts in the composer,
    // unsent, with the skill noted — the user taps Send.
    const signedIn = await waitForSignedIn();
    try {
      localStorage.setItem(
        "credon-pending-draft",
        JSON.stringify({ text: query.trim(), skill: skill ?? null })
      );
      // Retire the old auto-send key so a stale one can never fire.
      localStorage.removeItem("credon-pending-query");
      if (signedIn) localStorage.removeItem("credon-guest");
      else localStorage.setItem("credon-guest", "1");
    } catch {
      setLaunching(false);
      setLaunchError(
        "Your browser blocked saving the question. Open Credon directly and ask it there — nothing was lost, the question just wasn't carried over."
      );
      return;
    }
    router.push("/app");
  }

  return (
    <div className="min-h-dvh bg-paper font-sans text-ink antialiased">
      {/* ═══ NAV — flat bar, hairline bottom, no pill, no blur ═══ */}
      <header className="border-b border-ink/10 bg-paper">
        <nav aria-label="Primary" className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-5 sm:px-8">
          <Link href="/" className="flex items-center gap-2.5 transition-opacity hover:opacity-70" aria-label="Credon AI — home">
            <CredonMark size={28} />
            <span className="text-[17px] font-semibold tracking-tight">
              Credon<span className="font-normal text-stone-400"> AI</span>
            </span>
          </Link>

          <div className="hidden items-center gap-7 lg:flex">
            {NAV_LINKS.map((link) => (
              <a
                key={link.href}
                href={link.href}
                className="text-sm text-stone-600 transition-colors hover:text-ink"
              >
                {link.label}
              </a>
            ))}
          </div>

          <div className="flex items-center gap-5">
            <Link
              href="/login"
              className="hidden text-sm font-medium text-stone-700 transition-colors hover:text-ink sm:block"
            >
              Sign in
            </Link>
            <Link
              href="/register"
              className="rounded-md bg-ink px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-stone-800"
            >
              Start free
            </Link>
            <button
              type="button"
              className="flex h-10 w-10 items-center justify-center rounded-md border border-ink/10 text-ink lg:hidden"
              aria-expanded={menuOpen}
              aria-label={menuOpen ? "Close menu" : "Open menu"}
              onClick={() => setMenuOpen((v) => !v)}
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className="h-5 w-5" aria-hidden>
                {menuOpen ? <path d="M6 6l12 12M18 6 6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
              </svg>
            </button>
          </div>
        </nav>

        {/* Mobile menu — plain stacked links, no drawer theatrics */}
        {menuOpen && (
          <div className="border-t border-ink/10 px-5 pb-5 pt-3 sm:px-8 lg:hidden">
            <ul className="space-y-1">
              {NAV_LINKS.map((link) => (
                <li key={link.href}>
                  <a
                    href={link.href}
                    onClick={() => setMenuOpen(false)}
                    className="block rounded-md px-2 py-2.5 text-[15px] font-medium text-stone-700 hover:bg-ink/[0.04] hover:text-ink"
                  >
                    {link.label}
                  </a>
                </li>
              ))}
              <li>
                <Link
                  href="/login"
                  className="block rounded-md px-2 py-2.5 text-[15px] font-medium text-stone-700 hover:bg-ink/[0.04] hover:text-ink sm:hidden"
                >
                  Sign in
                </Link>
              </li>
            </ul>
          </div>
        )}
      </header>

      <main id="main">
        {/* ═══ HERO — flat paper, left-aligned, avatar as a figure ═══ */}
        <section className="mx-auto max-w-6xl px-5 pb-16 pt-14 sm:px-8 md:pb-24 md:pt-20">
          <div className="grid gap-12 lg:grid-cols-12 lg:gap-10">
            <div className="lg:col-span-7">
              <p className="anim-fade-up flex items-center gap-3 font-mono text-[12px] font-medium uppercase tracking-[0.16em] text-ember-deep">
                <span aria-hidden className="h-px w-8 bg-ember" />
                Credon AI — Research · Reason · Build
              </p>

              <h1 className="anim-fade-up d-1 mt-6 font-display text-display text-ink">
                One question in.
                <br />
                <em className="italic text-ember-deep">Finished work out.</em>
              </h1>

              <p className="anim-fade-up d-2 mt-6 max-w-xl text-lede text-stone-600">
                Credon is an AI that researches the live web, reads your documents, and does the
                job — with sources you can check, and an honest answer when it can&rsquo;t.
              </p>

              {/* Working hero composer — a rule, not a card */}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void launch(heroQuery);
                }}
                className="anim-fade-up d-3 mt-10 max-w-xl"
              >
                <label
                  htmlFor="hero-ask"
                  className="font-mono text-[12px] font-medium uppercase tracking-[0.16em] text-stone-500"
                >
                  Ask Credon
                </label>
                <div className="mt-2 flex items-end gap-3 border-b-2 border-ink pb-2 transition-colors focus-within:border-ember">
                  <input
                    id="hero-ask"
                    value={heroQuery}
                    onChange={(e) => setHeroQuery(e.target.value)}
                    placeholder="Research, code, exam prep…"
                    aria-label="Ask Credon anything"
                    className="h-11 min-w-0 flex-1 bg-transparent text-[16px] text-ink outline-none placeholder:text-stone-400"
                  />
                  <button
                    type="submit"
                    disabled={!heroQuery.trim() || launching}
                    className="flex h-11 shrink-0 items-center gap-2 rounded-md bg-ink px-5 text-[15px] font-medium text-white transition-colors hover:bg-stone-800 disabled:opacity-40"
                  >
                    {launching ? (
                      <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />
                    ) : (
                      "Ask →"
                    )}
                  </button>
                </div>
                {launchError ? (
                  <p role="alert" className="mt-3 text-[13.5px] leading-relaxed text-ember-deep">
                    {launchError}{" "}
                    <Link href="/app" className="font-medium underline underline-offset-2">
                      Open Credon →
                    </Link>
                  </p>
                ) : (
                  <p className="mt-3 text-[13px] text-stone-400">
                    Free to start · no signup needed to try
                  </p>
                )}
              </form>

              {/* Try prompts — a numbered index, not pills */}
              <div className="anim-fade-up d-4 mt-10 max-w-xl">
                <p className="font-mono text-[12px] font-medium uppercase tracking-[0.16em] text-stone-500">
                  Try one
                </p>
                <div className="mt-3">
                  {TRY_PROMPTS.map((prompt, i) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => void launch(prompt)}
                      disabled={launching}
                      className="group flex w-full items-baseline gap-4 border-t border-ink/10 py-3 text-left transition-colors last:border-b hover:bg-ink/[0.02] disabled:opacity-40"
                    >
                      <span className="font-mono text-[12px] text-ember">{String(i + 1).padStart(2, "0")}</span>
                      <span className="text-[15px] font-medium text-stone-800 group-hover:text-ink">{prompt}</span>
                      <span aria-hidden className="ml-auto text-stone-400 transition-transform group-hover:translate-x-0.5 group-hover:text-ember">
                        →
                      </span>
                    </button>
                  ))}
                </div>
                <p className="mt-5 text-[14px] text-stone-500">
                  <Link href="/app" className="font-medium text-ember-deep hover:underline">
                    Open Credon →
                  </Link>
                  <span aria-hidden className="mx-2 text-stone-300">·</span>
                  <Link href="/register" className="font-medium text-stone-700 hover:underline">
                    Create an account
                  </Link>{" "}
                  to save everything
                </p>
              </div>
            </div>

            {/* The character, as a figure — flat frame, no glow, no gradient ring */}
            <figure className="anim-fade-up d-2 lg:col-span-5">
              <div className="flex flex-col items-center border border-ink/10 bg-white px-6 py-10">
                <CredonAvatar size={168} />
                <figcaption className="mt-6 text-center">
                  <span className="block text-[15px] font-semibold tracking-tight">Credon</span>
                  <span className="mt-1 block font-mono text-[11px] uppercase tracking-[0.16em] text-stone-400">
                    Research · Reason · Build
                  </span>
                </figcaption>
              </div>
              <p className="mt-4 max-w-sm text-[13.5px] leading-relaxed text-stone-500 lg:ml-auto lg:text-right">
                One workspace, not a chatbot window — research, documents, code and agent jobs
                in the same place.
              </p>
            </figure>
          </div>
        </section>

        {/* ═══ HOW IT WORKS — numbered rows, hairlines, no cards ═══ */}
        <section id="how" className="scroll-mt-24 border-t border-ink/10">
          <div className="mx-auto max-w-6xl px-5 py-16 sm:px-8 md:py-24">
            <Reveal>
              <Eyebrow index="01" label="How it works" />
              <h2 className="mt-5 max-w-xl font-display text-h2 text-ink">
                Ask. Credon checks. Work comes back.
              </h2>
            </Reveal>
            <div className="mt-10">
              {HOW_STEPS.map((step, i) => (
                <Reveal key={step.n} delay={i === 1 ? "d-1" : i === 2 ? "d-2" : ""}>
                  <div className="grid gap-1 border-t border-ink/10 py-6 last:border-b sm:grid-cols-[3.5rem_1fr] sm:gap-6">
                    <span className="font-mono text-[13px] text-ember">{step.n}</span>
                    <div>
                      <h3 className="text-[17px] font-semibold tracking-tight text-ink">{step.title}</h3>
                      <p className="mt-1 max-w-2xl text-[14.5px] leading-relaxed text-stone-600">{step.line}</p>
                    </div>
                  </div>
                </Reveal>
              ))}
            </div>
          </div>
        </section>

        {/* ═══ JOBS — a numbered index, not a card grid ═══ */}
        <section id="capabilities" className="scroll-mt-24 border-t border-ink/10">
          <div className="mx-auto max-w-6xl px-5 py-16 sm:px-8 md:py-24">
            <Reveal>
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                  <Eyebrow index="02" label="What Credon does" />
                  <h2 className="mt-5 max-w-xl font-display text-h2 text-ink">
                    Six jobs it actually does.
                  </h2>
                </div>
                <p className="max-w-sm text-[14.5px] leading-relaxed text-stone-500">
                  Everything below works today. Nothing here is a mockup, a roadmap promise, or a
                  feature from another product.
                </p>
              </div>
            </Reveal>

            <div className="mt-10">
              {JOBS.map((job, i) => (
                <Reveal key={job.title} delay={i % 2 === 1 ? "d-1" : ""}>
                  <div className="grid gap-1 border-t border-ink/10 py-6 last:border-b sm:grid-cols-[3.5rem_1fr_auto] sm:items-baseline sm:gap-6">
                    <span className="font-mono text-[13px] text-stone-400">
                      {String(i + 1).padStart(2, "0")}
                    </span>
                    <div className="min-w-0">
                      <h3 className="text-[17px] font-semibold tracking-tight text-ink">{job.title}</h3>
                      <p className="mt-1 max-w-2xl text-[14.5px] leading-relaxed text-stone-600">
                        {job.line}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void launch(job.sample, job.title)}
                      disabled={launching}
                      className="group inline-flex items-center gap-1.5 self-start py-2 text-[14px] font-medium text-ember-deep transition-colors hover:text-ember disabled:opacity-40 sm:mt-0.5"
                      title={`Ask Credon: ${job.sample}`}
                    >
                      Try it
                      <span aria-hidden className="transition-transform group-hover:translate-x-0.5">→</span>
                    </button>
                  </div>
                </Reveal>
              ))}
            </div>
          </div>
        </section>

        {/* ═══ AGENT — hairline stepper, real terminal, plain rows ═══ */}
        <section id="agent" className="scroll-mt-24 border-t border-ink/10">
          <div className="mx-auto max-w-6xl px-5 py-16 sm:px-8 md:py-24">
            <Reveal>
              <Eyebrow index="03" label="Agent mode" />
              <h2 className="mt-5 max-w-2xl font-display text-h2 text-ink">
                Give it a goal. Watch the plan unfold.
              </h2>
              <p className="mt-4 max-w-xl leading-relaxed text-stone-600">
                Flip one switch and Credon stops answering sentence-by-sentence and starts working
                like an engineer — drafting a plan, searching, computing, and delivering the
                finished result.
              </p>
            </Reveal>

            {/* The four agent phases, on one rule */}
            <Reveal delay="d-1">
              <ol className="mt-10 grid grid-cols-2 gap-x-6 gap-y-5 border-t-2 border-ink pt-5 sm:grid-cols-4">
                {AGENT_STEPS.map((step, i) => (
                  <li key={step}>
                    <span className="block font-mono text-[13px] text-ember">{String(i + 1).padStart(2, "0")}</span>
                    <span className="mt-1 block text-[15px] font-medium text-ink">{step}</span>
                  </li>
                ))}
              </ol>
            </Reveal>

            <Reveal delay="d-2">
              <div className="mt-10 max-w-3xl">
                <AgentCard />
              </div>
            </Reveal>

            <Reveal delay="d-2">
              <div className="mt-10 grid max-w-3xl gap-x-10 sm:grid-cols-2">
                {AGENT_POINTS.map((item) => (
                  <p key={item} className="flex items-start gap-3 border-t border-ink/10 py-3 text-[14.5px] leading-snug text-stone-700">
                    <span aria-hidden className="mt-0.5 font-mono text-[13px] text-ember">✓</span>
                    {item}
                  </p>
                ))}
              </div>
              <div className="mt-10">
                <Link
                  href="/app"
                  className="inline-flex h-12 items-center gap-2 rounded-md bg-ink px-6 text-[15px] font-medium text-white transition-colors hover:bg-stone-800"
                >
                  Try Agent mode →
                </Link>
              </div>
            </Reveal>
          </div>
        </section>

        {/* ═══ UNDER THE HOOD — two columns, one dividing rule ═══ */}
        <section id="models" className="scroll-mt-24 border-t border-ink/10 bg-[#F3F1EC]">
          <div className="mx-auto max-w-6xl px-5 py-16 sm:px-8 md:py-24">
            <Reveal>
              <Eyebrow index="04" label="Under the hood" />
              <h2 className="mt-5 max-w-xl font-display text-h2 text-ink">
                One Credon mind, three engines behind it.
              </h2>
            </Reveal>

            <div className="mt-10 grid gap-12 md:grid-cols-2 md:gap-16">
              <Reveal>
                <p className="font-mono text-[12px] font-medium uppercase tracking-[0.16em] text-stone-400">
                  Fallback chain
                </p>
                <ul className="mt-5">
                  {PROVIDERS.map((p) => (
                    <li key={p.name} className="flex items-start gap-3 border-t border-ink/10 py-4 last:border-b">
                      {/* square markers, not dots: neutral stone — liveness
                          is not claimed here, it is read live on /status */}
                      <span aria-hidden className="mt-1.5 h-2.5 w-2.5 shrink-0 bg-stone-300" />
                      <div>
                        <p className="font-mono text-[15px] font-semibold text-ink">{p.name}</p>
                        <p className="mt-0.5 text-[13.5px] text-stone-500">{p.role}</p>
                      </div>
                    </li>
                  ))}
                </ul>
                <p className="mt-5 text-[13.5px] leading-relaxed text-stone-600">
                  The first provider that is actually answering right now answers — which one
                  that is changes as free-tier balances run out, so check the live status
                  instead of trusting this list. If none is live, Credon says so instead of
                  inventing an answer.{" "}
                  <Link href="/status" className="font-medium text-ember-deep hover:underline">
                    See live provider status →
                  </Link>
                </p>
              </Reveal>

              <Reveal delay="d-1">
                <div className="md:border-l md:border-ink/10 md:pl-12">
                  <p className="font-mono text-[12px] font-medium uppercase tracking-[0.16em] text-ember-deep">
                    The plain truth
                  </p>
                  <p className="mt-5 text-[16px] leading-relaxed text-stone-800">
                    Credon doesn&rsquo;t have a trained model of its own yet — a fine-tune pilot is
                    in progress. Until then DeepSeek, Groq and Gemini are the temporary engine
                    underneath, not Credon&rsquo;s identity.
                  </p>
                  <p className="mt-4 text-[14.5px] leading-relaxed text-stone-600">
                    What makes an answer Credon&rsquo;s is the research, the checking, and the
                    finished work on top.
                  </p>
                </div>
              </Reveal>
            </div>
          </div>
        </section>

        {/* ═══ FINAL CTA — plain, left-aligned, no card ═══ */}
        <section className="border-t border-ink/10">
          <div className="mx-auto max-w-6xl px-5 py-20 sm:px-8 md:py-28">
            <Reveal>
              <h2 className="max-w-xl font-display text-display text-ink">
                Start with one question.
              </h2>
              <p className="mt-4 max-w-md leading-relaxed text-stone-600">
                Open Credon free and turn hours of tab-hopping into minutes of focused work.
              </p>
              <div className="mt-8 flex flex-wrap items-center gap-5">
                <Link
                  href="/app"
                  className="inline-flex h-12 items-center gap-2 rounded-md bg-ember px-7 text-[15px] font-medium text-white transition-colors hover:bg-ember-deep"
                >
                  Open Credon →
                </Link>
                <Link
                  href="/register"
                  className="text-[15px] font-medium text-stone-800 underline decoration-stone-300 underline-offset-4 transition-colors hover:text-ink hover:decoration-ink"
                >
                  Create an account
                </Link>
              </div>
              <p className="mt-5 font-mono text-[12px] uppercase tracking-[0.14em] text-stone-400">
                Free to try · No card needed
              </p>
            </Reveal>
          </div>
        </section>
      </main>

      {/* ═══ FOOTER ═══ */}
      <footer className="border-t border-ink/10 bg-white px-5 py-12 sm:px-8">
        <div className="mx-auto max-w-6xl">
          <div className="flex flex-wrap items-start justify-between gap-8">
            <div className="max-w-xs">
              <Link href="/" className="flex items-center gap-2.5 transition-opacity hover:opacity-70" aria-label="Credon AI — home">
                <CredonMark size={24} />
                <span className="text-[15px] font-semibold">Credon AI</span>
              </Link>
              <p className="mt-3 text-[13.5px] leading-relaxed text-stone-500">
                An agentic AI workspace that researches, reasons, reads your documents and builds —
                free for students, researchers and builders.
              </p>
              <p className="mt-4 font-mono text-[11px] uppercase tracking-[0.16em] text-stone-400">
                Research · Reason · Build
              </p>
            </div>
            <div className="grid grid-cols-2 gap-10 sm:gap-16">
              <div>
                <p className="mb-3 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-stone-400">Product</p>
                <ul className="space-y-2 text-[13.5px] text-stone-600">
                  <li><a href="#capabilities" className="transition-colors hover:text-ink">Capabilities</a></li>
                  <li><a href="#agent" className="transition-colors hover:text-ink">Agent mode</a></li>
                  <li><a href="#models" className="transition-colors hover:text-ink">Under the hood</a></li>
                  <li><Link href="/changelog" className="transition-colors hover:text-ink">Changelog</Link></li>
                  <li><Link href="/status" className="transition-colors hover:text-ink">Status</Link></li>
                </ul>
              </div>
              <div>
                <p className="mb-3 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-stone-400">Company &amp; legal</p>
                <ul className="space-y-2 text-[13.5px] text-stone-600">
                  <li><Link href="/about" className="transition-colors hover:text-ink">About Credon</Link></li>
                  <li><Link href="/help" className="transition-colors hover:text-ink">Help &amp; FAQ</Link></li>
                  <li><Link href="/privacy" className="transition-colors hover:text-ink">Privacy policy</Link></li>
                  <li><Link href="/terms" className="transition-colors hover:text-ink">Terms of use</Link></li>
                  <li><Link href="/login" className="transition-colors hover:text-ink">Sign in</Link></li>
                </ul>
              </div>
            </div>
          </div>
          <div className="mt-10 flex flex-col items-start justify-between gap-3 border-t border-ink/10 pt-6 sm:flex-row sm:items-center">
            <p className="text-[12.5px] text-stone-400">© {new Date().getFullYear()} Credon AI. All rights reserved.</p>
            <Link href="/app" className="text-[12.5px] font-medium text-ember-deep hover:underline">
              Open Credon →
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}

/* ═══════════ pieces ═══════════ */

function AgentCard() {
  const lines = [
    { p: "$", t: "credon agent --goal \"audit this dataset\"", c: "text-white/40" },
    { p: "◇", t: "plan drafted · 4 steps", c: "text-[#f0956c]" },
    { p: "1/", t: "research  profiling best practices", c: "text-white/75" },
    { p: "✓", t: "5 sources fetched (arxiv, pandas docs)", c: "text-emerald-300/90" },
    { p: "2/", t: "code  df.describe() + null map", c: "text-white/75" },
    { p: "│", t: "found 3 outliers · 2% missing rows", c: "text-white/60" },
    { p: "3/", t: "code  impute + winsorize", c: "text-white/75" },
    { p: "✓", t: "dataset clean · saved audit.json", c: "text-emerald-300/90" },
    { p: "◆", t: "report ready with sources", c: "text-[#f0956c]" },
  ];
  return (
    <div className="relative overflow-hidden rounded-xl border border-ink/10 bg-[#0d0d10] p-5 shadow-lg shadow-stone-900/20">
      <div className="mb-4 flex items-center justify-between gap-3">
        <span className="flex items-center gap-2 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-white/40">
          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ember-soft" />
          credon-agent · session
        </span>
        {/* No "sandboxed" badge here: approved code runs once with a timeout, not in a locked-down sandbox — and this terminal is an illustration of the plan, not a live run. */}
      </div>
      <div className="space-y-2">
        {lines.map((line, i) => (
          <div
            key={i}
            className="term-line anim-fade-in flex gap-2.5"
            style={{ animationDelay: `${i * 0.09}s` }}
          >
            <span className="w-4 shrink-0 text-right text-white/25">{line.p}</span>
            <span className={line.c}>{line.t}</span>
          </div>
        ))}
        <div className="term-line term-caret pl-[26px] text-white/30" />
      </div>
    </div>
  );
}
