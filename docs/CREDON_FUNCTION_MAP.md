# Credon Function Map

**Date:** 1 Dec 2026 · **Repo HEAD:** `1ee8df7` (plus uncommitted work from other workers)
**Author:** Worker D — dead-code audit + function map
**Method:** every claim below was checked with repo-wide grep (imports, dynamic
imports, string references, route registrations, test references). A thing is
listed as dead only if nothing imports it, no route mounts it, no config
references it and no test covers it. Files owned by other workers were read,
never edited.

## Honest status today (read first)

Credon has **no working model**. Verified live 1 Dec 2026:

- DeepSeek: key valid, **402 insufficient balance** (generation fails).
- Groq: **401** (dead key in Render env).
- Gemini / Cerebras / OpenRouter: **no keys configured**.

So every model-backed feature below currently degrades to fallback synthesis
(search results stitched into an answer, sometimes wrong — live answer review
1 Dec 2026, 20:00 IST: 0/8 probes fully good). Web search itself works; the
brain that turns search into a good answer does not. **The P0 fix is a key,
not code:** a free Groq key (or Gemini key, or a DeepSeek top-up) in Render
env. Until then, judge every KEEP below as "works, but on fallback".

---

## A. User-facing — frontend routes & features

### A1. Routes

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `/` (landing) | Marketing landing, links to login/register, footer links to help/status/changelog/privacy/terms | Yes | **KEEP** |
| `/app` (workspace) | The whole product: chat, agent, uploads, sidebar, modals | Yes, degraded (no model) | **KEEP** |
| `/login`, `/register` | Firebase Auth sign in / sign up (auth-shell) | Yes | **KEEP** |
| `/help` | Help & FAQ page | Yes | **KEEP** |
| `/status` | Live status: `/health` + `/health/providers` | Yes — this page is the honest one; it shows providers down | **KEEP** |
| `/changelog` | What shipped | Yes | **KEEP** |
| `/privacy`, `/terms` | Policy pages | Yes | **KEEP** |
| `/about` | What Credon is / is not (new, staged by another worker) | Yes | **KEEP** |
| `/pcl-live` | Read-only observability for the Persistent Cognitive Loop (think demo, eval curves, state) | Yes, but unlinked from anywhere | **HIDE** — keep the route for debugging, do not link it in nav; it is a dev page, not a product page |
| `error.tsx`, `not-found.tsx` | App error / 404 pages | Yes | **KEEP** |

### A2. Workspace features (`/app`)

| Feature | What it does | Works today? | Verdict |
|---|---|---|---|
| Chat + streaming (`/chat/stream`) | Ask, streamed answer with thinking stages | Degraded — fallback synthesis, sometimes wrong or off-topic | **KEEP** — this is the product |
| Web search toggle | Live web search before answering | Yes (search works; synthesis is the weak part) | **KEEP** |
| Sources panel | Cited sources with real titles + domain fallback, never bare "Source" | Yes | **KEEP** |
| Images in answers | Image results beside text answers | Yes (when search returns them) | **KEEP** |
| Agent mode (`/agent/run`) | Multi-step plans: research → reason → code → browse; exam-prep plan (research + cheat-sheet PDF + quiz PDF) | Partly — plans run, research works, but exam-prep PDFs still fail live (reason step returns empty; agent synthesis falls back). Round 3: steps only tick when they actually produced something; final failure names the real provider state (DeepSeek 402 / Groq 401 / Gemini no-key) + what the run produced. Round 4: §5 decision policy enforced in the executor — send/share/run_code ask first via approval cards, submit/pay denied, >3-step plans need one plan approval. | **KEEP** — Credon's "do a job" differentiator; fix the model first, then the exam-prep synthesis |
| Model picker (composer + settings) | Pick which model answers | No — backend returns exactly one model, `credon`; a picker with one entry is noise | **HIDE** until there is genuinely more than one model to pick |
| Uploads: PDF / image / text (`/ingest/*`) | Attach files; PDFs preview + download; text extracted into chat context; text-less files get an honest "can't read" badge | Yes (blank/scanned PDF fix confirmed live 1 Dec) | **KEEP** |
| Knowledge modal | Upload text/PDF into the personal knowledge store, later retrieved as "knowledge" sources | Yes | **KEEP** |
| Downloads modal | Export current chat / one answer / all chats as PDF | Yes | **KEEP** |
| Copy · Share · Read aloud · Regenerate · 👍/👎 | Message actions, always visible on phones; Share = native sheet + clipboard fallback | Yes (per code; phone re-check owed by frontend worker) | **KEEP** |
| Read aloud / voice input (`lib/speech.ts`) | Browser TTS + speech recognition. Round 4: new engine — runtime voice pick (no hardcoded desktop names), Hinglish → Hindi voice, Devanagari → hi-IN, ~200-char sentence chunking (no 4500-char truncation, no Chrome long-utterance stall), speed 0.75×/1×/1.25×/1.5× persisted, clean stop, Stop state on the button, citation markers + URLs stripped before speaking | Yes, client-side (needs a real-phone voice check) | **KEEP** — Edge neural TTS evaluated as a later opt-in (free, no key, needs a backend proxy); Google Cloud TTS rejected (billing/card required); Piper rejected for now (needs a server). |
| Avatar + Activity panel | ONE avatar: single cap look (the 4-look picker is gone — see §H), reaction chip on the just-sent user message, live status line (Ready / Searching… / Writing…), Activity panel with real session facts + live timeline, NO engine diagnostics in the panel | Yes — round 4 (1 Dec): the 4-avatar row in Swapnil's 22:22 screenshot was a paint artefact (live bundle has one header mount; header button combined backdrop-filter blur with an infinitely animating child — the classic Android Chrome ghost-copy trigger). Fixed by removing the backdrop-filter from the header button and deleting the look picker. Live status had a real wiring bug: the stream `token` handler did `setStage(null)`, so the header fell back to "Credon is working…" for the whole answer — now `setStage("generating")`. Phone confirmation still owed. | **KEEP** — one avatar, one look, live status. |
| Sidebar: sessions / history | Past chats, grouped, rename/delete | Yes | **KEEP** |
| Tasks modal (checklists from answers) | Extracts checklists from answers, saves locally | Works, local-only | **HIDE** — real but niche; keep it, move it out of the main sidebar so the first screen stays chat-first |
| Slash commands + saved prompts (`lib/slash.ts`) | `/`-commands, saved prompt library | Works, local-only | **HIDE** — power-user feature, undiscoverable; keep, don't promote |
| Settings modal | Model, memory list/delete, appearance, font size, web/deep-think/code toggles, owner self-evolve section | Mostly yes | **KEEP**, except: **CUT the notifications toggle** — it enables nothing (FCM frontend removed this audit; see §D) |
| Profile modal | Account / profile | Yes | **KEEP** |
| Memory transparency (settings → Memory) | Lists what Credon learned, delete entries | Yes | **KEEP** |
| Feedback (thumbs-down → `/feedback`) | Sends criticism, optionally regenerates with it | Yes | **KEEP** |
| Direct mesh (`lib/direct.ts`) | Browser-side lanes straight to Groq / Gemini / NVIDIA / Cerebras / Mistral / OpenRouter, with local Q&A cache | Effectively off — needs `NEXT_PUBLIC_*` keys, none set | **HIDE** — keep the code, do not surface it until keys exist. The stale Groq lane (`llama-3.3-70b-versatile`, left the free tier Aug 2026) was fixed in the integration pass — lanes are now `gpt-oss-20b` / `gpt-oss-120b`. |
| Answer Refinery skill | Paste several AIs' answers, get one critiqued best answer scored 0–1 | **Yes — wired in the integration pass (1 Dec):** router mounted in `main.py`, `skills-panel.tsx` mounted in the workspace empty state | **KEEP** — it works end to end (rules judge while no model is available; model judge when one is). |
| Skills as packages (`backend/app/skills/`, agentskills.io shape) | 14 SKILL.md packages (exam-prep, research-report, build-tool, answer-refinery, expense-calculator, deep-research, code-review, test-writer, security-audit, csv-summarizer, pdf, docx, pptx, xlsx) — name + description + when-to-use + inputs/outputs/route/mode. Registry loads them, `match_skill()` intent-matches (threshold 0.70, margin 0.08); chat annotates `metadata.suggested_skill` on a confident match only, never changes routing; the UI shows a dismissible "Run skill?" chip above the composer that runs it as an Agent job. Every card shows its In:/Out: contract. | Yes — registry + hook + chip live in round 4; model-backed skills fail honestly without a key; Refinery (rules judge) and CSV work with no key | **KEEP** — the skill SHAPE is the Claude/Antigravity shape (frontmatter + progressive disclosure), not their brand. |
| CSV summariser skill | Attached CSV + summarise ask → real column stats (rows/columns, numeric min/max/mean/median, text distinct + top values) from stdlib csv, no model, no web search, route `csv_skill` | Yes, round 4 | **KEEP** |
| Document skills (DOCX / PPTX / XLSX) | `POST /api/v1/documents/read` (upload → extracted text), `/documents/docx|xlsx|pptx` (JSON → downloadable file). Stdlib only (zipfile + XML) — python-docx/pptx/openpyxl are NOT dependencies; files are real OOXML (LibreOffice-validated). Content generation still needs a model; file-writing works without one. | Yes, round 4 | **KEEP** — limits: docx no images/headers; pptx title + bullets only; xlsx one sheet, no formulas/charts. |
| Decision policy (§5) + approval cards | `services/decision_policy.py`: POLICY table (search/read/draft/write ALLOW; run_code/send/share/publish/delete ASK; submit/pay DENY), `decide()` from reversibility/resolvability/goal-uncertainty (never raw confidence), 8-call/2-round caps, assumption ledger, decision log + Ask-F1 stats, single-use approvals (15-min expiry). Agent executor enforces it; panel renders ASK cards (exact recipient + text, [Send as shown] [Edit] [Cancel]) and DENY as plain refusal. Approval language in tool/PDF text is detected, logged, never granted. | Yes, round 4 — 42 new tests; TestClient-proven (send → ASK + nothing executes; run_code → preview ASK; submit/pay → denied) | **KEEP** — chat-route `decide()` wiring deliberately left for later; after approving, the user re-sends the goal (no in-stream resume yet); no real send tool exists (approved send honestly says so). |
| Landing page (`/`) | Redesigned round 4: character-led hero (3D avatar 216px on an orange stage + speech bubble), one honest line, working hero composer → `/app`, 6 honest capability cards, "Under the hood" fallback chain + plain-truth box (no trained model of its own yet) | Yes, round 4 (build passes; phone look still owed) | **KEEP** |
| Push notifications (FCM) | Register device token, test push | **No** — only caller was the deleted old chat page | **CUT** (frontend part removed this audit; backend endpoints listed in §B) |

### A3. Things removed from the frontend in this audit

See §D. Headline: the entire old chat page (`chat-page.tsx`, 2,635 lines) is
gone — the live app is `workspace.tsx`. The shared `core.tsx` monolith
(1,661 lines) is trimmed to the two exports the live app actually uses.

---

## B. Backend — API routes & services

Base: `https://credon-ai-backend.onrender.com` (Render free tier).
All routes below are mounted under `/api/v1` unless noted.

### B1. Chat & models (`routes/chat.py`, `services/models.py`, `generation_v2.py`, `retrieval_v2.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `POST /chat`, `POST /chat/stream` | Chat + SSE streaming; web retrieval, knowledge retrieval, self-question guard, greeting/intro handling, follow-up context. Round 4: skill-intent hook annotates `metadata.suggested_skill` on a confident match only (never changes routing); attached-CSV branch answers from the file (route `csv_skill`) | Degraded (fallback synthesis; no working model) | **KEEP** |
| `POST /api/v1/documents/*` | See §B12 — DOCX/PPTX/XLSX read + write (new in round 4) | Yes | **KEEP** |
| `GET /models` | Returns exactly one model, `credon` | Yes | **KEEP** |
| `GET /chats/{user_id}`, `GET /chats/{user_id}/{session_id}`, `PATCH …`, `DELETE …` | Session list / transcript / rename / delete | Yes | **KEEP** |
| `POST /feedback` | Stores thumbs-down criticism | Yes | **KEEP** |
| `GET /read?url=` | Fetches + extracts a pasted URL for chat context | Yes | **KEEP** |
| `POST /notifications/token`, `POST /notifications/test` | Save FCM token, send test push | No live caller (only the deleted old chat page called `/token`) | **CUT** — endpoints + `push_notify`/`push_store` can go with the FCM feature; keep only if push is deliberately revived |
| `GET /agent/files` | List agent workspace files | No caller anywhere | **CUT** — or keep as a debug endpoint; it serves no UI |

### B2. Agent (`routes/agent.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `POST /agent/run` | SSE agent: plans steps (research / browse / reason / code), exam-prep special path (research → cheat-sheet PDF + quiz PDF), sandboxed workspace, git/GitHub ops (owner-only), guest rate limit. Round 4: §5 decision gates — submit/pay denied, send/share ask first, >3-step plans need plan approval, run_code needs exact-code approval (see §H) | Research/browse/code steps run; exam-prep PDFs fail live (model synthesis empty) | **KEEP** — the job-doing core |
| `POST /agent/approvals`, `GET /agent/approvals/{id}`, `POST /agent/approvals/{id}/decision` | Create / fetch / approve-reject-edit an approval (single-use, 15-min expiry, bound to one exact tool + payload). DENY tools → 400 on create | Yes, round 4 (TestClient-proven) | **KEEP** |
| `GET /agent/files` | (see B1) | No caller | **CUT** |

Agent skills inside `/agent/run`: **exam-prep** (notes/PYQ → cheat-sheet PDF +
10-question quiz + weak topics), **research**, **build-tool** (write + run code
in a sandboxed workspace). Exam-prep is the chosen first job; the other two
are the same engine with different plans.

### B3. Generation / documents (`routes/generate.py`, `services/doc_generator.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `GET /generate/notes`, `/generate/pyq`, `/generate/cheatsheet` | V1 exam-prep endpoints (notes / PYQ / cheat-sheet as JSON) | No caller — superseded by `/agent/run` | **CUT** — dead v1 surface; `/agent/run` is the exam-prep path now |
| `GET /generate/export/notes-pdf`, `/export/pyq-pdf`, `/export/cheatsheet-pdf` | V1 PDF exports for the above | No caller | **CUT** — same reason |
| `POST /generate/export/answer-pdf`, `/export/chat-pdf`, `/export/all-chats-pdf` | Export one answer / one chat / all chats as PDF | Yes, called from Downloads modal | **KEEP** |

### B4. Ingest (`routes/ingest.py`, `services/ocr_ingest.py`, `image_vision.py`, `knowledge_store.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `POST /ingest/pdf` | Extract text from a PDF; honest `ok:false` for blank/scanned | Yes | **KEEP** |
| `POST /ingest/image` | Vision description of an image (real description or honest "can't read") | Yes | **KEEP** |
| `POST /ingest/text` | Store pasted text in the knowledge store | Yes | **KEEP** |
| `POST /ingest/bulk` | Bulk text ingest | No caller | **CUT** |
| `POST /ingest/pdf-academic` | Academic-PDF ingest variant | No caller | **CUT** |

Scanned-PDF / image OCR: `services/ocr.py` (new, round 4) is a flag-gated
client (`CREDON_OCR_ENABLED`, default OFF; `CREDON_OCR_ENGINE` =
`tesseract` | `ocr_space`) wired into `ingest.py` — flag OFF is exactly
today's honest "can't read" behaviour (verified, no new network calls);
flag ON runs OCR when extraction yields no text and its text flows into
the same document path as text PDFs. **Recommended fix: Docker deploy
with Tesseract** (`render.yaml` runtime python → docker; the Dockerfile
already installs `tesseract-ocr`; Rs 0; Render free tier fits; first
build ~5–10 min; 12-page scan can take 1–3+ min on 0.1 CPU, ingest is
fire-and-forget so chat isn't blocked). Needs Swapnil/parent approval —
the deploy shape was NOT changed. Interim option: OCR.space free tier
(25,000 req/mo, 500/day per shared Render IP, 1 MB, 3 PDF pages, Hindi +
Marathi; files leave the server; needs a free key in env). EasyOCR /
PaddleOCR rejected (RAM doesn't fit 512 MB free tier). Until either
lands, "can't read this" stays honest.

### B5. Platform (`routes/platform.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `GET /memory/{user_id}`, `DELETE /memory/{user_id}/{item_id}` | Memory transparency list/delete | Yes (settings modal) | **KEEP** |
| `POST /schedule`, `GET /schedule/{user_id}`, `GET /schedule/{user_id}/results`, `DELETE /schedule/{job_id}` | Scheduled agent jobs (run due jobs, push on finish) | Yes (agent-panel schedule dialog) | **KEEP** |
| `POST /share`, `GET /share/{share_id}` | Share-link snapshots (shares.json) | No caller — frontend Share uses the native sheet since Phase 3 | **CUT — removed in this audit** (§D). Phase 3's "removed" claim was wrong: only the frontend call was removed; the endpoints were still live until now. |

### B6. System / health (`main.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `GET /health` | Liveness | Yes | **KEEP** |
| `GET /health/providers` | Real readiness probes per provider (DeepSeek/Groq/Gemini do a real generation probe now — a dead key can no longer show `ok`) | Yes | **KEEP** — the single most honest page in the system |
| `GET /health/mesh` | Mesh lane status | No caller (status page uses `/health/providers`) | **HIDE** — keep for ops, don't surface in UI |
| `GET /api/suggestions` | Follow-up suggestions | No caller | **CUT** |
| `GET /` | Root redirect/info | Yes | **KEEP** |

### B7. Cognitive loop — PCL (`app/cognitive/`, `routes` via `cognitive/router.py`)

| Route / module | What it does | Works today? | Verdict |
|---|---|---|---|
| `POST /cognitive/think`, `POST /cognitive/think/stream` | Plan → retrieve → verify loop around an answer | Think: yes (pcl-live demo); stream: no caller | **KEEP** think; **CUT** `/think/stream` (no caller) or wire it — it is the only streaming PCL path |
| `GET /cognitive/state` | Loop state for a user | Yes (pcl-live) | **KEEP** (debug) |
| `GET /cognitive/evals` | Eval curves / memory metrics | Yes (pcl-live) | **KEEP** (debug) |
| `POST /cognitive/teach`, `POST /cognitive/feedback` | Teach the loop / send feedback | No caller | **CUT** |
| Modules: `engine`, `planner`, `verifier`, `learner`, `memory`, `state`, `vectors`, `world_model`, `schemas` | The loop itself: plan, predict, verify, consolidate to semantic/episodic memory | Runs (local files + Postgres/pgvector when configured) | **KEEP** — this is the "Credon learns" story; keep it behind pcl-live until it visibly improves answers |

### B8. Self-evolution (`routes/selfevolve.py`, `services/self_evolve.py`, `github_svc.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `GET /system/status`, `POST /system/signal`, `POST /system/evolve`, `POST /system/autopilot` | Owner-only (OWNER_EMAIL allowlist): repo health, signal ingestion, propose/apply self-changes, autopilot | Status/evolve/signal called from settings modal (owner only) | **KEEP** — owner-only, invisible to guests; genuinely differentiating if it ever ships a change |

### B9. Refinery (`routes/refinery.py`)

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `POST /refinery/run` | Judge pasted answers from several AIs, return one best answer + per-answer scores 0–1; model judge when a model works, deterministic rules judge (keyword coverage, structure, sources, contradictions, extractive synthesis) when it doesn't — response labels which judge ran | **Yes — router mounted in `main.py` in the integration pass (1 Dec), panel mounted in the workspace empty state.** | **KEEP** — live. |

### B10. Services (one line each)

| Service | What it does | Verdict |
|---|---|---|
| `models.py` | Model fallback chain DeepSeek → Groq → Gemini; `generate_sync` / `generate_agent_sync`; 401/402 fail fast | **KEEP** |
| `generation_v2.py` | Grounded answer generation (the live one) | **KEEP** |
| `generation.py` | V1 Ollama-based generation | **CUT — deleted in this audit** (zero importers, superseded by v2) |
| `retrieval_v2.py` | Web retrieval (the live one) | **KEEP** |
| `retrieval.py` | V1 DuckDuckGo + Wikipedia retrieval | **CUT — deleted in this audit** (zero importers, superseded by v2) |
| `browse.py` | `read_page`, arXiv search, YouTube transcripts (agent browse step) | **KEEP** |
| `credon_brain.py` | Hardcoded knowledge dict + learned Q&A (fallback brain, *not* a trained model) | **KEEP** (as fallback only — do not present it as "the model") |
| `classification.py` | Query analysis for the pipeline | **KEEP** |
| `pipeline.py` | `generate_pipeline_stream` (chat streaming pipeline) | **KEEP** |
| `orchestrator.py` | Sequential model orchestration | **KEEP** |
| `free_agents.py` | Free-tier agents: `manager_plan`, `news_answer`, `weather_answer` | **KEEP** |
| `mesh.py` | Direct-lane mesh status (backend mirror of `lib/direct.ts`) | **KEEP** (but see the stale-Groq-model note in §A2) |
| `answer_validator.py` | Validates answers before returning | **KEEP** |
| `conversation_health.py` | Three-turn rule enforcement (stops degenerate loops) | **KEEP** |
| `memory_answer.py` | Answers from learned memory | **KEEP** |
| `knowledge_store.py` | Personal knowledge store (Postgres/pgvector + local JSON) | **KEEP** |
| `chat_store.py` | Chat transcripts (Firestore) | **KEEP** |
| `doc_generator.py` | Cheat-sheet / PYQ / notes PDFs | **KEEP** |
| `decision_policy.py` | §5 decision-maker core (round 4): POLICY, decide(), budgets, ledger, decision log, approvals | **KEEP** |
| `doc_formats.py` | Stdlib DOCX/PPTX/XLSX read + write (round 4) | **KEEP** |
| `ocr.py` | Flag-gated OCR client: Tesseract (local) / OCR.space (cloud) (round 4) | **KEEP** — flag OFF = today's behaviour |
| `skills/registry.py`, `skills/csv_summary.py` | SKILL.md registry + intent matcher; CSV stats (round 4) | **KEEP** |
| `github_svc.py` | Repo access for self-evolution | **KEEP** |
| `image_vision.py` | Image description | **KEEP** |
| `ocr_ingest.py` | PDF/image text extraction | **KEEP** |
| `self_evolve.py` | Self-improvement loop implementation | **KEEP** |
| `push_notify.py`, `push_store.py` | FCM push send + token store | **CUT** with the FCM feature (§B1) |
| `utils/language.py` | Language detection (en / Hinglish) | **KEEP** |
| `cognitive/*` | See §B7 | **KEEP** |

Stale reference (not removed, flagged): `main.py` has a `try: from
app.services.continuous_learning import start_background_learning` whose
except-branch comment says the file "was never committed". The import can
never succeed. Harmless, but it is dead code in the boot path — remove the
try/except when someone next touches `main.py`.

### B11. Training data, notebooks, scripts (not the live app)

| Item | What it is | Verdict |
|---|---|---|
| `backend/data/credon_distill_pilot.jsonl` (350 ex. local — batch 7, NOT yet pushed; 300 live) + `credon_distill_eval.jsonl` (50 q.) | Distillation training data (teacher-written) + held-out eval | **KEEP** — the fine-tune path |
| `backend/notebooks/credon_qlora_pilot.ipynb` | Colab QLoRA pilot (Qwen3-8B, 50 ex.) — **run COMPLETE 1 Dec ~20:07 IST**: T4, 3 epochs / 21 steps in 1m 09s, loss 2.943 → 1.3217, adapter (174.7 MB) + eval results in Drive `/credon-training/pilot-50/`. First pilot model exists, but it is a 50-example smoke test, not the real model — the real pilot is 500 examples. | **KEEP** |
| `backend/scripts/` (`auto_trainer.py`, `build_distill_dataset.py`, `smoke_test.py`, `_live_smoke.py`, `_stream_smoke.py`, `final_validation.py`, `quick_validate.py`, `workflow_check.py`, `test_ingest.py`, `test_subject.py`, `clean_learned.py`, `autonomous_feedback_bot.py`, `setup_supabase_pgvector.sql`) | Maintenance / validation / smoke scripts | **KEEP** — run manually, not imported by the app; `smoke_test` vs `_live_smoke` vs `_stream_smoke` overlap and could be merged later, but they are small and harmless |
| `backend/data/*.json` (learned, jobs, cognitive state, evals) | Local-file stores for the free tier | **KEEP** |

### B12. Documents — DOCX / PPTX / XLSX (`routes/documents.py`, `services/doc_formats.py`) — new in round 4

| Route | What it does | Works today? | Verdict |
|---|---|---|---|
| `GET /documents/formats` | Supported formats + PDF pointer | Yes | **KEEP** |
| `POST /documents/read` | Multipart upload of `.docx`/`.pptx`/`.xlsx` → extracted text (+ paragraphs/tables/slides/sheets, `char_count`). 400 on wrong extension / empty / corrupt / no readable text — never a guessed summary. 25 MB cap | Yes (round-trip 43/43, LibreOffice-validated real OOXML) | **KEEP** |
| `POST /documents/docx`, `/documents/xlsx`, `/documents/pptx` | JSON `{title, content|rows|slides}` → downloadable file | Yes | **KEEP** |

Stdlib only — no python-docx / python-pptx / openpyxl (not dependencies;
Render free tier + cold-start cost). PDF read/write not re-implemented
(pypdf + fpdf2 already exist). Content generation still needs a model.

---

## C. "Less is more but creative" — the cut list

**Cut in round 4 (1 Dec 2026, §H):** the 4-look picker (one cap look now);
the engine block from the Activity panel (engine row + DeepSeek/Groq
paragraph + supporting code — engine state lives on `/status` only);
the header button's `backdrop-filter` (paint-ghost trigger for the
4-avatar bug); the header ack bubble (reaction moved to the user message).

**Cut in this audit (§D):** old chat page, `core.tsx` monolith, v1
generation/retrieval services, share-link flow, dead icons, dead lib exports,
FCM frontend, unreferenced CSS, stale backup file.

**Cut next (coordinator decision, all proven zero-caller):**

1. `GET /generate/notes|pyq|cheatsheet` + 3 PDF exports — v1 exam-prep surface.
2. `POST /ingest/bulk`, `POST /ingest/pdf-academic` — uncalled ingest variants.
3. `POST /notifications/token|test`, `GET /agent/files`, `POST /cognitive/teach|feedback`, `GET /api/suggestions`, `POST /cognitive/think/stream` — uncalled endpoints.
4. `push_notify.py` / `push_store.py` — with the FCM feature.
5. Model picker UI — hide until >1 model exists.
6. Notifications toggle in settings — cut (enables nothing).

**Wired in the integration pass (1 Dec 2026) — no longer pending:**

7. Answer Refinery — `refinery.py` + `skills-panel.tsx`. Router mounted in
   `main.py`, panel mounted in the workspace empty state, exam-prep / research /
   build-tool skills run through the existing Agent mode. Live.
8. `request-error.tsx` — mounted in `message.tsx`'s error branch (engine /
   offline kinds + Retry + Check status) and `OfflineBanner` mounted above
   the composer in `workspace.tsx` (the deleted chat page's offline notice
   is gone with it). Live.

**Do not cut:** chat, agent/exam-prep, uploads, knowledge, downloads,
memory transparency, status page, PCL debug page, self-evolution (owner),
training data + notebook. Those are either the product or the path to the
model that makes the product real.

**Duplicates resolved by this audit:** `core.tsx` vs `lib/api.ts` types
(core trimmed); v1 vs v2 generation/retrieval (v1 deleted); two
`SettingsModal`s (core's deleted, `modals/settings-modal.tsx` live); two
`PrivacyModal`s (core's deleted, `/privacy` route live).
**Duplicates still open:** `CredonLogo` exists in three places
(`components/logo.tsx` live, `components/core.tsx` for pcl-live,
`credon-avatar.tsx` — another worker's file); `resolveApiBase` exists in
three places (`lib/api.ts`, `components/core.tsx`, `lib/cognitive.ts` local
copy). Unify to one import when someone next touches those files.

---

## D. What this audit removed (proof log)

| Removed | Proof it was dead |
|---|---|
| `frontend/src/components/chat-page.tsx` (2,635 lines) | Zero imports repo-wide (only a doc comment in staged `request-error.tsx` mentions it). Live app is `/app` → `workspace.tsx`; `/` → `landing.tsx`. |
| `frontend/src/app/page.tsx.bak` (1,096 lines) | `.bak` backup of the old landing-era page; zero references; Next.js never routes `.bak` files. |
| `frontend/src/app/credon-product.css` (17 lines) | Zero references anywhere in `frontend/` (not imported by `layout.tsx` or `globals.css`). |
| `backend/app/services/generation.py` (192 lines) | Zero importers in `app/` and `tests/`; no dynamic imports; superseded by `generation_v2.py`. |
| `backend/app/services/retrieval.py` (108 lines) | Zero importers in `app/` and `tests/`; superseded by `retrieval_v2.py`. |
| `frontend/src/components/core.tsx`: 1,661 → 57 lines | Only two import sites in the whole repo: `pcl-live/page.tsx` (`CredonLogo`, `resolveApiBase`) and the deleted `chat-page.tsx` (`import * as Core`). Kept exactly those two exports, byte-identical logic. |
| `frontend/src/components/chat/icons.tsx`: `IconCode`, `IconPaperclip`, `IconSettings` | Zero references repo-wide (even the deleted chat page didn't use them). 35 → 32 icons. |
| `frontend/src/lib/direct.ts`: `meshLaneCount()` | Export-only; zero callers (its sibling `directAvailable()` is the live one). |
| `frontend/src/lib/cognitive.ts`: `streamCognitive()`, `CognitivePlanStep`, `StreamEvent` | Export-only; `pcl-live` uses `cognitiveThink` only; `StreamEvent` was used only by `streamCognitive`. |
| `frontend/src/lib/firebase-client.ts`: `firebaseDb`, `FcmReadiness`, `getFcmReadiness()`, `enableFcmAndGetToken()` | `firebaseDb`: zero references anywhere. FCM helpers: only callers were the deleted chat page and the trimmed `core.tsx`. Live app uses Firebase Auth only. |
| `backend/app/routes/platform.py`: `POST /share`, `GET /share/{share_id}`, `ShareCreate`, `_SHARES_FILE` | Zero callers in `frontend/src` (Share button uses native sheet since Phase 3), zero test references, no other reader of `shares.json` (file never even existed in `backend/data/`). The "already removed" claim in Phase 3 was wrong — only the frontend call had been removed. |
| Round 4: `avatar-panel.tsx` 4-look picker + `credon-avatar.tsx` shades/headphones/cap overlays (except cap) | Swapnil asked for ONE hairstyle; `CredonLook` is now just `"cap"`, `loadCredonLook()` always returns `"cap"` (old saves migrate). The picker was the only place rendering four avatars at once. `CREDON_LOOKS` remains as a single-entry export (cap only) — nothing imports it. |
| Round 4: `avatar-panel.tsx` engine block (engine row, "DeepSeek is out of balance…" paragraph, unreachable paragraph, `getProviderStatus`, `providerFailureLine`, `EngineState`, open-time check) | User-facing panel must not show engine diagnostics — Swapnil's words. Verified zero matches in the built chunk for "Engine limited" / "DeepSeek is out of balance" / "Engine online" / "Checking engine". Engine state stays on `/status` only. |
| Round 4: header button `backdrop-filter: blur(12px)` | Only remaining trigger for the 4-avatar paint artefact (backdrop-filter + infinitely animating child on Android Chrome). Button now has a solid `var(--surface)` background. |

**Verification after removals:** `npx tsc --noEmit` clean (exit 0);
`python -m pytest tests/` → **45 passed, 6 skipped, 28 subtests passed**.
Test side-effects reverted (`backend/data/evals/*.json` rewritten by the eval
tests, and `frontend/tsconfig.tsbuildinfo` — both restored to HEAD content).
No commits, no pushes, no `git checkout/reset/clean` used.

## E. Not removed — and why

| Candidate | Why it stays |
|---|---|
| `frontend/src/components/chat/skills-panel.tsx` (515 lines) | Finished Refinery + agent-skills UI — **mounted** in the workspace empty state in the integration pass (1 Dec). |
| `frontend/src/components/chat/request-error.tsx` (112 lines) | In-chat error state — **mounted** in `message.tsx` error branch + `OfflineBanner` above the composer in the integration pass (1 Dec). |
| `backend/app/routes/refinery.py` (410 lines) | Backend half of the Refinery; complete — **router mounted** in `main.py` in the integration pass (1 Dec). |
| Uncalled endpoints (`/generate/notes|pyq|cheatsheet`, `/ingest/bulk`, `/ingest/pdf-academic`, `/notifications/*`, `/agent/files`, `/cognitive/teach|feedback`, `/api/suggestions`, `/health/mesh`, `/cognitive/think/stream`) | Registered routes are reachable by definition; deleting public API surface is a product call, not a dead-code call. Listed in §B/§C for the coordinator. |
| `frontend/src/app/pcl-live/page.tsx` | Unlinked debug page, but it is the only UI over the cognitive loop and its evals. HIDE, don't delete. |
| `backend/app/services/mesh.py`, `push_notify.py`, `push_store.py` | Mesh is imported by `main.py` + `models.py`. Push services are imported by live routes; they die with the endpoint decision in §C. |
| `backend/scripts/*` (incl. three overlapping smoke scripts) | Manual tools, not imported by the app; "unused" can't be proven for scripts someone runs by hand. |
| `docs/*.md`, `backend/docs/*` | Documentation; out of scope for a code audit. |
| Anything in files owned by other workers (`message.tsx`, `workspace.tsx`, `avatar-panel.tsx`, `credon-avatar.tsx`, `firebase.json`, `services/models.py`, `credon_brain.py`, `generation_v2.py`, `lib/api.ts`, app route pages, landing) | Untouched per instructions — dead-code candidates inside them (if any) are listed here for the coordinator instead of edited. None were found that are provably dead without editing those files: the model picker and notifications toggle in `workspace.tsx`/`settings-modal.tsx` are UI decisions, not dead code. |

## G. Worker F — home-screen icon, removals, expense-calculator skill (1 Dec 2026 ~22:15 IST)

**Verification:** `npx tsc --noEmit` clean (exit 0); `next build` passes
(16/16 static pages, incl. `/pcl-live` — route kept). Build artifacts
reverted (`frontend/out` restored, `frontend/.next` removed,
`next-env.d.ts` + `tsconfig.tsbuildinfo` restored to HEAD). No commits, no
pushes. Files touched: `frontend/public/manifest.webmanifest`,
`frontend/public/credon-avatar-icon.svg` (new),
`frontend/src/app/layout.tsx`, `frontend/src/components/chat/skills-panel.tsx`,
`frontend/src/components/landing/landing.tsx`, this map. Nothing else.

### G1. Home-screen icon (new) — SVG, not PNG (coordinator correction 1 Dec 2026 ~22:45 IST)

Worker F rendered the 3D avatar character (`credon-avatar.tsx`, Classic look, no
cap — the white C is the smile, per the component) to PNGs with resvg and
render-checked them (C legible at 192px and 48px). **The PNGs could not be
deployed:** the GitHub snapshot push accepts UTF-8 text only, and the
single-file upload route stores its `content` argument verbatim as text —
the first PNG uploaded that way landed as 19,356 bytes of base64 text, not
a PNG (verified via raw.githubusercontent.com; the broken file was deleted
again). `docs/image.png` in the repo came from the human initial commit,
not from any connector route. So the icon ships as a standalone SVG instead:

| File | Purpose |
|---|---|
| `frontend/public/credon-avatar-icon.svg` | The same 3D character, static, Classic look — same shapes/gradients as `credon-avatar.tsx`, character in the central 80% of a 60-unit viewBox (maskable safe zone). Render-checked at 192px and 48px (cairosvg + Lanczos downscale): C, eyes, blush and feet legible. |

Manifest `icons` lists the SVG twice (`purpose: any` + `purpose: maskable`,
`sizes: "any"`). Modern Android Chrome accepts an SVG manifest icon for Add
to Home screen — Swapnil's phone is Android (Vivo V27), so this is the icon
he will see. Favicon unchanged: `layout.tsx` `icon`/`shortcut` still
`/credon-logo.svg`; `apple` points at the SVG as a best-effort (iOS ignores
SVG touch icons — iPhones fall back to a screenshot). An iOS PNG can be
uploaded later via the GitHub web UI (Upload files in `frontend/public/`).
Not used: the old smiley (long gone) and the black-C variant — that question
is still open with Swapnil, so it was not silently picked. **Not verifiable
from this VM:** actual Add-to-Home-Screen behaviour on a real phone
(install prompt, icon shown on the home screen).

### G2. Removals executed (proof log)

| Removed / hid | Proof |
|---|---|
| `/pcl-live` — HIDE confirmed already in effect | Repo-wide grep finds zero links to it: only its own `page.tsx` and a comment in `core.tsx:14` mention `pcl-live`. No code change needed; route kept for debugging, still renders in the build (16/16 pages). |
| `landing.tsx`: `FeatureCard` + `IconBase`/`GlobeIcon`/`DocIcon`/`TerminalIcon`/`RouteIcon`/`BrainIcon` | Defined, never rendered: grep before removal found only their own definitions, zero uses repo-wide. Removed (~2.2k chars). |
| Landing stale copy (not code, but visibly wrong claims) | "One question. Seven lanes. Zero downtime." + "you never see a limit, a quota, or an error" is false today: exactly one model (`credon`), the mesh is effectively off (needs `NEXT_PUBLIC_*` keys, none set), and DeepSeek 402 quota errors exist. Rewrote to "One question. One Credon mind." + one model backed by a 3-provider fallback chain (DeepSeek → Groq → Gemini), with a link to `/status`; stats now "1 model — Credon" / "3 providers in the fallback chain" / "Live provider status" / "₹0 forever tier"; `MeshFlow` lanes are now DeepSeek/Groq/Gemini with an honest fallback caption. "Real sessions. Real outputs." → "What a session looks like." (the transcripts are hard-coded mocks, not real sessions). Nav "Models" + footer "Model family" → "Under the hood"; the `#models` anchor is kept so no link breaks. No redesign, no dead links found (all footer/nav links resolve to real routes/anchors). |

### G3. Expense-calculator skill (entry point, not a calculator)

`skills-panel.tsx`: new "Expense calculator" card (₹ glyph), `SkillId`
extended with `"expense-calculator"`. It runs through the existing
`handleRunSkill` → Agent mode path — no `workspace.tsx` change was needed
(`handleRunSkill` is skill-agnostic; verified by reading it). The goal is
shaped for a 19-year-old engineering student with student-life categories
(food, travel, phone/data, study material, fun) and a monthly budget view;
income/expenses typed in the card ride as context, and with the box empty
the goal tells the agent to ask one short question first (monthly income +
top 3 spending categories) instead of guessing numbers. The card copy says
it runs through Agent mode and needs a working model key, and will say so
instead of faking it. No calculator UI or logic was built here — the parent
builds the calculator directly as an artifact; this is the Credon entry
point for later.

### G4. Deliberately left (out of this worker's scope, or already gone)

| Item | Why it stays / was not touched |
|---|---|
| Model picker UI (§A2 HIDE) | Lives in `workspace.tsx:1544/1579` (`selectedModel` state) — outside worker F's allowed files. Verdict stands; needs the coordinator or a worker allowed to touch `workspace.tsx`. |
| Notifications toggle (§C.6 CUT) | Already gone — `settings-modal.tsx` has only two toggles, "Live web search" and "Spoken replies"; every remaining "notify" hit is the `onNotify` toast callback. Nothing to cut. |
| Tasks modal / slash commands HIDE (§A2) | Live in `workspace.tsx`, outside allowed files — not edited. |
| Backend endpoint cuts (§C.1–4: v1 `/generate/*`, `/ingest/bulk`, `/ingest/pdf-academic`, `/notifications/*`, `/agent/files`, `/cognitive/teach|feedback`, `/api/suggestions`, `/cognitive/think/stream`, `push_notify.py`/`push_store.py`) | Backend files, outside worker F's frontend scope — still open for the coordinator's decision. |
| Favicon + `src/app/icon.svg` | Untouched per the task (SVG logo stays the favicon). |
| `frontend/out/` (tracked static export) | The build rewrote it and `rm -rf frontend/out` briefly deleted tracked files; restored with `git checkout -- frontend/out`. `tsconfig.tsbuildinfo` was also restored to HEAD (it had been dirtied by a concurrent worker's run before this worker's `tsc`; it regenerates on the next typecheck). |

## F. Things I could not verify

- **Phone behaviour** (avatar animation, action-row visibility, PDF attach +
  preview on Swapnil's phone): not verifiable from this VM; owned by the
  frontend worker.
- **Live backend state after these removals**: the deletions are uncommitted
  and unpushed, so the live Render backend is unchanged. A re-probe of
  `/health/providers` and the exam-prep flow is needed after the coordinator
  pushes.
- **Whether any external client calls the uncalled endpoints** (e.g. someone
  curling `/api/suggestions` or `/agent/files`): no evidence in the repo
  either way; that is why they are flagged, not deleted.
- **`/health/mesh` consumers**: no in-repo caller; an external monitor could
  exist. Same reason for flag-not-delete.

## H. Round 4 — skills as packages, document skills, decision core, TTS, OCR, landing, avatar/Activity fixes (1 Dec 2026 ~22:15–22:35 IST)

One slice, nine workers + coordinator integration. Verification for the
slice: `npx tsc --noEmit` clean; production build passes (16 routes);
backend suite 93 passed (51 pre-existing + 42 new decision-policy tests;
`test_free_model_fallback::test_all_providers_fail_gives_honest_fallback_not_crash`
is a pre-existing order-dependent flake — fails once in a full run, passes
alone and on re-run, in a file no round-4 worker touched).

### H1. What landed

- **Landing redesign (H):** character-led hero, honest capability grid,
  plain-truth box (no trained model yet), working hero composer → `/app`.
- **Skills as packages (I):** 14 SKILL.md packages + stdlib registry +
  intent hook (`metadata.suggested_skill`, threshold 0.70, margin 0.08,
  never changes routing) + CSV summariser (real stats, no model) +
  skills-panel In:/Out: contracts on all 10 panel cards. Coordinator
  addition: the UI now consumes the hint — a dismissible "Run skill?"
  chip above the composer (`workspace.tsx` `renderSkillHint`, agent-mode
  skills only).
- **Document skills (J):** DOCX/PPTX/XLSX read + write, stdlib only,
  LibreOffice-validated, `POST /api/v1/documents/*`.
- **Avatar + occlusion (K):** header collapses to a 27px chip past 72px
  scroll (full hit area kept — see Q), forced full while streaming,
  reaction bubble suppressed while collapsed; avatar depth/gloss/happy
  eyes/hairline edge.
- **Chat + PDF polish (L):** `.credon-answer` rhythm, numbered tappable
  sources, Q&A air gaps + citation hairline in PDF exports.
- **Decision audit (M, read-only):** `/tmp/decision-audit.md` — ~19 asks,
  ~10 silent guesses, 2 dead confirmations. Top finding (#1) fixed in
  this slice (skill-hint chip). Rest are follow-ups, not shipped here:
  mode pre-choice, silent skill no-ops, "yes" = suggestion 1, look-command
  swallowing, image-gen swallowing, agent plan approval (partly covered
  by P's plan gate), ambiguity as tappable chips, expense income ask
  timing, 1-model picker.
- **TTS (N):** new `lib/speech.ts` engine (runtime voice pick, Hinglish →
  Hindi voice, chunking, speed 0.75–1.5×, Stop state). Coordinator applied
  N's exact `message.tsx` integration edits. Edge neural TTS is the
  later opt-in; Google Cloud TTS / Piper rejected (see §A2).
- **OCR (O):** flag-gated `services/ocr.py` + `ingest.py` wiring (flag OFF
  = today's behaviour). Docker + Tesseract recommended; deploy shape NOT
  changed (Swapnil/parent decision). OCR.space free tier is the interim
  option. Evaluation at `/tmp/ocr-evaluation.md`.
- **Decision core (P):** `services/decision_policy.py` + agent executor
  gates + approval endpoints + panel ApprovalCards (see §A2/B2). Chat-route
  `decide()` wiring deliberately left for later; resume-after-approval
  needs a `workspace.tsx` hook (user re-sends the goal for now); no real
  send tool yet.
- **Coordinator fixes in this slice:** Refinery contradiction detector
  (numbers must quantify a noun — Swapnil's "joins sql 3 vs 4 AND 2 vs 4"
  noise is now one flag per thing); `subject_search_query` drop-words
  ("Do you know chatgpt" → `"chatgpt"`, was `"know chatgpt"` → dictionary
  definitions); `_is_imperative_fragment` (page-heading main points);
  `search_hint` steering + franchise meaning for transformers.

### H2. The 4-avatar bug — root cause (Q, 1 Dec ~22:33 IST)

Swapnil's 22:22 screenshot showed FOUR identical 3D avatars in a row.
The React tree does not render 4: the live bundle (round 3, `7e7c7c8`)
has exactly one header mount (`size:44`), one `<svg>` per component, and
the picker (the only 4-avatar render) passes distinct looks at `size:40`
and returns `null` when closed; no historical version ever rendered 4
header avatars. The "Ready" pill sat between avatars 2 and 3 — impossible
for real layout. Conclusion: a **paint artefact** — the header button was
the only element combining `backdrop-filter: blur(12px)` with an
infinitely animating child, the textbook Android Chrome ghost-copy
trigger. Fixed by removing the backdrop-filter (solid surface now) and
deleting the look picker. GPU compositing can't be reproduced in this VM,
so Swapnil's phone must confirm it after deploy; if ghosts recur, the
next step is disabling the idle-bob animation on the header instance.

### H3. Still open after round 4 (not shipped)

- Chat-route `decide()` wiring; resume-after-approval; real send tool.
- OCR deploy decision (Docker + Tesseract vs OCR.space interim).
- Edge neural TTS as an opt-in "Neural voice" toggle.
- Decision-audit items M #2–#10 (see H1).
- Stream endpoint has no CSV branch (composer can't attach CSV today);
  the panel's CSV answers land in a per-user `csv-skill` session.
- Model picker UI + Tasks modal / slash-commands HIDE verdicts (§A2) —
  still open; they live in `workspace.tsx`.
- Uncalled backend endpoints (§C.1–4) — product call, not deleted.
- iOS home-screen PNG (upload via GitHub web UI); black-C logo question
  still open with Swapnil.
