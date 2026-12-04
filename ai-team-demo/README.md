# Credon AI Team — demo

Free open-source AIs working together like a developer group. Each AI has a
role, they share one workspace folder, and a conductor (`team.py`) passes
work between them. Built with CrewAI (sequential process).

## The team

| Role | Job | Output |
|---|---|---|
| Planner | Reads the request, writes a 3–4 step plan | `workspace/plan.md` |
| Coder | Writes the app from the plan | `workspace/streak_tracker.py` |
| Tester | Writes pytest tests | `workspace/tests/test_streak_tracker.py` |
| Conductor (this script, not an AI) | Runs pytest for real | `workspace/test-report.md` |
| Reviewer | Reads code + test report: SHIP IT or NEEDS FIX | `workspace/review.md` |
| Judge | Scores the result 0–1 against the original request | `workspace/verdict.md` |

The demo task: build a **study streak tracker** CLI in Python — `add
<minutes>`, `streak`, `total`, `reset`, data in `streaks.json`. One fix loop
max: if the reviewer finds a real bug, the coder gets one more turn, then
the team moves on and the judge scores whatever exists.

The shared workspace is `workspace/` — it also holds `tasks.md`, a
checklist the conductor owns, so it never lies about what is done.

## Which model runs each role

| Role | Ollama (local, no key) | Groq (free tier) |
|---|---|---|
| Planner | qwen3:8b | openai/gpt-oss-20b |
| Coder | qwen3-coder:8b | openai/gpt-oss-20b |
| Tester | qwen3-coder:8b | openai/gpt-oss-20b |
| Reviewer | qwen3:8b | openai/gpt-oss-20b |
| Judge | qwen3:8b (stand-in) | openai/gpt-oss-20b (stand-in) |

Why Groq runs gpt-oss-20b and not Qwen3 8B: Qwen3 8B is **not hosted on
Groq** (checked 4 Dec 2026 on console.groq.com/docs/models).
`qwen/qwen3-32b` was retired in July 2026 and Llama 3.3 70B / 3.1 8B are
Enterprise now. The free production models are `openai/gpt-oss-20b` and
`openai/gpt-oss-120b` — gpt-oss-20b is the fast, reasoning, free-tier one.
Override with `AI_TEAM_GROQ_MODEL` / `AI_TEAM_GROQ_CODER_MODEL`
(e.g. `qwen/qwen3.8-27b`, a preview model, for the coder).

## How to run it

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Option 1 — Groq free tier (fast, needs a free key, no card):
# get one at https://console.groq.com/keys
GROQ_API_KEY=<your key> python team.py

# Option 2 — Ollama on your laptop (no key at all):
ollama pull qwen3:8b qwen3-coder:8b
AI_TEAM_BACKEND=ollama python team.py

# No key, no model — proves the pipeline with canned outputs:
python team.py --stub

# Build the crews and print the shape, don't run:
python team.py --check
```

The Groq key comes from the `GROQ_API_KEY` env var only. Never put a key
in the code, the workspace, or a commit.

## The judge swap point

The judge is meant to be **Credon v1** — Swapnil's own Granite 4.2 8B
fine-tune (training on Kaggle). Until it is ready, Qwen3 8B / gpt-oss-20b
stands in. When v1 is served, change **one line** in `team.py`:

```python
JUDGE_MODEL = "ollama/credon-v1"
```

Nothing else changes.

## Troubleshooting

- `GROQ_API_KEY is not set` — set the env var (see above) or use
  `AI_TEAM_BACKEND=ollama`.
- `Invalid port` from httpx when the Ollama backend starts — your shell's
  `NO_PROXY` contains bracketed IPv6 addresses that httpx can't parse.
  Run with a clean value: `env -u no_proxy -u NO_PROXY
  AI_TEAM_BACKEND=ollama python team.py` (sandbox/proxied shells only;
  a normal laptop doesn't have this problem).

## Honest limits

- **Errors multiply.** Four agents in a chain, each ~80% reliable, means
  the chain is only ~40% reliable. Tasks are kept short, with examples in
  the prompt and a max-iteration cap (`MAX_ITER = 3`), for exactly this
  reason.
- **Groq's free budget is small for a team.** About 200k tokens/day per
  model. Four chatty agents burn it in a few runs. Backstories are kept
  to one or two sentences on purpose — long backstories add hundreds of
  prompt tokens per turn and overwhelm 7–8B models.
- **It won't match the closed AIs** on hard reasoning. It wins on cost
  (Rs 0), privacy, and ownership — not on raw smarts.
- **No shared brain.** Agents share files and text, not understanding.
  If the planner writes a vague plan, the coder guesses. The judge can
  only catch what it can see.
- **Credon v1 as judge is only as good as its 500 examples.** It judges
  style and format well; it can't verify deep correctness it was never
  trained on.
- **The fix loop was not live-tested** (it needs a real model run). The
  main chain — plan, code, tests, pytest, review, verdict — was verified
  end to end with `--stub`. The live Groq run was not tested in the
  sandbox (no key there); run it with your own key.
