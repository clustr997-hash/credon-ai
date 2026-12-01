"use client";

import { useEffect, useId, useState } from "react";

/**
 * CredonAvatar — Credon as a cute 3D-style character, built on the brand.
 *
 * The character is a plump little orange blob (the brand orange, with a
 * soft radial light, a strong glossy highlight plus a bright specular
 * dot, a deep inner bottom shade, a rim light down the right edge and a
 * darker offset layer so it reads as round and tactile, not flat) whose
 * face is the official logo's white C-swirl — now worn as its smile, with
 * a centre dot for a nose — plus two big dark eyes with bright glints
 * and warm blush cheeks. The logo mark itself (logo.tsx, header brand,
 * favicon) is untouched; this is the character, not the brand tile.
 *
 * TWO LOOKS: the cap and stylish hair. Swapnil asked for one hairstyle
 * first, then corrected it: keep the cap AND add one more look with
 * stylish hair — two looks total, switched from the Activity panel or
 * by chat ("wear the cap" / "wear stylish hair"). The picker shows ONE
 * avatar at a time (one large preview + two labeled buttons) — never a
 * row of avatar thumbnails; the 4-avatar row must never come back. The
 * hair is drawn as an overlay on the character, in the same SVG style
 * as the cap: a dark swept fringe with a flicked tuft, a sheen and a
 * crisp edge, sitting on top of the orange pot silhouette without
 * covering the eyes.
 *
 * Pure layered SVG + CSS, no image files, no new dependencies, so it
 * loads instantly on a phone and stays crisp at every size (26px message
 * avatar, 30px header, 56px panel, 68px empty state).
 *
 * Behaviours:
 * - Persistent animated presence: gentle idle bob + the eyes blink.
 * - Working scene instead of a spinner: while working, Credon lifts a
 *   touch and sits at a little laptop, typing — its little arms bob on
 *   the keyboard and the keys flash.
 * - Acknowledgement: pass a changing `ackKey` (e.g. bump it when the user
 *   sends a message) and the avatar does a quick bounce/nod AND pops its
 *   own reaction bubble — a little white pop with Credon's own C-mark and
 *   a sparkle, drawn in the same SVG style (no emoji character, no
 *   thumbs-up copied from anyone else). The bubble lives ~1.2s, then
 *   fades; the working scene takes over underneath it cleanly. During
 *   that same ~1.2s the eyes close into happy ∩ arcs, so the ack reads
 *   as a little smile, then the normal eyes come back. Pass
 *   `reaction={false}` to suppress just the bubble (the bounce and happy
 *   eyes still play).
 *   The ack lives ON the user's message now (a small CredonAvatar chip
 *   attached to the just-sent user bubble in message.tsx), NOT on the
 *   header avatar: the header passes no ackKey, so it keeps only the
 *   idle bob/blink, the working scene, and the status line.
 *
 * Small-size notes: no detail below ~2 units in the 48-unit viewBox
 * (nothing that vanishes under 44px), no text inside the avatar. The
 * eyes, swirl and cheeks are the only face details (the happy closed-eye
 * arcs swap in for the eyes during the ack, same footprint); feet and the ground
 * shadow are deliberately subtle. The C is drawn big and bold (scale
 * 0.9, stroke 3) with a soft warm drop shadow, so it still reads as the
 * Credon C at phone size.
 *
 * Usage:
 *   <CredonAvatar size={28} />                              — calm, in a message
 *   <CredonAvatar size={28} working />                      — typing at laptop
 *   <CredonAvatar size={44} working />                      — header, live
 *   <CredonAvatar size={26} ackKey={ackKey} />              — reaction chip on a user message
 */

/** Two looks: the cap and stylish hair. There used to be four
 * (classic / shades / headphones / cap); Swapnil asked for one
 * hairstyle, then corrected it to TWO — keep the cap and add stylish
 * hair. The other three are gone, and the picker never renders a row
 * of avatar thumbnails. */
export type CredonLook = "cap" | "hair";

export const CREDON_LOOKS: { id: CredonLook; label: string; hint: string }[] = [
  { id: "cap", label: "Cap", hint: "Credon's cap" },
  { id: "hair", label: "Stylish hair", hint: "Credon's stylish hair" },
];

const LOOK_KEY = "credon-avatar-look";
export const LOOK_CHANGED_EVENT = "credon-look-changed";

export function isCredonLook(v: unknown): v is CredonLook {
  return v === "cap" || v === "hair";
}

/** The saved look, or "cap" when nothing (or an old, retired look) is
 * stored — old saves migrate to the cap, so every CredonAvatar on
 * screen — header, panel, message chip, landing — wears the same
 * current look. */
export function loadCredonLook(): CredonLook {
  try {
    const saved = localStorage.getItem(LOOK_KEY);
    if (isCredonLook(saved)) return saved;
  } catch {
    /* ignore */
  }
  return "cap";
}

export function saveCredonLook(look: CredonLook) {
  try {
    localStorage.setItem(LOOK_KEY, look);
    window.dispatchEvent(new Event(LOOK_CHANGED_EVENT));
  } catch {
    /* ignore */
  }
}

/** Live status line for the header (and the Activity panel's header line —
 * same text, same source of truth: the workspace's `stage` state).
 * Short labels: the header line is 11.5px under a 44px avatar. When
 * Credon is streaming tokens the backend has stopped sending `status`
 * events, so `stage` is null — but tokens ARE being written, so that
 * reads as "Writing your answer…", never a generic "working". */
export function credonStatusText(stage: string | null, streaming: boolean): string {
  if (!streaming) return "Ready";
  switch (stage) {
    case "planning":
      return "Planning…";
    case "searching":
      return "Searching the web…";
    case "evaluating":
      return "Checking sources…";
    case "thinking":
      return "Thinking…";
    case "generating":
      return "Writing your answer…";
    case "composing":
      return "Polishing your answer…";
    default:
      return "Writing your answer…";
  }
}

export function CredonAvatar({
  size = 28,
  thinking = false,
  working = false,
  look,
  ackKey = 0,
  reaction = true,
  className = "",
}: {
  size?: number;
  /** @deprecated use `working` — kept so existing call sites keep working. */
  thinking?: boolean;
  working?: boolean;
  /** Overrides the saved look. When omitted, the saved look is used. */
  look?: CredonLook;
  /** Bump this to trigger the acknowledgement: a quick bounce/nod plus
   *  Credon's own reaction bubble (its C-mark with a sparkle) popping
   *  above the character for ~1.2s. Re-mounts on every change, so rapid
   *  double-sends re-trigger cleanly. */
  ackKey?: number;
  /** Set false to suppress just the reaction bubble (bounce + happy
   *  eyes still play). The header never passes an ackKey at all, so the
   *  bubble can only ever pop on a message chip. */
  reaction?: boolean;
  className?: string;
}) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const bodyId = `cavb${uid}`;
  const glossId = `cavg${uid}`;
  const clipId = `cavk${uid}`;
  const [storedLook, setStoredLook] = useState<CredonLook>("cap");
  /* Happy closed eyes for the ack reaction: on from the moment ackKey
   * changes, off again after ~1.2s (the bubble's lifetime). Initialised
   * from ackKey so a first render with ackKey > 0 already smiles. */
  const [happy, setHappy] = useState(() => ackKey > 0);

  useEffect(() => {
    if (ackKey <= 0) return;
    setHappy(true);
    const t = setTimeout(() => setHappy(false), 1200);
    return () => clearTimeout(t);
  }, [ackKey]);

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
      className={`relative inline-flex shrink-0 items-center justify-center ${isWorking ? "credon-avatar-working" : "credon-avatar-idle"} ${className}`}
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
              <stop offset="1" stopColor="#BE5C33" />
            </radialGradient>
            <radialGradient id={glossId} cx="0.5" cy="0.5" r="0.5">
              <stop stopColor="#FFFFFF" stopOpacity="0.85" />
              <stop offset="1" stopColor="#FFFFFF" stopOpacity="0" />
            </radialGradient>
            <clipPath id={clipId}>
              <path d="M24 5 C33 5 40.5 11.5 40.5 21.5 C40.5 32.5 33.5 42 24 42 C14.5 42 7.5 32.5 7.5 21.5 C7.5 11.5 15 5 24 5 Z" />
            </clipPath>
          </defs>

          {/* soft ground shadow — wide faint halo + tighter contact patch */}
          <ellipse cx="24" cy="45.6" rx="14.5" ry="2.3" fill="#3A1E10" opacity="0.08" />
          <ellipse cx="24" cy="45.4" rx="11" ry="1.8" fill="#3A1E10" opacity="0.16" />

          {/* the character — lifts a touch when the laptop appears */}
          <g transform={isWorking ? "translate(0 -2.5)" : undefined}>
            {/* darker offset layer behind the body: the 3D depth edge */}
            <path
              d="M24 5 C33 5 40.5 11.5 40.5 21.5 C40.5 32.5 33.5 42 24 42 C14.5 42 7.5 32.5 7.5 21.5 C7.5 11.5 15 5 24 5 Z"
              fill="#B85A33"
              opacity="0.55"
              transform="translate(1.3 1.9)"
            />
            {/* plump body — a hairline edge stroke crisps the silhouette
                at phone size (44px), where the soft gradient alone blurs */}
            <path
              d="M24 5 C33 5 40.5 11.5 40.5 21.5 C40.5 32.5 33.5 42 24 42 C14.5 42 7.5 32.5 7.5 21.5 C7.5 11.5 15 5 24 5 Z"
              fill={`url(#${bodyId})`}
              stroke="#A34A26"
              strokeWidth="0.7"
              strokeOpacity="0.4"
            />
            {/* inner shade along the base + glossy highlight + rim light,
                clipped to the body */}
            <g clipPath={`url(#${clipId})`}>
              <ellipse cx="24" cy="40.5" rx="13.5" ry="5" fill="#A34A26" opacity="0.24" />
              <ellipse cx="24" cy="41.5" rx="9" ry="2.6" fill="#8F3D1F" opacity="0.16" />
              {/* soft inner shadow hugging the base curve, so the belly
                  reads round instead of flat */}
              <path d="M12.5 35.5 Q24 43.5 35.5 35.5" stroke="#7E3418" strokeWidth="3" strokeLinecap="round" fill="none" opacity="0.16" />
              {/* faint warm bounce light on the lower-left — a second,
                  quieter gloss variation against the top-left highlight */}
              <ellipse cx="14" cy="34" rx="5.5" ry="3.2" fill="#FFD9B8" opacity="0.12" transform="rotate(-18 14 34)" />
              <ellipse cx="16.5" cy="12" rx="8.6" ry="5" fill={`url(#${glossId})`} transform="rotate(-24 16.5 12)" />
              {/* bright specular dot inside the gloss */}
              <ellipse cx="14.5" cy="10" rx="2.4" ry="1.4" fill="#FFFFFF" opacity="0.5" transform="rotate(-24 14.5 10)" />
              {/* rim light down the right edge — light catching the curve */}
              <path
                d="M38.4 11.5 C40.2 15 40.8 18.5 40.5 22.5 C40.2 27 38.8 31.5 36.2 35"
                stroke="#FFD9B8"
                strokeWidth="1.7"
                strokeLinecap="round"
                fill="none"
                opacity="0.5"
              />
            </g>

            {/* little feet peeking out at the base */}
            <rect x="13.5" y="40.3" width="7" height="4.2" rx="2.1" fill="#C9663D" />
            <rect x="27.5" y="40.3" width="7" height="4.2" rx="2.1" fill="#C9663D" />

            {/* blush cheeks — warmer and a touch bigger */}
            <circle cx="12.9" cy="27.8" r="2.7" fill="#FF7A5C" opacity="0.5" />
            <circle cx="35.1" cy="27.8" r="2.7" fill="#FF7A5C" opacity="0.5" />

            {/* eyes — bigger, with brighter glints and a tiny sparkle.
                During the ack reaction they close into happy ∩ arcs for
                ~1.2s (see `happy` above), so the bounce reads as a smile;
                the blink animation only runs on the open eyes. */}
            {happy ? (
              <g>
                <path d="M15.2 20.4 Q17.6 17.1 20 20.4" stroke="#2B2320" strokeWidth="2.1" strokeLinecap="round" fill="none" />
                <path d="M28 20.4 Q30.4 17.1 32.8 20.4" stroke="#2B2320" strokeWidth="2.1" strokeLinecap="round" fill="none" />
              </g>
            ) : (
              <>
                <g className="credon-avatar-eye">
                  <ellipse cx="17.6" cy="19.2" rx="2.55" ry="3.05" fill="#2B2320" />
                  <circle cx="18.7" cy="18.1" r="1.05" fill="#FFFFFF" />
                  <circle cx="16.9" cy="20.4" r="0.5" fill="#FFFFFF" opacity="0.8" />
                </g>
                <g className="credon-avatar-eye credon-avatar-eye-2">
                  <ellipse cx="30.4" cy="19.2" rx="2.55" ry="3.05" fill="#2B2320" />
                  <circle cx="31.5" cy="18.1" r="1.05" fill="#FFFFFF" />
                  <circle cx="29.7" cy="20.4" r="0.5" fill="#FFFFFF" opacity="0.8" />
                </g>
              </>
            )}

            {/* the face mark: the official logo's white C-swirl, worn as
                the smile, with its centre dot as a nose. Same path data
                as logo.tsx's swirl, scaled 0.9 and centred at (24, 30),
                with a soft warm drop shadow so the white reads clearly
                against the orange even at phone size. No separate mouth:
                the C IS the smile, and a second curve below it would
                read as a double mouth and fight the logo. */}
            <g transform="translate(9.6 15.6) scale(0.9)">
              <g transform="translate(0 0.8)" opacity="0.3">
                <path
                  d="M20.7 9 A 7.2 8 0 1 0 22 20.2"
                  stroke="#B84E24"
                  strokeWidth="3"
                  strokeLinecap="round"
                  fill="none"
                />
                <circle cx="16" cy="16" r="2" fill="#B84E24" />
              </g>
              <path
                d="M20.7 9 A 7.2 8 0 1 0 22 20.2"
                stroke="#FFFFFF"
                strokeWidth="3"
                strokeLinecap="round"
                fill="none"
              />
              <circle cx="16" cy="16" r="2" fill="#FFFFFF" />
            </g>

            {/* cap — the first look. Dome on the head, brim over the eyes,
                centre seam for a stitched look. Refined for small sizes:
                a sheen across the dome and a crisp edge stroke, so the
                cap still reads as a cap at 44px instead of a dark blob,
                plus a lighter top edge on the brim. */}
            {resolvedLook === "cap" && (
              <g>
                <path
                  d="M8.5 14.5 Q8.5 2 24 2 Q39.5 2 39.5 14.5 L39.5 15.5 L8.5 15.5 Z"
                  fill="#2B2B30"
                  stroke="#17171A"
                  strokeWidth="0.6"
                  strokeOpacity="0.5"
                />
                <ellipse cx="17" cy="7" rx="7" ry="2.8" fill="#FFFFFF" opacity="0.12" transform="rotate(-14 17 7)" />
                <path d="M24 5.5 Q24 9.5 24 13.5" stroke="#FFFFFF" strokeWidth="0.9" strokeLinecap="round" fill="none" opacity="0.18" />
                <rect x="5" y="13.5" width="38" height="4.2" rx="2.1" fill="#E08158" />
                <path d="M7 14.2 H41" stroke="#F5A97F" strokeWidth="0.8" strokeLinecap="round" fill="none" opacity="0.7" />
                <circle cx="24" cy="3.5" r="1.6" fill="#F5A97F" />
              </g>
            )}

            {/* stylish hair — the second look. A swept fringe hugging the
                top of the head, sweeping down to the right with a flicked
                tip, plus one tuft flicking up off the dome. Same stroke
                language as the cap (dark fill, hairline edge, sheen,
                strand lines). The fringe's lowest point stays above the
                eyes (tops ~16), so it never covers them, and the C smile
                below is untouched. At 44px it reads as a dark swept
                fringe, not a blob or a helmet. */}
            {resolvedLook === "hair" && (
              <g>
                <path
                  d="M8.8 15.8 C8.8 6.8 15 3.2 24 3.2 C32.5 3.2 38.6 6.4 39.2 14.6 C37.8 12.6 36.2 13.4 34.6 12.4 C33.4 14.6 31 12.6 28.6 13.8 C26.4 12.4 23.4 14.4 20.8 13 C18.4 14.8 15.4 12.6 13.2 13.8 C11.4 14.8 10 14.4 8.8 15.8 Z"
                  fill="#2E211A"
                  stroke="#17110D"
                  strokeWidth="0.6"
                  strokeOpacity="0.5"
                />
                {/* flicked tuft rising off the dome to the right */}
                <path
                  d="M28.5 7.8 C31.5 3.2 35.8 1 41 2.2 C39.2 3.8 37.4 5.6 36 8.2 C33.5 7.6 30.8 7.4 28.5 7.8 Z"
                  fill="#2E211A"
                  stroke="#17110D"
                  strokeWidth="0.6"
                  strokeLinejoin="round"
                  strokeOpacity="0.5"
                />
                <ellipse cx="17.5" cy="6.8" rx="6.5" ry="2.4" fill="#FFFFFF" opacity="0.12" transform="rotate(-14 17.5 6.8)" />
                {/* two strand lines following the sweep */}
                <path d="M13 6.5 Q20 4.5 28 6" stroke="#FFFFFF" strokeWidth="0.8" strokeLinecap="round" fill="none" opacity="0.14" />
                <path d="M15 10 Q22 8.5 30 10.5" stroke="#FFFFFF" strokeWidth="0.7" strokeLinecap="round" fill="none" opacity="0.1" />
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

      {/* Credon's own reaction: a little pop bubble with its C-mark and a
          sparkle, keyed to ackKey so every send re-pops it — even a rapid
          double-send. It floats above the character while the bounce
          plays, then fades on its own; the working scene (laptop) takes
          over underneath without fighting it, and the current look stays
          on the character throughout. Pure
          SVG + CSS — no emoji character, no thumbs-up. Suppressed when
          `reaction` is false (collapsed header) so it can never float
          over message text while the user is reading. */}
      {ackKey > 0 && reaction && (
        <span
          key={ackKey}
          className="credon-avatar-react pointer-events-none absolute"
          style={{ width: "38%", height: "38%", top: "-10%", right: "-12%" }}
          aria-hidden
        >
          <svg width="100%" height="100%" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            {/* tail pointing down-left at the character (drawn first so the
                bubble circle covers its base) */}
            <path d="M7.5 17.5 L5 21.5 L10.5 19.5 Z" fill="#FFFFFF" stroke="#E08158" strokeWidth="1" strokeLinejoin="round" />
            <circle cx="12" cy="11" r="10" fill="#FFFFFF" stroke="#E08158" strokeWidth="1.4" />
            {/* mini C-swirl — Credon's own mark, same shape as the face */}
            <path d="M15.8 6.8 A 5.2 5.2 0 1 0 16.6 15.4" stroke="#E08158" strokeWidth="2.1" strokeLinecap="round" fill="none" />
            <circle cx="12" cy="11" r="1.5" fill="#E08158" />
            {/* tiny sparkle */}
            <path d="M19 5.2 L19.6 6.2 L20.6 6.8 L19.6 7.4 L19 8.4 L18.4 7.4 L17.4 6.8 L18.4 6.2 Z" fill="#F5A623" />
          </svg>
        </span>
      )}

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
        .credon-avatar-react {
          animation: credon-avatar-react-pop 1.2s ease-out both;
          filter: drop-shadow(0 1px 2px rgba(58, 30, 16, 0.25));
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
        @keyframes credon-avatar-react-pop {
          0% { opacity: 0; transform: scale(0.3) translateY(5px); }
          16% { opacity: 1; transform: scale(1.15) translateY(0); }
          28% { transform: scale(1) translateY(-1px); }
          72% { opacity: 1; transform: scale(1) translateY(-1px); }
          100% { opacity: 0; transform: scale(0.9) translateY(-4px); }
        }
      `}</style>
    </span>
  );
}
