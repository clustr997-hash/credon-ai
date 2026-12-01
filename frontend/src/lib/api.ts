export type Source = {
  title: string;
  url: string;
  source_type?: "knowledge" | "web";
  snippet?: string;
  trust_score?: number | string;
};

export type ImageResult = {
  image_url: string;
  thumbnail: string;
  title: string;
  source_url: string;
};

export type ModelInfo = {
  id: string;
  label: string;
  provider: string;
  description: string;
  default?: boolean;
  available?: boolean;
};

export type ThinkingStage = "planning" | "searching" | "thinking" | "generating" | "composing" | null;

export type AgentStep = {
  id: number;
  kind: "research" | "browse" | "reason" | "code";
  title: string;
  detail?: string;
  status?: "pending" | "running" | "done";
  terminal?: string[];
};

export type AgentToolEvent = {
  name: string;
  status: "ok" | "error" | "disabled" | string;
  output?: string;
  files_changed?: string[];
};

export type AgentState = {
  goal: string;
  steps: AgentStep[];
  activeTerminal: string[];
  toolEvents?: AgentToolEvent[];
  filesChanged?: string[];
  capabilities?: Record<string, boolean>;
  unsafeEnabled?: boolean;
} | null;

export type Message = {
  role: "user" | "assistant";
  text: string;
  confidence?: string;
  sources?: Source[];
  images?: ImageResult[];
  thinking?: string;
  thinkDurationSec?: number;
  suggestions?: string[];
  timestamp: number;
  streaming?: boolean;
  thinkingStreaming?: boolean;
  replyTo?: string;
  attachments?: { type: "image" | "pdf"; name: string; url?: string; text?: string }[];
  agent?: AgentState;
  metadata?: Record<string, unknown>;
  error?: boolean;
};

export type SessionSummary = {
  session_id: string;
  last_updated: string;
  message_count: number;
  preview: string;
};

export type MemoryItem = { id: string; question: string; answer: string; ts?: string };
export type ScheduledJob = {
  id: string;
  goal: string;
  run_at: string;
  repeat: "once" | "daily" | "weekly";
  status: string;
  last_run?: string;
  result_preview?: string;
};
export type WorkspaceFile = { path: string; size: number; preview: string; modified?: string };

export function resolveApiBase(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE?.trim();
  if (typeof window !== "undefined") {
    const hostname = window.location.hostname;
    const runningLocally = hostname === "localhost" || hostname === "127.0.0.1";
    if (!runningLocally && (!configured || /localhost|127\.0\.0\.1/i.test(configured))) {
      return "https://credon-ai-backend.onrender.com";
    }
  }
  return configured || "http://localhost:8000";
}

export const API = resolveApiBase();
const RENDER_API = "https://credon-ai-backend.onrender.com";

/**
 * Probe candidate backends and remember the live one.
 * Order: configured/local → Render. Cached for the session.
 *
 * Render's free tier cold-starts in 30–60s, so a single short probe
 * almost always fails on first visit. Each candidate is retried up to
 * 3 times with backoff before it is declared unreachable.
 * `lastProbeOk` records whether the most recent probe actually got a
 * 200 from /health — getLiveApiBase still falls back to the configured
 * base when the probe fails, so callers must check backendProbeOk()
 * to know whether the engine is really awake.
 */
let liveApiBase: string | null = null;
let probePromise: Promise<string> | null = null;
let lastProbeOk = false;

export function backendProbeOk(): boolean {
  return lastProbeOk;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Clear the cached probe result so the next call re-probes from scratch. */
export function resetBackendProbe(): void {
  liveApiBase = null;
  probePromise = null;
  lastProbeOk = false;
}

async function probe(base: string, timeoutMs = 10000): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${base}/health`, { signal: controller.signal, cache: "no-store" });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

export function getLiveApiBase(): Promise<string> {
  if (liveApiBase) return Promise.resolve(liveApiBase);
  if (!probePromise) {
    probePromise = (async () => {
      const candidates = [API];
      if (API !== RENDER_API) candidates.push(RENDER_API);
      // Bound the whole probe: with two candidates a hanging /health
      // could otherwise eat over a minute before we can show anything.
      const deadline = Date.now() + 40000;
      for (const candidate of candidates) {
        for (let attempt = 0; attempt < 3; attempt++) {
          // Don't start a 10s probe that would run past the deadline.
          if (Date.now() + 10000 > deadline) break;
          if (attempt > 0) await sleep(attempt === 1 ? 2000 : 5000);
          if (await probe(candidate)) {
            lastProbeOk = true;
            liveApiBase = candidate;
            return candidate;
          }
        }
        if (Date.now() > deadline) break;
      }
      lastProbeOk = false;
      liveApiBase = API; // fall through; direct engine takes over
      return liveApiBase;
    })();
  }
  return probePromise;
}

export function markBackendUnreachable(): void {
  liveApiBase = "__direct__";
}

export function backendReachable(): boolean {
  return liveApiBase !== "__direct__";
}

export function newSessionId(): string {
  if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
  return `s-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export type StreamEvent = Record<string, any> & { type: string };

/** POST an endpoint and consume its `data:` SSE stream. */
export async function streamSSE(
  endpoint: string,
  body: unknown,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
  base?: string
): Promise<void> {
  const origin = base || (await getLiveApiBase());
  const response = await fetch(`${origin}${endpoint}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok || !response.body) {
    throw new Error(`Request failed (${response.status})`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";

    for (const part of parts) {
      for (const line of part.split("\n")) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data:")) continue;
        try {
          onEvent(JSON.parse(trimmed.slice(5).trim()));
        } catch {
          /* ignore malformed frames */
        }
      }
    }
  }
}

export function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function faviconFor(url: string): string {
  return `https://www.google.com/s2/favicons?domain=${encodeURIComponent(domainOf(url))}&sz=64`;
}
