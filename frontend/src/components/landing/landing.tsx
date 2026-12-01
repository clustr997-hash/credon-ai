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
  { label: "Capabilities", href: "#capabilities" },
  { label: "Agent", href: "#agent" },
  { label: "Under the hood", href: "#models" },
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

const CAPABILITIES: {
  icon: (props: { className?: string }) => React.ReactNode;
  title: string;
  line: string;
}[] = [
  {
    icon: CapIcon,
    title: "Exam prep",
    line: "Notes and past papers in, a study plan, cheat sheet and quiz out — built around what you get wrong.",
  },
  {
    icon: SearchIcon,
    title: "Research with live sources",
    line: "Credon searches the live web and links every claim, so you can check the source yourself.",
  },
  {
    icon: DocIcon,
    title: "Documents",
    line: "Attach a PDF and ask about it — Credon answers from the file's own text, not from a guess.",
  },
  {
    icon: AgentIcon,
    title: "Agent jobs",
    line: "Give it a goal and it plans, writes and runs code in a sandbox, then shows you every step.",
  },
  {
    icon: ScaleIcon,
    title: "Answer Refinery",
    line: "Paste answers from other AIs and Credon scores them against what you actually asked for, then blends the best parts.",
  },
  {
    icon: SparkIcon,
    title: "Skills",
    line: "Focused tools for student jobs — exam prep, PDFs, research, code review — each one does a finished job.",
  },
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
      {/* ═══ NAV ═══ */}
      <header
        className={`fixed inset-x-0 top-0 z-50 transition-all duration-300 ${
          scrolled ? "bg-[#FAF9F6]/85 backdrop-blur-xl border-b border-stone-900/[0.06]" : ""
        }`}
      >
        <nav className="mx-auto flex h-16 max-w-6xl items-center justify-between px-5">
          <Link href="/" className="flex items-center gap-2.5 transition-opacity hover:opacity-75">
            <CredonMark size={28} />
            <span className="text-[17px] font-semibold tracking-tight">
              Credon<span className="font-normal text-stone-400"> AI</span>
            </span>
          </Link>

          <div className="hidden items-center gap-1 md:flex">
            {NAV_LINKS.map((link) => (
              <a
                key={link.href}
                href={link.href}
                className="rounded-lg px-3.5 py-2 text-sm text-stone-600 transition-colors hover:bg-stone-900/[0.04] hover:text-stone-900"
              >
                {link.label}
              </a>
            ))}
          </div>

          <div className="flex items-center gap-2">
            <Link
              href="/login"
              className="hidden rounded-lg px-3.5 py-2 text-sm font-medium text-stone-700 transition-colors hover:bg-stone-900/[0.05] sm:block"
            >
              Sign in
            </Link>
            <Link
              href="/register"
              className="rounded-lg bg-stone-900 px-4 py-2 text-sm font-medium text-white shadow-sm transition-all hover:-translate-y-px hover:bg-stone-800 hover:shadow-md active:translate-y-0"
            >
              Start free
            </Link>
          </div>
        </nav>
      </header>

      {/* ═══ HERO — Credon the character, front and centre ═══ */}
      <section className="relative overflow-hidden px-5 pb-20 pt-28 md:pt-36">
        {/* warm orange wash behind the character */}
        <div
          aria-hidden
          className="pointer-events-none absolute right-[-160px] top-[-120px] h-[560px] w-[560px] rounded-full opacity-70"
          style={{ background: "radial-gradient(closest-side, rgba(224,129,88,0.20), transparent)" }}
        />
        <div
          aria-hidden
          className="pointer-events-none absolute left-[-180px] bottom-[-200px] h-[420px] w-[420px] rounded-full opacity-50"
          style={{ background: "radial-gradient(closest-side, rgba(224,129,88,0.10), transparent)" }}
        />

        <div className="relative mx-auto grid max-w-6xl items-center gap-12 md:grid-cols-[1.05fr_0.95fr] md:gap-8">
          {/* copy */}
          <div className="text-center md:text-left">
            <div className="anim-fade-up mb-6 inline-flex items-center gap-2 rounded-full border border-stone-900/[0.08] bg-white/70 px-3.5 py-1.5 text-[13px] text-stone-600 shadow-sm">
              <span className="relative flex h-1.5 w-1.5">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#c9653c] opacity-60" />
                <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-[#c9653c]" />
              </span>
              Free to start · no signup needed to try
            </div>

            <h1 className="anim-fade-up d-1 text-balance font-display text-[42px] leading-[1.06] tracking-[-0.02em] md:text-[64px]">
              Meet Credon.{" "}
              <em className="italic text-[#b4552e]">Ask it anything —</em>{" "}
              get finished work back.
            </h1>

            <p className="anim-fade-up d-2 mx-auto mt-6 max-w-xl text-balance text-[17px] leading-relaxed text-stone-600 md:mx-0 md:text-lg">
              Credon researches the live web, reads your documents, and turns
              your questions into finished answers — with sources you can check.
            </p>

            {/* working hero composer — typing here jumps straight into Credon */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                launch(heroQuery);
              }}
              className="anim-fade-up d-3 mx-auto mt-9 flex w-full max-w-xl items-center gap-2 rounded-2xl border border-stone-900/10 bg-white p-2 shadow-lg shadow-stone-900/[0.06] transition-all focus-within:border-[#c9653c]/40 focus-within:shadow-xl md:mx-0"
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

            <div className="anim-fade-up d-4 mt-5 flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-[13px] text-stone-500 md:justify-start">
              <Link
                href="/app"
                className="inline-flex items-center gap-1.5 font-medium text-[#b4552e] hover:underline"
              >
                Open Credon <ArrowIcon className="h-3.5 w-3.5" />
              </Link>
              <span aria-hidden className="hidden text-stone-300 sm:inline">·</span>
              <span>
                <Link href="/register" className="font-medium text-stone-700 hover:underline">
                  Create an account
                </Link>{" "}
                to save everything
              </span>
            </div>
          </div>

          {/* the character — large, on its own warm stage */}
          <div className="anim-fade-up d-2 relative mx-auto w-full max-w-[420px]">
            <div
              aria-hidden
              className="absolute inset-x-4 top-6 bottom-2 rounded-[48%_52%_46%_54%/58%_46%_54%_42%] bg-gradient-to-b from-[#f6c39e] via-[#eda87e] to-[#e08158] shadow-[0_24px_60px_-18px_rgba(185,90,50,0.45)]"
            />
            {/* dotted orbit ring */}
            <div
              aria-hidden
              className="absolute inset-x-0 top-2 bottom-0 rounded-[48%_52%_46%_54%/58%_46%_54%_42%] border border-dashed border-[#b4552e]/25"
            />
            <div className="relative flex flex-col items-center px-6 pb-8 pt-10">
              {/* speech bubble */}
              <div className="anim-float relative mb-2 rounded-2xl rounded-bl-md bg-white px-4 py-2.5 text-[14px] font-medium text-stone-800 shadow-md shadow-stone-900/10">
                Hi, I&rsquo;m Credon — what are we working on today?
              </div>
              <CredonAvatar size={216} />
              {/* floating chips — what Credon actually does */}
              <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
                {["Exam prep", "Live sources", "PDFs", "Agent jobs"].map((chip) => (
                  <span
                    key={chip}
                    className="rounded-full border border-white/60 bg-white/80 px-3 py-1 text-[12px] font-medium text-stone-700 shadow-sm backdrop-blur"
                  >
                    {chip}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* ═══ CAPABILITIES — what Credon really does, one honest line each ═══ */}
      <section id="capabilities" className="mx-auto max-w-6xl scroll-mt-20 px-5 py-20 md:py-28">
        <Reveal>
          <p className="mb-3 text-[13px] font-semibold uppercase tracking-[0.14em] text-[#b4552e]">
            What Credon does
          </p>
          <h2 className="max-w-xl font-display text-4xl leading-tight tracking-tight md:text-5xl">
            Six jobs. No pretending.
          </h2>
          <p className="mt-4 max-w-xl leading-relaxed text-stone-600">
            Everything below works today. Nothing here is a mockup, a roadmap
            promise, or a feature from another product.
          </p>
        </Reveal>
        <div className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {CAPABILITIES.map((cap, i) => (
            <Reveal key={cap.title} delay={i % 3 === 1 ? "d-1" : i % 3 === 2 ? "d-2" : ""}>
              <div className="flex h-full flex-col rounded-2xl border border-stone-900/[0.07] bg-white p-6 shadow-sm transition-all duration-300 hover:-translate-y-1 hover:shadow-lg">
                <span className="mb-4 flex h-11 w-11 items-center justify-center rounded-xl bg-[#c9653c]/10 text-[#b4552e]">
                  <cap.icon className="h-5.5 w-5.5" />
                </span>
                <h3 className="text-[17px] font-semibold tracking-tight">{cap.title}</h3>
                <p className="mt-2 text-[14.5px] leading-relaxed text-stone-600">{cap.line}</p>
              </div>
            </Reveal>
          ))}
        </div>
      </section>

      {/* ═══ AGENT ═══ */}
      <section id="agent" className="border-y border-stone-900/[0.06] bg-[#F3F1EC] scroll-mt-20">
        <div className="mx-auto grid max-w-6xl items-center gap-14 px-5 py-24 md:grid-cols-2 md:py-32">
          <Reveal>
            <p className="mb-3 text-[13px] font-semibold uppercase tracking-[0.14em] text-[#b4552e]">
              Agent mode
            </p>
            <h2 className="font-display text-4xl leading-tight tracking-tight md:text-5xl">
              Give it a goal. Watch the plan unfold.
            </h2>
            <p className="mt-5 max-w-lg leading-relaxed text-stone-600">
              Flip one switch and Credon stops answering sentence-by-sentence and starts
              working like an engineer: it drafts a plan, searches, computes, self-checks
              in a terminal, and delivers the finished result.
            </p>
            <ul className="mt-7 space-y-3.5">
              {[
                "Plans multi-step workflows before touching anything",
                "Runs Python in a locked-down sandbox with timeouts",
                "Streams every step live — nothing hidden",
                "Synthesizes a final report with sources",
              ].map((item) => (
                <li key={item} className="flex items-start gap-3 text-[15px] text-stone-700">
                  <span className="mt-1 flex h-4.5 w-4.5 shrink-0 items-center justify-center rounded-full bg-[#c9653c]/12 text-[10px] text-[#b4552e]">
                    ✓
                  </span>
                  {item}
                </li>
              ))}
            </ul>
            <Link
              href="/app"
              className="mt-9 inline-flex h-11 items-center gap-2 rounded-xl bg-stone-900 px-6 text-[15px] font-medium text-white transition-all hover:-translate-y-0.5 hover:shadow-lg"
            >
              Try Agent mode →
            </Link>
          </Reveal>

          <Reveal delay="d-2">
            <AgentCard />
          </Reveal>
        </div>
      </section>

      {/* ═══ UNDER THE HOOD — one model, honest about the engine ═══ */}
      <section id="models" className="scroll-mt-20">
        <div className="mx-auto max-w-6xl px-5 py-24 md:py-32">
          <Reveal className="text-center">
            <p className="mb-3 text-[13px] font-semibold uppercase tracking-[0.14em] text-[#b4552e]">
              Under the hood
            </p>
            <h2 className="mx-auto max-w-2xl font-display text-4xl leading-tight tracking-tight md:text-5xl">
              One question. One Credon mind.
            </h2>
            <p className="mx-auto mt-5 max-w-xl text-stone-600">
              Credon answers with one model, backed by a fallback chain across DeepSeek, Groq
              and Gemini — and when no provider is reachable it says so instead of inventing an
              answer.{" "}
              <Link href="/status" className="font-medium text-[#b4552e] hover:underline">
                See live provider status →
              </Link>
            </p>
          </Reveal>

          <Reveal delay="d-1">
            <MeshFlow />
          </Reveal>

          <Reveal delay="d-2">
            <div className="mx-auto mt-12 grid max-w-3xl grid-cols-2 gap-4 sm:grid-cols-4">
              {[
                { n: "1", l: "model — Credon" },
                { n: "3", l: "providers in the fallback chain" },
                { n: "Live", l: "provider status on the status page" },
                { n: "Free", l: "to try, no card needed" },
              ].map((stat) => (
                <div key={stat.l} className="rounded-2xl border border-stone-900/[0.07] bg-white p-5 text-center shadow-sm">
                  <p className="font-display text-3xl tracking-tight text-[#b4552e]">{stat.n}</p>
                  <p className="mt-1 text-[12.5px] text-stone-500">{stat.l}</p>
                </div>
              ))}
            </div>
          </Reveal>

          {/* the plain truth about the model */}
          <Reveal delay="d-2">
            <p className="mx-auto mt-10 max-w-xl rounded-2xl border border-[#c9653c]/20 bg-[#c9653c]/[0.06] px-5 py-4 text-center text-[14px] leading-relaxed text-stone-700">
              Plainly: Credon doesn&rsquo;t have a trained model of its own yet — a
              fine-tune pilot is in progress. Until then DeepSeek, Groq and Gemini
              are the temporary engine underneath, not Credon&rsquo;s identity. What
              makes an answer Credon&rsquo;s is the research, the checking, and the
              finished work on top.
            </p>
          </Reveal>
        </div>
      </section>

      {/* ═══ FINAL CTA ═══ */}
      <section className="px-5 pb-28">
        <Reveal className="grain relative mx-auto max-w-5xl overflow-hidden rounded-3xl bg-stone-900 px-8 py-20 text-center md:py-24">
          <div
            aria-hidden
            className="pointer-events-none absolute left-1/2 top-[-180px] h-[420px] w-[720px] -translate-x-1/2 rounded-full"
            style={{ background: "radial-gradient(closest-side, rgba(224,129,88,0.25), transparent)" }}
          />
          <div className="relative mb-6 flex justify-center">
            <CredonAvatar size={72} />
          </div>
          <h2 className="relative font-display text-4xl leading-tight text-[#FAF9F6] md:text-5xl">
            Your next big answer is one question away.
          </h2>
          <p className="relative mx-auto mt-4 max-w-md text-stone-300">
            Open Credon free and turn hours of tab-hopping into minutes of focused work.
          </p>
          <Link
            href="/app"
            className="relative mt-8 inline-flex h-12 items-center gap-2 rounded-xl bg-[#c9653c] px-8 text-[15px] font-medium text-white shadow-lg shadow-black/30 transition-all hover:-translate-y-0.5 hover:bg-[#b4552e]"
          >
            Open Credon →
          </Link>
        </Reveal>
      </section>

      {/* ═══ FOOTER ═══ */}
      <footer className="border-t border-stone-900/[0.06] px-5 py-12">
        <div className="mx-auto grid max-w-6xl gap-10 md:grid-cols-[1.4fr_1fr_1fr]">
          <div>
            <div className="flex items-center gap-2.5">
              <CredonMark size={24} />
              <span className="text-[15px] font-semibold">Credon AI</span>
            </div>
            <p className="mt-3 max-w-xs text-[13.5px] leading-relaxed text-stone-500">
              An agentic AI workspace that researches, reasons, reads your documents and builds —
              free for students, researchers and builders.
            </p>
          </div>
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
        <div className="mx-auto mt-10 flex max-w-6xl flex-col items-center justify-between gap-3 border-t border-stone-900/[0.06] pt-6 sm:flex-row">
          <p className="text-[12.5px] text-stone-400">© {new Date().getFullYear()} Credon AI. All rights reserved.</p>
          <p className="text-[12.5px] text-stone-400">Research · Reason · Build</p>
        </div>
      </footer>
    </div>
  );
}

/* ═══════════ pieces ═══════════ */

function MeshFlow() {
  const lanes = ["DeepSeek", "Groq", "Gemini"];
  return (
    <div className="mx-auto mt-12 max-w-3xl overflow-hidden rounded-2xl border border-stone-900/[0.08] bg-[#0d0d10] p-6 shadow-xl md:p-8">
      <div className="flex flex-col items-center gap-6 md:flex-row md:gap-4">
        {/* question */}
        <div className="w-full max-w-[180px] shrink-0 rounded-xl border border-white/[0.08] bg-white/[0.03] px-4 py-3 text-center">
          <p className="text-[12px] text-white/45">your question</p>
          <p className="mt-0.5 font-mono text-[12.5px] text-white/85">&quot;explain transformers&quot;</p>
        </div>

        {/* arrow */}
        <svg width="24" height="24" viewBox="0 0 24 24" className="shrink-0 rotate-90 text-white/25 md:rotate-0" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
          <path d="M4 12h16m0 0-5-5m5 5-5 5" />
        </svg>

        {/* mesh core */}
        <div className="relative flex-1 rounded-xl border border-[#e08158]/25 bg-[#e08158]/[0.05] p-4">
          <div className="flex flex-wrap items-center justify-center gap-2">
            {lanes.map((lane, i) => (
              <span
                key={lane}
                className="anim-fade-in rounded-full border border-[#e08158]/30 bg-[#e08158]/10 px-3 py-1 font-mono text-[11px] text-[#f0956c]"
                style={{ animationDelay: `${i * 0.1}s` }}
              >
                {lane}
              </span>
            ))}
          </div>
          <p className="mt-3 text-center text-[11.5px] leading-relaxed text-white/40">
            fallback chain — first live provider answers; if none is live, Credon says so
          </p>
        </div>

        {/* arrow */}
        <svg width="24" height="24" viewBox="0 0 24 24" className="shrink-0 rotate-90 text-white/25 md:rotate-0" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
          <path d="M4 12h16m0 0-5-5m5 5-5 5" />
        </svg>

        {/* answer */}
        <div className="w-full max-w-[170px] shrink-0 rounded-xl border border-emerald-400/20 bg-emerald-400/[0.05] px-4 py-3 text-center">
          <p className="text-[11px] text-emerald-300/70">via Credon</p>
          <p className="mt-0.5 text-[12.5px] text-white/85">answer + sources</p>
        </div>
      </div>
    </div>
  );
}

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
