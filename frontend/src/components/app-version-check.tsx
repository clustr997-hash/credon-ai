"use client";

import { useEffect, useRef, useState } from "react";

/**
 * AppVersionCheck — detects a newer deploy and nudges the user to reload.
 *
 * Why this exists: the app is a static export served by Firebase Hosting.
 * A phone that keeps the SPA open across a deploy keeps running the old
 * JS bundle (chunks are cached), so the user can stare at a stale avatar
 * and stale buttons for hours. This component polls the live `/` HTML
 * for the current Next.js build id and shows a small reload toast when
 * the deployed build id differs from the one this page booted with.
 *
 * Self-contained and deliberately boring: no backend, no new deps, and
 * every step is wrapped in try/catch so a failure here can never break
 * the app. Mounted once (e.g. in the root layout) with an optional
 * `busy` prop — while a generation is in progress we never prompt.
 */

const CHECK_INTERVAL_MS = 5 * 60 * 1000;

/**
 * Pull the Next.js build id out of a page's HTML. In the RSC flight
 * payload it appears as `"b":"<buildId>"`; in the served HTML the quotes
 * are backslash-escaped (`\"b\":\"<buildId>\"`), so the pattern tolerates
 * any number of backslashes before each quote. First match wins — it is
 * the root payload's build id.
 */
function extractBuildId(html: string): string | null {
  try {
    const m = html.match(/b\\*"\s*:\s*\\*"([A-Za-z0-9_-]{6,})/);
    return m ? m[1] : null;
  } catch {
    return null;
  }
}

/** Build id of the page this JS bundle booted from, or null if unreadable. */
function currentBuildId(): string | null {
  try {
    const fromDom = extractBuildId(document.documentElement.innerHTML);
    if (fromDom) return fromDom;
    // Fallback: scan the inline flight scripts directly.
    const scripts = document.querySelectorAll("script");
    for (const script of Array.from(scripts)) {
      const id = extractBuildId(script.textContent ?? "");
      if (id) return id;
    }
    return null;
  } catch {
    return null;
  }
}

export function AppVersionCheck({ busy = false }: { busy?: boolean }) {
  const [updateReady, setUpdateReady] = useState(false);
  const busyRef = useRef(busy);
  const bootedBuildIdRef = useRef<string | null>(null);

  useEffect(() => {
    busyRef.current = busy;
  }, [busy]);

  useEffect(() => {
    try {
      bootedBuildIdRef.current = currentBuildId();
      // If we cannot read our own build id, there is nothing to compare
      // against — stay silent instead of ever showing a wrong prompt.
      if (!bootedBuildIdRef.current) return;

      const check = async () => {
        try {
          if (busyRef.current) return;
          if (document.visibilityState !== "visible") return;
          const res = await fetch("/", { cache: "no-store" });
          if (!res.ok) return;
          const html = await res.text();
          const latest = extractBuildId(html);
          if (latest && latest !== bootedBuildIdRef.current) {
            setUpdateReady(true);
          }
        } catch {
          // Network hiccup or parse failure: ignore, retry next interval.
        }
      };

      const timer = window.setInterval(() => {
        void check();
      }, CHECK_INTERVAL_MS);
      return () => window.clearInterval(timer);
    } catch {
      // This component must never break the app.
      return;
    }
  }, []);

  if (!updateReady) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      style={{
        position: "fixed",
        left: "50%",
        bottom: "max(16px, env(safe-area-inset-bottom))",
        transform: "translateX(-50%)",
        zIndex: 9999,
        display: "flex",
        alignItems: "center",
        gap: 10,
        maxWidth: "calc(100vw - 32px)",
        padding: "10px 12px 10px 16px",
        borderRadius: 12,
        background: "var(--surface)",
        color: "var(--text)",
        border: "1px solid var(--accent)",
        boxShadow: "0 8px 28px rgba(0, 0, 0, 0.35)",
        fontSize: 14,
        lineHeight: 1.35,
      }}
    >
      <span style={{ flex: "1 1 auto" }}>
        A new Credon is ready — tap to reload
      </span>
      <button
        type="button"
        onClick={() => window.location.reload()}
        style={{
          flex: "0 0 auto",
          padding: "8px 14px",
          borderRadius: 8,
          border: "none",
          background: "var(--accent)",
          color: "#fff",
          fontSize: 14,
          fontWeight: 600,
          cursor: "pointer",
        }}
      >
        Reload
      </button>
      <button
        type="button"
        onClick={() => setUpdateReady(false)}
        style={{
          flex: "0 0 auto",
          padding: "8px 10px",
          borderRadius: 8,
          border: "none",
          background: "transparent",
          color: "var(--text)",
          fontSize: 14,
          cursor: "pointer",
        }}
      >
        Later
      </button>
    </div>
  );
}

export default AppVersionCheck;
