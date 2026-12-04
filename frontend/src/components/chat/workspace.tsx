"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { onAuthStateChanged, signOut, type User } from "firebase/auth";
import { firebaseAuth } from "@/lib/firebase-client";
import {
  backendProbeOk,
  backendReachable,
  fetchUserProfile,
  getLiveApiBase,
  markBackendUnreachable,
  migrateGuestSessions,
  newSessionId,
  resetBackendProbe,
  saveUserProfile,
  streamSSE,
  type AgentStep,
  type Message,
  type ModelInfo,
  type SessionSummary,
  type Source,
  type WorkspaceFile,
} from "@/lib/api";
import {
  CREDON_SYSTEM_PROMPT,
  cacheLookup,
  cacheStore,
  directAvailable,
  directChatStream,
  directComplete,
  type DirectMessage,
} from "@/lib/direct";
import { extractPdfText } from "@/lib/pdf";
import {
  createRecognizer,
  isSpeaking,
  speak,
  speechSupported,
  stopSpeaking,
} from "@/lib/speech";
import { extractChecklist, loadTasks, saveTasks } from "@/lib/slash";
import { Sidebar } from "./sidebar";
import { Composer, type ChatMode } from "./composer";
import { ChatMessage, EmptyStateHero, TypingIndicator } from "./message";
import { AgentPanel, ScheduleDialog } from "./agent-panel";
import { AgentWorkspace } from "./agent-workspace";
import { ArtifactPanel } from "./artifact-panel";
import { PreviewModal, previewUrlForFile, type PreviewTarget } from "./preview-modal";
import { SettingsModal } from "@/components/modals/settings-modal";
import { CredonAvatar, credonStatusText, saveCredonLook } from "@/components/credon-avatar";
import { CREDON_LOOKS, matchLookCommand, resolveAvatarState } from "@/components/credon-avatar-registry";
import type { CredonState } from "@/components/credon-avatar-registry";
import { AvatarPanel, type ActivityStep, type AvatarActivityItem } from "./avatar-panel";
import { SkillsPanel, type SkillId, type SkillRunRequest, type SkillRunResult } from "./skills-panel";
import { TeamPanel, type TeamRunResult } from "./team-panel";
import { OfflineBanner } from "./request-error";
import { DownloadsModal } from "@/components/modals/downloads-modal";
import { ProfileModal, type MemoryProfile } from "@/components/modals/profile-modal";
import { KnowledgeModal } from "@/components/modals/knowledge-modal";
import { TasksModal } from "@/components/modals/tasks-modal";

const STAGE_LABELS: Record<string, string> = {
  planning: "Planning…",
  searching: "Searching sources…",
  evaluating: "Evaluating sources…",
  thinking: "Thinking…",
  working: "Working…",
  generating: "Composing answer…",
  composing: "Polishing response…",
};

/** Plain labels for the Activity panel's live run timeline. */
const TIMELINE_LABELS: Record<string, string> = {
  planning: "Planning",
  searching: "Searching the web",
  evaluating: "Checking sources",
  thinking: "Thinking",
  working: "Working",
  generating: "Writing your answer",
  composing: "Polishing your answer",
};

/** Tool-event kinds that PAUSE an agent run mid-flight instead of
 * finishing it. The backend ends the SSE stream with a `done` event
 * right after emitting one of these (agent.py: the ASK gates —
 * plan_approval, approval_required — and the ask-a-question
 * options_request), so `streaming`/`stage` go quiet while the job is
 * actually unfinished: steps still pending/running, an approval or
 * question card on screen. A `denied` event is NOT a pause — the run
 * was refused outright, so the job is over and "Ready" is honest. */
const PAUSE_EVENT_NAMES = new Set(["approval_required", "plan_approval", "options_request"]);

/** True when an agent turn is paused on the user: it emitted a pause
 * event and its steps are unfinished. Checked against the latest
 * message, so a finished run (all steps done) or a later chat turn
 * never counts as paused. */
function agentIsPaused(agent: NonNullable<Message["agent"]> | null | undefined): boolean {
  if (!agent) return false;
  const paused = (agent.toolEvents ?? []).some((e) => PAUSE_EVENT_NAMES.has(e.name));
  if (!paused) return false;
  return (agent.steps ?? []).some((s) => s.status === "pending" || s.status === "running");
}

/** One human line for a pause/denial tool event, for the Terminal.
 * Round-4.1 bug 10: the Terminal used to dump the event's raw JSON
 * payload verbatim ("tool:plan_approval ask" followed by the full
 * {"approval_id":...,"steps":[...]} object) — internal gibberish to
 * the user. The structured payload still rides in toolEvents, where
 * the approval card reads it; the Terminal only ever gets this plain
 * sentence. Returns null for any other tool event, whose short human
 * output (e.g. "wrote index.html") is kept as-is. */
function humanToolLine(event: { name?: unknown; output?: unknown; [key: string]: unknown }): string | null {
  const name = String(event.name ?? "");
  if (name !== "plan_approval" && name !== "approval_required" && name !== "options_request" && name !== "denied") return null;
  let data: Record<string, unknown> = {};
  try {
    data = JSON.parse(String(event.output || "{}")) as Record<string, unknown>;
  } catch {
    /* unparseable payload — fall through to the generic line below */
  }
  if (name === "plan_approval") {
    const steps = Array.isArray(data.steps) ? (data.steps as Record<string, unknown>[]) : [];
    const titles = steps
      .slice(0, 4)
      .map((s) => String(s.title ?? ""))
      .filter(Boolean);
    return `◇ plan approval needed — ${steps.length} step${steps.length === 1 ? "" : "s"}${titles.length ? `: ${titles.join(" · ")}` : ""}. Tap "Approve plan" above to run it.`;
  }
  if (name === "approval_required") {
    return `◇ approval needed — ${String(data.summary ?? data.tool ?? "this action")}. Check the card above.`;
  }
  if (name === "options_request") {
    return `◇ Credon asked: ${String(data.question ?? "one detail is needed before starting")}`;
  }
  return `◇ Credon won't do that — ${String(data.reason ?? "denied by policy")}`;
}

type Attachment = { file: File; kind: "image" | "pdf"; text?: string; objectUrl?: string; unreadable?: boolean };

/** The obvious job for a file sent with no instruction. A question paper
 * gets answered question by question; notes get summarised; an image (or
 * an unreadable file) gets the honest "can't see it yet" path on the
 * backend — never a web search for the filename, never silence. */
function defaultInstructionFor(atts: Attachment[]): string {
  const readable = atts.filter((a) => a.text);
  const hasQuestions = readable.some((a) =>
    /Q\s*\d+\s*\(|PYQ|previous year|marks|question paper/i.test(a.text || "")
  );
  if (hasQuestions)
    return "Answer the questions in the attached document one by one, with clear explanations.";
  if (readable.length > 0)
    return "Summarise the attached document and list its key points.";
  return "What is in the attached file? Describe it.";
}

function loadJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? ({ ...fallback, ...JSON.parse(raw) } as T) : fallback;
  } catch {
    return fallback;
  }
}

export function Workspace() {
  const router = useRouter();

  /* ── auth ── */
  const [authReady, setAuthReady] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const [isGuest, setIsGuest] = useState(false);
  const [userId, setUserId] = useState("");

  /* ── chat ── */
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [currentSession, setCurrentSession] = useState("");
  const [query, setQuery] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [stage, setStage] = useState<string | null>(null);
  /* Pre-run work with a real label: reading a pasted page or an
   * attached file happens BEFORE setStreaming(true) (the assistant
   * message doesn't exist yet), so without this the avatar sat on
   * "Ready" for the whole ingest — seconds of real work with a fake
   * idle. While set, the avatar shows the thinking scene and the
   * header shows this exact label; cleared the moment the run starts.
   * Never a fake "working": it is only set around the two real awaits
   * in send() (link read, file ingest). */
  const [preparing, setPreparing] = useState<string | null>(null);
  /* Live run timeline for the Activity panel: one entry per stage the
   * run actually went through, with the time it started. Completed
   * steps stay visible for the rest of the chat; a new run starts a
   * fresh timeline. Never invented — only real stage changes land here. */
  const [runTimeline, setRunTimeline] = useState<ActivityStep[]>([]);
  const abortRef = useRef<AbortController | null>(null);
  /* Paused-agent flag, set synchronously by engineAgent's `tool`
   * handler when the backend pauses the run on the user and read by
   * its `done` handler — a ref, not state, because the `done` event
   * can arrive in the same SSE batch before React has re-rendered the
   * tool event into messages. Reset at the start of every send(). */
  const agentPausedRef = useRef(false);
  // Latest messages, readable after an awaited send() resolves: state
  // itself may not have flushed yet, so the skill-result check below
  // reads the ref instead of the stale closure value.
  const messagesRef = useRef<Message[]>([]);
  messagesRef.current = messages;

  /* Record stage changes into the run timeline. A stage arriving after
   * the previous run finished starts a fresh timeline; stage -> null
   * (run ended, or answer tokens streaming) closes the active step. */
  useEffect(() => {
    if (stage) {
      const label = TIMELINE_LABELS[stage] ?? "Working";
      setRunTimeline((prev) => {
        const active = prev.find((s) => s.state === "active");
        if (active && active.id === stage) return prev;
        const now = Date.now();
        let next = prev;
        if (active) {
          next = prev.map((s) => (s.state === "active" ? { ...s, state: "done" as const, endedAt: now } : s));
        } else if (prev.length > 0) {
          next = [];
        }
        return [...next, { id: stage, label, state: "active" as const, startedAt: now }];
      });
    } else {
      setRunTimeline((prev) => {
        if (!prev.some((s) => s.state === "active")) return prev;
        const now = Date.now();
        return prev.map((s) => (s.state === "active" ? { ...s, state: "done" as const, endedAt: now } : s));
      });
    }
  }, [stage]);

  /* ── composer ── */
  const [mode, setMode] = useState<ChatMode>("chat");
  /* ── skills: which named skill is running, and its last outcome ── */
  const [skillRunning, setSkillRunning] = useState<SkillId | null>(null);
  const [skillResult, setSkillResult] = useState<SkillRunResult | null>(null);
  /* ── team: whether a Team run is live, and its last outcome ── */
  const [teamRunning, setTeamRunning] = useState(false);
  const [teamResult, setTeamResult] = useState<TeamRunResult | null>(null);
  /* ── skill hint: timestamp of the assistant message whose
   * metadata.suggested_skill chip the user dismissed (or ran). ── */
  const [dismissedSkillHint, setDismissedSkillHint] = useState<number | null>(null);
  /* ── connectivity: the deleted chat page used to show the offline
   * notice; the live app needs one here instead. ── */
  const [isOnline, setIsOnline] = useState(() =>
    typeof navigator === "undefined" ? true : navigator.onLine
  );
  useEffect(() => {
    const on = () => setIsOnline(true);
    const off = () => setIsOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", off);
    };
  }, []);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadStatus, setUploadStatus] = useState<string | null>(null);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [selectedModel, setSelectedModel] = useState("");
  const [listening, setListening] = useState(false);
  const [voiceReplies, setVoiceReplies] = useState(false);
  const recognizerRef = useRef<ReturnType<typeof createRecognizer>>(null);
  const [toast, setToast] = useState<string | null>(null);

  /* ── ui ── */
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [downloadsOpen, setDownloadsOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [knowledgeOpen, setKnowledgeOpen] = useState(false);
  const [tasksOpen, setTasksOpen] = useState(false);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [artifact, setArtifact] = useState<Message | null>(null);
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget | null>(null);
  const [memory, setMemory] = useState<MemoryProfile>({ name: "", role: "", subjects: "", language: "", notes: "" });
  const [agentFiles, setAgentFiles] = useState<WorkspaceFile[]>([]);

  /* ── avatar ──
   * One avatar, ten looks (see the registry — credon-avatar-registry.tsx).
   * The ack key bumps on every send and is threaded to the just-sent
   * user message, where the reaction chip lives; the header avatar
   * never gets it. */
  const [avatarPanelOpen, setAvatarPanelOpen] = useState(false);
  const [avatarAckKey, setAvatarAckKey] = useState(0);

  /* ── avatar mood: transient reactions (celebrating / confused /
   * sorry / happy) flashed for ~2.5s by the run's outcome, then
   * cleared. `flashMood` is the only writer; the timeout ref lets a
   * new flash replace a running one. The resolved avatar state
   * (registry's resolveAvatarState) gives the mood top priority over
   * streaming/offline, so a finished job celebrates even while the
   * last tokens are still flushing. */
  const [transientMood, setTransientMood] = useState<CredonState | null>(null);
  const moodTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const flashMood = useCallback((mood: CredonState, ms = 2500) => {
    if (moodTimerRef.current) clearTimeout(moodTimerRef.current);
    setTransientMood(mood);
    moodTimerRef.current = setTimeout(() => setTransientMood(null), ms);
  }, []);
  useEffect(() => {
    return () => {
      if (moodTimerRef.current) clearTimeout(moodTimerRef.current);
    };
  }, []);
  /* ── avatar state + header status: the ONE derivation ──
   * The old code fed resolveAvatarState only `streaming` + `stage`,
   * and both go quiet the moment an SSE stream ends — so the avatar
   * fell back to idle/"Ready" in three situations where Credon was
   * NOT actually free:
   *  1. Pre-run work: reading a pasted page / attached file happens
   *     before setStreaming(true). `preparing` covers it — the avatar
   *     shows thinking and the header names the real job.
   *  2. Paused agent run: the backend ends the stream with `done`
   *     right after an approval/question event while steps are still
   *     pending. `agentAwaiting` covers it — the header says "Waiting
   *     for you…" instead of "Ready". The avatar animation stays idle
   *     (the engine really isn't computing) but the LABEL never claims
   *     the job is done. Checked against the latest message only, so
   *     a later chat turn clears it.
   *  3. Stale "running" steps from an interrupted run: those are fixed
   *     at the source (useAgentWorkspace live-gates them to pending),
   *     so they never reach this derivation as "working".
   * "Ready" therefore shows only when nothing is streaming, nothing
   * is being prepared, and no agent turn is paused on the user — i.e.
   * truly idle. `headerStatus` is the single string the header AND
   * the Activity panel render, so the two can never contradict. */
  const lastMsg = messages[messages.length - 1];
  const agentAwaiting = !streaming && agentIsPaused(lastMsg?.agent);
  const avatarBusy = streaming || preparing !== null;
  const headerStatus =
    preparing ??
    (agentAwaiting ? "Waiting for you…" : credonStatusText(stage, streaming, isOnline));
  const avatarState = resolveAvatarState({
    streaming: avatarBusy,
    stage: preparing ? "thinking" : stage,
    online: isOnline,
    mood: transientMood,
  });

  /* ── header: in flow, get out of the way while reading ──
   * The header used to float (absolute) over the message list, so at
   * 44px + status line it covered lines of text while scrolling —
   * Swapnil's 22:11 screenshots show "Good luck, Sroth…" and
   * "Coverage 0.70…" hidden behind the avatar pill, and the 20:30
   * screenshot shows an answer's first lines cut by the "Ready" card:
   * the list's pt-24 only cleared the header at scrollTop 0, and the
   * collapse below only kicked in past 72px, so any small scroll (or
   * any scroll at all while streaming, which forced the header full)
   * slid text underneath the solid-background card. It is in flow now:
   * a normal row above the message list that reserves its own height,
   * so no message text can ever slide underneath it, at any scroll
   * position, on any width. Once the list is scrolled down past
   * 72px the header still collapses to a small low-opacity chip —
   * the avatar scales down, the status line folds away, the side
   * controls fade — purely to give back room while reading, not to
   * avoid covering text. Scroll back near the top — or start
   * streaming, when the working state must be visible — and the full
   * header comes back. Tap still opens Activity in both states, and
   * the hamburger / settings pills stay reachable. Pure CSS + the
   * list's own scroll event; no new dependencies. */
  const HEADER_COLLAPSE_AT = 72;
  const [headerCompact, setHeaderCompact] = useState(false);
  const headerCompactRef = useRef(false);

  const scrollRef = useRef<HTMLDivElement>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2600);
  }, []);

  /* ── boot ── */
  useEffect(() => {
    setCollapsed(localStorage.getItem("credon-sidebar") === "1");
    setVoiceReplies(localStorage.getItem("credon-voice") === "1");
    setMemory(loadJson("credon-memory", memory));

    const guest = localStorage.getItem("credon-guest") === "1";
    setIsGuest(guest);

    if (!firebaseAuth) {
      const localId = localStorage.getItem("credon-uid") || `local-${newSessionId()}`;
      localStorage.setItem("credon-uid", localId);
      setUserId(localId);
      setAuthReady(true);
      return;
    }
    const unsub = onAuthStateChanged(firebaseAuth, (firebaseUser) => {
      if (firebaseUser) {
        localStorage.removeItem("credon-guest");
        setIsGuest(false);
        setUser(firebaseUser);
        setUserId(firebaseUser.uid);
        // Guest → signed-in migration: chats started under the guest id
        // (localStorage credon-uid) move onto the Firebase uid once, so
        // they don't vanish the moment the user signs in. Idempotent
        // server-side; the localStorage swap below stops repeat calls.
        const guestId = localStorage.getItem("credon-uid");
        if (guestId && guestId !== firebaseUser.uid) {
          localStorage.setItem("credon-uid", firebaseUser.uid);
          void migrateGuestSessions(guestId, firebaseUser.uid).catch(() => {});
        }
      } else if (!guest) {
        router.replace("/login");
        return;
      } else {
        const localId = localStorage.getItem("credon-uid") || `guest-${newSessionId()}`;
        localStorage.setItem("credon-uid", localId);
        setUserId(localId);
      }
      setAuthReady(true);
    });
    return () => unsub();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* probe backends + load models/sessions */
  useEffect(() => {
    if (!userId) return;
    setCurrentSession((prev) => prev || newSessionId());

    // Server profile is the source of truth for the name: the Profile
    // modal used to save it only to localStorage, so it never showed on
    // another device. Local values win where set; server fills gaps.
    void fetchUserProfile(userId)
      .then((p) => {
        // Fallback (round-4 item 7): a signed-in user who never saved a
        // profile has an empty server profile AND an empty memory, so
        // Settings → Your Profile showed Name "—". The Firebase
        // displayName is the real name — seed it so the profile never
        // shows all-blank for a signed-in user. Role / Subjects have
        // no account fallback and stay blank until typed, never invented.
        const fallbackName = p.name || user?.displayName || "";
        if (!fallbackName && !p.role && !p.subjects && !p.language && !p.notes) return;
        setMemory((prev) => ({
          ...prev,
          name: prev.name || fallbackName,
          role: prev.role || p.role,
          subjects: prev.subjects || p.subjects,
          language: prev.language || p.language,
          notes: prev.notes || p.notes,
        }));
      })
      .catch(() => {});

    void getLiveApiBase().then(async (base) => {
      const reachable = backendReachable();
      if (reachable) {
        try {
          const r = await fetch(`${base}/api/v1/models`);
          const data = await r.json();
          const list: ModelInfo[] = Array.isArray(data.models) ? data.models : [];
          setModels(list.filter((m) => m.available !== false));
          const preferred = list.find((m) => m.default) || list[0];
          if (preferred) setSelectedModel(preferred.id);
        } catch {
          /* direct mode */
        }
        fetch(`${base}/api/v1/chats/${encodeURIComponent(userId)}`)
          .then((r) => (r.ok ? r.json() : null))
          .then((list) => {
            // A failed refresh must never wipe the sidebar: only apply
            // when the server actually returned a session list.
            if (Array.isArray(list)) setSessions(list);
          })
          .catch(() => {});
      }
      if (directAvailable()) {
        setModels((prev) =>
          prev.length
            ? prev
            : [
                { id: "credon", label: "Credon", provider: "credon", description: "One model — real answers, checked against live sources", default: true },
              ]
        );
        setSelectedModel((prev) => prev || "credon");
      }
    });

    // Landing-page draft: put the prompt in the composer, UNSENT, with
    // the skill noted — never auto-send a prompt the user didn't type
    // here (the old credon-pending-query auto-send fired as a guest
    // even for signed-in users). Retire the old key if one lingers.
    localStorage.removeItem("credon-pending-query");
    const draftRaw = localStorage.getItem("credon-pending-draft");
    if (draftRaw) {
      localStorage.removeItem("credon-pending-draft");
      try {
        const draft = JSON.parse(draftRaw) as { text?: string; skill?: string | null };
        if (typeof draft.text === "string" && draft.text.trim()) {
          setQuery(draft.text.trim());
          if (draft.skill) notify(`From the landing page: ${draft.skill} — edit and send when ready`);
        }
      } catch {
        /* malformed draft — ignore, the composer stays empty */
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId]);

  /* autoscroll */
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  /* collapse the header once the reader has scrolled past it
   * (see HEADER_COLLAPSE_AT above). rAF-throttled so a fast fling
   * doesn't re-render every scroll event; state only flips when the
   * compactness actually changes. */
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    let raf = 0;
    const onScroll = () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        const compact = el.scrollTop > HEADER_COLLAPSE_AT;
        if (compact !== headerCompactRef.current) {
          headerCompactRef.current = compact;
          setHeaderCompact(compact);
        }
      });
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    return () => {
      el.removeEventListener("scroll", onScroll);
      if (raf) cancelAnimationFrame(raf);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* shortcuts */
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        startNewChat();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* ── actions ── */
  function toggleSidebar() {
    setCollapsed((prev) => {
      localStorage.setItem("credon-sidebar", prev ? "0" : "1");
      return !prev;
    });
  }

  function toggleVoice() {
    setVoiceReplies((prev) => {
      localStorage.setItem("credon-voice", prev ? "0" : "1");
      if (prev) stopSpeaking();
      else notify("Voice replies on — Credon will speak answers");
      return !prev;
    });
  }

  function startNewChat() {
    abortRef.current?.abort();
    setStreaming(false);
    setStage(null);
    setRunTimeline([]);
    setMessages([]);
    setAgentFiles([]);
    setCurrentSession(newSessionId());
    setQuery("");
    setMobileOpen(false);
  }

  async function openSession(id: string) {
    setMobileOpen(false);
    if (!backendReachable()) {
      notify("Chat history needs the Credon engine running");
      return;
    }
    abortRef.current?.abort();
    try {
      const base = await getLiveApiBase();
      const r = await fetch(`${base}/api/v1/chats/${encodeURIComponent(userId)}/${id}`);
      if (!r.ok) {
        notify("Could not load that chat");
        return;
      }
      const data = await r.json();
      if (!Array.isArray(data.messages)) {
        notify("Could not load that chat");
        return;
      }
      const restored: Message[] = (data.messages || []).map((m: Record<string, unknown>) => ({
        role: m.role as Message["role"],
        text: String(m.text ?? ""),
        confidence: (m.confidence as string) || undefined,
        sources: (m.sources as Source[]) || [],
        thinking: (m.thinking as string) || "",
        timestamp: Date.parse(String(m.created_at ?? "")) || Date.now(),
        // Files + agent state ride the transcript now (chat_store saves
        // them with the message): without these the PDF download chip
        // and the agent workspace vanished on reload (round-4 live
        // test, 3 Dec). The agent state lives in metadata.agent —
        // ChatMessage carries metadata through unchanged.
        files: (m.files as WorkspaceFile[]) || [],
        agent: ((m.metadata as { agent?: Message["agent"] } | undefined)?.agent as Message["agent"]) || null,
      }));
      setMessages(restored);
      setCurrentSession(id);
    } catch {
      notify("Could not load that chat");
    }
  }

  async function deleteSession(id: string) {
    setSessions((prev) => prev.filter((s) => s.session_id !== id));
    if (!backendReachable()) return;
    try {
      const base = await getLiveApiBase();
      await fetch(`${base}/api/v1/chats/${encodeURIComponent(userId)}/${id}`, { method: "DELETE" });
    } catch {
      /* ignore */
    }
    if (id === currentSession) startNewChat();
  }

  async function handleAttachFiles(files: FileList | null) {
    if (!files) return;
    const picked = Array.from(files);
    // Some systems report an empty MIME type — fall back to the extension
    // so a real PDF/image is never rejected for a missing type.
    const isSupported = (f: File) =>
      f.type.startsWith("image/") ||
      f.type === "application/pdf" ||
      /\.(pdf|png|jpe?g|webp|gif)$/i.test(f.name);
    const valid = picked.filter(isSupported).slice(0, 5);
    const dropped = picked.filter((f) => !isSupported(f));
    if (dropped.length > 0) {
      // Never drop a file silently: name it and say where it CAN go.
      notify(
        `Can't attach ${dropped.map((f) => f.name).join(", ")} — this chat only takes PDF or image files. ` +
          `Word, Excel and Slides files go through the Documents skill card.`
      );
    }
    for (const file of valid) {
      const kind: "image" | "pdf" = file.type.startsWith("image/") ? "image" : "pdf";
      // Every attachment gets an object URL so the preview modal can
      // actually show it — previously PDFs had none, so clicking a PDF
      // chip opened a preview with nothing in it.
      const att: Attachment = { file, kind, objectUrl: URL.createObjectURL(file) };
      if (kind === "pdf") {
        setUploading(true);
        setUploadStatus(`Reading ${file.name}…`);
        try {
          const { text } = await extractPdfText(file);
          if (text.trim()) {
            att.text = text;
            setUploadStatus(`${file.name} ready — ${text.length.toLocaleString()} characters read`);
          } else {
            // Scanned / image-only PDF: pdfjs finds no embedded text.
            // Keep the file (preview still works) but say so honestly
            // instead of a silent "No text extracted yet." later.
            att.unreadable = true;
            setUploadStatus(`No readable text in ${file.name} — it looks like a scanned or image file. You can still preview it.`);
          }
        } catch (err) {
          att.unreadable = true;
          // A timeout carries its own honest message — show it instead
          // of the generic line so the user knows what actually happened.
          setUploadStatus(err instanceof Error ? err.message : `Couldn't read ${file.name} in this browser`);
        }
        setTimeout(() => setUploadStatus(null), 2600);
        setUploading(false);
      } else {
        // Images: read them through the backend at attach time, like
        // PDFs — POST /ingest/image runs Groq vision first (no OCR key
        // needed) and returns the transcribed text. Only mark the chip
        // "no text" when that ingest actually comes back empty/failed.
        // (Previously every image was marked unreadable up front, so
        // the chip said "no text" even for a page full of text.)
        if (backendReachable()) {
          setUploading(true);
          setUploadStatus(`Reading ${file.name}…`);
          try {
            const base = await getLiveApiBase();
            const form = new FormData();
            form.append("user_id", userId);
            form.append("file", file);
            const res = await fetch(`${base}/api/v1/ingest/image`, { method: "POST", body: form });
            const data = await res.json();
            const seen = String(data.vision_text || data.transcribed_text || data.image_context || data.ocr_text || "").trim();
            if (seen) {
              att.text = seen;
              setUploadStatus(`${file.name} ready — ${seen.length.toLocaleString()} characters read`);
            } else {
              att.unreadable = true;
              setUploadStatus(`No readable text in ${file.name} — try a clearer, well-lit photo. You can still preview it.`);
            }
          } catch {
            att.unreadable = true;
            setUploadStatus(`Couldn't read ${file.name} — the engine didn't answer. You can still preview it.`);
          }
          setTimeout(() => setUploadStatus(null), 2600);
          setUploading(false);
        } else {
          att.unreadable = true;
        }
      }
      setAttachments((prev) => [...prev, att]);
    }
  }

  function previewAttachment(index: number) {
    const att = attachments[index];
    if (!att) return;
    setPreviewTarget({ kind: att.kind, name: att.file.name, url: att.objectUrl, text: att.text });
  }

  /* ── voice ── */
  function handleVoiceTap() {
    if (listening) {
      recognizerRef.current?.stop();
      return;
    }
    if (!speechSupported()) {
      notify("Voice input isn't supported in this browser");
      return;
    }
    const recognizer = createRecognizer(
      (finalText) => {
        const next = query ? `${query} ${finalText}` : finalText;
        setQuery(next);
        if (voiceReplies && next.trim()) {
          setTimeout(() => void send(next), 150);
        }
      },
      (interim) => setQuery((prev) => (prev.includes(interim) ? prev : `${prev ? `${prev} ` : ""}${interim}`)),
      () => setListening(false),
      (error) => {
        if (error === "not-allowed" || error === "service-not-allowed") {
          notify("Microphone is blocked — allow mic access for this site, then tap the mic again");
        }
      }
    );
    if (recognizer) {
      recognizerRef.current = recognizer;
      recognizer.start();
      setListening(true);
    }
  }

  /* ── image generation (free, keyless) ── */
  function tryImageGen(text: string): string | null {
    const m = text.match(/^(?:\/image|\/genimage)\s+(.+)/i) ||
      text.match(/^generate an image of\s+(.+)/i) ||
      text.match(/^draw\s+(?:me\s+)?(.+)/i);
    if (!m) return null;
    const prompt = m[1].trim();
    const url = `https://image.pollinations.ai/prompt/${encodeURIComponent(prompt)}?width=1024&height=768&nologo=true&seed=${Date.now() % 100000}`;
    return `![${prompt.slice(0, 60)}](${url})\n\n*Generated with Credon image — prompt: “${prompt}”*`;
  }

  /* ── avatar look: ten looks in the registry. A look command switches
   * the look with no model call — the matcher lives in the registry
   * (matchLookCommand), so this function never hardcodes a look name;
   * adding a look is one registry entry and its chat phrases work
   * here automatically. The ack bump + reaction chip already fired
   * above, so the switch still gets its reaction. Any other look word
   * is answered, not obeyed. */
  function tryAvatarLookCommand(text: string): boolean {
    const look = matchLookCommand(text);
    if (look) {
      const def = CREDON_LOOKS.find((l) => l.id === look);
      saveCredonLook(look);
      notify(def ? def.confirm : "Look changed.");
      return true;
    }
    const lower = text.toLowerCase();
    if (
      /\b(?:wear|put on|try)\s+(?:the\s+|a\s+)?(hat|suit|dress|mask)\b/.test(lower) ||
      /\b(?:normal|default|classic)\s+look\b/.test(lower) ||
      /\btake\s+(?:them|it|those)\s+off\b/.test(lower)
    ) {
      notify(
        `Credon has ${CREDON_LOOKS.length} looks — ${CREDON_LOOKS.map((l) => l.label).join(", ")}. Which one?`
      );
      return true;
    }
    return false;
  }

  /* ── send ── */
  /* ── team ──
   * The default task when the composer is empty: the AI Team demo's own
   * job (ai-team-demo/README.md) — a study streak tracker CLI the five
   * agents build, test, review and judge end to end. */
  const DEFAULT_TEAM_TASK =
    "Build a study streak tracker CLI in Python — commands: add <minutes>, streak, total, reset, data in streaks.json. Write the code, write pytest tests, run them, review the code and the test report, then score the result 0–1 against this request.";

  /* ── skills: a named skill runs through the existing Agent mode.
   * Refinery is excluded — the panel runs it inline against its own
   * endpoint. The goal carries the skill's input; the context (notes)
   * rides along so the agent sees it. The outcome lives in the chat
   * above; the panel only mirrors a one-line pointer to it. */
  async function handleRunSkill(req: SkillRunRequest) {
    if (req.skill === "refinery") return;
    if (streaming || skillRunning) return;
    setSkillRunning(req.skill);
    setSkillResult(null);
    setMode("agent");
    const fullGoal = req.context.trim()
      ? `${req.goal}\n\nContext:\n${req.context.trim()}`
      : req.goal;
    try {
      await send(fullGoal, { forceMode: "agent" });
      // The panel result must reflect what the run actually did, not
      // just that send() didn't throw: a refusal answer, an error
      // message, or agent steps left pending/running all count as not
      // finished cleanly.
      const lastAssistant = [...messagesRef.current]
        .reverse()
        .find((m) => m.role === "assistant" && !m.streaming);
      const text = (lastAssistant?.text ?? "").trim();
      const refused = /^(i'm sorry|i am sorry|sorry, i can't|i can't provide|i couldn't generate)/i.test(text);
      // A run paused on the user (plan approval / question) is NOT a
      // failure, and must never show the failure banner: every 4-step
      // plan pauses with all steps pending by design, so the old
      // `stuck` check read that as "did not finish cleanly" after
      // EVERY skill run (round-4.1 bug 5). A paused run shows no
      // banner at all — the approval card in the chat is the call to
      // action. Only a run that actually ended (not paused) with
      // steps still pending/running counts as stuck.
      const paused = agentIsPaused(lastAssistant?.agent);
      const stuck = !paused && (lastAssistant?.agent?.steps ?? []).some((s) => s.status === "pending" || s.status === "running");
      if (paused) {
        setSkillResult(null);
      } else if (!lastAssistant || lastAssistant.error === true || !text || refused || stuck) {
        // No "tap Regenerate" here: on the home view there is no chat
        // above and no Regenerate button — the old wording pointed at
        // controls that did not exist (round-4.1 bug 5).
        setSkillResult({ skill: req.skill, ok: false, message: "The skill run did not finish cleanly. See the chat above for what happened." });
      } else {
        setSkillResult({ skill: req.skill, ok: true, message: "Finished — the result is in the chat above." });
      }
    } catch {
      setSkillResult({ skill: req.skill, ok: false, message: "The skill run failed. See the chat above for what happened." });
    } finally {
      setSkillRunning(null);
    }
  }

  /* ── team: a Team run goes through send() with forceMode "team",
   * exactly the way a skill goes through send() with forceMode
   * "agent" — same user/assistant message pair, same streaming
   * pattern, same session. The task is the composer's current text;
   * with an empty composer the team builds the default study streak
   * tracker. The panel result mirrors what the run actually did:
   * an error message or an empty answer counts as not finished
   * cleanly — a run that ended with a verdict (even a low score) is
   * a finished run, not a failure. */
  async function handleRunTeam() {
    if (streaming || teamRunning) return;
    const task = query.trim() || DEFAULT_TEAM_TASK;
    setTeamRunning(true);
    setTeamResult(null);
    const startedAt = Date.now();
    try {
      await send(task, { forceMode: "team" });
      const lastAssistant = [...messagesRef.current]
        .reverse()
        .find((m) => m.role === "assistant" && !m.streaming && m.timestamp >= startedAt);
      const text = (lastAssistant?.text ?? "").trim();
      if (!lastAssistant || lastAssistant.error === true || !text) {
        setTeamResult({ ok: false, message: "The Team run did not finish cleanly. See the chat above for what happened." });
      } else {
        setTeamResult({ ok: true, message: "Finished — the result and the Judge's verdict are in the chat above." });
      }
    } catch {
      setTeamResult({ ok: false, message: "The Team run failed. See the chat above for what happened." });
    } finally {
      setTeamRunning(false);
    }
  }

  /* ── skill hint: the backend annotates a confident skill-intent match
   * (metadata.suggested_skill) on the chat answer. Until now nothing read
   * it, so a clear "exam prep" message got a plain chat answer and the
   * skill waited for a manual form fill (decision audit #1). Show one
   * dismissible chip above the composer offering to run that skill as an
   * Agent job, using the user's own message as the goal. Agent-mode
   * skills only — Refinery has its own panel and CSV already auto-routes
   * in chat, so neither gets a chip. */
  const SKILL_HINT_MAP: Record<string, { id: SkillId; label: string }> = {
    "exam-prep": { id: "exam-prep", label: "Exam prep" },
    "research-report": { id: "research", label: "Research report" },
    "build-tool": { id: "build-tool", label: "Build a tool" },
    "expense-calculator": { id: "expense-calculator", label: "Expense calculator" },
    "deep-research": { id: "deep-research", label: "Deep research" },
    "code-review": { id: "code-review", label: "Code review" },
    "test-writer": { id: "test-writer", label: "Test writer" },
    "security-audit": { id: "security-audit", label: "Security audit" },
  };

  function renderSkillHint() {
    if (streaming || skillRunning) return null;
    const lastAssistant = [...messages]
      .reverse()
      .find((m) => m.role === "assistant" && !m.streaming && !m.error);
    if (!lastAssistant || dismissedSkillHint === lastAssistant.timestamp) return null;
    const hint = lastAssistant.metadata?.suggested_skill as
      | { skill?: string; mode?: string }
      | undefined;
    if (!hint || hint.mode !== "agent" || typeof hint.skill !== "string") return null;
    const mapped = SKILL_HINT_MAP[hint.skill];
    if (!mapped) return null;
    const lastUser = [...messages].reverse().find((m) => m.role === "user" && m.text.trim());
    if (!lastUser) return null;
    const run = () => {
      setDismissedSkillHint(lastAssistant.timestamp);
      void handleRunSkill({ skill: mapped.id, goal: `${mapped.label}: ${lastUser.text.trim()}`, context: "" });
    };
    return (
      <div className="px-4 pb-2">
        <div className="flex items-center gap-2 rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] px-3 py-2 text-[13px] text-[var(--text)]">
          <span className="min-w-0 flex-1 truncate">This looks like {mapped.label} — run it as a skill?</span>
          <button
            type="button"
            onClick={run}
            className="shrink-0 rounded-lg bg-[var(--accent)] px-2.5 py-1 font-semibold text-white"
          >
            Run skill
          </button>
          <button
            type="button"
            onClick={() => setDismissedSkillHint(lastAssistant.timestamp)}
            aria-label="Dismiss"
            className="shrink-0 rounded-lg px-2 py-1 text-[var(--text-faint)]"
          >
            Dismiss
          </button>
        </div>
      </div>
    );
  }

  async function send(rawText?: string, opts: { feedbackNote?: string; forceMode?: ChatMode | "team" } = {}) {
    let text = (rawText ?? query).trim();
    const attached = [...attachments];
    // Attachment-only send: a file alone is a message. With no typed
    // instruction, Credon does the obvious job for the file — a question
    // paper gets answered, notes get summarised, an image gets the honest
    // can't-see-it reply. Never demand typed text. (The `uploading` gate
    // stays in the composer: extraction must finish first, so the text
    // below is complete when the message is sent.)
    if ((!text && attached.length === 0) || streaming || !authReady) return;
    // A new run starts fresh — a previous run's pause no longer applies.
    agentPausedRef.current = false;
    setAvatarAckKey((k) => k + 1); // avatar reacts the moment a message is sent — before the look-command / image-gen early returns, so every real send reacts
    if (!text) text = defaultInstructionFor(attached);
    // Skills run through Agent mode even when the composer is in chat mode.
    const runMode = opts.forceMode ?? mode;
    stopSpeaking();

    /* avatar look command — "wear sunglasses" etc. changes the look, no model call */
    if (tryAvatarLookCommand(text)) {
      setQuery("");
      if (attached.length > 0) {
        // The file was NOT sent with the look command — it stays attached
        // for the next real message, and the user must be told that.
        notify("Look changed — your file is still attached and will go with your next message.");
      }
      return;
    }

    // (The sorry reaction for an unreadable attachment fires after the
    // ingest step below, once vision/OCR has had its chance.)


    /* link awareness: pasted URL → Credon reads the page first */
    const urlMatch = text.match(/https?:\/\/[^\s)]+/);
    let linkContext = "";
    if (urlMatch && backendReachable() && runMode !== "agent" && runMode !== "team") {
      // Real work before the run starts: the avatar must show it,
      // not "Ready". Cleared right after — before the image-gen early
      // return below, so no label can leak past this block.
      setPreparing("Reading that page…");
      try {
        const base = await getLiveApiBase();
        setUploadStatus(`Reading ${new URL(urlMatch[0]).hostname}…`);
        const res = await fetch(`${base}/api/v1/read?url=${encodeURIComponent(urlMatch[0])}`);
        const data = await res.json();
        setUploadStatus(null);
        if (data.ok && data.text) {
          linkContext = `The user shared this page (${urlMatch[0]}). Content:\n${String(data.text).slice(0, 5000)}`;
          notify("Page read — answering with it in context");
        }
      } catch {
        setUploadStatus(null);
      }
      setPreparing(null);
    }

    /* image generation shortcut */
    const imageUrlMd = tryImageGen(text);
    if (imageUrlMd) {
      setMessages((prev) => [
        ...prev,
        { role: "user", text, timestamp: Date.now() },
        { role: "assistant", text: imageUrlMd, timestamp: Date.now() + 1 },
      ]);
      setQuery("");
      if (attached.length > 0) {
        // The image turn did not send the file — it stays attached for
        // the next real message instead of being silently dropped.
        notify("Image ready — your file is still attached and will go with your next message.");
      }
      return;
    }

    /* attachments: backend ingest is persistence only (later questions
     * can retrieve the document) — except for files the browser could
     * not read (scanned PDFs, images): for those, await the ingest
     * response and use its vision/OCR text as the document text, so a
     * scanned file gets a real answer instead of the "can't read it"
     * reply. Attachments with browser text stay fire-and-forget so a
     * slow ingest never delays the chat. */
    if (attached.length > 0 && backendReachable()) {
      // Real work before the run starts (vision/OCR ingest can take
      // seconds): the avatar must show it, not "Ready". Cleared right
      // after the await, before the run itself starts.
      setPreparing("Reading your file…");
      const base = await getLiveApiBase().catch(() => null);
      if (base) {
        await Promise.all(
          attached.map(async (att) => {
            const form = new FormData();
            form.append("user_id", userId);
            form.append("file", att.file);
            form.append("source_type", "pdf");
            const url = `${base}${att.kind === "image" ? "/api/v1/ingest/image" : "/api/v1/ingest/pdf"}`;
            if (att.text) {
              void fetch(url, { method: "POST", body: form }).catch(() => {
                /* persistence only — non-fatal */
              });
              return;
            }
            try {
              const res = await fetch(url, { method: "POST", body: form });
              const data = await res.json();
              const seen = String(data.vision_text || data.image_context || data.ocr_text || "").trim();
              if (seen) {
                att.text = seen;
                att.unreadable = false;
              }
            } catch {
              /* non-fatal — the unreadable note below still applies */
            }
          })
        );
      }
      setPreparing(null);
    }
    // An unreadable attachment means Credon can't do the job for the
    // file — the sorry reaction, while the answer itself says so
    // plainly instead of guessing. Checked after the ingest above, so
    // a file the vision model just read does not get a sorry.
    if (attached.some((a) => a.unreadable)) flashMood("sorry");
    setAttachments([]);

    const userMessage: Message = {
      role: "user",
      text,
      timestamp: Date.now(),
      attachments: attached.map((a) => ({ type: a.kind, name: a.file.name, url: a.objectUrl, text: a.text, size: a.file.size })),
    };
    const assistantMessage: Message = { role: "assistant", text: "", timestamp: Date.now() + 1, streaming: true };
    setMessages((prev) => [...prev, userMessage, assistantMessage]);
    setQuery("");
    setStreaming(true);
    setStage(runMode === "agent" || runMode === "team" ? "planning" : "searching");

    const controller = new AbortController();
    abortRef.current = controller;

    const patchAssistant = (patch: Partial<Message>) =>
      setMessages((prev) => {
        const next = [...prev];
        const idx = next.findIndex((m) => m.streaming);
        if (idx >= 0) next[idx] = { ...next[idx], ...patch };
        return next;
      });

    const pdfContext = [
      attached
        .filter((a) => a.text)
        .map((a) => `Document: ${a.file.name}\n${a.text!.slice(0, 14000)}`)
        .join("\n\n"),
      // Unreadable attachments: tell the model plainly so it says so
      // instead of guessing what's inside the file.
      attached
        .filter((a) => a.unreadable && !a.text)
        .map(
          (a) =>
            `The user attached ${a.file.name} (${a.kind}), but no readable text could be extracted from it — it is probably a scanned or image-based file. Say so plainly if asked about it and do not guess its contents.`
        )
        .join("\n"),
      linkContext,
    ]
      .filter(Boolean)
      .join("\n\n");

    try {
      if (runMode === "agent") {
        await runAgent(text, pdfContext, controller.signal, patchAssistant);
      } else if (runMode === "team") {
        await runTeam(text, controller.signal, patchAssistant);
      } else {
        await runChat(text, pdfContext, attached, controller.signal, patchAssistant, opts.feedbackNote);
      }
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) {
        recordSignal("error", `chat failure: ${error instanceof Error ? error.message : "unknown"}`);
        // The run failed outright — the confused reaction.
        flashMood("confused");
        patchAssistant({ streaming: false, error: true, text: "Something interrupted this answer. Tap regenerate to try again." });
      }
    } finally {
      setStreaming(false);
      setStage(null);
      setPreparing(null);
      abortRef.current = null;
      if (backendReachable()) {
        const base = await getLiveApiBase();
        fetch(`${base}/api/v1/chats/${encodeURIComponent(userId)}`)
          .then((r) => (r.ok ? r.json() : null))
          .then((list) => {
            // A failed refresh must never wipe the sidebar: only apply
            // when the server actually returned a session list.
            if (Array.isArray(list)) setSessions(list);
          })
          .catch(() => {});
      }
    }
  }

  /* ── chat pipeline: engine → retry → direct fallback ──
   * One engine failure is NOT proof the backend is dead: Render's free
   * tier cold-starts in 30–60s and deploys restart it, so a first request
   * can fail while the engine is just waking up. Never permanently mark
   * the backend unreachable after one failure — re-probe and try once
   * more. Only if the retry also fails do we fall through, and only to
   * the in-browser mesh when it actually exists (it never does in the
   * production Firebase build, which ships no provider keys). Otherwise
   * show an honest waking-up message with a working Regenerate path. */
  async function runChat(
    text: string,
    pdfContext: string,
    attached: Attachment[],
    signal: AbortSignal,
    patch: (p: Partial<Message>) => void,
    feedbackNote?: string
  ) {
    const finalText = feedbackNote ? `${text}\n\n(Improve the previous answer — criticism: ${feedbackNote})` : text;

    // A previous failure marked the engine unreachable — re-probe before
    // giving up. The backend may have woken up since (cold start / deploy).
    let triedReprobe = false;
    if (!backendReachable()) {
      patch({ thinking: "Waking up the Credon engine — first reply can take up to a minute…" });
      resetBackendProbe();
      await getLiveApiBase();
      triedReprobe = true;
    }

    if (backendReachable()) {
      try {
        await engineChat(finalText, pdfContext, signal, patch);
        return;
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") throw error;
        if (!triedReprobe) {
          // One failure is not proof the backend is dead. Retry once.
          // Re-probe first only when the engine was known-up (a deploy
          // or broken stream); when the probe never succeeded, the POST
          // itself is the wake-up call, so just re-attempt it.
          patch({ thinking: "The engine didn't answer — retrying…" });
          if (backendProbeOk()) {
            resetBackendProbe();
            await getLiveApiBase();
          }
          try {
            await engineChat(finalText, pdfContext, signal, patch);
            return;
          } catch (retryError) {
            if (retryError instanceof DOMException && retryError.name === "AbortError") throw retryError;
          }
        }
        markBackendUnreachable();
      }
    }

    if (directAvailable()) {
      await directChat(finalText, pdfContext, attached, signal, patch);
      return;
    }
    // No engine and no in-browser fallback: Credon can't do this one
    // — the sorry reaction, with an honest message.
    flashMood("sorry");
    patch({
      streaming: false,
      thinking: "",
      error: true,
      text: "The Credon engine is waking up — it can take up to a minute on the free tier. Tap Regenerate to try again.",
    });
  }

  async function engineChat(text: string, pdfContext: string, signal: AbortSignal, patch: (p: Partial<Message>) => void) {
    const base = await getLiveApiBase();
    let thinkStart = 0;
    let got = false;
    // SSE `token` / `thinking_token` events carry DELTA fragments, not
    // cumulative text (backend chat_stream yields one event per model
    // token) — so each fragment must be APPENDED to a local accumulator
    // and the accumulated text patched in. The old code patched
    // `text: event.content`, replacing the whole answer with the latest
    // fragment, so when the stream ended the message held only the last
    // token — usually "." — until a refresh reloaded the saved answer.
    let answer = "";
    let thinkingText = "";
    await streamSSE(
      "/api/v1/chat/stream",
      {
        user_id: userId,
        session_id: currentSession,
        query: text,
        language: "auto",
        model: selectedModel || null,
        deep_think: mode === "think",
        code_mode: false,
        // The attached file's text, sent top-level AND in metadata: the
        // backend now reads it as a first-class source, and a bare
        // instruction like "Answers" is answered FROM the file.
        document_context: pdfContext.slice(0, 12000) || undefined,
        metadata: {
          master_mode: mode === "think",
          user_profile: memory,
          document_context: pdfContext.slice(0, 12000) || undefined,
        },
      },
      (event) => {
        got = true;
        switch (event.type) {
          case "status":
            setStage(event.stage in STAGE_LABELS ? event.stage : "thinking");
            break;
          case "thinking":
          case "thinking_token":
            if (!thinkStart) thinkStart = Date.now();
            if (event.type === "thinking_token") {
              thinkingText += String(event.content ?? "");
              patch({ thinkingStreaming: true, thinking: thinkingText });
            } else {
              // Full-content `thinking` event (e.g. cached thinking):
              // replace, and keep the accumulator in sync.
              thinkingText = String(event.content ?? "");
              patch({ thinkingStreaming: false, thinking: thinkingText });
            }
            break;
          case "thinking_done":
            thinkingText = String(event.content ?? thinkingText);
            patch({ thinkingStreaming: false, thinking: event.content ?? undefined, thinkDurationSec: thinkStart ? Math.round((Date.now() - thinkStart) / 1000) : undefined });
            break;
          case "sources":
            patch({ sources: event.sources ?? [], confidence: event.confidence });
            break;
          case "token":
            // Tokens flowing IS the writing phase: keep the stage on
            // "generating" so the header status reads "Writing your
            // answer…" and the Activity timeline keeps a live step —
            // the old setStage(null) here dropped the status back to a
            // generic "working" for the whole answer.
            setStage("generating");
            answer += String(event.content ?? "");
            patch({ text: answer });
            break;
          case "done": {
            // Commit the finished answer at once: prefer the backend's
            // final text (the exact answer it saved — the same text a
            // refresh would show), else the accumulated stream. This is
            // the flush that makes the completed answer render with no
            // refresh.
            const finalText = typeof event.answer === "string" && event.answer ? event.answer : answer;
            patch({
              streaming: false,
              thinkingStreaming: false,
              confidence: event.confidence,
              suggestions: event.suggestions ?? [],
              metadata: event.metadata,
              files: event.files ?? [],
              // The backend's done event carries the final,
              // answer-filtered sources (round-4: only sources that
              // support a claim in the answer survive). Apply them
              // here so the live display matches what a refresh shows
              // — previously only the early `sources` event fed the
              // panel, so filtered-out sources stayed visible live.
              sources: event.sources ?? [],
              ...(finalText ? { text: finalText } : {}),
            });
            // The job landed — celebrate for a couple of seconds.
            flashMood("celebrating");
            // Voice replies: speak the finished answer, same as the
            // direct-mesh and agent paths already do. Uses finalText
            // (the backend's saved answer), not the stream accumulator.
            if (voiceReplies && finalText) speak(finalText);
            break;
          }
        }
      },
      signal,
      base
    );
    if (!got) throw new Error("engine silent");
    patch({ streaming: false });
  }

  async function directChat(
    text: string,
    pdfContext: string,
    attached: Attachment[],
    signal: AbortSignal,
    patch: (p: Partial<Message>) => void
  ) {
    if (!directAvailable()) {
      // The in-browser mesh only exists when provider keys are shipped
      // with the build. The production Firebase build ships none, so
      // there is no fallback here — say so honestly instead of the
      // old dead-end error message.
      patch({
        streaming: false,
        thinking: "",
        error: true,
        text: "The Credon engine is waking up — it can take up to a minute on the free tier. Tap Regenerate to try again.",
      });
      return;
    }

    /* cache-first: repeat questions answer instantly */
    const cached = cacheLookup(text);
    if (cached && !pdfContext) {
      setStage(null);
      let shown = "";
      for (const word of cached.split(" ")) {
        shown += (shown ? " " : "") + word;
        patch({ text: shown });
        await new Promise((r) => setTimeout(r, 8));
      }
      patch({ streaming: false, metadata: { routing: { selected_route: "memory_cache" } } });
      flashMood("celebrating");
      if (voiceReplies && cached) speak(cached);
      return;
    }

    setStage("thinking");

    const history: DirectMessage[] = [{ role: "system", content: CREDON_SYSTEM_PROMPT }];
    if (memory.name || memory.role || memory.subjects || memory.notes) {
      history.push({
        role: "system",
        content: `About the user — name: ${memory.name || "unknown"}; role: ${memory.role || "unknown"}; subjects: ${memory.subjects || "unspecified"}; notes: ${memory.notes || "none"}. Personalize when relevant.`,
      });
    }
    if (pdfContext) {
      history.push({ role: "system", content: `The user attached documents. Use them when relevant:\n\n${pdfContext}` });
    }
    const recent = messages.slice(-8).filter((m) => !m.error && m.text);
    for (const m of recent) history.push({ role: m.role, content: m.text.slice(0, 2500) });
    history.push({ role: "user", content: text });

    const images = attached.filter((a) => a.kind === "image").slice(0, 2);
    const imageDataUrls: string[] = [];
    for (const img of images) {
      imageDataUrls.push(
        await new Promise<string>((resolve) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result));
          reader.readAsDataURL(img.file);
        })
      );
    }

    setStage(null);
    const result = await directChatStream(
      history,
      (token) => {
        setMessages((prev) => {
          const next = [...prev];
          const idx = next.findIndex((m) => m.streaming);
          if (idx >= 0) next[idx] = { ...next[idx], text: next[idx].text + token };
          return next;
        });
      },
      signal,
      imageDataUrls
    );

    if (!result.ok) {
      patch({ streaming: false, error: true, text: "The model network didn't respond. Please try again in a moment." });
      // The direct fallback failed outright — the confused reaction.
      flashMood("confused");
      return;
    }

    /* remember for instant repeat answers */
    setMessages((prev) => {
      const last = [...prev].reverse().find((m) => m.streaming);
      if (last?.text) cacheStore(text, last.text);
      return prev;
    });

    patch({ streaming: false, thinkingStreaming: false });
    flashMood("celebrating");
    if (voiceReplies) {
      setMessages((prev) => {
        const last = [...prev].reverse().find((m) => m.role === "assistant" && m.text);
        if (last) speak(last.text);
        return prev;
      });
    }
  }

  /* ── agent pipeline ── */
  async function runAgent(goal: string, pdfContext: string, signal: AbortSignal, patch: (p: Partial<Message>) => void) {
    const contextBits = [memory.notes, memory.subjects && `subjects: ${memory.subjects}`, pdfContext && `documents: ${pdfContext.slice(0, 6000)}`]
      .filter(Boolean)
      .join(" | ");

    // A previous failure marked the engine unreachable — re-probe before
    // giving up. The backend may have woken up since (cold start / deploy).
    if (!backendReachable()) {
      resetBackendProbe();
      await getLiveApiBase();
    }

    if (backendReachable()) {
      try {
        await engineAgent(goal, contextBits, signal, patch);
        return;
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") throw error;
        // Same rule as chat: one failure is not proof the backend is
        // dead. Re-probe and try once more before declaring it unreachable.
        if (backendProbeOk()) {
          resetBackendProbe();
          await getLiveApiBase();
        }
        try {
          await engineAgent(goal, contextBits, signal, patch);
          return;
        } catch (retryError) {
          if (retryError instanceof DOMException && retryError.name === "AbortError") throw retryError;
        }
        markBackendUnreachable();
      }
    }
    patch({ streaming: false, error: true, text: "Agent mode needs the Credon engine. It is waking up — it can take up to a minute on the free tier. Tap Regenerate to try again." });
    // Agent mode with no engine at all: Credon can't do this one.
    flashMood("sorry");
  }

  async function engineAgent(goal: string, context: string, signal: AbortSignal, patch: (p: Partial<Message>) => void) {
    const base = await getLiveApiBase();
    await streamSSE(
      "/api/v1/agent/run",
      {
        user_id: userId,
        session_id: currentSession,
        goal,
        max_steps: 4,
        context,
        is_follow_up: messages.some((m) => m.agent),
        auth_email: user?.email || "",
        unsafe_tools_enabled: isOwner && localStorage.getItem("credon.agent.unsafeTools") === "true",
      },
      (event) => {
        switch (event.type) {
          case "capabilities":
            setMessages((prev) => {
              const next = [...prev];
              const idx = next.findIndex((m) => m.streaming);
              if (idx >= 0) {
                const existing = next[idx].agent || { goal, steps: [], activeTerminal: [] };
                next[idx] = {
                  ...next[idx],
                  agent: { ...existing, capabilities: event.capabilities || {}, unsafeEnabled: Boolean(event.unsafe_enabled) },
                };
              }
              return next;
            });
            break;
          case "tool":
            // A pause-kind tool event ends this stream with `done`
            // while the job is unfinished — remember it synchronously
            // (a ref: the `done` event can arrive before React has
            // re-rendered the tool event into messages) so the `done`
            // handler below doesn't celebrate a paused run.
            if (PAUSE_EVENT_NAMES.has(String(event.name))) agentPausedRef.current = true;
            // Bug 10: pause/denial events carry a raw JSON payload as
            // their output — that JSON must never reach the Terminal
            // (it used to print verbatim). humanToolLine renders one
            // plain sentence instead; other tool events keep their
            // short human output.
            const humanLine = humanToolLine(event);
            const terminalAdd =
              humanLine !== null
                ? [humanLine]
                : [`tool:${String(event.name)} ${String(event.status)}`, ...(event.output ? String(event.output).split("\n").slice(0, 10) : [])];
            setMessages((prev) => {
              const next = [...prev];
              const idx = next.findIndex((m) => m.streaming);
              if (idx >= 0 && next[idx].agent) {
                const agent = next[idx].agent!;
                const changed = Array.isArray(event.files_changed) ? event.files_changed.map(String) : [];
                next[idx] = {
                  ...next[idx],
                  agent: {
                    ...agent,
                    toolEvents: [...(agent.toolEvents || []), { name: String(event.name), status: String(event.status), output: String(event.output || ""), files_changed: changed }],
                    filesChanged: Array.from(new Set([...(agent.filesChanged || []), ...changed])),
                    activeTerminal: [...agent.activeTerminal, ...terminalAdd].slice(-100),
                  },
                };
              }
              return next;
            });
            break;
          case "plan": {
            // The plan landing is a real stage change: keep the live
            // stage (header status + Activity timeline) on "planning"
            // even if the run was started from a skill or a follow-up.
            setStage("planning");
            const steps: AgentStep[] = (event.steps || []).map((s: Record<string, unknown>) => ({
              id: Number(s.id),
              kind: (s.kind as AgentStep["kind"]) || "reason",
              title: String(s.title),
              detail: String(s.detail ?? ""),
              status: "pending",
              url: String(s.url ?? ""),
              search_query: String(s.search_query ?? ""),
            }));
            patch({
              agent: { goal: event.goal || goal, steps, activeTerminal: [`$ credon agent --goal "${goal}"`, "◇ plan drafted"], toolEvents: [], filesChanged: [] },
            });
            break;
          }
          case "step_start":
            // The agent run is past planning once a step starts: move the
            // live stage (header status + Activity timeline) to "working"
            // — the step is executing (research / browse / reason /
            // code), so the avatar shows its working scene and the
            // status reads "Working…". "Thinking" is the engine reasoning
            // in chat mode, not an agent step running, and the stage must
            // never sit on "Planning…" for the whole run.
            setStage("working");
            setMessages((prev) => {
              const next = [...prev];
              const idx = next.findIndex((m) => m.streaming);
              if (idx >= 0 && next[idx].agent) {
                const agent = next[idx].agent!;
                next[idx] = {
                  ...next[idx],
                  agent: {
                    ...agent,
                    steps: agent.steps.map((s) =>
                      s.id === event.step_id ? { ...s, status: "running" as const } : s.status === "running" ? { ...s, status: "done" as const } : s
                    ),
                    activeTerminal: [...agent.activeTerminal, `$ ${String(event.kind)} step: ${String(event.title)}`].slice(-80),
                  },
                };
              }
              return next;
            });
            break;
          case "step_done":
            setMessages((prev) => {
              const next = [...prev];
              const idx = next.findIndex((m) => m.streaming);
              if (idx >= 0 && next[idx].agent) {
                const agent = next[idx].agent!;
                next[idx] = {
                  ...next[idx],
                  agent: {
                    ...agent,
                    steps: agent.steps.map((s) => (s.id === event.step_id ? { ...s, status: "done" as const } : s)),
                    activeTerminal: [...agent.activeTerminal, ...(Array.isArray(event.terminal) ? (event.terminal as string[]) : []), "──────────"].slice(-90),
                  },
                };
              }
              return next;
            });
            break;
          case "file":
            // A file being written is the agent producing output — the
            // run is still working the job, so the live stage stays on
            // "working" (the file itself shows in the Files pane and
            // the terminal). It must NOT flip to "composing": that
            // stage means polishing the final answer, which is not
            // what a file write is, and the timeline would gain a fake
            // "Polishing your answer" step mid-run.
            setStage("working");
            setAgentFiles((prev) => {
              const exists = prev.find((f) => f.path === event.file.path);
              if (exists) return prev.map((f) => (f.path === event.file.path ? event.file : f));
              return [...prev, event.file];
            });
            break;
          case "done":
            patch({ streaming: false, text: event.answer ?? "", sources: event.sources ?? [], metadata: event.metadata, files: event.files ?? [] });
            // The backend's `done` now carries `paused: true` for runs
            // that stopped on the user (round-4.1 follow-up) — trust
            // it as well as the tool-event detection above, so a
            // paused run is recognised even if the pause event was
            // missed.
            if (event.paused === true) agentPausedRef.current = true;
            // The job landed — celebrate for a couple of seconds. But
            // NOT when the run paused on the user (approval / question):
            // the backend ends the stream with `done` right after a
            // pause event while steps are unfinished, and celebrating
            // an unfinished job is a fake completion. The header then
            // shows "Waiting for you…" from the paused turn instead.
            if (!agentPausedRef.current) flashMood("celebrating");
            if (voiceReplies && event.answer) speak(String(event.answer));
            break;
        }
      },
      signal,
      base
    );
    patch({ streaming: false });
  }

  /* ── team pipeline ──
   * Mirrors runAgent/engineAgent exactly, against POST /api/v1/team/run
   * instead of /api/v1/agent/run: same re-probe-and-retry-once rule
   * (one failure is not proof the engine is dead — Render cold-starts),
   * same "engine waking up" fallback, same folding of plan /
   * step_start / step_done / file / done events into the streaming
   * message's `agent: AgentState`, so the same AgentWorkspace renders
   * the five agents' live states, terminal lines and files. No
   * approvals exist in team runs, so there is no pause handling here.
   * The `done` event's verdict is shown twice — as a terminal line
   * (`◇ verdict: Score 0.9 — <reason>`, visible in the workspace
   * Terminal pane) and in the message text — and only when the backend
   * actually sent one: a failed run shows its honest error and never
   * a fake verdict or fake score. */
  async function runTeam(task: string, signal: AbortSignal, patch: (p: Partial<Message>) => void) {
    // A previous failure marked the engine unreachable — re-probe before
    // giving up. The backend may have woken up since (cold start / deploy).
    if (!backendReachable()) {
      resetBackendProbe();
      await getLiveApiBase();
    }

    if (backendReachable()) {
      try {
        await engineTeam(task, signal, patch);
        return;
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") throw error;
        // Same rule as chat/agent: one failure is not proof the backend
        // is dead. Re-probe and try once more before declaring it unreachable.
        if (backendProbeOk()) {
          resetBackendProbe();
          await getLiveApiBase();
        }
        try {
          await engineTeam(task, signal, patch);
          return;
        } catch (retryError) {
          if (retryError instanceof DOMException && retryError.name === "AbortError") throw retryError;
        }
        markBackendUnreachable();
      }
    }
    patch({ streaming: false, error: true, text: "Team mode needs the Credon engine. It is waking up — it can take up to a minute on the free tier. Tap Regenerate to try again." });
    // Team mode with no engine at all: Credon can't do this one.
    flashMood("sorry");
  }

  async function engineTeam(task: string, signal: AbortSignal, patch: (p: Partial<Message>) => void) {
    const base = await getLiveApiBase();
    // run_id arrives on the `done` event (captured from any event that
    // carries it, in case the backend adds it earlier) — it is what the
    // post-run GET /api/v1/team/files call needs.
    let runId = "";
    await streamSSE(
      "/api/v1/team/run",
      {
        user_id: userId,
        session_id: currentSession,
        task,
        auth_email: user?.email || "",
        stub: false,
      },
      (event) => {
        if (typeof event.run_id === "string" && event.run_id) runId = event.run_id;
        switch (event.type) {
          case "plan": {
            setStage("planning");
            const steps: AgentStep[] = (event.steps || []).map((s: Record<string, unknown>) => ({
              id: Number(s.id),
              kind: "code",
              title: String(s.title),
              detail: String(s.detail ?? ""),
              status: "pending",
            }));
            patch({
              agent: { goal: event.goal || task, steps, activeTerminal: [`$ credon team --task "${task}"`, "◇ plan drafted — Planner, Coder, Tester, Reviewer, Judge"], toolEvents: [], filesChanged: [] },
            });
            break;
          }
          case "step_start":
            setStage("working");
            setMessages((prev) => {
              const next = [...prev];
              const idx = next.findIndex((m) => m.streaming);
              if (idx >= 0 && next[idx].agent) {
                const agent = next[idx].agent!;
                next[idx] = {
                  ...next[idx],
                  agent: {
                    ...agent,
                    steps: agent.steps.map((s) =>
                      s.id === event.step_id ? { ...s, status: "running" as const } : s.status === "running" ? { ...s, status: "done" as const } : s
                    ),
                    activeTerminal: [...agent.activeTerminal, `$ code step: ${String(event.title)}`].slice(-80),
                  },
                };
              }
              return next;
            });
            break;
          case "step_done":
            setMessages((prev) => {
              const next = [...prev];
              const idx = next.findIndex((m) => m.streaming);
              if (idx >= 0 && next[idx].agent) {
                const agent = next[idx].agent!;
                next[idx] = {
                  ...next[idx],
                  agent: {
                    ...agent,
                    steps: agent.steps.map((s) => (s.id === event.step_id ? { ...s, status: "done" as const } : s)),
                    activeTerminal: [...agent.activeTerminal, ...(Array.isArray(event.terminal) ? (event.terminal as string[]) : []), "──────────"].slice(-90),
                  },
                };
              }
              return next;
            });
            break;
          case "file":
            setStage("working");
            setAgentFiles((prev) => {
              const exists = prev.find((f) => f.path === event.file.path);
              if (exists) return prev.map((f) => (f.path === event.file.path ? event.file : f));
              return [...prev, event.file];
            });
            break;
          case "done": {
            const files: WorkspaceFile[] = Array.isArray(event.files) ? (event.files as WorkspaceFile[]) : [];
            const answer = typeof event.answer === "string" ? event.answer : "";
            const verdict = (event.verdict ?? null) as { score?: unknown; text?: unknown } | null;
            const score = verdict && typeof verdict.score === "number" ? verdict.score : null;
            const verdictText = verdict && typeof verdict.text === "string" ? verdict.text.trim() : "";
            // The verdict line, only from what the backend actually
            // sent — a null score means no score is shown at all.
            const verdictLine =
              score !== null
                ? `◇ verdict: Score ${score} — ${verdictText}`
                : verdictText
                  ? `◇ verdict: ${verdictText}`
                  : "";
            if (event.error) {
              const reason = answer || String(event.error);
              setMessages((prev) => {
                const next = [...prev];
                const idx = next.findIndex((m) => m.streaming);
                if (idx >= 0 && next[idx].agent) {
                  const agent = next[idx].agent!;
                  next[idx] = {
                    ...next[idx],
                    agent: { ...agent, activeTerminal: [...agent.activeTerminal, `✕ team run failed — ${reason}`].slice(-90) },
                  };
                }
                return next;
              });
              patch({ streaming: false, error: true, text: reason, files });
              flashMood("sorry");
            } else {
              if (verdictLine) {
                setMessages((prev) => {
                  const next = [...prev];
                  const idx = next.findIndex((m) => m.streaming);
                  if (idx >= 0 && next[idx].agent) {
                    const agent = next[idx].agent!;
                    next[idx] = {
                      ...next[idx],
                      agent: { ...agent, activeTerminal: [...agent.activeTerminal, verdictLine].slice(-90) },
                    };
                  }
                  return next;
                });
              }
              const verdictSuffix =
                score !== null
                  ? `\n\n**Team verdict: ${score} / 1**${verdictText ? ` — ${verdictText}` : ""}`
                  : verdictText
                    ? `\n\n**Team verdict:** ${verdictText}`
                    : "";
              patch({ streaming: false, text: `${answer}${verdictSuffix}`, files });
              flashMood("celebrating");
              if (voiceReplies && answer) speak(String(answer));
            }
            // The run's files, re-listed from the backend so anything
            // the `done` payload missed still lands in the workspace
            // Files pane and on the message's download chips.
            if (runId) void fetchTeamFiles(runId);
            break;
          }
        }
      },
      signal,
      base
    );
    patch({ streaming: false });
  }

  /* After a team run's `done`, list the run's files and merge them into
   * the workspace Files pane (via agentFiles, the same path agent file
   * events use) and onto the just-finished message (so they render as
   * download chips even if `done` carried none). A failed list is
   * silent — the files already streamed in still show. */
  async function fetchTeamFiles(runId: string) {
    try {
      const base = await getLiveApiBase();
      const res = await fetch(
        `${base}/api/v1/team/files?user_id=${encodeURIComponent(userId)}&session_id=${encodeURIComponent(currentSession)}&run_id=${encodeURIComponent(runId)}`
      );
      if (!res.ok) return;
      const data = await res.json().catch(() => ({}));
      const files: WorkspaceFile[] = Array.isArray((data as { files?: unknown }).files)
        ? ((data as { files: WorkspaceFile[] }).files)
        : Array.isArray(data)
          ? (data as WorkspaceFile[])
          : [];
      if (!files.length) return;
      setAgentFiles((prev) => {
        const merged = [...prev];
        for (const f of files) {
          const i = merged.findIndex((x) => x.path === f.path);
          if (i >= 0) merged[i] = f;
          else merged.push(f);
        }
        return merged;
      });
      setMessages((prev) => {
        const next = [...prev];
        const idx = [...next].reverse().findIndex((m) => m.role === "assistant" && m.agent);
        if (idx < 0) return prev;
        const at = next.length - 1 - idx;
        const existing = next[at].files ?? [];
        const merged = [...existing];
        for (const f of files) {
          const i = merged.findIndex((x) => x.path === f.path);
          if (i >= 0) merged[i] = f;
          else merged.push(f);
        }
        next[at] = { ...next[at], files: merged };
        return next;
      });
    } catch {
      /* silent — streamed-in files still show */
    }
  }

  /* graceful agent when engine is off: plan + reason via direct models */
  async function directAgent(goal: string, signal: AbortSignal, patch: (p: Partial<Message>) => void) {
    if (!directAvailable()) {
      patch({ streaming: false, error: true, text: "Agent mode needs either the Credon engine running or a configured model network." });
      return;
    }
    const terminal = [`$ credon agent --goal "${goal}"`, "◇ planning (on-device routing)…"];
    patch({ agent: { goal, steps: [{ id: 0, kind: "reason", title: "Planning", status: "running" }], activeTerminal: [...terminal] } });

    const planRaw = await directComplete(
      [
        { role: "system", content: "You are Credon Agent's planner. Return ONLY a JSON object: {\"steps\":[{\"id\":1,\"kind\":\"reason\",\"title\":\"...\",\"detail\":\"...\"}]} with 3 concise steps (kinds: research|reason|code). No code execution or web access is available right now, so prefer reason steps that produce the full deliverable." },
        { role: "user", content: goal },
      ],
      signal
    );
    let steps: AgentStep[] = [];
    try {
      const parsed = JSON.parse((planRaw.match(/\{[\s\S]*\}/) || [])[0] || "{}");
      steps = (parsed.steps || []).slice(0, 4).map((s: Record<string, unknown>, i: number) => ({
        id: Number(s.id) || i + 1,
        kind: (["research", "browse", "code"].includes(String(s.kind)) ? "reason" : String(s.kind)) as AgentStep["kind"],
        title: String(s.title || `Step ${i + 1}`),
        detail: String(s.detail || ""),
        status: "pending" as const,
      }));
    } catch {
      steps = [];
    }
    if (!steps.length) {
      steps = [
        { id: 1, kind: "reason", title: "Analyze the goal", status: "pending" },
        { id: 2, kind: "reason", title: "Produce the deliverable", status: "pending" },
      ];
    }
    patch({
      agent: {
        goal,
        steps,
        activeTerminal: [...terminal, "◇ plan drafted", "⚠ engine offline — research & code execution unavailable, reasoning only"],
      },
    });

    const collected: string[] = [];
    for (const step of steps) {
      patchAgentStep(step.id, "running");
      const analysis = await directComplete(
        [
          { role: "system", content: `${CREDON_SYSTEM_PROMPT}\nYou are executing one step of a plan. Be specific and complete (max 300 words).` },
          { role: "user", content: `Goal: ${goal}\nStep: ${step.title} — ${step.detail}\n\nPrevious findings:\n${collected.join("\n\n").slice(-3000)}` },
        ],
        signal
      );
      collected.push(`### ${step.title}\n${analysis}`);
      patchAgentStep(step.id, "done");
      setMessages((prev) => {
        const next = [...prev];
        const idx = next.findIndex((m) => m.streaming);
        if (idx >= 0 && next[idx].agent) {
          const agent = next[idx].agent!;
          next[idx] = { ...next[idx], agent: { ...agent, activeTerminal: [...agent.activeTerminal, `✓ ${step.title}`] } };
        }
        return next;
      });
    }

    setStage("composing");
    const final = await directComplete(
      [
        { role: "system", content: CREDON_SYSTEM_PROMPT },
        { role: "user", content: `Goal: ${goal}\n\nWork:\n${collected.join("\n\n").slice(-8000)}\n\nSynthesize the complete final answer as polished markdown.` },
      ],
      signal
    );
    setStage(null);
    patch({ streaming: false, text: final || "The agent couldn't complete this run. Try again." });
    if (voiceReplies && final) speak(final);
  }

  function patchAgentStep(stepId: number, status: "running" | "done") {
    setMessages((prev) => {
      const next = [...prev];
      const idx = next.findIndex((m) => m.streaming);
      if (idx >= 0 && next[idx].agent) {
        const agent = next[idx].agent!;
        next[idx] = { ...next[idx], agent: { ...agent, steps: agent.steps.map((s) => (s.id === stepId ? { ...s, status } : s)) } };
      }
      return next;
    });
  }

  /* ── split answer ── */
  async function sendSplit(text: string) {
    if (streaming) return;
    setMessages((prev) => [
      ...prev,
      { role: "user", text, timestamp: Date.now() },
      { role: "assistant", text: "", timestamp: Date.now() + 1, streaming: true },
    ]);
    setStreaming(true);
    // Split mode runs two direct streams in parallel with no SSE
    // stages — keep the live stage on "generating" so the header
    // status and the Activity timeline show a real live step.
    setStage("generating");
    const controller = new AbortController();
    abortRef.current = controller;

    let a = "";
    let b = "";
    const render = () => {
      setMessages((prev) => {
        const next = [...prev];
        const idx = next.findIndex((m) => m.streaming);
        if (idx >= 0) {
          next[idx] = {
            ...next[idx],
            text:
              `### Route A · Direct\n\n${a || "…"}\n\n---\n\n### Route B · Step by step\n\n${b || "…"}`,
          };
        }
        return next;
      });
    };

    const baseMessages = (persona: string): DirectMessage[] => [
      { role: "system", content: `${CREDON_SYSTEM_PROMPT}\n${persona}` },
      { role: "user", content: text },
    ];

    await Promise.all([
      directChatStream(baseMessages("Answer directly and concisely."), (t) => { a += t; render(); }, controller.signal).catch(() => {}),
      directChatStream(baseMessages("Think through the problem step by step before answering."), (t) => { b += t; render(); }, controller.signal).catch(() => {}),
    ]);

    setMessages((prev) => {
      const next = [...prev];
      const idx = next.findIndex((m) => m.streaming);
      if (idx >= 0) next[idx] = { ...next[idx], streaming: false };
      return next;
    });
    setStage(null);
    setStreaming(false);
    abortRef.current = null;
    flashMood("celebrating");
  }

  /* ── message actions ── */
  function regenerate() {
    // Slice to the last USER message (not just the last assistant):
    // send() below appends a fresh user + assistant pair, so leaving
    // the old user bubble in place duplicated the question (bug 12).
    const lastUserIdx = messages.map((m) => m.role).lastIndexOf("user");
    if (lastUserIdx < 0) return;
    const lastUser = messages[lastUserIdx];
    notify("Regenerating…");
    setMessages((prev) => prev.slice(0, lastUserIdx));
    void send(lastUser.text);
  }

  function editMessage(index: number, newText: string) {
    setMessages((prev) => prev.slice(0, index));
    void send(newText);
  }

  async function giveFeedback(rating: "up" | "down", reason?: string) {
    const target = [...messages].reverse().find((m) => m.role === "assistant" && m.text);
    if (rating === "down") {
      recordSignal("thumbs_down", `${reason || "unspecified"}: ${target?.text.slice(0, 200) || "no answer"}`);
      if (reason) {
        notify("Regenerating with your feedback…");
        regenerate();
      }
    } else if (rating === "up") {
      notify("Thanks — that helps Credon learn");
    }
    if (!backendReachable() || !target) return;
    try {
      const base = await getLiveApiBase();
      await fetch(`${base}/api/v1/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId, session_id: currentSession, message_text: target.text, rating, reason }),
      });
    } catch {
      /* silent */
    }
  }

  async function shareMessage(message: Message) {
    const text = (message.text || "").trim();
    if (!text) return;
    // Credon has no public chat-link backend, so share is the single answer's
    // text via the device share sheet (native on mobile), clipboard fallback.
    const shareData = { title: "Credon AI", text: text.slice(0, 4000) };
    if (typeof navigator !== "undefined" && navigator.share) {
      try {
        await navigator.share(shareData);
        return;
      } catch (err) {
        // User dismissed the sheet — AbortError is not a failure, do nothing.
        if (err instanceof DOMException && err.name === "AbortError") return;
        // Any other share error falls through to the clipboard fallback.
      }
    }
    try {
      await navigator.clipboard.writeText(text);
      notify("Copied to share");
    } catch {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        notify("Copied to share");
      } catch {
        notify("Couldn't access the clipboard");
      }
    }
  }

  function speakMessage(message: Message) {
    if (isSpeaking()) {
      stopSpeaking();
      return;
    }
    speak(message.text, { id: String(message.timestamp) });
  }

  function openArtifact(message: Message) {
    setArtifact(message);
  }

  /* Default refine instruction: the canvas Refine button is always
   * enabled, so an empty/blank instruction means "just make this
   * document better" — improve it without inventing anything. */
  const DEFAULT_REFINE_INSTRUCTION =
    "Improve readability, structure and clarity; fix any errors; tighten the wording; keep all facts as they are; do not add new claims.";

  function refineArtifact(instruction: string, currentText: string) {
    const effective = instruction.trim() || DEFAULT_REFINE_INSTRUCTION;
    const docMessage: Message = {
      role: "user",
      text: `Refine this document — ${effective}:\n\n${currentText.slice(0, 6000)}`,
      timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, docMessage]);
    void (async () => {
      setStreaming(true);
      // No SSE stages on this path either — same "generating" live
      // step as split mode, so the header/avatar don't go quiet.
      setStage("generating");
      const controller = new AbortController();
      const result = await directComplete(
        [
          { role: "system", content: `${CREDON_SYSTEM_PROMPT}\nYou are refining an existing document. Return the FULL updated document in markdown — no commentary.` },
          { role: "user", content: docMessage.text },
        ],
        controller.signal
      );
      if (result) {
        setArtifact((prev) => (prev ? { ...prev, text: result } : prev));
        setMessages((prev) => [
          ...prev,
          { role: "assistant", text: `Updated the document in your workspace — *${instruction.trim() ? effective : "a general polish"}*`, timestamp: Date.now() },
        ]);
        notify("Document refined");
        flashMood("celebrating");
      } else {
        notify("Refinement failed — try again");
        flashMood("confused");
      }
      setStage(null);
      setStreaming(false);
    })();
  }

  function saveMessageTasks(message: Message) {
    const items = extractChecklist(message.text);
    if (!items.length) return;
    const existing = loadTasks();
    const fresh = items.map((text, i) => ({
      id: `t-${Date.now().toString(36)}-${i}`,
      text,
      done: false,
      created: Date.now(),
    }));
    saveTasks([...fresh, ...existing]);
    notify(`${fresh.length} tasks saved — find them in the sidebar`);
  }

  /* Full header at the top of the list, or whenever Credon is working
   * (the working state must stay visible). Collapsed to the small chip
   * only while the user is scrolled down reading and nothing is
   * streaming. */
  const headerFull = !headerCompact || streaming;

  const displayName = isGuest ? "" : user?.displayName || memory.name || "";
  const OWNER_EMAIL = process.env.NEXT_PUBLIC_OWNER_EMAIL || "";
  const isOwner = !isGuest && Boolean(user?.email) && user!.email!.toLowerCase() === OWNER_EMAIL.toLowerCase();

  function recordSignal(kind: string, detail: string) {
    if (!backendReachable()) return;
    void getLiveApiBase().then((base) => {
      fetch(`${base}/api/v1/system/signal`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind, detail, user_id: userId }),
      }).catch(() => {});
    });
  }

  if (!authReady) {
    return (
      <div className="flex h-dvh items-center justify-center" style={{ background: "var(--bg)" }}>
        <div className="flex flex-col items-center gap-4">
          <span className="h-8 w-8 animate-spin rounded-full border-2 border-[var(--accent)] border-t-transparent" />
          <p className="text-[13px]" style={{ color: "var(--text-faint)" }}>Loading your workspace…</p>
        </div>
      </div>
    );
  }

  const lastMessage = messages[messages.length - 1];
  /* Agent Workspace, mounted per agent turn (see the message list
   * below): the workspace renders directly above its own answer,
   * immediately after the user's message — never docked below the
   * whole list, where the answer used to end up above it. The latest
   * agent message is the live run: its Files pane merges the live
   * file events (agentFiles) with the files its `done` event carried,
   * deduped by path. Older agent turns keep only their own
   * message.files, so a later run's files never leak into an earlier
   * turn's workspace in scroll-back. */
  const latestAgentMessage = [...messages].reverse().find((m) => m.agent);
  /* The reaction chip lives on the just-sent user message: only the
   * latest user message gets the current ackKey; every earlier one gets
   * 0, so exactly one chip ever shows. */
  const lastUserIndex = messages.map((m) => m.role).lastIndexOf("user");

  /* ── avatar panel: only real activity from this session ──
   * The live run itself is shown by the panel's timeline (from the
   * real stage changes), so this list keeps only finished facts. */
  const answeredCount = messages.filter((m) => m.role === "assistant" && m.text).length;
  const askedCount = messages.filter((m) => m.role === "user").length;
  const avatarActivity: AvatarActivityItem[] = [
    // The user's own questions first: the panel must show something real
    // the moment anything has been sent — even before the first answer
    // lands. "Nothing yet" only appears in a brand-new empty chat.
    ...(askedCount
      ? [{ label: `You asked ${askedCount} question${askedCount > 1 ? "s" : ""}`, detail: "This chat" }]
      : []),
    ...(agentFiles.length
      ? [
          {
            label: `Made ${agentFiles.length} file${agentFiles.length > 1 ? "s" : ""} with Agent mode`,
            detail: agentFiles
              .map((f) => f.path.split("/").pop() || f.path)
              .slice(0, 3)
              .join(", "),
          },
        ]
      : []),
    ...(answeredCount
      ? [{ label: `Answered ${answeredCount} message${answeredCount > 1 ? "s" : ""}`, detail: "This chat" }]
      : []),
    ...(sessions.length
      ? [{ label: `${sessions.length} saved chat${sessions.length > 1 ? "s" : ""}`, detail: "In history" }]
      : []),
  ];

  return (
    <div className="flex h-dvh overflow-hidden" style={{ background: "var(--bg)" }}>
      <Sidebar
        variant="desktop"
        collapsed={collapsed}
        onToggleCollapse={toggleSidebar}
        sessions={sessions}
        currentSessionId={currentSession}
        isGuest={isGuest}
        userName={displayName}
        userEmail={user?.email || ""}
        onNewChat={startNewChat}
        onSelectSession={openSession}
        onDeleteSession={deleteSession}
        onOpenKnowledge={() => setKnowledgeOpen(true)}
        onOpenTasks={() => setTasksOpen(true)}
        onOpenDownloads={() => setDownloadsOpen(true)}
        onOpenProfile={() => setProfileOpen(true)}
        onSignOut={async () => {
          if (firebaseAuth) await signOut(firebaseAuth);
          localStorage.removeItem("credon-guest");
          router.push("/login");
        }}
        onGoHome={() => router.push("/")}
      />
      <Sidebar
        variant="mobile"
        collapsed={false}
        onToggleCollapse={() => {}}
        open={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        sessions={sessions}
        currentSessionId={currentSession}
        isGuest={isGuest}
        userName={displayName}
        userEmail={user?.email || ""}
        onNewChat={startNewChat}
        onSelectSession={openSession}
        onDeleteSession={deleteSession}
        onOpenKnowledge={() => { setMobileOpen(false); setKnowledgeOpen(true); }}
        onOpenTasks={() => { setMobileOpen(false); setTasksOpen(true); }}
        onOpenDownloads={() => { setMobileOpen(false); setDownloadsOpen(true); }}
        onOpenProfile={() => { setMobileOpen(false); setProfileOpen(true); }}
        onSignOut={async () => {
          if (firebaseAuth) await signOut(firebaseAuth);
          localStorage.removeItem("credon-guest");
          router.push("/login");
        }}
        onGoHome={() => router.push("/")}
      />

      <main className="relative flex min-w-0 flex-1 flex-col">
        {/* header — NOT a strip: fully transparent sides, no
          background fill, no bottom border. It is IN FLOW, a normal
          row above the message list that reserves its own height — it
          used to float (absolute) over the chat, and the solid
          "Ready" card covered the first lines of an answer whenever
          the list was scrolled even slightly (the 20:30 screenshot:
          "...alize and ...ine retail ...nces." cut by the card), or
          at any scroll while streaming. In flow it can never cover
          message text, at any scroll position or phone width. The
          controls are small blurred pills so they stay legible without
          becoming a bar again.
          ONE Credon: the animated avatar top-middle, live status line
          under it, tap opens Activity. No per-message avatars anywhere. The button is
          ONE mount — the live bundle was audited for the 4-avatar bug
          (22:22 screenshots): the workspace chunk mounts exactly one
          44px header avatar, and no loop in the tree can produce four,
          so the copies were a paint artefact of this button, the only
          element that combined backdrop-filter blur with an infinitely
          animating child. The button now has a solid background and NO
          backdrop-filter, and the look picker (one large preview +
          ten labeled buttons, never a row of avatar thumbnails) cannot
          produce four avatars, so there is no longer any path — DOM or
          paint — to four avatars.
          READING MODE: once the list is scrolled down past 72px the
          header collapses to a small low-opacity chip (avatar scaled
          to ~27px, status line folded away, side pills faded) to give
          back room while reading; it springs back to full size at the
          top of the list or while streaming. Only the inner visuals
          shrink — the button itself keeps its full 48px hit area in
          both states, so the tap target never drops below 44px. The
          avatar keeps animating while collapsed: the collapse scales
          this wrapper, never the avatar, so its own CSS animations
          (bob, typing, sway, Z) keep running at ~27px. Tap
          still opens Activity in both states. */}
        <header className="shrink-0 px-3 py-2">
          <div className="grid grid-cols-[1fr_auto_1fr] items-start gap-2">
            <div className={`pointer-events-auto flex items-center justify-start pt-2 transition-opacity duration-300 ${headerFull ? "" : "opacity-60"}`}>
              <button
                onClick={() => setMobileOpen(true)}
                aria-label="Open menu"
                className="flex h-9 w-9 items-center justify-center rounded-full transition-colors hover:bg-white/[0.05] lg:hidden"
                style={{ color: "var(--text-dim)", background: "color-mix(in srgb, var(--surface) 72%, transparent)", backdropFilter: "blur(12px)", WebkitBackdropFilter: "blur(12px)" }}
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
                  <path d="M4 6h16M4 12h16M4 18h16" />
                </svg>
              </button>
            </div>
            <button
              onClick={() => setAvatarPanelOpen(true)}
              aria-label="Credon — tap to see activity"
              title="Credon — activity"
              className="pointer-events-auto flex min-h-[48px] min-w-[48px] items-center justify-center rounded-2xl px-3 pb-1 pt-1 transition-colors hover:bg-white/[0.05]"
              style={{ background: "var(--surface)" }}
            >
              {/* The scale lives on this inner wrapper, never on the
                button: the visuals shrink to 0.62 when collapsed while
                the button keeps its full 48px hit area, so tapping
                Activity always lands on a >=44px target. No
                backdrop-filter here (see the 4-avatar note above):
                solid surface, so the compositor has no backdrop to
                sample around the animating avatar. */}
              <span
                className={`flex origin-top flex-col items-center gap-0.5 transition-all duration-300 ease-out ${headerFull ? "scale-100 opacity-100" : "scale-[0.62] opacity-80"}`}
              >
                {/* Round-4 phone fix: the animated 3D avatar is back
                  at the top — round 3 had swapped it for the static
                  official logo and Swapnil reported the lost animation
                  as a regression. The logo stays the brand mark on
                  landing / favicon / auth; this header is the living
                  character, driven by the resolved avatarState
                  (thinking / writing / working / idle / sleeping /
                  celebrating / confused / sorry / happy). It keeps
                  animating in the collapsed state too: the collapse
                  only scales this wrapper, never the avatar itself. */}
                <CredonAvatar size={44} state={avatarState} />
                {/* One status string for the whole app (headerStatus):
                  preparing / waiting / the real stage / "Ready" only
                  when truly idle. Never a second copy. */}
                <span
                  className={`max-w-[62vw] truncate overflow-hidden text-center text-[11.5px] transition-all duration-300 ${headerFull ? "max-h-5 opacity-100" : "max-h-0 opacity-0"}`}
                  style={{ color: avatarBusy || agentAwaiting ? "var(--accent-text)" : "var(--text-faint)" }}
                >
                  {headerStatus}
                </span>
              </span>
            </button>
            <div className={`pointer-events-auto flex items-center justify-end gap-1.5 pt-2 transition-opacity duration-300 ${headerFull ? "" : "opacity-60"}`}>
              {!backendReachable() && directAvailable() && (
                <span className="hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] sm:flex" style={{ background: "color-mix(in srgb, var(--surface-2) 85%, transparent)", color: "var(--text-faint)", backdropFilter: "blur(12px)", WebkitBackdropFilter: "blur(12px)" }} title="Credon engine offline — answering via the model network">
                  <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
                  on-device routing
                </span>
              )}
              {/* Settings is the only header icon kept: Knowledge and
                Export already live in the sidebar ("Knowledge & PDFs",
                "Export center"), so they were duplicates here. Settings
                has no sidebar entry, so it stays — as one small ghost
                pill, not a row of icons. */}
              <HeaderBtn label="Settings" onClick={() => setSettingsOpen(true)}><IconGearSvg /></HeaderBtn>
            </div>
          </div>
        </header>

        {/* messages */}
        <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
          {messages.length === 0 ? (
            <div className="mx-auto w-full max-w-3xl px-4 pb-10 pt-6">
              <EmptyStateHero name={displayName} onPick={(q) => (mode === "agent" ? setQuery(q) : void send(q))} mode={mode} sessions={sessions} subjects={memory.subjects} />
              <SkillsPanel
                onRunSkill={(req) => void handleRunSkill(req)}
                runningSkill={skillRunning}
                lastResult={skillResult}
                userId={userId}
                disabled={streaming}
              />
              <TeamPanel
                onRunTeam={() => void handleRunTeam()}
                running={teamRunning}
                lastResult={teamResult}
                disabled={streaming}
              />
            </div>
          ) : (
            <div className="mx-auto w-full max-w-3xl space-y-7 px-4 pb-10 pt-6">
              {messages.map((message, index) => (
                <div key={`${message.timestamp}-${index}`}>
                  {/* Agent turn order: workspace FIRST, answer below.
                    The assistant message carries the run's agent state
                    (plan / step / file events fold into message.agent
                    while it streams), so the workspace mounts here —
                    directly after the user's message — and stays
                    visible while the agent works; the answer streams
                    in underneath it. Non-agent messages have no
                    .agent, so they render exactly as before. */}
                  {message.agent && (
                    <AgentPanel
                      agent={message.agent}
                      streaming={Boolean(message.streaming)}
                      files={
                        message === latestAgentMessage
                          ? [
                              ...new Map(
                                [...(message.files ?? []), ...agentFiles].map(
                                  (f) => [f.path, f] as const
                                )
                              ).values(),
                            ]
                          : [...(message.files ?? [])]
                      }
                      sources={message.sources ?? []}
                      reportText={message.text}
                      onSchedule={() => setScheduleOpen(true)}
                      onPreviewFile={async (file) => {
                        // Built HTML (game / tool): open it in the preview
                        // modal, where it actually runs and can be shared.
                        // The inline URL comes from the backend
                        // (preview_url) or is derived from the download
                        // URL (+inline=1); the share link IS the playable
                        // page, served by Credon's own backend.
                        const base = await getLiveApiBase();
                        const rel = file.preview_url ?? (file.download_url ? previewUrlForFile(file.download_url) : undefined);
                        if (!rel) return;
                        const abs = `${base}${rel}`;
                        setPreviewTarget({ kind: "html", name: file.path.split("/").pop() || file.path, url: abs, shareUrl: abs });
                      }}
                      // One-tap resume after a plan approval (round-4
                      // final sweep): re-sends the same goal in agent
                      // mode, which consumes the stored approval and
                      // executes — the user no longer has to re-type
                      // the goal by hand after tapping Approve.
                      onRunApproved={(goal) => void send(goal, { forceMode: "agent" })}
                    />
                  )}
                  <ChatMessage
                    message={message}
                    index={index}
                    streaming={streaming}
                    ackKey={message.role === "user" && index === lastUserIndex ? avatarAckKey : 0}
                    avatarState={avatarState}
                    isLatestUser={message.role === "user" && index === lastUserIndex}
                    onRegenerate={!message.streaming && index === messages.length - 1 && message.role === "assistant" ? regenerate : undefined}
                    onFeedback={!message.streaming ? giveFeedback : undefined}
                    onSuggestion={(s) => void send(s)}
                    onEdit={editMessage}
                    onShare={shareMessage}
                    onOpenArtifact={openArtifact}
                    onPreviewAttachment={(att) => setPreviewTarget({ kind: att.type, name: att.name, url: att.url, text: att.text })}
                    onSpeak={speakMessage}
                    onSaveTasks={saveMessageTasks}
                  />
                  {message.streaming && !message.text && !message.agent && stage && (
                    <div className="mt-2">
                      <TypingIndicator stage={STAGE_LABELS[stage] || STAGE_LABELS.thinking} />
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {!isOnline && (
          <div className="px-4 pb-2">
            <OfflineBanner />
          </div>
        )}

        {renderSkillHint()}

        {messages.length > 0 && (
          <TeamPanel
            compact
            onRunTeam={() => void handleRunTeam()}
            running={teamRunning}
            lastResult={teamResult}
            disabled={streaming}
          />
        )}

        <Composer
          value={query}
          onChange={setQuery}
          onSend={() => {
            if (query.trim().startsWith("/split ")) {
              const q = query.replace("/split", "").trim();
              setQuery("");
              void sendSplit(q);
              return;
            }
            void send();
          }}
          onStop={() => abortRef.current?.abort()}
          streaming={streaming}
          mode={mode}
          onModeChange={setMode}
          models={models}
          selectedModel={selectedModel}
          onSelectModel={setSelectedModel}
          attachments={attachments}
          onAttachFiles={handleAttachFiles}
          onRemoveAttachment={(i) => setAttachments((prev) => prev.filter((_, idx) => idx !== i))}
          onPreviewAttachment={previewAttachment}
          uploading={uploading}
          uploadStatus={uploadStatus}
          listening={listening}
          onVoiceTap={handleVoiceTap}
          voiceEnabled={voiceReplies}
          onVoiceToggle={toggleVoice}
          onNotify={notify}
        />
      </main>

      {/* canvas */}
      {artifact && (
        <ArtifactPanel
          message={artifact}
          onClose={() => setArtifact(null)}
          onRefine={refineArtifact}
          onNotify={notify}
        />
      )}

      {/* modals */}
      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        voiceReplies={voiceReplies}
        onVoiceRepliesChange={toggleVoice}
        models={models}
        selectedModel={selectedModel}
        onSelectModel={setSelectedModel}
        memoryProfile={memory}
        userId={userId}
        onNotify={notify}
        ownerEmail={OWNER_EMAIL}
        isOwner={isOwner}
      />
      <DownloadsModal
        open={downloadsOpen}
        onClose={() => setDownloadsOpen(false)}
        userId={userId}
        currentSessionId={currentSession}
        sessions={sessions}
        messages={messages}
      />
      <ProfileModal
        open={profileOpen}
        onClose={() => setProfileOpen(false)}
        isGuest={isGuest}
        userName={displayName}
        userEmail={user?.email || ""}
        photoUrl={user?.photoURL}
        memory={memory}
        onSaveMemory={(m) => {
          setMemory(m);
          localStorage.setItem("credon-memory", JSON.stringify(m));
          // Also save to the server profile so the name (and the rest)
          // survives reloads on other devices instead of living only
          // in this browser's localStorage.
          void saveUserProfile(userId, m).catch(() => {});
          notify("Memory updated");
        }}
      />
      <KnowledgeModal
        open={knowledgeOpen}
        onClose={() => setKnowledgeOpen(false)}
        userId={userId}
        onOpenDocument={(doc) => {
          // Library row → canvas: the document opens as an artifact,
          // where Refine is always available (round-4 live test: the
          // rows were dead <li>s and Refine was unreachable).
          setKnowledgeOpen(false);
          setArtifact({ role: "assistant", text: doc.text, timestamp: Date.now(), sources: [] });
        }}
      />
      <TasksModal open={tasksOpen} onClose={() => setTasksOpen(false)} onNotify={notify} />
      <ScheduleDialog
        open={scheduleOpen}
        onClose={() => setScheduleOpen(false)}
        goal={lastMessage?.agent?.goal || query}
        userId={userId}
        onNotify={notify}
      />
      <PreviewModal target={previewTarget} onClose={() => setPreviewTarget(null)} />
      <AvatarPanel
        open={avatarPanelOpen}
        onClose={() => setAvatarPanelOpen(false)}
        status={headerStatus}
        working={streaming}
        avatarState={avatarState}
        activity={avatarActivity}
        timeline={runTimeline}
        onOpenTasks={() => {
          setAvatarPanelOpen(false);
          setTasksOpen(true);
        }}
      />

      {/* toast */}
      {toast && (
        <div className="anim-scale-in pointer-events-none fixed bottom-24 left-1/2 z-[80] -translate-x-1/2">
          <div className="rounded-full border px-4 py-2 text-[13px] shadow-xl" style={{ borderColor: "var(--border-strong)", background: "var(--surface-3)", color: "var(--text)" }}>
            {toast}
          </div>
        </div>
      )}
    </div>
  );
}

function HeaderBtn({ children, label, onClick }: { children: React.ReactNode; label: string; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      title={label}
      aria-label={label}
      className="flex h-9 w-9 items-center justify-center rounded-full transition-colors hover:bg-white/[0.05]"
      style={{ color: "var(--text-dim)", background: "color-mix(in srgb, var(--surface) 72%, transparent)", backdropFilter: "blur(12px)", WebkitBackdropFilter: "blur(12px)" }}
    >
      {children}
    </button>
  );
}
function IconGearSvg() {
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.22.44.66.76 1.51 1H21a2 2 0 1 1 0 4h-.09c-.85.24-1.29.56-1.51 1z" />
    </svg>
  );
}
