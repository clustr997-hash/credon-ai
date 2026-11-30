"use client";

import { useId } from "react";

/**
 * CredonAvatar — Credon's face.
 *
 * A friendly, Muse-style persona for Credon: a warm gradient face with
 * two eyes and a smile, plus a small spark. While Credon is thinking
 * the eyes bounce and the whole face gently pulses; otherwise it sits
 * calm. Pure SVG + CSS, no image files, no new dependencies.
 *
 * Usage:
 *   <CredonAvatar size={28} />                 — calm, in a message header
 *   <CredonAvatar size={28} thinking />         — pulsing, while generating
 *   <CredonAvatar size={64} />                  — hero, on the empty state
 */
export function CredonAvatar({
  size = 28,
  thinking = false,
  className = "",
}: {
  size?: number;
  thinking?: boolean;
  className?: string;
}) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const bgId = `cav${uid}`;
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center ${thinking ? "credon-avatar-thinking" : ""} ${className}`}
      style={{ width: size, height: size }}
      role="img"
      aria-label="Credon"
      title="Credon"
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 48 48"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden
      >
        {/* face */}
        <rect x="2" y="2" width="44" height="44" rx="14" fill={`url(#${bgId})`} />
        <defs>
          <linearGradient id={bgId} x1="6" y1="4" x2="42" y2="46" gradientUnits="userSpaceOnUse">
            <stop stopColor="#F5A97F" />
            <stop offset="0.55" stopColor="#E08158" />
            <stop offset="1" stopColor="#BC4E28" />
          </linearGradient>
        </defs>
        {/* eyes */}
        <circle className="credon-avatar-eye" cx="18" cy="20" r="3.2" fill="#FFFFFF" />
        <circle className="credon-avatar-eye credon-avatar-eye-2" cx="30" cy="20" r="3.2" fill="#FFFFFF" />
        {/* cheeks */}
        <circle cx="13.5" cy="27" r="2.4" fill="rgba(255,255,255,0.35)" />
        <circle cx="34.5" cy="27" r="2.4" fill="rgba(255,255,255,0.35)" />
        {/* smile */}
        <path
          d="M18 29.5 Q24 35 30 29.5"
          stroke="#FFFFFF"
          strokeWidth="2.6"
          strokeLinecap="round"
          fill="none"
        />
        {/* spark */}
        <circle cx="38" cy="10" r="2" fill="#FFFFFF" />
      </svg>
      <style jsx>{`
        .credon-avatar-thinking {
          animation: credon-avatar-pulse 1.4s ease-in-out infinite;
        }
        .credon-avatar-thinking .credon-avatar-eye {
          animation: credon-avatar-bob 0.9s ease-in-out infinite;
        }
        .credon-avatar-thinking .credon-avatar-eye-2 {
          animation-delay: 0.15s;
        }
        @keyframes credon-avatar-pulse {
          0%, 100% { transform: scale(1); opacity: 1; }
          50% { transform: scale(1.07); opacity: 0.85; }
        }
        @keyframes credon-avatar-bob {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-1.6px); }
        }
      `}</style>
    </span>
  );
}
