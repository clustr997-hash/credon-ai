"use client";

import { useId } from "react";

/**
 * Credon mark — Swapnil's official logo
 * (~/workspace/user/media_library/image/Screenshot_2026_1201_173951.png):
 * an orange rounded-square tile with a single thick white "C" swirl —
 * a near-circle open to the right, slightly taller than wide — and a
 * small white dot at its centre. No spark, no second arc: the PNG is
 * one bold swirl plus the dot.
 *
 * Geometry measured off the PNG (120x122, tile 62x62 at x35–96/y49–110):
 * swirl centreline runs from the upper-right tip, over the top, around
 * the left and down to the lower-right tip, opening ~90° on the right;
 * stroke ~2.8 units, centre dot r~1.8, tile corner radius ~9.
 *
 * Gradient IDs are unique per instance (useId) so multiple marks
 * on one page can never break each other's paint.
 */

/** The mark's inner artwork (defs + tile + swirl + dot), no outer svg. */
export function CredonMarkArt({
  bgId,
  coreId,
  dotClassName,
}: {
  bgId: string;
  coreId: string;
  /** Extra class on the centre dot (avatar blink/bob hooks). */
  dotClassName?: string;
}) {
  return (
    <>
      <defs>
        <linearGradient id={bgId} x1="3" y1="2" x2="29" y2="31" gradientUnits="userSpaceOnUse">
          <stop stopColor="#F2A87F" />
          <stop offset="0.55" stopColor="#E4835B" />
          <stop offset="1" stopColor="#C9663D" />
        </linearGradient>
        <radialGradient id={coreId} cx="0.35" cy="0.3" r="1">
          <stop stopColor="#FFFFFF" />
          <stop offset="1" stopColor="#FFE3D1" />
        </radialGradient>
      </defs>

      <rect x="1" y="1" width="30" height="30" rx="9" fill={`url(#${bgId})`} />

      {/* the swirl: one thick white C, open to the right */}
      <path
        d="M20.7 9 A 7.2 8 0 1 0 22 20.2"
        stroke="#FFFFFF"
        strokeWidth="2.8"
        strokeLinecap="round"
        pathLength={100}
      />
      {/* centre dot */}
      <circle cx="16" cy="16" r="1.8" fill={`url(#${coreId})`} className={dotClassName} />
    </>
  );
}

export function CredonMark({
  size = 32,
  animate = false,
  className = "",
}: {
  size?: number;
  animate?: boolean;
  className?: string;
}) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const bgId = `cbg${uid}`;
  const coreId = `ccore${uid}`;

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={`${animate ? "logo-draw" : ""} ${className}`}
      aria-hidden
    >
      <CredonMarkArt bgId={bgId} coreId={coreId} />
    </svg>
  );
}

export function CredonLogo({
  size = 28,
  theme = "dark",
  animate = false,
  href,
  tagline = true,
}: {
  size?: number;
  theme?: "dark" | "light";
  animate?: boolean;
  href?: string;
  tagline?: boolean;
}) {
  const wordColor = theme === "light" ? "text-stone-900" : "text-[var(--text)]";
  const content = (
    <span className="inline-flex items-center gap-2.5 select-none">
      <CredonMark size={size} animate={animate} />
      <span className={`font-semibold tracking-tight ${wordColor}`} style={{ fontSize: size * 0.62 }}>
        Credon
        {tagline && <span className="text-[var(--text-faint,rgba(150,150,150,0.9))] font-normal"> AI</span>}
      </span>
    </span>
  );
  if (href) {
    return (
      <a href={href} className="transition-opacity hover:opacity-80">
        {content}
      </a>
    );
  }
  return content;
}
