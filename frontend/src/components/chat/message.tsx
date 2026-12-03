"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { Message, SessionSummary, Source, WorkspaceFile } from "@/lib/api";
import { API, domainOf, faviconFor } from "@/lib/api";
import { Markdown } from "./markdown";
import { AgentPanel } from "./agent-panel";
import { RequestError } from "./request-error";
import { CredonAvatar } from "@/components/credon-avatar";
import type { CredonState } from "@/components/credon-avatar-registry";
import { getRate, onSpeakingChange, setRate, TTS_RATES } from "@/lib/speech";
import {
  IconBrain,
  IconCheck,
  IconChevronDown,
  IconChevronRight,
  IconCopy,
  IconFile,
  IconGlobe,
  IconPencil,
  IconRefresh,
  IconShare,
  IconSparkle,
  IconThumbDown,
  IconThumbUp,
  IconVolume,
  IconX,
} from "./icons";

const FEEDBACK_REASONS = [
  { id: "incorrect", label: "Incorrect" },
  { id: "irrelevant", label: "Missed the point" },
  { id: "too_long", label: "Too long" },
  { id: "too_slow", label: "Too slow" },
  { id: "other", label: "Something else" },
] as const;

/* ── answer prose rhythm ──
   globals.css owns the base .prose-credon rules, but this component
   owns the answer surface, so the fine reading rhythm — paragraph,
   list and heading spacing, line-height — lives here, injected once
   per page load and scoped under .credon-answer so it never touches
   anything else (notes, agent panel, empty state). */
const ANSWER_PROSE_CSS = `
.credon-answer .prose-credon { line-height: 1.75; }
.credon-answer .prose-credon p { margin: 0.75em 0; }
.credon-answer .prose-credon ul, .credon-answer .prose-credon ol { margin: 0.7em 0; }
.credon-answer .prose-credon li { margin: 0.4em 0; }
.credon-answer .prose-credon li > ul, .credon-answer .prose-credon li > ol { margin: 0.35em 0; }
.credon-answer .prose-credon h2 { margin-top: 1.5em; }
.credon-answer .prose-credon h3 { margin: 1.25em 0 0.5em; }
.credon-answer .prose-credon blockquote { margin: 1em 0; }
`;

let answerProseStylesInjected = false;

function useAnswerProseStyles() {
  useEffect(() => {
    if (typeof document === "undefined" || answerProseStylesInjected) return;
    const el = document.createElement("style");
    el.setAttribute("data-credon-answer-prose", "");
    el.textContent = ANSWER_PROSE_CSS;
    document.head.appendChild(el);
    answerProseStylesInjected = true;
  }, []);
}

export type FeedbackReason = (typeof FEEDBACK_REASONS)[number]["id"];

function routeChip(message: Message): string | null {
  const meta = message.metadata as Record<string, unknown> | undefined;
  const routing = meta?.routing as { selected_route?: string; reason?: string } | undefined;
  if (!routing?.selected_route) return null;
  const route = routing.selected_route.replace(/_/g, " ");
  const seconds = message.thinkDurationSec;
  const sources = message.sources?.length ?? 0;
  const bits = [route];
  if (seconds) bits.push(`${seconds}s`);
  if (sources) bits.push(`${sources} source${sources > 1 ? "s" : ""}`);
  return bits.join(" · ");
}

function shouldOpenAsArtifact(message: Message): boolean {
  if (!message.text) return false;
  const codeBlocks = (message.text.match(/```/g) || []).length / 2;
  return message.text.length > 2600 || codeBlocks >= 2 || /^##\s+Slide\s/im.test(message.text);
}

/* ── thinking block ── */
function ThinkingBlock({
  thinking,
  durationSec,
  streaming,
}: {
  thinking: string;
  durationSec?: number;
  streaming: boolean;
}) {
  const [open, setOpen] = useState(streaming);
  useEffect(() => {
    if (streaming) setOpen(true);
  }, [streaming]);
  if (!thinking && !streaming) return null;

  return (
    <div className="anim-scale-in mb-3 overflow-hidden rounded-2xl border" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
      <button onClick={() => setOpen((v) => !v)} className="flex w-full items-center gap-2.5 px-4 py-2.5 text-left">
        <span className="text-[var(--accent-text)]">
          <IconBrain size={15} />
        </span>
        <span className={`text-[12.5px] font-medium ${streaming ? "shimmer-text" : ""}`} style={streaming ? undefined : { color: "var(--text-dim)" }}>
          {streaming ? "Thinking…" : `Thought for ${durationSec ? `${durationSec}s` : "a moment"}`}
        </span>
        <span className="ml-auto text-[var(--text-faint)]">
          {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
        </span>
      </button>
      {open && (
        <div className="max-h-52 overflow-y-auto border-t px-4 py-3 text-[13px] leading-relaxed whitespace-pre-wrap" style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}>
          {thinking || "…"}
          {streaming && <span className="stream-caret" />}
        </div>
      )}
    </div>
  );
}

/* ── sources ── */
// Titles that carry no information — render the source's domain instead.
const GENERIC_SOURCE_TITLES = new Set(["source", "untitled", "web source", "sources"]);

function SourcesPanel({ sources }: { sources: Source[] }) {
  const [open, setOpen] = useState(false);
  if (!sources.length) return null;

  const knowledgeSources = sources.filter((source) => source.source_type === "knowledge" || source.url.startsWith("credon://knowledge/"));
  const webSources = sources.filter((source) => !knowledgeSources.includes(source));
  const headerLabel = webSources.length === 0 ? "Knowledge used" : `${sources.length} source${sources.length > 1 ? "s" : ""}`;

  // Numbered like the PDF export's [n] citations, so sources can be
  // referred to by number. `n` is the global number across both
  // sections (knowledge first, then web). Note the PDF numbers
  // citations in stored order, so the numbers match the export only
  // when the stored order is knowledge-first too — the numbering is
  // consistent within each surface either way.
  function renderSource(source: Source, n: number, type: "knowledge" | "web") {
    const domain = type === "knowledge" ? "Uploaded knowledge" : domainOf(source.url);
    // A source with a missing or generic title ("Source", "Untitled")
    // renders its domain instead — never the literal word "Source".
    const rawTitle = (source.title || "").trim();
    const displayTitle = GENERIC_SOURCE_TITLES.has(rawTitle.toLowerCase()) ? domain : rawTitle || domain;
    return (
      <a
        key={`${source.url}-${n}`}
        href={source.url}
        target="_blank"
        rel="noopener noreferrer"
        title={displayTitle}
        aria-label={`Source ${n}: ${displayTitle}`}
        className="flex items-start gap-2.5 rounded-lg px-2.5 py-2 transition-colors hover:bg-white/[0.03]"
      >
        <span
          className="mt-0.5 w-4 shrink-0 text-right font-mono text-[11px] leading-[1.5]"
          style={{ color: "var(--text-faint)" }}
        >
          {n}
        </span>
        <span className="mt-0.5 shrink-0 text-[var(--text-dim)]">
          {type === "knowledge" ? <IconFile size={15} /> : (
            <>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={faviconFor(source.url)} alt="" width={16} height={16} className="rounded-sm" />
            </>
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px]" style={{ color: "var(--text)" }}>
            {displayTitle}
          </span>
          <span className="block truncate text-[11.5px]" style={{ color: "var(--text-faint)" }}>
            {domain}
          </span>
        </span>
      </a>
    );
  }

  return (
    <div className="mt-3 overflow-hidden rounded-xl border" style={{ borderColor: "var(--border)", background: "var(--surface)" }}>
      <button onClick={() => setOpen((v) => !v)} className="flex w-full items-center gap-2.5 px-3.5 py-2.5 transition-colors hover:bg-white/[0.02]">
        <span className="text-[var(--text-dim)]">
          {webSources.length === 0 ? <IconFile size={15} /> : <IconGlobe size={15} />}
        </span>
        <span className="text-[12.5px] font-medium" style={{ color: "var(--text-dim)" }}>
          {headerLabel}
        </span>
        <span className="ml-auto text-[var(--text-faint)]">
          {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
        </span>
      </button>
      {open && (
        <div className="space-y-3 border-t p-2" style={{ borderColor: "var(--border)" }}>
          {knowledgeSources.length > 0 && (
            <section>
              <p className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wide" style={{ color: "var(--text-faint)" }}>
                Local uploaded knowledge
              </p>
              {knowledgeSources.map((source, i) => renderSource(source, i + 1, "knowledge"))}
            </section>
          )}
          {webSources.length > 0 && (
            <section>
              <p className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wide" style={{ color: "var(--text-faint)" }}>
                Live web results
              </p>
              {webSources.map((source, i) => renderSource(source, knowledgeSources.length + i + 1, "web"))}
            </section>
          )}
        </div>
      )}
    </div>
  );
}

function formatFileSize(bytes?: number): string | null {
  if (bytes == null || Number.isNaN(bytes)) return null;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/* ── files attached to the answer ──
   The agent's `done` event carries `files` (cheat-sheet.pdf, quiz.pdf,
   report-*.md), each with a `download_url` served as an attachment by
   GET /api/v1/agent/file. They render here as download chips ON the
   answer message — never only in the panel's Files tab, and never as a
   bare URL pasted into the answer text. `Message.files` is not declared
   in lib/api.ts yet (patch owed there); read it through a local cast so
   messages without files simply show nothing. */
type MessageWithFiles = Message & { files?: WorkspaceFile[] };
type DownloadableFile = WorkspaceFile & { download_url?: string };

function messageFiles(message: Message): WorkspaceFile[] {
  return (message as MessageWithFiles).files ?? [];
}

function AttachedFileChips({ files }: { files: WorkspaceFile[] }) {
  const downloadable = files.filter((f) => typeof (f as DownloadableFile).download_url === "string");
  if (downloadable.length === 0) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {downloadable.map((file) => {
        const url = (file as DownloadableFile).download_url!;
        const name = file.path.split("/").pop() || file.path;
        const size = formatFileSize(file.size);
        return (
          <a
            key={file.path}
            href={`${API}${url}`}
            download={name}
            className="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12.5px] font-medium transition-colors hover:border-[var(--border-strong)]"
            style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text)" }}
          >
            <IconFile size={13} />
            {name}
            {size ? <span style={{ color: "var(--text-faint)" }}>· {size}</span> : null}
          </a>
        );
      })}
    </div>
  );
}

type MessageAttachment = NonNullable<Message["attachments"]>[number];

/* ── user-message attachment ──
   Images render as a real thumbnail from the attachment's object URL
   (workspace.tsx creates one for every attachment) with the file name
   (+ size when present) beneath; tap opens the full-size preview modal.
   PDFs keep the previous chip behaviour. An image with no usable URL, or
   one that fails to load, gets an honest "couldn't load" state — never a
   dead chip that looks tappable but shows nothing. */
function AttachmentThumb({
  file,
  onPreview,
}: {
  file: MessageAttachment;
  onPreview?: (attachment: { type: "image" | "pdf"; name: string; url?: string; text?: string }) => void;
}) {
  const [imgFailed, setImgFailed] = useState(false);
  const size = formatFileSize(file.size);

  if (file.type === "pdf") {
    return (
      <button
        onClick={() => onPreview?.(file)}
        className="inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11.5px] transition-colors hover:border-[var(--border-strong)]"
        style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text-dim)" }}
      >
        <IconFile size={12} />
        {file.name}
      </button>
    );
  }

  if (!file.url || imgFailed) {
    return (
      <div
        className="flex max-w-[220px] items-center gap-2 rounded-xl border px-3 py-2.5 text-left text-[12px] leading-snug"
        style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text-dim)" }}
      >
        <span className="shrink-0">
          <IconImageFallback />
        </span>
        <span>
          Couldn&apos;t load this image
          <span className="block truncate text-[11px]" style={{ color: "var(--text-faint)" }}>
            {file.name}
          </span>
        </span>
      </div>
    );
  }

  return (
    <button
      onClick={() => onPreview?.(file)}
      title={`${file.name} — tap to view full size`}
      className="block max-w-[220px] overflow-hidden rounded-xl border text-left transition-colors hover:border-[var(--border-strong)]"
      style={{ borderColor: "var(--border)", background: "var(--surface)" }}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={file.url} alt={file.name} onError={() => setImgFailed(true)} className="max-h-44 w-full object-cover" />
      <span className="block truncate px-2 py-1.5 text-[11.5px]" style={{ color: "var(--text-dim)" }}>
        {file.name}
        {size ? <span style={{ color: "var(--text-faint)" }}> · {size}</span> : null}
      </span>
    </button>
  );
}

export function ChatMessage({
  message,
  index,
  streaming,
  ackKey = 0,
  avatarState,
  isLatestUser = false,
  onRegenerate,
  onFeedback,
  onSuggestion,
  onEdit,
  onShare,
  onOpenArtifact,
  onPreviewAttachment,
  onSpeak,
  onSaveTasks,
}: {
  message: Message;
  index: number;
  streaming: boolean;
  /** Ack key for the just-sent user message (0 everywhere else): the
   * avatar reaction lives ON this message, not in the header. The
   * workspace passes the current key only to the latest user message,
   * so exactly one chip ever shows. */
  ackKey?: number;
  /** The workspace's resolved avatar state (registry's
   * resolveAvatarState) — the chip mirrors it, so the avatar on the
   * latest user message REACTS with the run instead of sitting as a
   * static image: thinking while the model reasons, working at its
   * laptop while a job runs, celebrating when the answer lands,
   * confused on an error, sorry when Credon can't do something,
   * sleeping when the net is off. Same state the header avatar
   * shows; the ack (ackKey) only adds the ~1.2s happy bounce/bubble
   * on top. When omitted the chip is idle. */
  avatarState?: CredonState;
  /** True only for the latest user message: the chip renders on that
   * bubble whenever it is the latest one — so the reaction is there
   * after a reload too, not only in the session it was sent in — and
   * never on older user messages, so there is never a row of avatars. */
  isLatestUser?: boolean;
  onRegenerate?: () => void;
  onFeedback?: (rating: "up" | "down", reason?: string) => void;
  onSuggestion?: (s: string) => void;
  onEdit?: (index: number, newText: string) => void;
  onShare?: (message: Message) => void;
  onOpenArtifact?: (message: Message) => void;
  onPreviewAttachment?: (attachment: { type: "image" | "pdf"; name: string; url?: string; text?: string }) => void;
  onSpeak?: (message: Message) => void;
  onSaveTasks?: (message: Message) => void;
}) {
  const [copied, setCopied] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [rate, setRateState] = useState(() => getRate());

  // Any stop (second tap, new message, new read) clears this button.
  // Only ever clears here — the button sets itself true on tap — so a
  // read started from another message can't light this one up.
  useEffect(
    () => onSpeakingChange((s) => { if (!s) setSpeaking(false); }),
    []
  );
  const [editing, setEditing] = useState(false);
  const [editText, setEditText] = useState(message.text);
  const [showReasons, setShowReasons] = useState(false);
  const [givenFeedback, setGivenFeedback] = useState<"up" | "down" | null>(null);
  const editRef = useRef<HTMLTextAreaElement>(null);
  useAnswerProseStyles();

  useEffect(() => {
    if (editing) {
      setEditText(message.text);
      setTimeout(() => editRef.current?.focus(), 30);
    }
  }, [editing, message.text]);

  async function copyText() {
    // Clipboard API first; textarea + execCommand fallback for older browsers
    // and non-secure contexts where navigator.clipboard is unavailable.
    let ok = false;
    try {
      await navigator.clipboard.writeText(message.text);
      ok = true;
    } catch {
      try {
        const ta = document.createElement("textarea");
        ta.value = message.text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand("copy");
        document.body.removeChild(ta);
      } catch {
        /* clipboard unavailable */
      }
    }
    if (ok) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    }
  }

  /* ── user message ── */
  if (message.role === "user") {
    if (editing) {
      return (
        <div className="message-bubble flex justify-end pl-10">
          <div className="w-full max-w-[85%] md:max-w-[75%]">
            <textarea
              ref={editRef}
              value={editText}
              rows={Math.min(8, editText.split("\n").length + 1)}
              onChange={(e) => setEditText(e.target.value)}
              className="w-full resize-none rounded-2xl border px-4 py-3 text-[14.5px] leading-relaxed outline-none"
              style={{ borderColor: "rgba(224,129,88,0.5)", background: "var(--surface)", color: "var(--text)" }}
            />
            <div className="mt-2 flex justify-end gap-2">
              <button
                onClick={() => setEditing(false)}
                className="rounded-lg px-3 py-1.5 text-[12.5px] font-medium"
                style={{ color: "var(--text-dim)" }}
              >
                Cancel
              </button>
              <button
                onClick={() => {
                  if (editText.trim() && editText !== message.text) onEdit?.(index, editText.trim());
                  setEditing(false);
                }}
                className="rounded-lg px-3.5 py-1.5 text-[12.5px] font-medium text-white"
                style={{ background: "var(--accent)" }}
              >
                Send
              </button>
            </div>
          </div>
        </div>
      );
    }

    return (
      <div className="message-bubble group flex justify-end pl-10">
        <div className="max-w-[85%] md:max-w-[75%]">
          {message.attachments && message.attachments.length > 0 && (
            <div className="mb-1.5 flex flex-wrap justify-end gap-1.5">
              {message.attachments.map((file, i) => (
                <AttachmentThumb key={i} file={file} onPreview={onPreviewAttachment} />
              ))}
            </div>
          )}
          {message.replyTo && (
            <p className="mb-1 truncate pr-1 text-right text-[11.5px]" style={{ color: "var(--text-faint)" }}>
              replying to: {message.replyTo}
            </p>
          )}
          <div
            className="relative rounded-2xl rounded-br-md px-4 py-3 text-[14.5px] leading-[1.7] whitespace-pre-wrap"
            style={{ background: "var(--accent-soft)", color: "var(--text)" }}
          >
            {message.text}
            {/* Credon's reaction, ON the message: a small avatar chip
              pinned to the bubble's bottom-left corner, on the latest
              user message only. It is the registry avatar, not a static
              image: it takes the workspace's resolved `avatarState`, so
              it reacts with the run — thinking (thought bubble) while
              the model reasons, working (laptop, typing) while a job
              runs, celebrating (hops + sparkles) when the answer lands,
              confused on an error, sorry when Credon can't do something,
              sleeping when the net is off — the same state the header
              avatar shows. On a send (ackKey) it first does the ~1.2s
              ack bounce + happy eyes + its own mini C-mark bubble, then
              settles into the live state. The look follows the stored
              look, so changing it in the Activity panel or by a chat
              command ("wear the wizard hat") changes this chip too.
              pointer-events-none so it can never block the Edit button
              or text selection. */}
            {isLatestUser && (
              <span
                className="pointer-events-none absolute -bottom-2.5 -left-2.5"
                title="Credon got it"
                aria-hidden
              >
                <CredonAvatar size={26} state={avatarState ?? "idle"} ackKey={ackKey} />
              </span>
            )}
          </div>
          {!streaming && onEdit && (
            <div className="msg-action-row mt-1 flex justify-end">
              <button
                onClick={() => setEditing(true)}
                className="msg-action-btn flex items-center gap-1 rounded-md px-2 py-1 text-[11.5px] hover:bg-white/5"
                style={{ color: "var(--text-faint)" }}
              >
                <IconPencil size={12} />
                Edit
              </button>
            </div>
          )}
        </div>
      </div>
    );
  }

  /* ── assistant message ── */
  const chip = routeChip(message);
  const artifact = shouldOpenAsArtifact(message);
  const attached = messageFiles(message);

  return (
    <div className="message-bubble group">
      {/* No pr-10 here: the assistant column is full-width by design.
        A 40px right inset used to leave a dead strip on the right at
        phone width (390px) — sources, chips and answer text all stopped
        ~56px short of the edge while the left only had px-4. The user
        bubble keeps its pl-10 (it is right-aligned); the assistant side
        needs no mirror inset. Desktop readability still comes from the
        max-w-3xl column in workspace.tsx. */}
      {/* One Credon only: the top-middle avatar is the presence. The
        per-message avatar + "Credon" heading were a second Credon, so
        they are gone. The confidence chip is gone too — it showed HIGH
        on wrong answers (the "Answers" reply about answers.com) and on
        fallback synthesis, so it was a fake signal, not information. */}

      {message.agent && <AgentPanel agent={message.agent} streaming={Boolean(message.streaming)} files={attached} />}

      <ThinkingBlock
        thinking={message.thinking || ""}
        durationSec={message.thinkDurationSec}
        streaming={Boolean(message.thinkingStreaming)}
      />

      {message.error ? (
        <RequestError
          kind={typeof navigator !== "undefined" && !navigator.onLine ? "offline" : "engine"}
          detail={message.text}
          onRetry={onRegenerate}
        />
      ) : message.text ? (
        <div className="credon-answer">
          <Markdown content={message.text} />
        </div>
      ) : null}

      {/* Files the run produced, attached to the answer itself as
        download chips — the PDFs must be one tap away here, not only
        in the panel's Files tab. */}
      <AttachedFileChips files={attached} />

      {message.streaming && message.text && <span className="stream-caret" />}

      {artifact && !message.streaming && onOpenArtifact && (
        <button
          onClick={() => onOpenArtifact(message)}
          className="mt-3 flex items-center gap-2 rounded-xl border px-3.5 py-2 text-[12.5px] font-medium transition-all hover:-translate-y-px"
          style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--accent-text)" }}
        >
          <IconSparkle size={14} />
          Open in workspace
        </button>
      )}

      {!message.streaming && onSaveTasks && /\-\s*\[\s?\]\s/.test(message.text) && (
        <button
          onClick={() => onSaveTasks(message)}
          className="mt-3 flex items-center gap-2 rounded-xl border px-3.5 py-2 text-[12.5px] font-medium transition-all hover:-translate-y-px"
          style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text-dim)" }}
        >
          ☐ Save as tasks
        </button>
      )}

      <SourcesPanel sources={message.sources || []} />

      {message.suggestions && message.suggestions.length > 0 && !message.streaming && (
        <div className="mt-3 flex flex-wrap gap-2">
          {message.suggestions.slice(0, 3).map((suggestion) => (
            <button
              key={suggestion}
              onClick={() => onSuggestion?.(suggestion)}
              className="rounded-full border px-3 py-1.5 text-[12.5px] transition-all hover:-translate-y-px"
              style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text-dim)" }}
            >
              {suggestion}
            </button>
          ))}
        </div>
      )}

      {/* The row renders as soon as the message has ANY text — including
          while it is still streaming — so it is visible under every Credon
          answer on a phone with no tap needed. Copy / Share / Read aloud
          work on the text so far; Regenerate stays disabled until the
          answer finishes so it can never fire mid-stream. Feedback only
          exists after completion (workspace passes onFeedback then). */}
      {message.text ? (
        <div className="mt-3 flex items-center gap-1">
          <div className="msg-action-row flex items-center gap-1">
            <ActionBtn label={copied ? "Copied" : "Copy"} onClick={copyText}>
              {copied ? <IconCheck size={15} /> : <IconCopy size={15} />}
            </ActionBtn>
            {onShare && (
              <ActionBtn label="Share" onClick={() => onShare(message)}>
                <IconShare size={15} />
              </ActionBtn>
            )}
            {onSpeak && (
              <ActionBtn
                label={speaking ? "Stop reading" : "Read aloud"}
                active={speaking}
                onClick={() => { setSpeaking(true); onSpeak(message); }}
              >
                <IconVolume size={15} />
              </ActionBtn>
            )}
            {onSpeak && (
              <ActionBtn
                label={`Reading speed: ${rate}× — tap to change`}
                onClick={() => {
                  const next = TTS_RATES[(TTS_RATES.indexOf(rate as (typeof TTS_RATES)[number]) + 1) % TTS_RATES.length];
                  setRate(next);
                  setRateState(next);
                  // If this message is being read right now, restart it at the new speed.
                  if (speaking) { setSpeaking(true); onSpeak(message); }
                }}
              >
                <span className="text-[11px] font-semibold">{rate}×</span>
              </ActionBtn>
            )}
            {index > 0 && onRegenerate && (
              <ActionBtn label="Regenerate" onClick={onRegenerate}>
                <IconRefresh size={15} />
              </ActionBtn>
            )}
            {index > 0 && !onRegenerate && message.streaming && (
              <ActionBtn label="Regenerate — available when the answer finishes" disabled>
                <IconRefresh size={15} />
              </ActionBtn>
            )}
            {onFeedback && (
              <>
                <ActionBtn
                  label="Good answer"
                  active={givenFeedback === "up"}
                  onClick={() => {
                    setGivenFeedback("up");
                    onFeedback("up");
                  }}
                >
                  <IconThumbUp size={15} />
                </ActionBtn>
                <ActionBtn
                  label="Needs work"
                  active={givenFeedback === "down"}
                  onClick={() => setShowReasons((v) => !v)}
                >
                  <IconThumbDown size={15} />
                </ActionBtn>
              </>
            )}
          </div>
          {chip && !message.streaming && (
            <span
              className="ml-1 hidden font-mono text-[10.5px] tracking-wide opacity-60 transition-opacity group-hover:opacity-100 sm:inline"
              style={{ color: "var(--text-faint)" }}
            >
              {chip}
            </span>
          )}
        </div>
      ) : null}

      {showReasons && onFeedback && (
        <div className="anim-scale-in mt-2 inline-flex flex-wrap items-center gap-1.5 rounded-xl border p-2" style={{ borderColor: "var(--border-strong)", background: "var(--surface-2)" }}>
          <span className="px-1 text-[12px]" style={{ color: "var(--text-faint)" }}>
            What was wrong?
          </span>
          {FEEDBACK_REASONS.map((reason) => (
            <button
              key={reason.id}
              onClick={() => {
                setGivenFeedback("down");
                setShowReasons(false);
                onFeedback("down", reason.id);
              }}
              className="rounded-lg border px-2.5 py-1 text-[12px] transition-all hover:border-[var(--border-strong)]"
              style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
            >
              {reason.label}
            </button>
          ))}
          <button
            onClick={() => setShowReasons(false)}
            aria-label="Cancel"
            className="rounded-lg p-1.5 hover:bg-white/[0.06]"
            style={{ color: "var(--text-faint)" }}
          >
            <IconX size={13} />
          </button>
        </div>
      )}
    </div>
  );
}

function ActionBtn({
  children,
  label,
  onClick,
  active,
  disabled,
}: {
  children: React.ReactNode;
  label: string;
  onClick?: () => void;
  active?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      onClick={onClick}
      title={label}
      aria-label={label}
      disabled={disabled}
      className="msg-action-btn flex h-8 w-8 items-center justify-center rounded-lg transition-colors hover:bg-white/5 active:bg-white/[0.08] disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent"
      style={{ color: active ? "var(--accent-text)" : "var(--text-faint)" }}
    >
      {children}
    </button>
  );
}

function IconImageFallback() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
      <rect x="3" y="4" width="18" height="16" rx="2.5" />
      <circle cx="9" cy="10" r="1.6" />
      <path d="m4 18 5-5 3.5 3.5L16 13l4 4" />
    </svg>
  );
}

export function TypingIndicator({ stage }: { stage: string }) {
  // No avatar here: the top-middle avatar already shows this stage with
  // its working scene. A second avatar + "Searching sources…" was the
  // duplicate Credon from Swapnil's screenshot.
  return (
    <div className="message-bubble flex items-center gap-2.5 py-1">
      <span className="shimmer-text text-[13.5px]">{stage}</span>
      <span className="flex gap-1">
        <span className="pulse-dot h-1 w-1 rounded-full bg-[var(--accent)]" />
        <span className="pulse-dot pulse-dot-2 h-1 w-1 rounded-full bg-[var(--accent)]" />
        <span className="pulse-dot pulse-dot-3 h-1 w-1 rounded-full bg-[var(--accent)]" />
      </span>
    </div>
  );
}

/* ── dynamic home suggestions ──
   The old four chips were identical on every visit. These are built
   from real state only — never invented:
   - time of day (the greeting already varies; the chips fit it too),
   - the user's own recent sessions: `preview` is the session's first
     question (≤120 chars, newest first), so "Continue: <topic>" only
     ever names a session that exists, and a thread chip (PDF / exam /
     Credon / BAIL-MAN) only appears when that preview mentions it,
   - subjects the user typed in their profile ("Revise <subject>").
   With no history at all, a rotating generic pool still changes every
   visit: the seed is day-of-year + home visits (localStorage, so it
   works for guests with no account), and the last set shown is stored
   so the next visit never repeats the same four. Every chip still
   carries a real `q` that gets sent on tap. */

type StarterChip = { icon?: React.ReactNode; label: string; q: string };

const VISITS_KEY = "credon-home-visits";
const LAST_CHIPS_KEY = "credon-home-last-chips";

function readVisitCount(): number {
  if (typeof window === "undefined") return 0;
  try {
    const parsed = JSON.parse(localStorage.getItem(VISITS_KEY) || "null") as { count?: unknown } | null;
    return typeof parsed?.count === "number" ? parsed.count : 0;
  } catch {
    return 0;
  }
}

function bumpVisitCount(): void {
  try {
    localStorage.setItem(VISITS_KEY, JSON.stringify({ count: readVisitCount() + 1 }));
  } catch {
    /* private mode — rotation still varies by date */
  }
}

/* Small deterministic PRNG so a seed always yields the same order. */
function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function seededShuffle<T>(items: readonly T[], seed: number): T[] {
  const arr = [...items];
  const rand = mulberry32(seed);
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

/* Short label from a session preview: whole words, never mid-word. */
function shortTopic(preview: string): string {
  const clean = preview.replace(/\s+/g, " ").trim();
  if (clean.length <= 34) return clean;
  const cut = clean.slice(0, 34);
  const lastSpace = cut.lastIndexOf(" ");
  return `${(lastSpace > 20 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
}

type RecentThread = "pdf" | "exam" | "credon" | "film";

/* Which ongoing thread a recent session belongs to, from its own first
 * question. No match → no thread chip, never a guessed one. */
function detectThread(preview: string): RecentThread | null {
  const p = preview.toLowerCase();
  if (/\b(pdf|pyq|question paper|previous year)\b/.test(p)) return "pdf";
  if (/\b(exam|dbms|dsa|placement|revision|revise|cheat[- ]?sheet|quiz|semester|unit\s*\d)\b/.test(p)) return "exam";
  if (/\bcredon\b/.test(p)) return "credon";
  if (/\b(bail-?man|film|reel|shot list)\b/.test(p)) return "film";
  return null;
}

function threadChip(thread: RecentThread, topic: string, preview: string): StarterChip {
  switch (thread) {
    case "pdf":
      return { icon: <IconFile size={14} />, label: "Quiz me on that PDF", q: `Quiz me on the PDF we worked on — "${preview}". One question at a time, and explain the answer when I get stuck.` };
    case "exam":
      return { icon: <IconSparkle size={14} />, label: "Cheat-sheet from my notes", q: `Make a cheat-sheet from the notes in our recent chat about "${preview}".` };
    case "credon":
      return { icon: <IconSparkle size={14} />, label: "Next step on Credon", q: `What's the next step on building Credon, based on our recent chat about "${preview}"?` };
    case "film":
      return { icon: <IconSparkle size={14} />, label: "Work on BAIL-MAN", q: `Let's work on BAIL-MAN — pick up from our recent chat about "${preview}".` };
  }
}

const TIME_POOLS: Record<"late" | "morning" | "afternoon" | "evening", StarterChip[]> = {
  late: [
    { icon: <IconSparkle size={14} />, label: "Plan tomorrow", q: "Help me plan tomorrow — study time, Credon work, and the one thing I must finish." },
    { icon: <IconRefresh size={14} />, label: "One last quiz question", q: "Ask me one quick quiz question on an engineering topic — keep it short." },
    { icon: <IconGlobe size={14} />, label: "Today's tech news, briefly", q: "Summarise today's most important tech news in a few lines." },
    { icon: <IconSparkle size={14} />, label: "One useful idea for tonight", q: "Give me one useful idea to think about before I sleep — something practical." },
    { icon: <IconRefresh size={14} />, label: "Wind-down revision", q: "A short, calm revision round before I stop for the day — one question at a time." },
  ],
  morning: [
    { icon: <IconSparkle size={14} />, label: "Plan my day", q: "Help me plan today — study, Credon work, and the one thing I must finish." },
    { icon: <IconRefresh size={14} />, label: "Quick revision quiz", q: "Give me a quick 10-minute revision — ask me one question at a time." },
    { icon: <IconSparkle size={14} />, label: "Teach me one concept", q: "Teach me one important exam concept in simple words — your pick, with an example." },
    { icon: <IconGlobe size={14} />, label: "This morning's news", q: "Summarise this morning's most important news in India and the world, briefly." },
    { icon: <IconRefresh size={14} />, label: "Make today's study plan", q: "Make me a study plan for today — exam prep, with time blocks." },
    { icon: <IconSparkle size={14} />, label: "Explain a concept simply", q: "Explain how transformers work in simple words" },
  ],
  afternoon: [
    { icon: <IconGlobe size={14} />, label: "Research with live sources", q: "What are this week's biggest AI breakthroughs?" },
    { icon: <IconSparkle size={14} />, label: "Explain a concept simply", q: "Explain how transformers work in simple words" },
    { icon: <IconFile size={14} />, label: "Work with my PDFs", q: "I want to work with a PDF — what can you do with one I upload?" },
    { icon: <IconRefresh size={14} />, label: "Plan something big", q: "Help me plan a 30-day DSA prep schedule for placements" },
    { icon: <IconSparkle size={14} />, label: "Teach me something in 5 minutes", q: "Teach me something useful in 5 minutes — your pick, explained simply." },
    { icon: <IconGlobe size={14} />, label: "Today's tech news", q: "Summarise today's most important tech news in a few lines." },
  ],
  evening: [
    { icon: <IconSparkle size={14} />, label: "Plan tomorrow", q: "Help me plan tomorrow — study time, Credon work, and the one thing I must finish." },
    { icon: <IconRefresh size={14} />, label: "Quick quiz", q: "Quiz me — one question at a time, on an engineering topic of your choice." },
    { icon: <IconGlobe size={14} />, label: "Today's tech news", q: "Summarise today's most important tech news in a few lines." },
    { icon: <IconSparkle size={14} />, label: "Teach me something in 5 minutes", q: "Teach me something useful in 5 minutes — your pick, explained simply." },
    { icon: <IconRefresh size={14} />, label: "Make a study plan", q: "Make me a study plan for this week — exam prep, with daily targets." },
    { icon: <IconSparkle size={14} />, label: "Explain a concept simply", q: "Explain how transformers work in simple words" },
  ],
};

/* Fallback pool: used to fill the set, and the whole set when there is
 * no recent history at all. Still rotates by seed on every visit. */
const GENERIC_POOL: StarterChip[] = [
  { icon: <IconSparkle size={14} />, label: "Explain a concept simply", q: "Explain how transformers work in simple words" },
  { icon: <IconGlobe size={14} />, label: "Research with live sources", q: "What are this week's biggest AI breakthroughs?" },
  { icon: <IconFile size={14} />, label: "Work with my PDFs", q: "I want to work with a PDF — what can you do with one I upload?" },
  { icon: <IconRefresh size={14} />, label: "Plan something big", q: "Help me plan a 30-day DSA prep schedule for placements" },
  { icon: <IconSparkle size={14} />, label: "Teach me something in 5 minutes", q: "Teach me something useful in 5 minutes — your pick, explained simply." },
  { icon: <IconGlobe size={14} />, label: "Today's tech news", q: "Summarise today's most important tech news in a few lines." },
  { icon: <IconRefresh size={14} />, label: "Make a study plan", q: "Make me a study plan for this week — exam prep, with daily targets." },
  { icon: <IconGlobe size={14} />, label: "Biggest story today, simply", q: "What's the biggest story in the world today, explained simply?" },
];

/* Agent mode keeps its goal templates — those are job starters, not
 * home suggestions, and rotating them would hide the point of the mode. */
const AGENT_STARTERS: StarterChip[] = [
  { label: "Build a Python expense tracker", q: "Build a simple expense tracker in Python with a CSV storage layer, add/update/list features and a demo run" },
  { label: "Research + write a mini report", q: "Research the current state of solid-state batteries and write a one-page report with sources" },
  { label: "Scrape & analyze a web page", q: "Open https://news.ycombinator.com and summarize the top 5 stories with links" },
  { label: "Make a slide deck", q: "Make a 6-slide deck about the solar system with a '## Slide N:' structure I can export to PPTX" },
];

/* Pure picker: exactly 4 chips. Session chips are capped at 2 so at
 * least half the set always rotates, even with the same history. */
export function pickStarters(opts: { hour: number; sessions: SessionSummary[]; subjects?: string; seed: number }): StarterChip[] {
  const { hour, sessions, subjects, seed } = opts;
  const part = hour < 5 ? "late" : hour < 12 ? "morning" : hour < 17 ? "afternoon" : "evening";
  const picked: StarterChip[] = [];
  const seen = new Set<string>();
  const add = (chip: StarterChip) => {
    if (picked.length >= 4 || seen.has(chip.label)) return;
    seen.add(chip.label);
    picked.push(chip);
  };

  // 1. Continuations from real recent sessions (newest first, max 2 chips).
  const recents = [...(sessions || [])]
    .filter((s) => s.preview && s.preview.trim())
    .sort((a, b) => Date.parse(b.last_updated || "") - Date.parse(a.last_updated || ""))
    .slice(0, 2);
  for (const s of recents) {
    if (picked.length >= 2) break;
    const preview = s.preview.replace(/\s+/g, " ").trim();
    const topic = shortTopic(preview);
    add({ icon: <IconRefresh size={14} />, label: `Continue: ${topic}`, q: `Continue where we left off on "${preview}" — give me a one-line recap of what we covered, then pick up from there.` });
    if (picked.length >= 2) break;
    const thread = detectThread(preview);
    if (thread) add(threadChip(thread, topic, preview));
  }

  // 2. A subject the user typed in their own profile, when there is one.
  const firstSubject = (subjects || "")
    .split(",")
    .map((x) => x.trim())
    .find(Boolean);
  if (firstSubject) {
    add({ icon: <IconSparkle size={14} />, label: `Revise ${shortTopic(firstSubject)}`, q: `Quiz me on ${firstSubject} — one question at a time, exam style.` });
  }

  // 3. Time-of-day pool, rotated by seed.
  for (const chip of seededShuffle(TIME_POOLS[part], seed)) add(chip);

  // 4. Generic pool, rotated by a different seed, to fill to 4.
  for (const chip of seededShuffle(GENERIC_POOL, seed + 7)) add(chip);

  return picked.slice(0, 4);
}

export function EmptyStateHero({
  name,
  onPick,
  mode,
  sessions,
  subjects,
}: {
  name: string;
  onPick: (q: string) => void;
  mode?: string;
  sessions?: SessionSummary[];
  subjects?: string;
}) {
  const hour = new Date().getHours();
  const greeting = hour < 5 ? "Working late" : hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";

  // Rotation seed: day-of-year + home visits (localStorage, so it works
  // for guests with no account). Read once per mount; the count is
  // bumped in an effect below so the next visit gets a new seed.
  const [seed] = useState(() => {
    const now = new Date();
    const dayOfYear = Math.floor((now.getTime() - new Date(now.getFullYear(), 0, 0).getTime()) / 86400000);
    return dayOfYear * 1000 + readVisitCount();
  });

  useEffect(() => {
    bumpVisitCount();
  }, []);

  const starters = useMemo(() => {
    if (mode === "agent") return AGENT_STARTERS;
    let attempt = seed;
    let picked = pickStarters({ hour, sessions: sessions ?? [], subjects, seed: attempt });
    // Never the same four twice in a row: compare the SET (order-free),
    // so a mere reshuffle of the same four still counts as a repeat.
    // If it matches the last set shown, re-roll with the next seed
    // (a few tries, then accept).
    if (typeof window !== "undefined") {
      try {
        const last = localStorage.getItem(LAST_CHIPS_KEY);
        let guard = 0;
        while (last && picked.map((c) => c.label).sort().join("|") === last && guard < 5) {
          attempt += 1;
          guard += 1;
          picked = pickStarters({ hour, sessions: sessions ?? [], subjects, seed: attempt });
        }
      } catch {
        /* private mode */
      }
    }
    return picked;
  }, [mode, hour, sessions, subjects, seed]);

  useEffect(() => {
    if (mode === "agent") return;
    try {
      localStorage.setItem(LAST_CHIPS_KEY, starters.map((c) => c.label).sort().join("|"));
    } catch {
      /* private mode */
    }
  }, [starters, mode]);

  return (
    <div className="flex h-full flex-col items-center justify-center px-6 pb-24">
      {/* No big avatar here: the top-middle avatar is already the
        presence on this screen. A second large avatar was a duplicate. */}
      <p className="anim-fade-up mt-5 text-center text-[14px]" style={{ color: "var(--text-dim)" }}>
        Hi, I&apos;m Credon — ask me anything, or give me a job.
      </p>
      <h1 className="anim-fade-up mt-3 text-balance text-center font-display text-[32px] leading-tight tracking-tight md:text-[42px]">
        {greeting}{name ? `, ${name}` : ""}.
        <br />
        <em className="italic" style={{ color: "var(--accent-text)" }}>
          {mode === "agent" ? "Give me a goal — I'll handle the rest." : "What should we work on?"}
        </em>
      </h1>
      <div className="anim-fade-up d-2 mt-9 grid w-full max-w-lg grid-cols-1 gap-2 sm:grid-cols-2">
        {starters.map((starter, i) => (
          <button
            key={starter.label}
            onClick={() => onPick(starter.q)}
            className={`suggestion-chip anim-fade-up d-${Math.min(i + 2, 5)} flex items-center gap-2.5 rounded-xl border px-3.5 py-3 text-left text-[13px] transition-all hover:-translate-y-0.5`}
            style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text-dim)" }}
          >
            <span style={{ color: "var(--accent-text)" }}>{starter.icon ?? "◈"}</span>
            {starter.label}
          </button>
        ))}
      </div>
    </div>
  );
}
