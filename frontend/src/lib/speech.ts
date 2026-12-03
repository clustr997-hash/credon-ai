"use client";

/** Voice conversation: speech recognition + spoken replies. All on-device, free. */

type RecognitionLike = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  start: () => void;
  stop: () => void;
  onresult: ((e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: ((e: { error?: string }) => void) | null;
  onend: (() => void) | null;
};

export function speechSupported(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as unknown as Record<string, unknown>;
  return Boolean(w.SpeechRecognition || w.webkitSpeechRecognition);
}

export function createRecognizer(
  onFinal: (text: string) => void,
  onInterim: (text: string) => void,
  onEnd: () => void,
  /** Raw recognition error (e.g. "not-allowed" when the mic is blocked,
   *  "no-speech" on silence). Callers decide what to show: only
   *  permission errors deserve a toast — "no-speech" is just silence. */
  onError?: (error: string) => void
): { start: () => void; stop: () => void } | null {
  const w = window as unknown as Record<string, new () => RecognitionLike>;
  const Ctor = (w.SpeechRecognition || w.webkitSpeechRecognition) as
    | (new () => RecognitionLike)
    | undefined;
  if (!Ctor) return null;

  const recognition = new Ctor();
  recognition.lang = "en-IN";
  recognition.interimResults = true;
  recognition.continuous = false;

  recognition.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const result = event.results[i];
      const transcript = result[0]?.transcript ?? "";
      if (result.isFinal) onFinal(transcript.trim());
      else interim += transcript;
    }
    if (interim) onInterim(interim);
  };
  recognition.onerror = (e) => {
    // The error used to be swallowed here, so a blocked mic ended the
    // listen silently: the "Listening…" indicator vanished with no
    // explanation. Surface the raw error so the caller can say why.
    onError?.(e?.error ?? "");
    onEnd();
  };
  recognition.onend = () => onEnd();

  return {
    start: () => {
      try {
        recognition.start();
      } catch {
        /* already started */
      }
    },
    stop: () => {
      try {
        recognition.stop();
      } catch {
        /* not running */
      }
    },
  };
}

/* ── spoken replies ──
 * Browser speechSynthesis only — no network, no key, no cost. Quality is
 * whatever voices the device ships (on Swapnil's Vivo/Chrome that is
 * normally Google's en-IN / Hindi voices; this module picks the best one
 * at runtime instead of assuming a name exists). */

export function ttsSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

/** Common Hinglish words (Roman script). Two+ hits => read it as Hindi. */
const HINGLISH_WORDS = new Set([
  "kya", "hai", "hain", "kaise", "kaisa", "kaisi", "kyun", "kab", "kahan",
  "mera", "meri", "mere", "tum", "tumhara", "aap", "aapka", "hum", "humara",
  "karo", "karna", "chahiye", "nahi", "nahin", "matlab", "aur", "bhi",
  "ka", "ki", "ke", "se", "mein", "main", "yeh", "ye", "woh", "jo",
  "batao", "samjhao", "liye", "saath", "bahut", "accha", "theek",
]);

/** "hi-IN" for Devanagari or Hinglish text, else "en-IN". */
export function detectSpeechLang(text: string): "hi-IN" | "en-IN" {
  if (/[\u0900-\u097F]/.test(text)) return "hi-IN";
  const words = text.toLowerCase().replace(/[^a-z\s]/g, " ").split(/\s+/);
  let hits = 0;
  for (const w of words) if (HINGLISH_WORDS.has(w)) hits++;
  return hits >= 2 ? "hi-IN" : "en-IN";
}

/** Best voice for a language. Prefers an exact-lang local voice, then a
 *  named natural/Google voice, then any voice for that language. When
 *  the device has NO voice for the language, returns null instead of a
 *  wrong-language voice — the browser's default for utterance.lang is
 *  a better guess than e.g. a French voice reading Hindi. */
export function pickVoice(lang: string): SpeechSynthesisVoice | null {
  if (!ttsSupported()) return null;
  const voices = window.speechSynthesis.getVoices();
  if (voices.length === 0) return null;
  const base = lang.split("-")[0].toLowerCase();
  const sameLang = voices.filter((v) => v.lang.toLowerCase().startsWith(base));
  if (sameLang.length === 0) return null;
  const pool = sameLang;
  const score = (v: SpeechSynthesisVoice): number =>
    (v.lang.toLowerCase() === lang.toLowerCase() ? 4 : 0) +
    (v.localService ? 2 : 0) +
    (/natural|neural|google/i.test(v.name) ? 1 : 0);
  return [...pool].sort((a, b) => score(b) - score(a))[0] ?? null;
}

/** Voices load async on Chrome — resolve once they arrive (or after 1s). */
function ensureVoices(): Promise<void> {
  if (!ttsSupported()) return Promise.resolve();
  if (window.speechSynthesis.getVoices().length > 0) return Promise.resolve();
  return new Promise((resolve) => {
    let done = false;
    const finish = () => { if (!done) { done = true; resolve(); } };
    window.speechSynthesis.addEventListener("voiceschanged", finish, { once: true });
    window.setTimeout(finish, 1000);
  });
}

/* ── playback speed (persisted) ── */
const RATE_KEY = "credon-tts-rate";
export const TTS_RATES = [0.75, 1, 1.25, 1.5] as const;

export function getRate(): number {
  try {
    const saved = Number(localStorage.getItem(RATE_KEY));
    return TTS_RATES.includes(saved as (typeof TTS_RATES)[number]) ? saved : 1;
  } catch {
    return 1;
  }
}

export function setRate(rate: number): void {
  const clamped = TTS_RATES.reduce((best, r) => (Math.abs(r - rate) < Math.abs(best - rate) ? r : best));
  try { localStorage.setItem(RATE_KEY, String(clamped)); } catch { /* private mode */ }
}

/* ── speaking state (so the Read-aloud button can show Stop) ──
 * Listeners get the id of the message being read (when the caller
 * passes one), so only that message's button shows "Stop reading".
 * A stop with no id clears every button. */
const listeners = new Set<(speaking: boolean, id?: string) => void>();
let speaking = false;
let speakingId: string | undefined;

function setSpeaking(value: boolean): void {
  if (speaking === value) return;
  speaking = value;
  const id = speakingId;
  listeners.forEach((fn) => fn(value, id));
}

export function onSpeakingChange(fn: (speaking: boolean, id?: string) => void): () => void {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export function isSpeaking(): boolean {
  return speaking || (ttsSupported() && window.speechSynthesis.speaking);
}

/* ── text prep + chunking ──
 * Chrome stalls/cuts long utterances, so answers are split into
 * ~200-char sentence chunks and queued one at a time. */

export function stripForSpeech(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?```/g, " Code block skipped. ")
    .replace(/\${1,2}[^$]*\${1,2}/g, " ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/https?:\/\/\S+/g, " link ")
    .replace(/\[\d+\]/g, " ")
    .replace(/[#*_>`|]/g, "")
    .replace(/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function chunkText(text: string, maxLen = 200): string[] {
  const sentences = text.match(/[^.!?…]+[.!?…]+["')\]]*\s*|[^.!?…]+$/g) ?? [text];
  const chunks: string[] = [];
  for (const raw of sentences) {
    const s = raw.trim();
    if (!s) continue;
    if (s.length <= maxLen) { chunks.push(s); continue; }
    // Long sentence: split on commas/semicolons, then on word
    // boundaries if needed — never mid-word (a hard slice turns e.g.
    // "photosynthesis" into two nonsense words the voice misreads).
    for (const part of s.split(/(?<=[,;])\s+/)) {
      const p = part.trim();
      if (!p) continue;
      if (p.length <= maxLen) chunks.push(p);
      else {
        let rest = p;
        while (rest.length > maxLen) {
          let cut = rest.lastIndexOf(" ", maxLen);
          if (cut <= 0) cut = maxLen; // one very long word: unavoidable
          chunks.push(rest.slice(0, cut).trim());
          rest = rest.slice(cut).trim();
        }
        if (rest) chunks.push(rest);
      }
    }
  }
  return chunks;
}

/* ── the engine ── */
let sessionId = 0;

export type SpeakOptions = {
  rate?: number;
  onStart?: () => void;
  /** Fires when the queue finishes, errors out, or is stopped. */
  onEnd?: () => void;
  /** Word highlight while reading. speechSynthesis `boundary` events are
   *  unreliable across browsers (Chrome Android fires them, some browsers
   *  don't) — callers must treat this as best-effort: if no events arrive,
   *  nothing breaks, there is simply no highlight. */
  onWord?: (charIndex: number, charLength: number) => void;
  /** Stable id of the message being read (e.g. its timestamp). Passed to
   *  onSpeakingChange listeners so only that message's button shows
   *  "Stop reading" — a read started from another message must not light
   *  every button up. */
  id?: string;
};

export function speak(text: string, opts: SpeakOptions = {}): void {
  if (!ttsSupported()) return;
  const synth = window.speechSynthesis;
  const clean = stripForSpeech(text);
  if (!clean) return;
  const chunks = chunkText(clean);
  if (chunks.length === 0) return;
  // A previous read may still be queued: cancel it — but silently.
  // stopSpeaking() notifies listeners, and a notify(false) here would
  // clobber the new tap's optimistic button state (React batches the
  // tap's setSpeaking(true) with this notify, last write wins). The
  // fresh read sets speaking true again below, and finish() clears it.
  // When nothing is speaking, skip cancel() entirely: the
  // cancel-then-speak race drops the next utterance on Chrome/Android.
  // Either way the session is bumped so a stale async start can't fire.
  // (The cancel runs after the text checks above, so a no-op speak
  // never stops a read that is already playing.)
  if (speaking || synth.speaking || synth.pending) {
    sessionId++;
    synth.cancel();
    speaking = false;
    speakingId = undefined;
  } else {
    sessionId++;
  }
  const session = sessionId;
  const lang = detectSpeechLang(clean);
  const rate = opts.rate ?? getRate();
  let offset = 0;
  let started = false;
  let finished = false;
  let startTimer = 0;
  let stallTimer = 0;

  // Optimistic: the button shows Stop at once, and finish() below can
  // now always clear it. Previously speaking only turned true inside
  // onstart, so when an utterance never started, finish() was a no-op
  // (speaking was already false) and the button stuck on "Stop reading".
  speakingId = opts.id;
  setSpeaking(true);

  const clearTimers = () => {
    window.clearTimeout(startTimer);
    window.clearTimeout(stallTimer);
  };

  const finish = () => {
    if (finished || session !== sessionId) return;
    finished = true;
    clearTimers();
    setSpeaking(false);
    opts.onEnd?.();
  };

  // No onstart/onend for 30s: Chrome can report speaking=true while
  // nothing audible happens. Cancel the stuck queue so the button (and
  // the next read) is not wedged. Re-armed on every chunk boundary; a
  // 200-char chunk at the slowest rate takes ~21s, so 30s never cuts a
  // healthy read short.
  const armStallTimer = () => {
    window.clearTimeout(stallTimer);
    stallTimer = window.setTimeout(() => {
      if (session === sessionId && !finished) {
        synth.cancel();
        finish();
      }
    }, 30000);
  };

  const speakChunk = (index: number) => {
    if (session !== sessionId || index >= chunks.length) { finish(); return; }
    const chunk = chunks[index];
    const utterance = new SpeechSynthesisUtterance(chunk);
    utterance.lang = lang;
    utterance.rate = rate;
    utterance.pitch = 1;
    utterance.volume = 1;
    const voice = pickVoice(lang);
    if (voice) utterance.voice = voice;
    utterance.onstart = () => {
      if (session !== sessionId) return;
      started = true;
      setSpeaking(true);
      opts.onStart?.();
      armStallTimer();
    };
    utterance.onend = () => {
      if (session !== sessionId) return;
      offset += chunk.length + 1;
      armStallTimer();
      speakChunk(index + 1);
    };
    utterance.onerror = () => finish();
    utterance.onboundary = (e) => {
      if (e.name === "word" && session === sessionId) {
        opts.onWord?.(offset + e.charIndex, e.charLength);
      }
    };
    // Chrome leaves synthesis paused after some interruptions; a paused
    // queue never fires onstart. Resume before every chunk.
    try { synth.resume(); } catch { /* ignore */ }
    synth.speak(utterance);
  };

  const start = () => {
    if (session !== sessionId || finished) return;
    speakChunk(0);
    // Safety net: if onstart never fires the utterance was dropped
    // (blocked voice, no user gesture left, empty voice list) — do not
    // hang the UI on "Stop reading". The old check also required
    // !speechSynthesis.speaking, but Chrome can report speaking=true
    // while silent, so the timeout fires on !started alone.
    startTimer = window.setTimeout(() => {
      if (session === sessionId && !finished && !started) {
        synth.cancel();
        finish();
      }
    }, 3000);
    armStallTimer();
  };

  // Voices load async on Chrome — but speak() must still happen inside
  // the tap's user gesture when possible: Chrome on Android silently
  // drops speak() called without recent activation. When voices are
  // already loaded, start synchronously; only wait when the list is
  // still empty.
  if (synth.getVoices().length > 0) start();
  else void ensureVoices().then(start);
}

export function stopSpeaking(): void {
  sessionId++;
  if (ttsSupported()) window.speechSynthesis.cancel();
  setSpeaking(false);
  speakingId = undefined;
}
