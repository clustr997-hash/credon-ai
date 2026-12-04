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
  url?: string;
  search_query?: string;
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
  attachments?: { type: "image" | "pdf"; name: string; url?: string; text?: string; size?: number }[];
  agent?: AgentState;
  metadata?: Record<string, unknown>;
  error?: boolean;
  // Files the backend attached to this answer (agent PDFs, "make a
  // PDF" output): rendered as download chips under the answer.
  files?: WorkspaceFile[];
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
export type WorkspaceFile = { path: string; size: number; preview: string; modified?: string; download_url?: string; preview_url?: string };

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

/* ── provider generation status ────────────────────────────────
 * GET /health/providers runs a REAL generation probe per model
 * provider (a tiny completion), so ok:false means the model genuinely
 * cannot generate — not just a stale key check. Each call costs one
 * tiny DeepSeek completion, so the result is cached in memory for
 * 5 minutes and at most one request is ever in flight. Callers must
 * only call this when the user actually opens the Activity panel —
 * never on a timer, never on every render. */
export type ProviderStatusEntry = {
  name: string;
  ok: boolean;
  error: string;
};

export type ProviderStatus = {
  /** True when at least one model provider can actually generate. */
  canGenerate: boolean;
  /** Model providers only (deepseek/groq/gemini/openrouter/cerebras). */
  providers: ProviderStatusEntry[];
  /** False when the backend itself could not be reached at all. */
  reachable: boolean;
  checkedAt: number;
};

const MODEL_PROVIDERS = ["deepseek", "groq", "gemini", "openrouter", "cerebras"] as const;
const PROVIDER_STATUS_TTL_MS = 5 * 60 * 1000;

let providerStatusCache: ProviderStatus | null = null;
let providerStatusCacheAt = 0;
let providerStatusInFlight: Promise<ProviderStatus> | null = null;

export function getProviderStatus(): Promise<ProviderStatus> {
  const now = Date.now();
  if (providerStatusCache && now - providerStatusCacheAt < PROVIDER_STATUS_TTL_MS) {
    return Promise.resolve(providerStatusCache);
  }
  if (providerStatusInFlight) return providerStatusInFlight;
  providerStatusInFlight = (async () => {
    try {
      const base = await getLiveApiBase();
      const res = await fetch(`${base}/health/providers`, { cache: "no-store" });
      if (!res.ok) throw new Error(`health check failed (${res.status})`);
      const data = await res.json();
      const checks = (data?.checks ?? {}) as Record<string, { ok?: boolean; error?: string }>;
      const providers: ProviderStatusEntry[] = MODEL_PROVIDERS.map((name) => ({
        name,
        ok: Boolean(checks[name]?.ok),
        error: String(checks[name]?.error ?? ""),
      }));
      const result: ProviderStatus = {
        canGenerate: providers.some((p) => p.ok),
        providers,
        reachable: true,
        checkedAt: Date.now(),
      };
      providerStatusCache = result;
      providerStatusCacheAt = Date.now();
      return result;
    } catch {
      // Backend unreachable — never cache this, so reopening the panel
      // re-probes instead of showing a stale failure.
      return { canGenerate: false, providers: [], reachable: false, checkedAt: Date.now() };
    } finally {
      providerStatusInFlight = null;
    }
  })();
  return providerStatusInFlight;
}

/* ── chat sessions / profile / scheduled jobs ─────────────────────
 * Round-4 persistence fixes (Dec 2026): every call below goes
 * through getLiveApiBase() — the probed live backend — never a raw
 * NEXT_PUBLIC_API_BASE-or-localhost guess. The ScheduleDialog used
 * to fetch `process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000"`
 * directly, so on the production phone build its schedule calls went
 * to localhost and silently failed. These helpers are the single
 * place for session/profile/schedule traffic; callers check the
 * boolean/array result instead of assuming success. A failed fetch
 * returns a safe empty value — it never throws the caller's list
 * away (the old `.then(r => r.json())` without an r.ok check let a
 * single 500 wipe the sidebar to []). */

export type UserProfile = {
  name: string;
  role: string;
  subjects: string;
  language: string;
  notes: string;
};

export type StorageStatus = {
  backend: "firestore" | "local_file";
  durable: boolean;
  detail?: string;
  what_happens?: string;
  firestore?: { configured?: boolean; ok?: boolean; error?: string };
};

async function apiJson(path: string, init?: RequestInit): Promise<unknown | null> {
  try {
    const base = await getLiveApiBase();
    const res = await fetch(`${base}${path}`, { cache: "no-store", ...init });
    if (!res.ok) return null;
    return (await res.json()) as unknown;
  } catch {
    return null;
  }
}

/** All chat sessions for a user, newest first. [] when unreachable. */
export async function fetchSessions(userId: string): Promise<SessionSummary[]> {
  if (!userId) return [];
  const data = await apiJson(`/api/v1/chats/${encodeURIComponent(userId)}`);
  return Array.isArray(data) ? (data as SessionSummary[]) : [];
}

/** Transcript of one session: the raw `{ messages: [...] }` payload. */
export async function fetchTranscript(
  userId: string,
  sessionId: string
): Promise<{ messages: Array<Record<string, unknown>> } | null> {
  if (!userId || !sessionId) return null;
  const data = await apiJson(`/api/v1/chats/${encodeURIComponent(userId)}/${encodeURIComponent(sessionId)}`);
  if (!data || typeof data !== "object" || !Array.isArray((data as { messages?: unknown }).messages)) return null;
  return data as { messages: Array<Record<string, unknown>> };
}

export async function deleteChatSession(userId: string, sessionId: string): Promise<boolean> {
  return (
    (await apiJson(`/api/v1/chats/${encodeURIComponent(userId)}/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
    })) !== null
  );
}

export async function renameChatSession(userId: string, sessionId: string, preview: string): Promise<boolean> {
  return (
    (await apiJson(`/api/v1/chats/${encodeURIComponent(userId)}/${encodeURIComponent(sessionId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preview }),
    })) !== null
  );
}

/** Server-side profile (name, role, subjects…); empty profile when never saved. */
export async function fetchUserProfile(userId: string): Promise<UserProfile> {
  const empty: UserProfile = { name: "", role: "", subjects: "", language: "", notes: "" };
  if (!userId) return empty;
  const data = await apiJson(`/api/v1/profile/${encodeURIComponent(userId)}`);
  const profile = (data as { profile?: Partial<UserProfile> } | null)?.profile;
  if (!profile || typeof profile !== "object") return empty;
  return {
    name: typeof profile.name === "string" ? profile.name : "",
    role: typeof profile.role === "string" ? profile.role : "",
    subjects: typeof profile.subjects === "string" ? profile.subjects : "",
    language: typeof profile.language === "string" ? profile.language : "",
    notes: typeof profile.notes === "string" ? profile.notes : "",
  };
}

export async function saveUserProfile(userId: string, profile: UserProfile): Promise<boolean> {
  if (!userId) return false;
  return (
    (await apiJson(`/api/v1/profile/${encodeURIComponent(userId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(profile),
    })) !== null
  );
}

/** Move guest chats onto the signed-in Firebase uid after sign-in. */
export async function migrateGuestSessions(
  guestId: string,
  userId: string
): Promise<{ sessions_moved: number; messages_moved: number }> {
  if (!guestId || !userId || guestId === userId) return { sessions_moved: 0, messages_moved: 0 };
  const data = await apiJson("/api/v1/chats/migrate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ from_user_id: guestId, to_user_id: userId }),
  });
  const d = (data ?? {}) as { sessions_moved?: unknown; messages_moved?: unknown };
  return {
    sessions_moved: typeof d.sessions_moved === "number" ? d.sessions_moved : 0,
    messages_moved: typeof d.messages_moved === "number" ? d.messages_moved : 0,
  };
}

/** Which store chats actually land in, and whether it survives redeploys. */
export async function fetchStorageStatus(): Promise<StorageStatus | null> {
  const data = await apiJson("/api/v1/storage/status");
  if (!data || typeof data !== "object") return null;
  const d = data as StorageStatus;
  if (d.backend !== "firestore" && d.backend !== "local_file") return null;
  return d;
}

/** Scheduled jobs, via the live backend (never localhost on the phone). */
export async function fetchScheduledJobs(userId: string): Promise<ScheduledJob[]> {
  if (!userId) return [];
  const data = await apiJson(`/api/v1/schedule/${encodeURIComponent(userId)}`);
  const jobs = (data as { jobs?: unknown } | null)?.jobs;
  return Array.isArray(jobs) ? (jobs as ScheduledJob[]) : [];
}

export async function createScheduledJob(
  userId: string,
  goal: string,
  runAtISO: string,
  repeat: "once" | "daily" | "weekly"
): Promise<ScheduledJob | null> {
  const data = await apiJson("/api/v1/schedule", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, goal, run_at: runAtISO, repeat }),
  });
  if (!data || typeof data !== "object" || typeof (data as { id?: unknown }).id !== "string") return null;
  return data as ScheduledJob;
}

export async function deleteScheduledJob(jobId: string): Promise<boolean> {
  return (await apiJson(`/api/v1/schedule/${encodeURIComponent(jobId)}`, { method: "DELETE" })) !== null;
}
