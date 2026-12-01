"use client";

import { useEffect, useId, useState } from "react";

/**
 * CredonAvatar — Credon's face, Muse-style behaviours, Credon's own look.
 *
 * - Persistent animated presence: gentle idle bob + blinking eyes.
 * - Working scene instead of a spinner: while working, Credon sits at a
 *   little laptop, typing — eyes bob, face pulses.
 * - Acknowledgement: pass a changing `ackKey` (e.g. bump it when the user
 *   sends a message) and the avatar does a quick bounce/nod.
 * - Changeable look: classic / sunglasses / headphones / cap. The chosen
 *   look is saved in localStorage and every CredonAvatar on screen picks
 *   it up (via a `credon-look-changed` event), so the look also appears
 *   in the working scene and next to messages.
 *
 * Pure SVG + CSS, no image files, no new dependencies.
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
  const bgId = `cav${uid}`;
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
          {/* face */}
          <rect x="2" y="2" width="44" height="44" rx="14" fill={`url(#${bgId})`} />
          <defs>
            <linearGradient id={bgId} x1="6" y1="4" x2="42" y2="46" gradientUnits="userSpaceOnUse">
              <stop stopColor="#F5A97F" />
              <stop offset="0.55" stopColor="#E08158" />
              <stop offset="1" stopColor="#BC4E28" />
            </linearGradient>
          </defs>

          {/* face group lifts a touch when the laptop appears */}
          <g transform={isWorking ? "translate(0 -3)" : undefined}>
            {/* eyes */}
            {resolvedLook === "shades" ? (
              <g>
                <rect x="12" y="15.5" width="10.5" height="7" rx="3.5" fill="#1F1F24" />
                <rect x="25.5" y="15.5" width="10.5" height="7" rx="3.5" fill="#1F1F24" />
                <path d="M22.5 18.5 H25.5" stroke="#1F1F24" strokeWidth="2" strokeLinecap="round" />
                <circle cx="15" cy="17.5" r="1.2" fill="rgba(255,255,255,0.75)" />
                <circle cx="28.5" cy="17.5" r="1.2" fill="rgba(255,255,255,0.75)" />
              </g>
            ) : (
              <g>
                <circle className="credon-avatar-eye" cx="18" cy="20" r="3.2" fill="#FFFFFF" />
                <circle className="credon-avatar-eye credon-avatar-eye-2" cx="30" cy="20" r="3.2" fill="#FFFFFF" />
              </g>
            )}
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
          </g>

          {/* cap — sits on top of the face */}
          {resolvedLook === "cap" && (
            <g>
              <path d="M7 15 Q7 3 24 3 Q41 3 41 15 L41 16.5 L7 16.5 Z" fill="#2B2B30" />
              <rect x="4" y="14.5" width="40" height="4.5" rx="2.25" fill="#E08158" />
              <circle cx="24" cy="4.5" r="1.6" fill="#F5A97F" />
            </g>
          )}

          {/* headphones — band over the head, cups on the ears */}
          {resolvedLook === "headphones" && (
            <g>
              <path d="M11 24 Q11 5 24 5 Q37 5 37 24" stroke="#2B2B30" strokeWidth="3.6" strokeLinecap="round" fill="none" />
              <rect x="6.5" y="20" width="6" height="11" rx="3" fill="#2B2B30" />
              <rect x="35.5" y="20" width="6" height="11" rx="3" fill="#2B2B30" />
            </g>
          )}

          {/* working scene: little laptop in front, Credon typing */}
          {isWorking && (
            <g>
              <rect x="13" y="33" width="22" height="9" rx="2" fill="#FFFFFF" opacity="0.95" />
              <rect className="credon-avatar-key" x="16" y="36" width="3.4" height="2.4" rx="0.8" fill="#E08158" />
              <rect className="credon-avatar-key credon-avatar-key-2" x="21.3" y="36" width="3.4" height="2.4" rx="0.8" fill="#E08158" />
              <rect className="credon-avatar-key credon-avatar-key-3" x="26.6" y="36" width="3.4" height="2.4" rx="0.8" fill="#E08158" />
              <rect x="9" y="42" width="30" height="3.4" rx="1.7" fill="#2B2B30" />
            </g>
          )}

          {/* spark */}
          <circle cx="38" cy="10" r="2" fill="#FFFFFF" />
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
        .credon-avatar-ack {
          animation: credon-avatar-ack-bounce 0.55s ease;
        }
        @keyframes credon-avatar-idle-bob {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-1px); }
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
