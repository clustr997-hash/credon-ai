import type { ReactElement } from "react";

/**
 * Credon avatar registry — the single source of truth for everything
 * the avatar can look like and feel like.
 *
 * RULE: looks, reactions and animation states live HERE, as data.
 * The chat UI (workspace.tsx, avatar-panel.tsx, message.tsx,
 * landing.tsx) only READS this registry — it never hardcodes a look
 * id, a look label, a chat command or a state trigger. Adding a look,
 * a reaction or a state is one entry in this file (plus, for a look,
 * one small Art component and, for a state, one CSS class in
 * credon-avatar.tsx) — never an edit to the chat UI. See
 * AVATAR_REGISTRY.md next to this file for the schema and recipes.
 *
 * Art is drawn in the same 48-unit viewBox as credon-avatar.tsx:
 * the body spans roughly x 7.5–40.5, y 5–42; the eyes sit at
 * y ~16–22, x 15–20 and 28–33; the C-smile lives at y ~24–36.
 * A look overlay must never cover the eyes, must use shapes >= ~2
 * units (nothing that vanishes at 44px), and must be a distinct
 * silhouette + colour so it reads at phone size.
 */

export const CREDON_LOOK_IDS = [
  "cap",
  "hair",
  "headphones",
  "glasses",
  "hoodie",
  "party",
  "sleepy",
  "wizard",
  "shades",
  "chef",
] as const;

export type CredonLook = (typeof CREDON_LOOK_IDS)[number];

/** One look entry. `Art` is the SVG overlay drawn on the character;
 * `commands` are the chat phrases that select it (matched
 * case-insensitively, whole words); `confirm` is the toast shown when
 * a chat command switches to it. */
export type CredonLookDef = {
  id: CredonLook;
  label: string;
  hint: string;
  commands: string[];
  confirm: string;
  Art: () => ReactElement;
};

/* ── look art ────────────────────────────────────────────────
 * Each Art is one <g> overlay in the 48-unit viewBox. Same stroke
 * language throughout: dark fill, hairline edge, a sheen, a crisp
 * edge — so every look feels like the same character dressing up. */

function CapArt(): ReactElement {
  return (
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
  );
}

function HairArt(): ReactElement {
  return (
    <g>
      <path
        d="M8.8 15.8 C8.8 6.8 15 3.2 24 3.2 C32.5 3.2 38.6 6.4 39.2 14.6 C37.8 12.6 36.2 13.4 34.6 12.4 C33.4 14.6 31 12.6 28.6 13.8 C26.4 12.4 23.4 14.4 20.8 13 C18.4 14.8 15.4 12.6 13.2 13.8 C11.4 14.8 10 14.4 8.8 15.8 Z"
        fill="#2E211A"
        stroke="#17110D"
        strokeWidth="0.6"
        strokeOpacity="0.5"
      />
      <path
        d="M28.5 7.8 C31.5 3.2 35.8 1 41 2.2 C39.2 3.8 37.4 5.6 36 8.2 C33.5 7.6 30.8 7.4 28.5 7.8 Z"
        fill="#2E211A"
        stroke="#17110D"
        strokeWidth="0.6"
        strokeLinejoin="round"
        strokeOpacity="0.5"
      />
      <ellipse cx="17.5" cy="6.8" rx="6.5" ry="2.4" fill="#FFFFFF" opacity="0.12" transform="rotate(-14 17.5 6.8)" />
      <path d="M13 6.5 Q20 4.5 28 6" stroke="#FFFFFF" strokeWidth="0.8" strokeLinecap="round" fill="none" opacity="0.14" />
      <path d="M15 10 Q22 8.5 30 10.5" stroke="#FFFFFF" strokeWidth="0.7" strokeLinecap="round" fill="none" opacity="0.1" />
    </g>
  );
}

function HeadphonesArt(): ReactElement {
  return (
    <g>
      <path
        d="M9.5 21.5 C9.5 8.5 15 3.5 24 3.5 C33 3.5 38.5 8.5 38.5 21.5"
        stroke="#2B2B30"
        strokeWidth="3.2"
        strokeLinecap="round"
        fill="none"
      />
      <rect x="5.5" y="18" width="7" height="10.5" rx="3.5" fill="#2B2B30" stroke="#17171A" strokeWidth="0.6" strokeOpacity="0.5" />
      <rect x="35.5" y="18" width="7" height="10.5" rx="3.5" fill="#2B2B30" stroke="#17171A" strokeWidth="0.6" strokeOpacity="0.5" />
      <circle cx="9" cy="23.2" r="2.1" fill="#E08158" />
      <circle cx="39" cy="23.2" r="2.1" fill="#E08158" />
      <ellipse cx="17" cy="7" rx="6" ry="2.2" fill="#FFFFFF" opacity="0.12" transform="rotate(-14 17 7)" />
    </g>
  );
}

function GlassesArt(): ReactElement {
  return (
    <g>
      <path d="M12.5 18 L8.8 17" stroke="#2B2B30" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <path d="M35.5 18 L39.2 17" stroke="#2B2B30" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <rect x="12.3" y="15.3" width="10.6" height="8.4" rx="3.4" fill="#FFFFFF" fillOpacity="0.1" stroke="#2B2B30" strokeWidth="2.2" />
      <rect x="25.1" y="15.3" width="10.6" height="8.4" rx="3.4" fill="#FFFFFF" fillOpacity="0.1" stroke="#2B2B30" strokeWidth="2.2" />
      <path d="M22.9 18.6 Q24 17.6 25.1 18.6" stroke="#2B2B30" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <path d="M14.5 16.5 L17 22" stroke="#FFFFFF" strokeWidth="1" strokeLinecap="round" fill="none" opacity="0.45" />
      <path d="M27.3 16.5 L29.8 22" stroke="#FFFFFF" strokeWidth="1" strokeLinecap="round" fill="none" opacity="0.45" />
    </g>
  );
}

function HoodieArt(): ReactElement {
  return (
    <g>
      <path
        d="M8.5 32 C6.5 18 12 4.5 24 4.5 C36 4.5 41.5 18 39.5 32"
        stroke="#2E6E6A"
        strokeWidth="6"
        strokeLinecap="round"
        fill="none"
      />
      <path
        d="M11 30 C10 19 14.5 8.5 24 8.5"
        stroke="#FFFFFF"
        strokeWidth="1.2"
        strokeLinecap="round"
        fill="none"
        opacity="0.16"
      />
      <path d="M16.5 30.5 L15.5 38" stroke="#2E6E6A" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <path d="M31.5 30.5 L32.5 38" stroke="#2E6E6A" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <circle cx="15.4" cy="39.2" r="1.5" fill="#F5A623" />
      <circle cx="32.6" cy="39.2" r="1.5" fill="#F5A623" />
    </g>
  );
}

function PartyArt(): ReactElement {
  return (
    <g>
      <path
        d="M16.5 11.5 L23.5 1 L30 12.5 Z"
        fill="#E85D75"
        stroke="#B23A52"
        strokeWidth="0.6"
        strokeLinejoin="round"
        strokeOpacity="0.5"
      />
      <path d="M19.2 8.2 L27.2 8.9" stroke="#FFFFFF" strokeWidth="1.6" strokeLinecap="round" fill="none" opacity="0.85" />
      <circle cx="23.5" cy="1.8" r="2.1" fill="#FFFFFF" stroke="#E08158" strokeWidth="0.6" />
      <ellipse cx="23.5" cy="12.3" rx="7.5" ry="2.1" fill="#E85D75" stroke="#B23A52" strokeWidth="0.6" strokeOpacity="0.5" transform="rotate(-8 23.5 12.3)" />
      <circle cx="38" cy="5.5" r="1.2" fill="#7FB069" />
      <circle cx="42" cy="10" r="1.2" fill="#5B8DEF" />
      <circle cx="35.5" cy="2.5" r="1" fill="#F5A623" />
      <path d="M40.5 2 L41 3.2 L42.2 3.7 L41 4.2 L40.5 5.4 L40 4.2 L38.8 3.7 L40 3.2 Z" fill="#FFD166" />
    </g>
  );
}

function SleepyArt(): ReactElement {
  return (
    <g>
      <path
        d="M8.5 14.5 Q8.5 2.5 24 2.5 Q36 2.5 38.5 10 L39.5 15.5 L8.5 15.5 Z"
        fill="#5B8DEF"
        stroke="#3D63A8"
        strokeWidth="0.6"
        strokeOpacity="0.5"
      />
      <path
        d="M34 5.5 C38 4.5 42 7 43 11 C41.5 10 40 9.5 38.5 10 C37 8 35.5 6.5 34 5.5 Z"
        fill="#5B8DEF"
        stroke="#3D63A8"
        strokeWidth="0.6"
        strokeLinejoin="round"
        strokeOpacity="0.5"
      />
      <circle cx="43" cy="12.5" r="2.2" fill="#FFFFFF" stroke="#E08158" strokeWidth="0.6" />
      <ellipse cx="17" cy="7" rx="6.5" ry="2.4" fill="#FFFFFF" opacity="0.14" transform="rotate(-14 17 7)" />
      <path d="M4.5 3.5 L8 3.5 L4.5 7.5 L8 7.5" stroke="#5B8DEF" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" fill="none" />
    </g>
  );
}

function WizardArt(): ReactElement {
  return (
    <g>
      <path
        d="M13 13.5 C15 6.5 19 2 25 1.2 C29 0.8 31.5 2 33 4.5 C31 4 29.5 4.2 28 5.5 C30 8 31.5 10.5 32.5 13.5 Z"
        fill="#6D4C9E"
        stroke="#4A2F73"
        strokeWidth="0.6"
        strokeLinejoin="round"
        strokeOpacity="0.5"
      />
      <path d="M15.8 10.2 Q23.5 8.2 31 10.8" stroke="#F5A623" strokeWidth="1.6" strokeLinecap="round" fill="none" />
      <ellipse cx="24" cy="13.5" rx="14.5" ry="3.2" fill="#6D4C9E" stroke="#4A2F73" strokeWidth="0.6" strokeOpacity="0.5" />
      <path d="M20 5.5 L20.5 6.9 L21.9 7.4 L20.5 7.9 L20 9.3 L19.5 7.9 L18.1 7.4 L19.5 6.9 Z" fill="#FFD166" />
      <path d="M27.5 6.5 L27.9 7.6 L29 8 L27.9 8.4 L27.5 9.5 L27.1 8.4 L26 8 L27.1 7.6 Z" fill="#FFD166" />
    </g>
  );
}

function ShadesArt(): ReactElement {
  return (
    <g>
      <path d="M12.5 18 L8.8 17" stroke="#17171A" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <path d="M35.5 18 L39.2 17" stroke="#17171A" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <rect x="12.3" y="15.3" width="10.6" height="8.4" rx="3.4" fill="#17171A" />
      <rect x="25.1" y="15.3" width="10.6" height="8.4" rx="3.4" fill="#17171A" />
      <path d="M22.9 18.6 Q24 17.6 25.1 18.6" stroke="#17171A" strokeWidth="1.8" strokeLinecap="round" fill="none" />
      <path d="M14.5 16.5 L17 22" stroke="#FFFFFF" strokeWidth="1" strokeLinecap="round" fill="none" opacity="0.5" />
      <path d="M27.3 16.5 L29.8 22" stroke="#FFFFFF" strokeWidth="1" strokeLinecap="round" fill="none" opacity="0.5" />
    </g>
  );
}

function ChefArt(): ReactElement {
  return (
    <g>
      <circle cx="15.5" cy="7.5" r="5" fill="#FFFFFF" stroke="#C9C9C9" strokeWidth="0.6" />
      <circle cx="24" cy="6" r="5.5" fill="#FFFFFF" stroke="#C9C9C9" strokeWidth="0.6" />
      <circle cx="32.5" cy="7.5" r="5" fill="#FFFFFF" stroke="#C9C9C9" strokeWidth="0.6" />
      <rect x="10.5" y="11" width="27" height="5" rx="2.5" fill="#FFFFFF" stroke="#C9C9C9" strokeWidth="0.6" />
      <path d="M14 13.5 H34" stroke="#D8D8D8" strokeWidth="0.8" strokeLinecap="round" fill="none" opacity="0.8" />
    </g>
  );
}

/* ── the look table ────────────────────────────────────────────
 * Order is picker order. "<label> look" works for every look
 * automatically (see matchLookCommand); `commands` adds the natural
 * phrasings ("wear X", "put on your X", …). */

export const CREDON_LOOKS: CredonLookDef[] = [
  { id: "cap", label: "Cap", hint: "Credon's classic cap", commands: ["wear the cap", "wear a cap", "wear cap"], confirm: "Cap look — done.", Art: CapArt },
  { id: "hair", label: "Stylish hair", hint: "Swept fringe, flicked tuft", commands: ["wear stylish hair", "stylish hair", "change your hair", "change the hair"], confirm: "Stylish hair — looking sharp.", Art: HairArt },
  { id: "headphones", label: "Headphones", hint: "Deep-focus mode", commands: ["wear headphones", "wear the headphones", "put on your headphones", "put on headphones"], confirm: "Headphones on — deep-focus mode.", Art: HeadphonesArt },
  { id: "glasses", label: "Glasses", hint: "Sharp-eyed reader", commands: ["wear glasses", "wear the glasses", "put on your glasses", "put on glasses"], confirm: "Glasses on — sharp-eyed reader.", Art: GlassesArt },
  { id: "hoodie", label: "Hoodie", hint: "Cosy teal hood", commands: ["wear the hoodie", "wear a hoodie", "wear hoodie", "put on your hoodie", "put on the hoodie"], confirm: "Hoodie on — cosy mode.", Art: HoodieArt },
  { id: "party", label: "Party", hint: "Party hat and confetti", commands: ["wear the party hat", "wear a party hat", "celebration look"], confirm: "Party look — confetti ready.", Art: PartyArt },
  { id: "sleepy", label: "Sleepy", hint: "Nightcap, lights out", commands: ["wear the nightcap", "wear a nightcap", "sleep look", "go to sleep"], confirm: "Sleepy look — lights out.", Art: SleepyArt },
  { id: "wizard", label: "Wizard", hint: "Pointed hat, big ideas", commands: ["wear the wizard hat", "wear a wizard hat", "be a wizard"], confirm: "Wizard look — big ideas incoming.", Art: WizardArt },
  { id: "shades", label: "Shades", hint: "Cool black sunglasses", commands: ["wear shades", "wear the shades", "wear sunglasses", "wear the sunglasses", "sunglasses look"], confirm: "Shades on — cool mode.", Art: ShadesArt },
  { id: "chef", label: "Chef", hint: "Tall white chef hat", commands: ["wear the chef hat", "wear a chef hat", "be a chef"], confirm: "Chef look — cooking something up.", Art: ChefArt },
];

export function isCredonLook(v: unknown): v is CredonLook {
  return typeof v === "string" && (CREDON_LOOK_IDS as readonly string[]).includes(v);
}

function phraseRe(phrase: string): RegExp {
  const esc = phrase
    .replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
    .replace(/\s+/g, "\\s+");
  return new RegExp(`\\b${esc}\\b`, "i");
}

/** Match a chat message against the registry's look commands.
 * "<label> look" works for every look automatically, e.g. "wizard
 * look", "shades look". Returns the look id, or null. The workspace
 * calls this — it never hardcodes a look name. */
export function matchLookCommand(text: string): CredonLook | null {
  const lower = text.toLowerCase();
  for (const look of CREDON_LOOKS) {
    if (phraseRe(`${look.label} look`).test(lower)) return look.id;
    for (const cmd of look.commands) {
      if (phraseRe(cmd).test(lower)) return look.id;
    }
  }
  return null;
}

/* ── states & reactions ────────────────────────────────────────
 * A state is how the avatar FEELS / what it is DOING right now.
 * Every state is a REAL animation (CSS class in credon-avatar.tsx),
 * never a static image swap: the eyes, the body motion and the
 * extras (thought bubble, Zzz, sparkles, sweat drop, brows) all
 * animate. `triggers` is the human-readable rule for when the state
 * shows — resolveAvatarState() below is the code version of it, and
 * the workspace is the only place that calls it. */

export type CredonEyeVariant =
  | "open" // normal eyes, looking ahead
  | "up" // looking up, thinking
  | "down" // looking down at the laptop, working
  | "closed" // ∪ closed eyes, sleeping (also the sleepy look)
  | "happy" // ∩ happy arcs, celebrating / ack
  | "sideways" // glance to the side, confused
  | "downcast"; // looking down, sorry

export type CredonStateExtra =
  | "thought-bubble" // three pulsing dots, thinking
  | "writing-page" // little page whose lines draw in, writing
  | "zzz" // floating Z, sleeping
  | "sparkles" // twinkling stars, celebrating
  | "sweat-drop" // sorry
  | "brows-confused" // one brow raised, confused
  | "brows-sorry"; // brows slanting down-inward, sorry

export type CredonState =
  | "idle"
  | "thinking"
  | "writing"
  | "working"
  | "sleeping"
  | "celebrating"
  | "confused"
  | "sorry"
  | "happy";

export type CredonStateDef = {
  id: CredonState;
  label: string;
  eyes: CredonEyeVariant;
  extras: CredonStateExtra[];
  /** CSS class on the avatar wrapper (credon-avatar.tsx) — this is
   * what makes the state a real animation. */
  bodyClass: string;
  /** When this state shows, in plain words. */
  triggers: string;
};

export const CREDON_STATES: Record<CredonState, CredonStateDef> = {
  idle: {
    id: "idle",
    label: "Idle",
    eyes: "open",
    extras: [],
    bodyClass: "credon-avatar-idle",
    triggers: "Not streaming, online, no transient mood — the Ready state. Gentle bob + blink.",
  },
  thinking: {
    id: "thinking",
    label: "Thinking",
    eyes: "up",
    extras: ["thought-bubble"],
    bodyClass: "credon-avatar-thinking",
    triggers: "Streaming and the backend stage is 'thinking' (reasoning). Slow sway + pulsing thought bubble.",
  },
  writing: {
    id: "writing",
    label: "Writing",
    eyes: "down",
    extras: ["writing-page"],
    bodyClass: "credon-avatar-writing",
    triggers: "Streaming and the backend stage is 'generating' or 'composing' (writing the answer out). Types at the laptop in a faster, eager rhythm, eyes on the screen, with a little page beside it whose lines draw in one by one.",
  },
  working: {
    id: "working",
    label: "Working",
    eyes: "down",
    extras: [],
    bodyClass: "credon-avatar-working",
    triggers: "Streaming in any other stage (planning, searching, evaluating) or an Agent job running. Sits at a laptop, typing — arms bob, keys flash, eyes on the screen.",
  },
  sleeping: {
    id: "sleeping",
    label: "Sleeping",
    eyes: "closed",
    extras: ["zzz"],
    bodyClass: "credon-avatar-sleeping",
    triggers: "The net is off (navigator.onLine is false) and nothing is streaming. Slow breathing + a Z floating up.",
  },
  celebrating: {
    id: "celebrating",
    label: "Celebrating",
    eyes: "happy",
    extras: ["sparkles"],
    bodyClass: "credon-avatar-celebrating",
    triggers: "A job completes successfully (answer received, no error). Shows ~2.5s: happy eyes, little hops, twinkling stars.",
  },
  confused: {
    id: "confused",
    label: "Confused",
    eyes: "sideways",
    extras: ["brows-confused"],
    bodyClass: "credon-avatar-confused",
    triggers: "A chat or Agent run fails with an error. Shows ~2.5s: sideways glance, one brow raised, head tilt.",
  },
  sorry: {
    id: "sorry",
    label: "Sorry",
    eyes: "downcast",
    extras: ["sweat-drop", "brows-sorry"],
    bodyClass: "credon-avatar-sorry",
    triggers: "Credon can't do something: an attached file is unreadable, or the engine is offline and only the waking-up message can be shown. Shows ~2.5s: downcast eyes, sad brows, sweat drop.",
  },
  happy: {
    id: "happy",
    label: "Happy",
    eyes: "happy",
    extras: [],
    bodyClass: "credon-avatar-happy",
    triggers: "Acknowledgement — the moment a message is sent (the ack bounce + happy eyes for ~1.2s). Also usable as a transient happy flash.",
  },
};

/** The one place that decides what the avatar is doing right now.
 * Priority: a transient mood (celebrating / confused / sorry /
 * happy, flashed for ~2.5s by the workspace) wins; then streaming
 * (thinking stage → thinking, generating/composing stages →
 * writing, any other stage → working); then offline → sleeping;
 * otherwise idle. */
export function resolveAvatarState(input: {
  streaming: boolean;
  stage: string | null;
  online: boolean;
  mood: CredonState | null;
}): CredonState {
  if (input.mood) return input.mood;
  if (input.streaming) {
    if (input.stage === "thinking") return "thinking";
    if (input.stage === "generating" || input.stage === "composing") return "writing";
    return "working";
  }
  if (!input.online) return "sleeping";
  return "idle";
}
