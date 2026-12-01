import Link from "next/link";

/**
 * RequestError — the in-chat "request failed" state.
 *
 * Today a failed request is a bare red text bubble ("The Credon engine is
 * waking up… Tap Regenerate to try again") with no button of its own and no
 * way to find out why. This component replaces that bubble with something
 * actionable: what happened, what to do, and a link to live status.
 *
 * Mount point (coordinator): in `components/chat/message.tsx`, replace the
 * `{message.error ? (<p …>{message.text}</p>) : …}` branch with
 * `<RequestError kind="engine" onRetry={onRegenerate} detail={message.text} />`.
 * `onRegenerate` is already a prop of that component. Pass kind="offline"
 * when `navigator.onLine` is false at failure time.
 *
 * Offline is handled separately in the app shell: `components/chat/workspace.tsx`
 * renders an `OfflineBanner` above the composer from a `navigator.onLine`
 * listener, so this file also exports `OfflineBanner` only for reuse
 * elsewhere — do not mount a second offline banner in chat.
 */

export type RequestErrorKind = "engine" | "offline" | "generic";

const COPY: Record<RequestErrorKind, { title: string; body: string }> = {
  engine: {
    title: "Couldn't reach Credon",
    body: "The request failed. The engine runs on a free tier — it may just be waking up (first reply can take up to a minute), or a model provider may be down. Your message is safe; nothing was lost.",
  },
  offline: {
    title: "You're offline",
    body: "This device has no connection right now, so the request never left. Your message and draft are saved locally — retry once you're back online.",
  },
  generic: {
    title: "Something went wrong",
    body: "The request didn't complete. It may be a passing glitch — retry, and if it keeps failing, check the live status page.",
  },
};

export function RequestError({
  kind = "engine",
  detail,
  onRetry,
}: {
  kind?: RequestErrorKind;
  /** Optional honest detail, e.g. the engine's own message. Shown small, never raw internals. */
  detail?: string;
  /** Called when the user taps Retry. If omitted, no Retry button is shown. */
  onRetry?: () => void;
}) {
  const copy = COPY[kind];
  return (
    <div
      role="alert"
      className="rounded-xl border px-4 py-3.5"
      style={{
        borderColor: "rgba(248,113,113,0.25)",
        background: "rgba(248,113,113,0.06)",
        color: "var(--text)",
      }}
    >
      <p className="text-[14px] font-semibold">{copy.title}</p>
      <p className="mt-1 text-[13.5px] leading-relaxed" style={{ color: "var(--text-dim)" }}>
        {copy.body}
      </p>
      {detail ? (
        <p className="mt-2 truncate text-[12.5px]" style={{ color: "var(--text-faint)" }} title={detail}>
          {detail}
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {onRetry ? (
          <button
            type="button"
            onClick={onRetry}
            className="rounded-lg px-4 py-2 text-[13px] font-medium text-white transition-all hover:-translate-y-px"
            style={{ background: "var(--accent)" }}
          >
            Retry
          </button>
        ) : null}
        <Link
          href="/status"
          className="rounded-lg border px-4 py-2 text-[13px] font-medium transition-all hover:-translate-y-px"
          style={{ borderColor: "var(--border)", color: "var(--text-dim)" }}
        >
          Check status
        </Link>
      </div>
    </div>
  );
}

/** Small offline pill. Inside chat, the workspace already mounts this above
 * the composer — use that, not a second copy. */
export function OfflineBanner() {
  return (
    <div
      role="status"
      className="rounded-xl border px-3 py-2 text-[12.5px]"
      style={{
        borderColor: "rgba(251,191,36,0.3)",
        background: "rgba(251,191,36,0.08)",
        color: "var(--text-dim)",
      }}
    >
      You&apos;re offline — Credon will retry when the connection returns. Drafts are saved on
      this device.
    </div>
  );
}
