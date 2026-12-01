"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CredonMark } from "@/components/logo";
import { CredonAvatar } from "@/components/credon-avatar";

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

const NAV_LINKS = [
  { label: "How it works", href: "#how" },
  { label: "Jobs", href: "#capabilities" },
  { label: "Agent", href: "#agent" },
  { label: "Engine", href: "#models" },
];

/* Small inline icons — pure SVG, no emoji, no new assets. */
function CapIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M22 9 12 4 2 9l10 5 10-5Z" />
      <path d="M6 11.5V16c0 1.7 2.7 3 6 3s6-1.3 6-3v-4.5" />
      <path d="M22 9v5" />
    </svg>
  );
}
function SearchIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" className={className} aria-hidden>
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.8-3.8" />
    </svg>
  );
}
function DocIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z" />
      <path d="M14 2v6h6" />
      <path d="M9 13h6M9 17h6" />
    </svg>
  );
}
function AgentIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <rect x="3" y="4" width="18" height="14" rx="2" />
      <path d="m8 21 4-3 4 3" />
      <path d="m7 9 2 2-2 2" />
      <path d="M13 13h4" />
    </svg>
  );
}
function ScaleIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M12 3v18" />
      <path d="M5 7h14" />
      <path d="m7 7-3 6a3.5 3.5 0 0 0 6 0L7 7Z" />
      <path d="m17 7-3 6a3.5 3.5 0 0 0 6 0l-3-6Z" />
    </svg>
  );
}
function SparkIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M12 2v4M12 18v4M2 12h4M18 12h4" />
      <path d="m5 5 2.5 2.5M16.5 16.5 19 19M19 5l-2.5 2.5M7.5 16.5 5 19" />
      <circle cx="12" cy="12" r="3.2" />
    </svg>
  );
}
function ArrowIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M4 12h16m0 0-5-5m5 5-5 5" />
    </svg>
  );
}

const JOBS: {
  icon: (props: { className?: string }) => React.ReactNode;
  title: string;
  line: string;
  sample: string;
}[] = [
  {
    icon: CapIcon,
    title: "Exam prep",
    line: "Notes and past papers in, a study plan, cheat sheet and quiz out — built around what you get wrong.",
    sample: "Make a 7-day study plan for DBMS unit 1",
  },
  {
    icon: SearchIcon,
    title: "Research with live sources",
    line: "Credon searches the live web and links every claim, so you can check the source yourself.",
    sample: "Explain how transformers work, with sources",
  },
  {
    icon: DocIcon,
    title: "Documents",
    line: "Attach a PDF and ask about it — Credon answers from the file's own text, not from a guess.",
    sample: "Summarise this PDF and quiz me on it",
  },
  {
    icon: AgentIcon,
    title: "Agent jobs",
    line: "Give it a goal and it plans, writes and runs code in a sandbox, then shows you every step.",
    sample: "Build a small expense calculator for me",
  },
  {
    icon: ScaleIcon,
    title: "Answer Refinery",
    line: "Paste answers from other AIs and Credon scores them against what you actually asked for, then blends the best parts.",
    sample: "Compare these two answers and blend the best",
  },
  {
    icon: SparkIcon,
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
    n: "1",
    title: "You ask",
    line: "Type a question or attach a PDF. No signup needed to try.",
  },
  {
    n: "2",
    title: "Credon checks",
    line: "It searches the live web, reads your file, and plans the work before answering.",
  },
  {
    n: "3",
    title: "Finished work back",
    line: "An answer with sources, a plan, or a cheat sheet — or an honest “I can't reach a model right now” instead of a made-up answer.",
  },
];

const AGENT_STEPS = ["Plan", "Research", "Code", "Report"];

const PROVIDERS = [
  { name: "DeepSeek", role: "First in line — the temporary engine", dot: "bg-[#e08158]" },
  { name: "Groq", role: "Fallback if DeepSeek is unreachable", dot: "bg-stone-400" },
  { name: "Gemini", role: "Fallback if Groq is unreachable", dot: "bg-stone-400" },
];

export default function LandingPage() {
  const router = useRouter();
  const [scrolled, setScrolled] = useState(false);
  const [heroQuery, setHeroQuery] = useState("");
  const [launching, setLaunching] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 12);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  function launch(query: string) {
    if (!query.trim()) return;
    setLaunching(true);
    localStorage.setItem("credon-pending-query", query.trim());
    localStorage.setItem("credon-guest", "1");
    router.push("/app");
  }

  return (
    <div className="min-h-dvh bg-[#FAF9F6] text-stone-900 antialiased selection:bg-[#c9653c]/15">
      {/* ═══ NAV — floating pill, not a full-width bar ═══ */}
      <header className="fixed inset-x-3 top-3 z-50 sm:inset-x-5">
        <nav
          className={`mx-auto flex h-14 max-w-6xl items-center justify-between gap-2 rounded-full border px-3 pl-4 transition-all duration-300 sm:px-4 ${
            scrolled
              ? "border-stone-900/[0.08] bg-white/90 shadow-lg shadow-stone-900/[0.07] backdrop-blur-xl"
              : "border-stone-900/[0.06] bg-white/70 shadow-sm backdrop-blur-lg"
          }`}
        >
          <Link href="/" className="flex items-center gap-2.5 transition-opacity hover:opacity-75">
            <CredonMark size={28} />
            <span className="text-[17px] font-semibold tracking-tight">
              Credon<span className="font-normal text-stone-400"> AI</span>
            </span>
          </Link>

          <div className="hidden items-center gap-1 lg:flex">
            {NAV_LINKS.map((link) => (
              <a
                key={link.href}
                href={link.href}
                className="rounded-full px-3.5 py-2 text-sm text-stone-600 transition-colors hover:bg-stone-900/[0.04] hover:text-stone-900"
              >
                {link.label}
              </a>
            ))}
          </div>

          <div className="flex items-center gap-2">
            <Link
              href="/login"
              className="hidden rounded-full px-3.5 py-2 text-sm font-medium text-stone-700 transition-colors hover:bg-stone-900/[0.05] sm:block"
            >
              Sign in
            </Link>
            <Link
              href="/register"
              className="rounded-full bg-stone-900 px-4 py-2 text-sm font-medium text-white shadow-sm transition-all hover:-translate-y-px hover:bg-stone-800 hover:shadow-md active:translate-y-0"
            >
              Start free
            </Link>
          </div>
        </nav>
      </header>

      {/* ═══ HERO — dark stage card, avatar on top, everything centred ═══ */}
      <section className="px-3 pt-24 sm:px-5 sm:pt-28">
        <div className="relative mx-auto max-w-6xl overflow-hidden rounded-[2rem] bg-[#16130f] px-5 pb-14 pt-12 text-center sm:rounded-[2.5rem] md:pb-20 md:pt-16">
          {/* warm glow, centred this time — no side blob */}
          <div
            aria-hidden
            className="pointer-events-none absolute left-1/2 top-[-220px] h-[480px] w-[720px] -translate-x-1/2 rounded-full opacity-80"
            style={{ background: "radial-gradient(closest-side, rgba(224,129,88,0.28), transparent)" }}
          />
          <div
            aria-hidden
            className="pointer-events-none absolute bottom-[-260px] left-1/2 h-[420px] w-[680px] -translate-x-1/2 rounded-full opacity-40"
            style={{ background: "radial-gradient(closest-side, rgba(224,129,88,0.16), transparent)" }}
          />

          <div className="relative">
            {/* the character, first thing you see */}
            <div className="anim-fade-up mx-auto w-fit">
              <div className="rounded-full border border-white/15 bg-white/[0.04] p-2 shadow-[0_20px_60px_-20px_rgba(224,129,88,0.5)]">
                <div className="rounded-full bg-gradient-to-b from-[#f6c39e] via-[#eda87e] to-[#e08158] p-1.5">
                  <CredonAvatar size={168} />
                </div>
              </div>
            </div>

            <p className="anim-fade-up d-1 mt-7 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.05] px-3.5 py-1.5 text-[13px] text-stone-300">
              <span className="relative flex h-1.5 w-1.5">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#e08158] opacity-60" />
                <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-[#e08158]" />
              </span>
              Free to start · no signup needed to try
            </p>

            <h1 className="anim-fade-up d-1 mx-auto mt-5 max-w-2xl text-balance font-display text-[40px] leading-[1.05] tracking-[-0.02em] text-[#FAF9F6] md:text-[60px]">
              One question in.{" "}
              <em className="italic text-[#f0956c]">Finished work out.</em>
            </h1>

            <p className="anim-fade-up d-2 mx-auto mt-5 max-w-xl text-balance text-[16.5px] leading-relaxed text-stone-300 md:text-lg">
              Credon is an AI that researches the live web, reads your documents, and does the
              job — with sources you can check, and an honest answer when it can&rsquo;t.
            </p>

            {/* working hero composer — typing here jumps straight into Credon */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                launch(heroQuery);
              }}
              className="anim-fade-up d-3 mx-auto mt-8 flex w-full max-w-xl items-center gap-2 rounded-2xl border border-white/10 bg-white p-2 shadow-2xl shadow-black/40 transition-all focus-within:border-[#c9653c]/50"
            >
              <input
                value={heroQuery}
                onChange={(e) => setHeroQuery(e.target.value)}
                placeholder="Ask Credon anything — research, code, exam prep…"
                className="h-11 min-w-0 flex-1 bg-transparent px-3.5 text-[15px] text-stone-900 outline-none placeholder:text-stone-400"
              />
              <button
                type="submit"
                disabled={!heroQuery.trim() || launching}
                className="flex h-11 shrink-0 items-center gap-2 rounded-xl bg-[#c9653c] px-5 text-[14.5px] font-medium text-white transition-all hover:bg-[#b4552e] disabled:opacity-40"
              >
                {launching ? (
                  <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />
                ) : (
                  "Ask →"
                )}
              </button>
            </form>

            {/* tap a prompt — it asks straight away */}
            <div className="anim-fade-up d-4 mt-5 flex flex-wrap items-center justify-center gap-2">
              <span className="text-[13px] text-stone-400">Try:</span>
              {TRY_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  onClick={() => launch(prompt)}
                  disabled={launching}
                  className="rounded-full border border-white/15 bg-white/[0.06] px-3.5 py-1.5 text-[13px] text-stone-200 transition-colors hover:border-[#e08158]/50 hover:bg-white/10 hover:text-white disabled:opacity-40"
                >
                  {prompt}
                </button>
              ))}
            </div>

            <div className="anim-fade-up d-4 mt-6 text-[13px] text-stone-400">
              <Link href="/app" className="inline-flex items-center gap-1.5 font-medium text-[#f0956c] hover:underline">
                Open Credon <ArrowIcon className="h-3.5 w-3.5" />
              </Link>
              <span aria-hidden className="mx-2 text-stone-600">·</span>
              <Link href="/register" className="font-medium text-stone-200 hover:underline">
                Create an account
              </Link>{" "}
              to save everything
            </div>
          </div>
        </div>
      </section>

      {/* ═══ HOW IT WORKS — three steps, new section ═══ */}
      <section id="how" className="mx-auto max-w-6xl scroll-mt-24 px-5 py-16 md:py-24">
        <Reveal className="text-center">
          <p className="mb-3 text-[13px] font-semibold uppercase tracking-[0.14em] text-[#b4552e]">
            How it works
          </p>
          <h2 className="mx-auto max-w-xl font-display text-3xl leading-tight tracking-tight md:text-[42px]">
            Ask. Credon checks. Work comes back.
          </h2>
        </Reveal>
        <div className="mt-10 grid gap-4 md:grid-cols-3">
          {HOW_STEPS.map((step, i) => (
            <Reveal key={step.n} delay={i === 1 ? "d-1" : i === 2 ? "d-2" : ""}>
              <div className="relative h-full rounded-2xl border border-stone-900/[0.07] bg-white p-6 shadow-sm">
                <span className="flex h-9 w-9 items-center justify-center rounded-full bg-[#c9653c]/10 font-display text-[17px] font-semibold text-[#b4552e]">
                  {step.n}
                </span>
                <h3 className="mt-4 text-[17px] font-semibold tracking-tight">{step.title}</h3>
                <p className="mt-2 text-[14.5px] leading-relaxed text-stone-600">{step.line}</p>
              </div>
            </Reveal>
          ))}
        </div>
      </section>

      {/* ═══ JOBS — a numbered list, not a card grid ═══ */}
      <section id="capabilities" className="scroll-mt-24 border-y border-stone-900/[0.06] bg-white">
        <div className="mx-auto max-w-6xl px-5 py-16 md:py-24">
          <Reveal>
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <p className="mb-3 text-[13px] font-semibold uppercase tracking-[0.14em] text-[#b4552e]">
                  What Credon does
                </p>
                <h2 className="max-w-xl font-display text-3xl leading-tight tracking-tight md:text-[42px]">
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
                <div className="flex flex-col gap-3 border-t border-stone-900/[0.07] py-6 last:border-b sm:flex-row sm:items-start sm:gap-6">
                  <span className="hidden font-mono text-[13px] text-stone-400 sm:block sm:pt-1">
                    {String(i + 1).padStart(2, "0")}
                  </span>
                  <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[#c9653c]/10 text-[#b4552e]">
                    <job.icon className="h-5 w-5" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <h3 className="text-[17px] font-semibold tracking-tight">{job.title}</h3>
                    <p className="mt-1 max-w-2xl text-[14.5px] leading-relaxed text-stone-600">
                      {job.line}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => launch(job.sample)}
                    disabled={launching}
                    className="group inline-flex shrink-0 items-center gap-1.5 self-start rounded-full border border-stone-900/10 px-3.5 py-1.5 text-[13px] font-medium text-stone-700 transition-colors hover:border-[#c9653c]/40 hover:text-[#b4552e] disabled:opacity-40 sm:mt-1"
                    title={`Ask Credon: ${job.sample}`}
                  >
                    Try it
                    <ArrowIcon className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
                  </button>
                </div>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* ═══ AGENT — centred: stepper, then the terminal, then the detail ═══ */}
      <section id="agent" className="scroll-mt-24">
        <div className="mx-auto max-w-6xl px-5 py-16 md:py-24">
          <Reveal className="text-center">
            <p className="mb-3 text-[13px] font-semibold uppercase tracking-[0.14em] text-[#b4552e]">
              Agent mode
            </p>
            <h2 className="mx-auto max-w-2xl font-display text-3xl leading-tight tracking-tight md:text-[42px]">
              Give it a goal. Watch the plan unfold.
            </h2>
            <p className="mx-auto mt-4 max-w-xl leading-relaxed text-stone-600">
              Flip one switch and Credon stops answering sentence-by-sentence and starts working
              like an engineer — drafting a plan, searching, computing, and delivering the
              finished result.
            </p>
          </Reveal>

          {/* the four agent phases, as a stepper */}
          <Reveal delay="d-1">
            <ol className="mx-auto mt-10 flex max-w-2xl items-center justify-between gap-1 sm:gap-2">
              {AGENT_STEPS.map((step, i) => (
                <li key={step} className="flex flex-1 flex-col items-center gap-2 text-center">
                  <span className="flex h-8 w-8 items-center justify-center rounded-full border border-[#c9653c]/30 bg-white font-mono text-[12px] font-semibold text-[#b4552e] shadow-sm">
                    {i + 1}
                  </span>
                  <span className="text-[12.5px] font-medium text-stone-700 sm:text-[13.5px]">{step}</span>
                  {i < AGENT_STEPS.length - 1 && (
                    <span aria-hidden className="hidden" />
                  )}
                </li>
              ))}
            </ol>
          </Reveal>

          <Reveal delay="d-2">
            <div className="mx-auto mt-8 max-w-2xl">
              <AgentCard />
            </div>
          </Reveal>

          <Reveal delay="d-2">
            <div className="mx-auto mt-8 grid max-w-3xl gap-3 sm:grid-cols-2">
              {[
                "Plans multi-step workflows before touching anything",
                "Runs Python in a locked-down sandbox with timeouts",
                "Streams every step live — nothing hidden",
                "Synthesizes a final report with sources",
              ].map((item) => (
                <p key={item} className="flex items-start gap-2.5 rounded-xl border border-stone-900/[0.06] bg-white px-4 py-3 text-[14px] leading-snug text-stone-700 shadow-sm">
                  <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[#c9653c]/12 text-[10px] text-[#b4552e]">
                    ✓
                  </span>
                  {item}
                </p>
              ))}
            </div>
            <div className="mt-8 text-center">
              <Link
                href="/app"
                className="inline-flex h-11 items-center gap-2 rounded-xl bg-stone-900 px-6 text-[15px] font-medium text-white transition-all hover:-translate-y-0.5 hover:shadow-lg"
              >
                Try Agent mode →
              </Link>
            </div>
          </Reveal>
        </div>
      </section>

      {/* ═══ UNDER THE HOOD — provider list + plain truth, side by side ═══ */}
      <section id="models" className="scroll-mt-24 border-t border-stone-900/[0.06] bg-[#F3F1EC]">
        <div className="mx-auto max-w-6xl px-5 py-16 md:py-24">
          <Reveal>
            <p className="mb-3 text-[13px] font-semibold uppercase tracking-[0.14em] text-[#b4552e]">
              Under the hood
            </p>
            <h2 className="max-w-xl font-display text-3xl leading-tight tracking-tight md:text-[42px]">
              One Credon mind, three engines behind it.
            </h2>
          </Reveal>

          <div className="mt-10 grid gap-5 md:grid-cols-2">
            <Reveal>
              <div className="h-full rounded-2xl border border-stone-900/[0.07] bg-white p-6 shadow-sm md:p-7">
                <p className="text-[13px] font-semibold uppercase tracking-[0.12em] text-stone-400">
                  Fallback chain
                </p>
                <ul className="mt-5 space-y-5">
                  {PROVIDERS.map((p) => (
                    <li key={p.name} className="flex items-start gap-3">
                      <span className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${p.dot}`} />
                      <div>
                        <p className="font-mono text-[15px] font-semibold text-stone-900">{p.name}</p>
                        <p className="mt-0.5 text-[13.5px] text-stone-500">{p.role}</p>
                      </div>
                    </li>
                  ))}
                </ul>
                <p className="mt-6 border-t border-stone-900/[0.06] pt-4 text-[13.5px] leading-relaxed text-stone-600">
                  The first live provider answers. If none is live, Credon says so instead of
                  inventing an answer.{" "}
                  <Link href="/status" className="font-medium text-[#b4552e] hover:underline">
                    See live provider status →
                  </Link>
                </p>
              </div>
            </Reveal>

            <Reveal delay="d-1">
              <div className="flex h-full flex-col justify-center rounded-2xl border border-[#c9653c]/20 bg-[#c9653c]/[0.06] p-6 md:p-7">
                <p className="text-[13px] font-semibold uppercase tracking-[0.12em] text-[#b4552e]">
                  The plain truth
                </p>
                <p className="mt-4 text-[16px] leading-relaxed text-stone-800">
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

      {/* ═══ FINAL CTA — plain, light, no card ═══ */}
      <section className="px-5 py-20 text-center md:py-28">
        <Reveal>
          <h2 className="mx-auto max-w-xl font-display text-4xl leading-tight tracking-tight md:text-5xl">
            Start with one question.
          </h2>
          <p className="mx-auto mt-4 max-w-md leading-relaxed text-stone-600">
            Open Credon free and turn hours of tab-hopping into minutes of focused work.
          </p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link
              href="/app"
              className="inline-flex h-12 items-center gap-2 rounded-xl bg-[#c9653c] px-8 text-[15px] font-medium text-white shadow-lg shadow-[#c9653c]/25 transition-all hover:-translate-y-0.5 hover:bg-[#b4552e]"
            >
              Open Credon →
            </Link>
            <Link
              href="/register"
              className="inline-flex h-12 items-center rounded-xl border border-stone-900/10 bg-white px-8 text-[15px] font-medium text-stone-800 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md"
            >
              Create an account
            </Link>
          </div>
          <p className="mt-5 text-[13px] text-stone-400">Free to try · no card needed</p>
        </Reveal>
      </section>

      {/* ═══ FOOTER ═══ */}
      <footer className="border-t border-stone-900/[0.06] bg-white px-5 py-12">
        <div className="mx-auto max-w-6xl">
          <div className="flex flex-wrap items-start justify-between gap-8">
            <div className="max-w-xs">
              <div className="flex items-center gap-2.5">
                <CredonMark size={24} />
                <span className="text-[15px] font-semibold">Credon AI</span>
              </div>
              <p className="mt-3 text-[13.5px] leading-relaxed text-stone-500">
                An agentic AI workspace that researches, reasons, reads your documents and builds —
                free for students, researchers and builders.
              </p>
              <p className="mt-4 text-[12.5px] text-stone-400">Research · Reason · Build</p>
            </div>
            <div className="grid grid-cols-2 gap-10 sm:gap-16">
              <div>
                <p className="mb-3 text-[11px] font-semibold uppercase tracking-[0.14em] text-stone-400">Product</p>
                <ul className="space-y-2 text-[13.5px] text-stone-600">
                  <li><a href="#capabilities" className="transition-colors hover:text-stone-900">Capabilities</a></li>
                  <li><a href="#agent" className="transition-colors hover:text-stone-900">Agent mode</a></li>
                  <li><a href="#models" className="transition-colors hover:text-stone-900">Under the hood</a></li>
                  <li><Link href="/changelog" className="transition-colors hover:text-stone-900">Changelog</Link></li>
                  <li><Link href="/status" className="transition-colors hover:text-stone-900">Status</Link></li>
                </ul>
              </div>
              <div>
                <p className="mb-3 text-[11px] font-semibold uppercase tracking-[0.14em] text-stone-400">Company & legal</p>
                <ul className="space-y-2 text-[13.5px] text-stone-600">
                  <li><Link href="/about" className="transition-colors hover:text-stone-900">About Credon</Link></li>
                  <li><Link href="/help" className="transition-colors hover:text-stone-900">Help & FAQ</Link></li>
                  <li><Link href="/privacy" className="transition-colors hover:text-stone-900">Privacy policy</Link></li>
                  <li><Link href="/terms" className="transition-colors hover:text-stone-900">Terms of use</Link></li>
                  <li><Link href="/login" className="transition-colors hover:text-stone-900">Sign in</Link></li>
                </ul>
              </div>
            </div>
          </div>
          <div className="mt-10 flex flex-col items-center justify-between gap-3 border-t border-stone-900/[0.06] pt-6 sm:flex-row">
            <p className="text-[12.5px] text-stone-400">© {new Date().getFullYear()} Credon AI. All rights reserved.</p>
            <Link href="/app" className="text-[12.5px] font-medium text-[#b4552e] hover:underline">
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
    <div className="anim-float relative">
      <div
        aria-hidden
        className="absolute inset-x-6 -bottom-5 h-20 rounded-full bg-[#c9653c]/15 blur-2xl"
      />
      <div className="relative overflow-hidden rounded-2xl border border-stone-900/[0.09] bg-[#0d0d10] p-5 shadow-2xl shadow-stone-900/25">
        <div className="mb-4 flex items-center justify-between">
          <span className="flex items-center gap-2 text-[11px] font-medium uppercase tracking-wider text-white/40">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#e08158]" />
            credon-agent · session
          </span>
          <span className="rounded-md bg-emerald-400/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
            sandboxed
          </span>
        </div>
        <div className="space-y-2">
          {lines.map((line, i) => (
            <div
              key={i}
              className="term-line flex gap-2.5 anim-fade-in"
              style={{ animationDelay: `${i * 0.09}s` }}
            >
              <span className="w-4 shrink-0 text-right text-white/25">{line.p}</span>
              <span className={line.c}>{line.t}</span>
            </div>
          ))}
          <div className="term-line term-caret pl-[26px] text-white/30" />
        </div>
      </div>
    </div>
  );
}
