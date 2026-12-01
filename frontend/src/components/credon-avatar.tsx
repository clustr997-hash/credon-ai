"use client";

import { useEffect, useId, useState } from "react";

/**
 * CredonAvatar — Credon as a cute 3D-style character, built on the brand.
 *
 * The character is a plump little orange blob (the brand orange, with a
 * soft radial light, a glossy highlight, an inner bottom shade and a
 * darker offset layer so it reads as dimensional, not flat) whose face
 * is the official logo's white C-swirl — now worn as its smile, with a
 * centre dot for a nose — plus two dark eyes with glints and soft blush
 * cheeks. The logo mark itself (logo.tsx, header brand, favicon) is
 * untouched; this is the character, not the brand tile.
 *
 * Pure layered SVG + CSS, no image files, no new dependencies, so it
 * loads instantly on a phone and stays crisp at every size (26px message
 * avatar, 30px header, 56px panel, 68px empty state).
 *
 * Behaviours (unchanged from the flat-mark version):
 * - Persistent animated presence: gentle idle bob + the eyes blink.
 * - Working scene instead of a spinner: while working, Credon lifts a
 *   touch and sits at a little laptop, typing — its little arms bob on
 *   the keyboard and the keys flash.
 * - Acknowledgement: pass a changing `ackKey` (e.g. bump it when the user
 *   sends a message) and the avatar does a quick bounce/nod.
 * - Changeable look: classic / sunglasses / headphones / cap, drawn as
 *   overlays on the character (lenses over the eyes, a cap on its head,
 *   a band + cups for headphones). The chosen look is saved in
 *   localStorage and every CredonAvatar on screen picks it up (via a
 *   `credon-look-changed` event), so the look also appears in the
 *   working scene and next to messages.
 *
 * Small-size notes: no detail below ~2 units in the 48-unit viewBox
 * (nothing that vanishes under 44px), no text inside the avatar. The
 * eyes, swirl and cheeks are the only face details; feet and the ground
 * shadow are deliberately subtle.
 *
 * Usage:
 *   <CredonAvatar size={28} />                              — calm, in a message
 *   <CredonAvatar size={28} working />                      — typing at laptop
 *   <CredonAvatar size={30} working ackKey={ackKey} />      — header, live
 *   <CredonAvatar size={56} look="shades" />                — look picker preview
 */

export type CredonLook = "classic" | "shades" | "headphones" | "cap";

export const CREDON_LOOKS: { id: CredonLook; label: string; hint: string }[] = [
  { id: "classic", label: "Classic", hint: "Just Credon" },
  { id: "shades", label: "Sunglasses", hint: "Cool Credon" },
  { id: "headphones", label: "Headphones", hint: "Deep focus" },
  { id: "cap", label: "Cap", hint: "Out and about" },
];

const LOOK_KEY = "credon-avatar-look";
const LOOK_CHANGED_EVENT = "credon-look-changed";

export function isCredonLook(v: unknown): v is CredonLook {
  return v === "classic" || v === "shades" || v === "headphones" || v === "cap";
}

export function loadCredonLook(): CredonLook {
  try {
    const v = localStorage.getItem(LOOK_KEY);
    return isCredonLook(v) ? v : "classic";
  } catch {
    return "classic";
  }
}

export function saveCredonLook(look: CredonLook) {
  try {
    localStorage.setItem(LOOK_KEY, look);
    window.dispatchEvent(new Event(LOOK_CHANGED_EVENT));
  } catch {
    /* ignore */
  }
}

/** Live status line for the header, wired to the real chat stage. */
export function credonStatusText(stage: string | null, streaming: boolean): string {
  if (!streaming) return "Ready";
  switch (stage) {
    case "planning":
      return "Credon is planning…";
    case "searching":
      return "Credon is searching the web…";
    case "evaluating":
      return "Credon is checking sources…";
    case "thinking":
      return "Credon is thinking…";
    case "generating":
      return "Credon is writing your answer…";
    case "composing":
      return "Credon is polishing your answer…";
    default:
      return "Credon is working…";
  }
}

export function CredonAvatar({
  size = 28,
  thinking = false,
  working = false,
  look,
  ackKey = 0,
  className = "",
}: {
  size?: number;
  /** @deprecated use `working` — kept so existing call sites keep working. */
  thinking?: boolean;
  working?: boolean;
  /** Overrides the saved look. When omitted, the saved look is used. */
  look?: CredonLook;
  /** Bump this to trigger the acknowledgement bounce (e.g. on send). */
  ackKey?: number;
  className?: string;
}) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const bodyId = `cavb${uid}`;
  const glossId = `cavg${uid}`;
  const clipId = `cavk${uid}`;
  const [storedLook, setStoredLook] = useState<CredonLook>("classic");

  useEffect(() => {
    const update = () => setStoredLook(loadCredonLook());
    update();
    window.addEventListener(LOOK_CHANGED_EVENT, update);
    window.addEventListener("storage", update);
    return () => {
      window.removeEventListener(LOOK_CHANGED_EVENT, update);
      window.removeEventListener("storage", update);
    };
  }, []);

  const isWorking = working || thinking;
  const resolvedLook = look ?? storedLook;

  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center ${isWorking ? "credon-avatar-working" : "credon-avatar-idle"} ${className}`}
      style={{ width: size, height: size }}
      role="img"
      aria-label="Credon"
      title="Credon"
    >
      {/* key change re-triggers the ack bounce without remounting the face */}
      <span
        key={ackKey}
        className={`inline-flex items-center justify-center ${ackKey > 0 ? "credon-avatar-ack" : ""}`}
        style={{ width: size, height: size }}
      >
        <svg
          width={size}
          height={size}
          viewBox="0 0 48 48"
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
          aria-hidden
        >
          <defs>
            {/* soft top-left light falling to a deeper orange at the base */}
            <radialGradient id={bodyId} cx="0.36" cy="0.26" r="0.95">
              <stop stopColor="#FBC49B" />
              <stop offset="0.5" stopColor="#EF9E6E" />
              <stop offset="0.82" stopColor="#DE7F4E" />
              <stop offset="1" stopColor="#C9663D" />
            </radialGradient>
            <radialGradient id={glossId} cx="0.5" cy="0.5" r="0.5">
              <stop stopColor="#FFFFFF" stopOpacity="0.65" />
              <stop offset="1" stopColor="#FFFFFF" stopOpacity="0" />
            </radialGradient>
            <clipPath id={clipId}>
              <path d="M24 5 C33 5 40.5 11.5 40.5 21.5 C40.5 32.5 33.5 42 24 42 C14.5 42 7.5 32.5 7.5 21.5 C7.5 11.5 15 5 24 5 Z" />
            </clipPath>
          </defs>

          {/* soft ground shadow */}
          <ellipse cx="24" cy="45.4" rx="12.5" ry="1.9" fill="#3A1E10" opacity="0.14" />

          {/* the character — lifts a touch when the laptop appears */}
          <g transform={isWorking ? "translate(0 -2.5)" : undefined}>
            {/* darker offset layer behind the body: the 3D depth edge */}
            <path
              d="M24 5 C33 5 40.5 11.5 40.5 21.5 C40.5 32.5 33.5 42 24 42 C14.5 42 7.5 32.5 7.5 21.5 C7.5 11.5 15 5 24 5 Z"
              fill="#B85A33"
              opacity="0.55"
              transform="translate(1.3 1.9)"
            />
            {/* plump body */}
            <path
              d="M24 5 C33 5 40.5 11.5 40.5 21.5 C40.5 32.5 33.5 42 24 42 C14.5 42 7.5 32.5 7.5 21.5 C7.5 11.5 15 5 24 5 Z"
              fill={`url(#${bodyId})`}
            />
            {/* inner shade along the base + glossy highlight, clipped to the body */}
            <g clipPath={`url(#${clipId})`}>
              <ellipse cx="24" cy="40" rx="13" ry="4.5" fill="#A34A26" opacity="0.18" />
              <ellipse cx="17" cy="12.5" rx="7.5" ry="4.4" fill={`url(#${glossId})`} transform="rotate(-24 17 12.5)" />
            </g>

            {/* little feet peeking out at the base */}
            <rect x="14" y="40.5" width="6.5" height="4" rx="2" fill="#C9663D" />
            <rect x="27.5" y="40.5" width="6.5" height="4" rx="2" fill="#C9663D" />

            {/* blush cheeks */}
            <circle cx="13.6" cy="27" r="2.3" fill="#FF8A66" opacity="0.42" />
            <circle cx="34.4" cy="27" r="2.3" fill="#FF8A66" opacity="0.42" />

            {/* eyes — these blink (idle) and bob (working) */}
            <g className="credon-avatar-eye">
              <ellipse cx="18" cy="19.5" rx="2.3" ry="2.7" fill="#2B2320" />
              <circle cx="18.9" cy="18.4" r="0.85" fill="#FFFFFF" />
            </g>
            <g className="credon-avatar-eye credon-avatar-eye-2">
              <ellipse cx="30" cy="19.5" rx="2.3" ry="2.7" fill="#2B2320" />
              <circle cx="30.9" cy="18.4" r="0.85" fill="#FFFFFF" />
            </g>

            {/* the face mark: the official logo's white C-swirl, worn as
                the smile, with its centre dot as a nose. Same path data
                as logo.tsx's swirl, scaled 0.75 and centred at (24, 29.5). */}
            <g transform="translate(12 17.5) scale(0.75)">
              <path
                d="M20.7 9 A 7.2 8 0 1 0 22 20.2"
                stroke="#FFFFFF"
                strokeWidth="2.8"
                strokeLinecap="round"
                fill="none"
              />
              <circle cx="16" cy="16" r="1.8" fill="#FFFFFF" />
            </g>

            {/* sunglasses — lenses over the eyes */}
            {resolvedLook === "shades" && (
              <g>
                <rect x="13" y="16" width="10" height="7" rx="3.5" fill="#1F1F24" />
                <rect x="25" y="16" width="10" height="7" rx="3.5" fill="#1F1F24" />
                <path d="M23 19.5 H25" stroke="#1F1F24" strokeWidth="2" strokeLinecap="round" />
                <circle cx="15.8" cy="18" r="1.2" fill="rgba(255,255,255,0.75)" />
                <circle cx="27.8" cy="18" r="1.2" fill="rgba(255,255,255,0.75)" />
              </g>
            )}

            {/* cap — dome on the head, brim over the eyes */}
            {resolvedLook === "cap" && (
              <g>
                <path d="M8.5 14.5 Q8.5 2 24 2 Q39.5 2 39.5 14.5 L39.5 15.5 L8.5 15.5 Z" fill="#2B2B30" />
                <rect x="5" y="13.5" width="38" height="4.2" rx="2.1" fill="#E08158" />
                <circle cx="24" cy="3.5" r="1.6" fill="#F5A97F" />
              </g>
            )}

            {/* headphones — band over the head, cups on the ears */}
            {resolvedLook === "headphones" && (
              <g>
                <path d="M11.5 23 Q11.5 4.5 24 4.5 Q36.5 4.5 36.5 23" stroke="#2B2B30" strokeWidth="3.6" strokeLinecap="round" fill="none" />
                <rect x="6.5" y="19.5" width="6" height="11.5" rx="3" fill="#2B2B30" />
                <rect x="35.5" y="19.5" width="6" height="11.5" rx="3" fill="#2B2B30" />
                <rect x="8" y="22.5" width="3" height="5.5" rx="1.5" fill="#E08158" opacity="0.9" />
                <rect x="37" y="22.5" width="3" height="5.5" rx="1.5" fill="#E08158" opacity="0.9" />
              </g>
            )}
          </g>

          {/* working scene: little laptop in front, Credon typing */}
          {isWorking && (
            <g>
              <rect x="12" y="35.5" width="24" height="8" rx="2" fill="#FFFFFF" opacity="0.96" />
              <rect x="12" y="35.5" width="24" height="2.4" rx="1.2" fill="#FFE9DC" />
              <rect className="credon-avatar-key" x="16" y="38.5" width="3.4" height="2.4" rx="0.8" fill="#E08158" />
              <rect className="credon-avatar-key credon-avatar-key-2" x="21.3" y="38.5" width="3.4" height="2.4" rx="0.8" fill="#E08158" />
              <rect className="credon-avatar-key credon-avatar-key-3" x="26.6" y="38.5" width="3.4" height="2.4" rx="0.8" fill="#E08158" />
              {/* little arms on the keyboard, typing */}
              <ellipse className="credon-avatar-arm" cx="17.5" cy="37" rx="2.6" ry="2.2" fill="#DE7F4E" />
              <ellipse className="credon-avatar-arm credon-avatar-arm-2" cx="30.5" cy="37" rx="2.6" ry="2.2" fill="#DE7F4E" />
              <rect x="8" y="43.5" width="32" height="3.2" rx="1.6" fill="#2B2B30" />
            </g>
          )}
        </svg>
      </span>
      <style jsx>{`
        .credon-avatar-idle {
          animation: credon-avatar-idle-bob 4s ease-in-out infinite;
        }
        .credon-avatar-idle .credon-avatar-eye {
          transform-box: fill-box;
          transform-origin: center;
          animation: credon-avatar-blink 4.2s ease-in-out infinite;
        }
        .credon-avatar-idle .credon-avatar-eye-2 {
          animation-delay: 0.06s;
        }
        .credon-avatar-working {
          animation: credon-avatar-pulse 1.4s ease-in-out infinite;
        }
        .credon-avatar-working .credon-avatar-eye {
          transform-box: fill-box;
          transform-origin: center;
          animation: credon-avatar-bob 0.9s ease-in-out infinite;
        }
        .credon-avatar-working .credon-avatar-eye-2 {
          animation-delay: 0.15s;
        }
        .credon-avatar-working .credon-avatar-key {
          animation: credon-avatar-key-press 0.9s ease-in-out infinite;
        }
        .credon-avatar-working .credon-avatar-key-2 {
          animation-delay: 0.15s;
        }
        .credon-avatar-working .credon-avatar-key-3 {
          animation-delay: 0.3s;
        }
        .credon-avatar-working .credon-avatar-arm {
          transform-box: fill-box;
          transform-origin: center;
          animation: credon-avatar-arm-type 0.9s ease-in-out infinite;
        }
        .credon-avatar-working .credon-avatar-arm-2 {
          animation-delay: 0.45s;
        }
        .credon-avatar-ack {
          animation: credon-avatar-ack-bounce 0.55s ease;
        }
        @keyframes credon-avatar-idle-bob {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-1.5px); }
        }
        @keyframes credon-avatar-blink {
          0%, 91%, 100% { transform: scaleY(1); }
          94% { transform: scaleY(0.08); }
          97% { transform: scaleY(1); }
        }
        @keyframes credon-avatar-pulse {
          0%, 100% { transform: scale(1); opacity: 1; }
          50% { transform: scale(1.07); opacity: 0.85; }
        }
        @keyframes credon-avatar-bob {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-1.6px); }
        }
        @keyframes credon-avatar-key-press {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.35; }
        }
        @keyframes credon-avatar-arm-type {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-1.2px); }
        }
        @keyframes credon-avatar-ack-bounce {
          0% { transform: translateY(0) scale(1); }
          35% { transform: translateY(-4px) scale(1.06); }
          70% { transform: translateY(0.5px) scale(0.99); }
          100% { transform: translateY(0) scale(1); }
        }
      `}</style>
    </span>
  );
}
