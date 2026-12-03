# Credon Avatar Registry

One file — `credon-avatar-registry.tsx`, next to this doc — is the
single source of truth for everything the avatar can look like and
feel like. The chat UI (`workspace.tsx`, `avatar-panel.tsx`,
`message.tsx`, `landing.tsx`) only **reads** the registry; it never
hardcodes a look id, a look label, a chat command, or a state
trigger. If you add or change a look, a reaction, or a state, you
edit the registry (and, for a new look/state, one small piece of art
or CSS named below) — never the chat UI.

## What's in the registry

### Looks — `CREDON_LOOKS`

Ten looks today: Cap, Stylish hair, Headphones, Glasses, Hoodie,
Party, Sleepy, Wizard, Shades, Chef. One entry per look:

```ts
{
  id: "wizard",                    // stable id, stored in localStorage
  label: "Wizard",                 // picker button + "<label> look" command
  hint: "Pointed hat, big ideas",  // picker subtitle for this look
  commands: ["wear the wizard hat", "be a wizard"],  // chat phrases
  confirm: "Wizard look — big ideas incoming.",       // toast on switch
  Art: WizardArt,                  // the SVG overlay (same file, below)
}
```

`"<label> look"` works for every look automatically (e.g. "wizard
look", "shades look") — no need to list it in `commands`.
`matchLookCommand(text)` is the matcher the workspace calls; it
tests each entry's label + commands case-insensitively, whole words.

**Art rules** (the 48-unit viewBox in `credon-avatar.tsx`): the
body spans roughly x 7.5–40.5, y 5–42; eyes sit at y ~16–22,
x 15–20 and 28–33; the C-smile lives at y ~24–36. A look overlay
must never cover the eyes, must use shapes ≥ ~2 units (nothing that
vanishes at 44px), and must be a distinct silhouette + colour so it
reads at phone size. Verify new art at 44px and 192px (see below).

`isCredonLook(v)` is the guard used when loading a saved look — an
old/retired id falls back to the cap, so saved looks never break.

### States & reactions — `CREDON_STATES`

Nine states today: idle, thinking, writing, working, sleeping,
celebrating, confused, sorry, happy. One entry per state:

```ts
{
  id: "thinking",
  label: "Thinking",
  eyes: "up",                       // eye variant (see below)
  extras: ["thought-bubble"],       // animated extras
  bodyClass: "credon-avatar-thinking",  // CSS class in credon-avatar.tsx
  triggers: "Streaming and the backend stage is 'thinking' …",
}
```

Eye variants: `open` | `up` | `down` | `closed` | `happy` |
`sideways` | `downcast`. Extras: `thought-bubble` |
`writing-page` | `zzz` | `sparkles` | `sweat-drop` |
`brows-confused` | `brows-sorry`.
Every state is a **real animation** (its `bodyClass` keyframes in
`credon-avatar.tsx` plus the animated eyes/extras), never a static
image swap. The sleepy look forces closed eyes in every state
except happy/celebrating.

**Trigger map** (the code version is `resolveAvatarState()` in the
registry; the workspace is the only caller):

| State | Trigger |
|---|---|
| `idle` | Not streaming, online, no transient mood. Gentle bob + blink. |
| `thinking` | Streaming and stage is `thinking` (model reasoning). Sway + subtle 3D tilt + pulsing thought bubble. |
| `writing` | Streaming and stage is `generating` or `composing` (typing the answer out). Laptop typing at a faster, eager rhythm + a little page whose lines draw in. |
| `working` | Streaming in any other stage (planning / searching / evaluating) or an Agent job running. Laptop scene, typing arms, keys flash, eyes on the screen. |
| `sleeping` | The net is off (`navigator.onLine` false) and nothing is streaming. Slow breathing + floating Z. |
| `celebrating` | A job completes successfully (answer received, no error). ~2.5s: happy eyes, hops, twinkling stars. |
| `confused` | A chat/Agent run fails with an error. ~2.5s: sideways glance, raised brow, head tilt. |
| `sorry` | Credon can't do something (unreadable attachment, engine offline). ~2.5s: downcast eyes, sad brows, sweat drop. |
| `happy` | Acknowledgement when a message is sent (ack bounce + happy eyes ~1.2s). |

Priority in `resolveAvatarState()`: transient mood (celebrating /
confused / sorry / happy, flashed ~2.5s by the workspace via
`flashMood`) > streaming (thinking stage → thinking,
generating/composing stages → writing, any other stage → working)
> offline → sleeping > idle.

**Where the resolved state shows:** the workspace calls
`resolveAvatarState()` once and passes the one result to both live
surfaces, so they can never disagree — the header avatar (44px,
with the status line) and the Activity panel preview (56px). The
header avatar is the animated character again since round 4: round
3 had swapped it for the static official logo and Swapnil reported
the lost animation as a regression, so the logo stays the brand
mark (landing / favicon / auth) while the header is the living
character. The small avatar chip on the latest user message was
removed in round 3 (`message.tsx` keeps the props but renders no
avatar) — no per-message avatars anywhere. The look is the same
everywhere too: every `CredonAvatar` reads the stored look
(`loadCredonLook` + `LOOK_CHANGED_EVENT`), so switching looks in the
Activity panel or by a chat command ("wear the wizard hat") changes
the header and the panel at once — no second picker, no per-surface
look state.

The header status line follows the same source of truth:
`credonStatusText(stage, streaming, online)` reads "Sleeping — net
is off" when offline and idle.

## Recipes

### Add a look (no UI edits)

1. Add the id to `CREDON_LOOK_IDS`.
2. Write one small `Art` component in the registry (a `<g>` overlay,
   art rules above) and add one `CREDON_LOOKS` entry (label, hint,
   commands, confirm, Art).
3. Render-check it at 44px and 192px (see below). Done — the picker,
   the chat commands, and every avatar on screen pick it up.

### Add or change a reaction / state (no UI edits)

1. Add one `CREDON_STATES` entry (eyes variant, extras, `bodyClass`,
   `triggers`).
2. Add the matching CSS class + keyframes in `credon-avatar.tsx`
   (one block, named after `bodyClass`).
3. Wire the trigger in `workspace.tsx` only if it is a new trigger
   moment (existing triggers already call `flashMood` /
   `resolveAvatarState`): celebrating on a `done` event, confused on
   a run error, sorry on a can't-do path.

### Change a trigger

Edit `resolveAvatarState()` (steady states) or the `flashMood()`
call sites in `workspace.tsx` (transient moods). Nothing else reads
run outcomes for the avatar.

## Rules that must never regress

- **One preview + labelled buttons, never a thumbnail row.** The
  picker shows a single 72px preview and one button per look. The
  4-avatar row must never come back.
- **The header is in flow — never float it over the chat again.**
  The header is a normal row above the message list that reserves
  its own height. It used to be `absolute` over the scrollport, and
  its solid-background "Ready" card covered the first lines of an
  answer whenever the list was scrolled even slightly (the list's
  pt-24 only cleared it at scrollTop 0, and the collapse only kicked
  in past 72px — plus streaming forced it full at any scroll). In
  flow it can never cover message text, at any scroll position or
  phone width. The collapse-on-scroll stays, but only to give back
  room while reading.
- **No per-message avatars anywhere.** The small avatar chip on
  the latest user message was removed in round 3 — the header
  avatar (44px) and the Activity panel preview (56px) are the only
  Credon faces in chat. Never a row of them.
- **No `backdrop-filter: blur` on any element containing an
  animating avatar.** The old 4-avatar ghost-copy bug was a paint
  artefact of exactly that combination (Android Chrome). The header
  avatar button has a solid background for this reason.
- **No text inside the avatar art** (the Z and the thought dots are
  drawn shapes, not text) and no detail below ~2 units in the
  48-unit viewBox.

## Verifying art without a browser

Render the component server-side and rasterise it (the check script
lives outside the repo; the recipe: transpile the registry +
`credon-avatar.tsx` with the project's TypeScript compiler,
`renderToStaticMarkup` each look × each state, rasterise with
`sharp` at 192px and 44px, and inspect the contact sheets). Every
look must be a distinct silhouette at 44px, and every state must
show its animation cue (laptop / thought bubble / Z / sparkles /
sweat drop / brows) without covering the eyes.
