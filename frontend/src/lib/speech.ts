"use client";

/** Voice conversation: speech recognition + spoken replies. All on-device, free. */

type RecognitionLike = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  start: () => void;
  stop: () => void;
  onresult: ((e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: (() => void) | null;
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
  onEnd: () => void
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
  recognition.onerror = () => onEnd();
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

/* ── speaking state (so the Read-aloud button can show Stop) ── */
const listeners = new Set<(speaking: boolean) => void>();
let speaking = false;

function setSpeaking(value: boolean): void {
  if (speaking === value) return;
  speaking = value;
  listeners.forEach((fn) => fn(value));
}

export function onSpeakingChange(fn: (speaking: boolean) => void): () => void {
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
};

export function speak(text: string, opts: SpeakOptions = {}): void {
  if (!ttsSupported()) return;
  stopSpeaking(); // cancels any in-flight queue and bumps the session
  const session = sessionId;
  const clean = stripForSpeech(text);
  if (!clean) return;
  const chunks = chunkText(clean);
  const lang = detectSpeechLang(clean);
  const rate = opts.rate ?? getRate();
  let offset = 0;
  let started = false;

  const finish = () => {
    if (session !== sessionId) return;
    setSpeaking(false);
    opts.onEnd?.();
  };

  const speakChunk = (index: number) => {
    if (session !== sessionId || index >= chunks.length) { finish(); return; }
    const chunk = chunks[index];
    const utterance = new SpeechSynthesisUtterance(chunk);
    utterance.lang = lang;
    utterance.rate = rate;
    utterance.pitch = 1;
    const voice = pickVoice(lang);
    if (voice) utterance.voice = voice;
    utterance.onstart = () => {
      if (!started) { started = true; setSpeaking(true); opts.onStart?.(); }
    };
    utterance.onend = () => { offset += chunk.length + 1; speakChunk(index + 1); };
    utterance.onerror = () => finish();
    utterance.onboundary = (e) => {
      if (e.name === "word" && session === sessionId) {
        opts.onWord?.(offset + e.charIndex, e.charLength);
      }
    };
    window.speechSynthesis.speak(utterance);
  };

  // Voices may not be loaded yet on first use — wait briefly, then go.
  void ensureVoices().then(() => {
    if (session !== sessionId) return;
    speakChunk(0);
    // Safety net: if onstart never fires (blocked voice), don't hang the UI.
    window.setTimeout(() => { if (session === sessionId && !started && !window.speechSynthesis.speaking) finish(); }, 3000);
  });
}

export function stopSpeaking(): void {
  sessionId++;
  if (ttsSupported()) window.speechSynthesis.cancel();
  setSpeaking(false);
}
