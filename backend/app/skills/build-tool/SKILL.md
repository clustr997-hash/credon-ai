---
name: build-tool
description: Build a small working tool or app from a description — code as files, run it, and report that it works. Use when the user asks to build, make, or code a small tool, app, or calculator.
when_to_use: "build me a tool", "make a small app", "build a calculator", "write a program that does this", "build a small tool"
inputs: a description of the tool to build
outputs: working code as files + a run report showing it works
route: POST /api/v1/agent/run (build-tool plan)
mode: agent
---
# Build a Small Tool

1. Read the description and pick the simplest thing that does the job —
   one small tool, not a framework.
2. Write the working code as files in the workspace.
3. Run it (or its tests) and record the real output in a short run report.
   If it was NOT actually run — no approval yet, no runner, no model —
   the report must say exactly "Not executed — code only, run it
   yourself" and must never show sample, example, or invented output.
   A made-up run report is worse than no report.
4. If it fails, fix it or say exactly what failed — never claim it works
   without running it.
5. Needs a working model to write and run the code. If no model is live,
   say so honestly instead of faking files or a run report.
6. Ponytail rule — reuse first: before writing new code, check what
   already exists (a helper, a standard-library call, a built-in
   template) and use that; write only the smallest change that works.
   Never cut validation, error handling, or security to make it shorter.

## How the agent actually builds (backend/app/routes/agent.py)

Build goals ("make a dino game", "build a calculator", "make a racing
game") take a forced path — they never depend on the model drafting a
plan, because a model that returns no plan used to yield a plan with no
code step at all ("Plan done, no files"):

- `_is_build_goal` detects the goal (build verb + buildable noun, or the
  "Build a small tool:" wrapper). `_build_plan_for_goal` returns a fixed
  2-step plan: design, then a "build" step that writes `index.html`.
- The "build" step asks the model once for one self-contained HTML file
  (all CSS/JS inline). If the model returns nothing usable, the step
  writes the built-in working template for the kind (`_fallback_build_html`:
  calculator, dino, racing, snake, generic starter) — a real playable
  file, never an empty step. The step is ok ONLY when the file lands.
- Writing a static HTML file is NOT executing code: the build step and
  the code step's HTML write-through never go through the `run_code`
  approval gate. Only actually RUNNING Python still needs approval.
- Every HTML file info carries `preview_url` (`download_url` +
  `&inline=1`). GET /api/v1/agent/file with `inline=1` serves it as
  text/html for the preview iframe and for share links — the link itself
  is the playable game. The in-Credon preview is the `html` kind of
  `PreviewModal` (sandboxed iframe); the Canvas (`artifact-panel.tsx`)
  offers Preview & play + Copy link for built files on the answer.
- A built thing is never "published" to a public host: there is no
  hosting on this setup. The share link opens the file from Credon's own
  backend, so anyone with the link can play it; it is not a public page
  and it stops working if the workspace file is deleted.
