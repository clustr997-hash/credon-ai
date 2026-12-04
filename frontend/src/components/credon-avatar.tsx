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
 * TEN LOOKS, NINE STATES — all defined as DATA in
 * credon-avatar-registry.tsx (see AVATAR_REGISTRY.md). This file
 * renders whatever the registry says: it never hardcodes a look or a
 * state. Looks: cap, stylish hair, headphones, glasses, hoodie,
 * party, sleepy, wizard, shades, chef — each a distinct silhouette
 * with its own colour, switched from the Activity panel or by chat
 * ("wear the cap" / "wizard look" / …). The picker shows ONE avatar
 * at a time (one large preview + labelled switch buttons) — never a
 * row of avatar thumbnails; the 4-avatar row must never come back.
 * States (reactions): idle, thinking, writing, working, sleeping,
 * celebrating, confused, sorry, happy — each a REAL animation (CSS
 * class + animated eyes/extras), triggered by what Credon is doing:
 * thinking while the model reasons, writing while it types the
 * answer out (faster typing + a page whose lines draw in),
 * working at a laptop while a job runs, sleeping when the net is
 * off, celebrating when a job completes, confused on failure,
 * sorry when it can't do something.
 * Pass `state` (resolved by the workspace via the registry's
 * resolveAvatarState); `working`/`thinking` are kept as deprecated
 * aliases that map to the working/thinking states.
 *
 * Pure layered SVG + CSS, no image files, no new dependencies, so it
 * loads instantly on a phone and stays crisp at every size (26px message
 * avatar, 30px header, 56px panel, 68px empty state).
 *
 * Behaviours:
 * - Persistent animated presence: gentle idle bob + the eyes blink.
 * - Working scene instead of a spinner: while working, Credon lifts a
 *   touch and sits at a little laptop, typing — its little arms bob on
 *   the keyboard and the keys flash — and its eyes drop to look down
 *   at the screen, so the working state reads even at 26px. The whole
 *   avatar pulses gently while a job runs and returns to the calm idle
 *   bob (and the "Ready" status) the moment streaming stops.
 *   Writing is the same laptop scene at a faster, eager rhythm
 *   (keys/arms/eyes ~0.55s instead of 0.9s, a slight forward lean)
 *   plus a little page floating top-right whose three lines draw in
 *   one by one — so writing an answer reads differently from
 *   running an agent job even at 44px.
 * - 3D depth: the body is layered — a warm ambient halo behind the
 *   figure, a darker offset layer, a multi-stop radial gradient, a
 *   deep inner base shade, a glossy highlight with a specular dot,
 *   a strong rim light down the right edge plus a faint one on the
 *   left, and lit feet — so it reads as a round tactile toy, not a
 *   flat sticker. Thinking adds a subtle 3D tilt (a few degrees of
 *   rotateY rocking side to side) on top of the sway.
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
 *   idle bob/blink, the working scene, and the status line. The chip
 *   also takes `state` — the workspace passes its resolved avatarState,
 *   so the same chip that acks a send then shows thinking/working while
 *   the run streams and celebrates (or looks confused/sorry) on the
 *   outcome, instead of sitting as a static image. The chip renders on
 *   the latest user message only (message.tsx `isLatestUser`), so the
 *   reaction is there after a reload too, and never a row of avatars.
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
 *   <CredonAvatar size={44} state={avatarState} />          — header / panel, live (state from
 *                                                              resolveAvatarState in the registry)
 *   <CredonAvatar size={44} state="sleeping" />             — asleep, net off
 *   <CredonAvatar size={26} state={avatarState} ackKey={ackKey} /> — reaction chip on the latest
 *     user message: mirrors the workspace's resolved state, so it reacts
 *     with the run (thinking / working / celebrating / confused / sorry /
 *     sleeping); ackKey only drives the ~1.2s ack bounce/bubble on a send.
 */

import { CREDON_LOOKS, CREDON_STATES, isCredonLook } from "./credon-avatar-registry";
import type { CredonLook, CredonState } from "./credon-avatar-registry";

/** Looks and states live in the registry — this file re-exports them
 * so existing import sites keep working. New code should import from
 * credon-avatar-registry directly. */
export { CREDON_LOOKS, isCredonLook };
export type { CredonLook, CredonState };

const LOOK_KEY = "credon-avatar-look";
export const LOOK_CHANGED_EVENT = "credon-look-changed";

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
 * reads as "Writing your answer…", never a generic "working". The
 * "working" stage is the agent run's: a step is executing (research /
 * browse / reason / code), so the label is "Working…", never the
 * answer-writing label. "Ready" is returned ONLY when nothing is
 * streaming — the workspace must also have no pre-run work
 * (reading a file/page) and no agent turn paused on the user before
 * it lets this read "Ready"; this function just maps its inputs. When
 * the net is off and nothing is streaming, Credon is asleep — the
 * status says so instead of "Ready". */
export function credonStatusText(stage: string | null, streaming: boolean, online = true): string {
  if (!streaming && !online) return "Sleeping — net is off";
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
    case "working":
      return "Working…";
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
  state,
  look,
  ackKey = 0,
  reaction = true,
  className = "",
}: {
  size?: number;
  /** @deprecated use `state="thinking"` — kept so existing call sites keep working. */
  thinking?: boolean;
  /** @deprecated use `state="working"` — kept so existing call sites keep working. */
  working?: boolean;
  /** What Credon is doing/feeling right now (registry state). Wins
   * over `working`/`thinking` when given. When omitted, the avatar
   * is idle unless `working`/`thinking` is set. */
  state?: CredonState;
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
   * from ackKey so a first render with ackKey > 0 already smiles.
   * The ackKey change is picked up during render (the documented
   * "adjust state when props change" pattern) — never by calling
   * setState synchronously inside an effect; the effect only owns
   * the 1.2s switch-off timer. */
  const [happy, setHappy] = useState(() => ackKey > 0);
  const [prevAckKey, setPrevAckKey] = useState(ackKey);
  if (prevAckKey !== ackKey) {
    setPrevAckKey(ackKey);
    if (ackKey > 0) setHappy(true);
  }

  useEffect(() => {
    if (!happy) return;
    const t = setTimeout(() => setHappy(false), 1200);
    return () => clearTimeout(t);
  }, [happy]);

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

  /* The state comes from the registry: `state` wins, the deprecated
   * `working`/`thinking` props map to their states, otherwise idle.
   * The state def drives the wrapper animation class, the eye
   * variant and the extras — this component never hardcodes what a
   * state looks like beyond the CSS classes the registry names. */
  const resolvedState: CredonState = state ?? (working ? "working" : thinking ? "thinking" : "idle");
  const stateDef = CREDON_STATES[resolvedState];
  /* The laptop scene serves both typing states: working (agent job,
   * steady rhythm) and writing (answer being typed out, faster
   * rhythm + the page extra). The CSS class is what differs. */
  const isTyping = resolvedState === "working" || resolvedState === "writing";
  const resolvedLook = look ?? storedLook;
  const LookArt = CREDON_LOOKS.find((l) => l.id === resolvedLook)?.Art;

  /* Eyes: the ack's happy arcs win for ~1.2s after a send; otherwise
   * the state's eye variant — except the sleepy look, whose closed
   * eyes stay closed in every state except happy/celebrating. */
  const eyeVariant =
    happy || stateDef.eyes === "happy"
      ? "happy"
      : resolvedLook === "sleepy"
        ? "closed"
        : stateDef.eyes;
  const eyeShift =
    eyeVariant === "up"
      ? "translate(0 -1.2)"
      : eyeVariant === "down"
        ? "translate(0 1.3)"
        : eyeVariant === "sideways"
          ? "translate(1.6 0.6)"
          : eyeVariant === "downcast"
            ? "translate(0 1.6)"
            : undefined;

  return (
    <span
      className={`relative inline-flex shrink-0 items-center justify-center ${stateDef.bodyClass} ${className}`}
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
              <stop offset="0.68" stopColor="#E88A5C" />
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
          <g transform={isTyping ? "translate(0 -2.5)" : undefined}>
            {/* warm ambient halo behind the figure: a faint glow that
                lifts it off the surface background and sells the
                roundness before any edge is drawn */}
            <ellipse cx="24" cy="24" rx="19" ry="20" fill="#E08158" opacity="0.14" />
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
                opacity="0.55"
              />
              {/* faint second rim light on the left — a quiet wrap-around
                  bounce so the left edge doesn't go dead flat */}
              <path
                d="M9.8 13 C8.6 16.5 8.2 19.5 8.5 23"
                stroke="#FFD9B8"
                strokeWidth="1.2"
                strokeLinecap="round"
                fill="none"
                opacity="0.2"
              />
            </g>

            {/* little feet peeking out at the base, each with a tiny
                top highlight so they read as rounded, not flat tabs */}
            <rect x="13.5" y="40.3" width="7" height="4.2" rx="2.1" fill="#C9663D" />
            <rect x="27.5" y="40.3" width="7" height="4.2" rx="2.1" fill="#C9663D" />
            <ellipse cx="17" cy="41.2" rx="2.2" ry="0.8" fill="#FFD9B8" opacity="0.3" />
            <ellipse cx="31" cy="41.2" rx="2.2" ry="0.8" fill="#FFD9B8" opacity="0.3" />

            {/* blush cheeks — warmer and a touch bigger */}
            <circle cx="12.9" cy="27.8" r="2.7" fill="#FF7A5C" opacity="0.5" />
            <circle cx="35.1" cy="27.8" r="2.7" fill="#FF7A5C" opacity="0.5" />

            {/* eyes — bigger, with brighter glints and a tiny sparkle.
                The variant comes from the active state (registry):
                happy ∩ arcs for the ack / celebrating, ∪ closed eyes
                for sleeping and the sleepy look, and open eyes shifted
                by the variant — up when thinking, down at the laptop
                when working, sideways when confused, downcast when
                sorry — so the working/thinking expressions read even
                at 26px, where the laptop itself is small. The blink
                animation only runs on the open eyes in the idle state. */}
            {eyeVariant === "happy" ? (
              <g>
                <path d="M15.2 20.4 Q17.6 17.1 20 20.4" stroke="#2B2320" strokeWidth="2.1" strokeLinecap="round" fill="none" />
                <path d="M28 20.4 Q30.4 17.1 32.8 20.4" stroke="#2B2320" strokeWidth="2.1" strokeLinecap="round" fill="none" />
              </g>
            ) : eyeVariant === "closed" ? (
              <g>
                <path d="M15.2 19.2 Q17.6 21.8 20 19.2" stroke="#2B2320" strokeWidth="2.1" strokeLinecap="round" fill="none" />
                <path d="M28 19.2 Q30.4 21.8 32.8 19.2" stroke="#2B2320" strokeWidth="2.1" strokeLinecap="round" fill="none" />
              </g>
            ) : (
              <g transform={eyeShift}>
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
              </g>
            )}

            {/* brows — state extras from the registry. Confused: one
                brow raised, the other flat. Sorry: both brows slanting
                down toward the centre. Only ever drawn over open eyes. */}
            {stateDef.extras.includes("brows-confused") && eyeVariant !== "happy" && eyeVariant !== "closed" && (
              <g stroke="#2B2320" strokeWidth="1.6" strokeLinecap="round" fill="none">
                <path d="M14.5 13.2 Q17.6 11.6 20.5 13" />
                <path d="M27.5 14.6 Q30.4 14.2 32.8 14.6" />
              </g>
            )}
            {stateDef.extras.includes("brows-sorry") && eyeVariant !== "happy" && eyeVariant !== "closed" && (
              <g stroke="#2B2320" strokeWidth="1.6" strokeLinecap="round" fill="none">
                <path d="M14.5 12.5 L20 14.5" />
                <path d="M33.5 12.5 L28 14.5" />
              </g>
            )}

            {/* sweat drop — the sorry extra. A blue teardrop at the
                top-right of the head, bobbing gently. */}
            {stateDef.extras.includes("sweat-drop") && (
              <path
                className="credon-avatar-sweat"
                d="M41 3.5 C43.2 6.8 43.8 9 41 10.8 C38.2 9 38.8 6.8 41 3.5 Z"
                fill="#7FB8E8"
              />
            )}

            {/* sparkles — the celebrating extra. Two gold stars that
                twinkle while the avatar hops. */}
            {stateDef.extras.includes("sparkles") && (
              <g fill="#FFD166">
                <path className="credon-avatar-sparkle" d="M7 6.5 L7.6 8.2 L9.3 8.8 L7.6 9.4 L7 11.1 L6.4 9.4 L4.7 8.8 L6.4 8.2 Z" />
                <path className="credon-avatar-sparkle credon-avatar-sparkle-2" d="M41 9 L41.5 10.4 L42.9 10.9 L41.5 11.4 L41 12.8 L40.5 11.4 L39.1 10.9 L40.5 10.4 Z" />
              </g>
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

            {/* the look overlay — one <g> from the registry (see
                credon-avatar-registry.tsx). Adding a look is one
                registry entry; this file never changes for a new look. */}
            {LookArt && <LookArt />}
          </g>

          {/* typing scene: little laptop in front, Credon typing.
              Shared by working (agent job, steady rhythm) and writing
              (answer being typed, faster rhythm — the CSS class on the
              wrapper picks the tempo). */}
          {isTyping && (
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

      {/* Writing: a little page with three lines that draw in one
          by one, floating top-right like the thought bubble — same
          overlay pattern, no backdrop-filter anywhere near it. */}
      {stateDef.extras.includes("writing-page") && (
        <span
          className="credon-avatar-writing-page pointer-events-none absolute"
          style={{ width: "42%", height: "42%", top: "-14%", right: "-14%" }}
          aria-hidden
        >
          <svg width="100%" height="100%" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M6 3.5 H15 L18.5 7 V20.5 H6 Z" fill="#FFFFFF" stroke="#E08158" strokeWidth="1.2" strokeLinejoin="round" />
            <path d="M15 3.5 V7 H18.5" fill="#FFE9DC" stroke="#E08158" strokeWidth="1" strokeLinejoin="round" />
            <rect className="credon-avatar-write-line" x="8.5" y="10" width="7.5" height="1.6" rx="0.8" fill="#E08158" />
            <rect className="credon-avatar-write-line credon-avatar-write-line-2" x="8.5" y="13.4" width="7.5" height="1.6" rx="0.8" fill="#E08158" />
            <rect className="credon-avatar-write-line credon-avatar-write-line-3" x="8.5" y="16.8" width="4.5" height="1.6" rx="0.8" fill="#E08158" />
          </svg>
        </span>
      )}

      {/* Thinking: a thought bubble with three pulsing dots, floating
          top-right like the reaction bubble — same overlay pattern, no
          backdrop-filter anywhere near it. */}
      {stateDef.extras.includes("thought-bubble") && (
        <span
          className="credon-avatar-thought pointer-events-none absolute"
          style={{ width: "42%", height: "42%", top: "-14%", right: "-14%" }}
          aria-hidden
        >
          <svg width="100%" height="100%" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <circle cx="12" cy="10.5" r="9.5" fill="#FFFFFF" stroke="#E08158" strokeWidth="1.2" />
            <circle cx="8.5" cy="10.5" r="1.6" fill="#E08158" className="credon-avatar-thought-dot" />
            <circle cx="12" cy="10.5" r="1.6" fill="#E08158" className="credon-avatar-thought-dot credon-avatar-thought-dot-2" />
            <circle cx="15.5" cy="10.5" r="1.6" fill="#E08158" className="credon-avatar-thought-dot credon-avatar-thought-dot-3" />
            <circle cx="7" cy="19" r="1.6" fill="#FFFFFF" stroke="#E08158" strokeWidth="0.8" />
            <circle cx="4.5" cy="21.5" r="1.1" fill="#FFFFFF" stroke="#E08158" strokeWidth="0.8" />
          </svg>
        </span>
      )}

      {/* Sleeping: a Z that floats up and fades, looping while the net
          is off. Two Zs in one bubble for depth. */}
      {stateDef.extras.includes("zzz") && (
        <span
          className="credon-avatar-zzz pointer-events-none absolute"
          style={{ width: "32%", height: "32%", top: "-14%", right: "-8%" }}
          aria-hidden
        >
          <svg width="100%" height="100%" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M4 6 L14 6 L6 13 L14 13" stroke="#5B8DEF" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" fill="none" />
            <path d="M13 15 L19 15 L14 20 L19 20" stroke="#5B8DEF" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" fill="none" opacity="0.7" />
          </svg>
        </span>
      )}

      <style jsx>{`
        .credon-avatar-idle {
          animation: credon-avatar-idle-bob 3.2s ease-in-out infinite;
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
        /* ── states: one class per registry state (bodyClass). Every
           state is a real animation, never a static swap. ── */
        .credon-avatar-thinking {
          animation: credon-avatar-think-sway 3s ease-in-out infinite;
        }
        .credon-avatar-thought {
          filter: drop-shadow(0 1px 2px rgba(58, 30, 16, 0.2));
        }
        .credon-avatar-thought-dot {
          animation: credon-avatar-thought-pulse 1.2s ease-in-out infinite;
        }
        .credon-avatar-thought-dot-2 {
          animation-delay: 0.2s;
        }
        .credon-avatar-thought-dot-3 {
          animation-delay: 0.4s;
        }
        /* Writing: same laptop scene as working, but a faster, eager
           tempo (keys/arms/eyes ~0.55s instead of 0.9s) plus a slight
           forward lean — so typing an answer reads differently from
           running an agent job. The page's lines draw in one by one. */
        .credon-avatar-writing {
          animation: credon-avatar-write-lean 0.9s ease-in-out infinite;
        }
        .credon-avatar-writing .credon-avatar-eye {
          transform-box: fill-box;
          transform-origin: center;
          animation: credon-avatar-bob 0.55s ease-in-out infinite;
        }
        .credon-avatar-writing .credon-avatar-eye-2 {
          animation-delay: 0.1s;
        }
        .credon-avatar-writing .credon-avatar-key {
          animation: credon-avatar-key-press 0.55s ease-in-out infinite;
        }
        .credon-avatar-writing .credon-avatar-key-2 {
          animation-delay: 0.1s;
        }
        .credon-avatar-writing .credon-avatar-key-3 {
          animation-delay: 0.2s;
        }
        .credon-avatar-writing .credon-avatar-arm {
          transform-box: fill-box;
          transform-origin: center;
          animation: credon-avatar-arm-type 0.55s ease-in-out infinite;
        }
        .credon-avatar-writing .credon-avatar-arm-2 {
          animation-delay: 0.28s;
        }
        .credon-avatar-writing-page {
          filter: drop-shadow(0 1px 2px rgba(58, 30, 16, 0.2));
        }
        .credon-avatar-write-line {
          transform-box: fill-box;
          transform-origin: left center;
          animation: credon-avatar-write-line 1.5s ease-in-out infinite;
        }
        .credon-avatar-write-line-2 {
          animation-delay: 0.25s;
        }
        .credon-avatar-write-line-3 {
          animation-delay: 0.5s;
        }
        .credon-avatar-sleeping {
          animation: credon-avatar-breathe 3.2s ease-in-out infinite;
        }
        .credon-avatar-zzz {
          animation: credon-avatar-zzz-float 2.4s ease-out infinite;
        }
        .credon-avatar-celebrating {
          animation: credon-avatar-celebrate-hop 0.7s ease infinite;
        }
        .credon-avatar-celebrating .credon-avatar-sparkle {
          transform-box: fill-box;
          transform-origin: center;
          animation: credon-avatar-sparkle-twinkle 0.9s ease-in-out infinite;
        }
        .credon-avatar-celebrating .credon-avatar-sparkle-2 {
          animation-delay: 0.45s;
        }
        .credon-avatar-confused {
          animation: credon-avatar-confused-tilt 2.2s ease-in-out infinite;
        }
        .credon-avatar-sorry {
          animation: credon-avatar-sorry-bow 2.4s ease-in-out infinite;
        }
        .credon-avatar-sorry .credon-avatar-sweat {
          transform-box: fill-box;
          transform-origin: center;
          animation: credon-avatar-sweat-bob 1.6s ease-in-out infinite;
        }
        .credon-avatar-happy {
          animation: credon-avatar-happy-bob 1s ease-in-out infinite;
        }
        @keyframes credon-avatar-think-sway {
          0%, 100% { transform: perspective(220px) rotateY(-4deg) rotate(-2deg) translateY(0); }
          50% { transform: perspective(220px) rotateY(4deg) rotate(2deg) translateY(-1px); }
        }
        @keyframes credon-avatar-write-lean {
          0%, 100% { transform: translateY(0) rotate(0deg); }
          50% { transform: translateY(-1px) rotate(1deg); }
        }
        @keyframes credon-avatar-write-line {
          0%, 20% { opacity: 0.25; transform: scaleX(0.3); }
          55%, 100% { opacity: 1; transform: scaleX(1); }
        }
        @keyframes credon-avatar-thought-pulse {
          0%, 100% { opacity: 0.35; }
          50% { opacity: 1; }
        }
        @keyframes credon-avatar-breathe {
          0%, 100% { transform: scale(1); }
          50% { transform: scale(1.025); }
        }
        @keyframes credon-avatar-zzz-float {
          0% { opacity: 0; transform: translateY(4px); }
          25% { opacity: 1; }
          100% { opacity: 0; transform: translateY(-6px); }
        }
        @keyframes credon-avatar-celebrate-hop {
          0%, 100% { transform: translateY(0); }
          40% { transform: translateY(-4px); }
          60% { transform: translateY(0); }
        }
        @keyframes credon-avatar-sparkle-twinkle {
          0%, 100% { opacity: 0.3; transform: scale(0.8) rotate(0deg); }
          50% { opacity: 1; transform: scale(1.15) rotate(20deg); }
        }
        @keyframes credon-avatar-confused-tilt {
          0%, 100% { transform: rotate(-1.5deg); }
          50% { transform: rotate(1.5deg); }
        }
        @keyframes credon-avatar-sorry-bow {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(1px); }
        }
        @keyframes credon-avatar-sweat-bob {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(1.2px); }
        }
        @keyframes credon-avatar-happy-bob {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-2px); }
        }
        @keyframes credon-avatar-idle-bob {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-2.5px); }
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
