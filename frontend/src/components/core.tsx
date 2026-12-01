"use client";

/**
 * components/core.tsx — trimmed 1 Dec 2026 (dead-code audit).
 *
 * This file used to be the 1,661-line shared monolith for the old chat page
 * (types, helpers, Settings/Privacy/Updates/Dislike/Knowledge modals,
 * SourcesPanel, ThinkingBlock, FlowTimeline, AgentInsightCard, ImageGrid,
 * ChartBlock, TtsPanel, …). The old chat page
 * (components/chat-page.tsx) was deleted as dead — the live app is
 * components/chat/workspace.tsx, which defines its own types/helpers or
 * imports them from lib/api.ts — so everything in here except the two
 * exports below had zero live importers. Only these two are still used,
 * both by app/pcl-live/page.tsx:
 *   - resolveApiBase(): API base URL (local vs production Render backend)
 *   - CredonLogo: the /credon-logo.svg mark (note: the live chat uses the
 *     SVG-mark version in components/logo.tsx instead — see that file)
 */

import Image from "next/image";

export function resolveApiBase(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE?.trim();
  const productionApi = "https://credon-ai-backend.onrender.com";

  if (typeof window !== "undefined") {
    const hostname = window.location.hostname;
    const runningLocally = hostname === "localhost" || hostname === "127.0.0.1";

    if (!runningLocally && (!configured || /localhost|127\.0\.0\.1/i.test(configured))) {
      return productionApi;
    }
  }

  return configured || "http://localhost:8000";
}

export function CredonLogo({ size = 32, animate = false, className = "" }: { size?: number; animate?: boolean; className?: string }) {
  const sizeClass =
    size === 22 ? "w-[22px] h-[22px]" :
    size === 28 ? "w-7 h-7" :
    size === 40 ? "w-10 h-10" :
    "w-8 h-8";

  return (
    <div className={`relative ${sizeClass} ${className}`}>
      <Image
        src="/credon-logo.svg"
        alt="Credon AI"
        width={size}
        height={size}
        unoptimized
        className={animate ? "animate-logo-pulse" : ""}
      />
      {animate && (
        <div className="absolute inset-0 rounded-full bg-cyan-400/20 animate-ping animate-ping-slow" />
      )}
    </div>
  );
}
