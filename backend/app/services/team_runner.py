"""Credon AI Team — lean sequential runner (no CrewAI).

Wires the ai-team-demo crew into Credon itself, minus the part that
does not fit Render's free tier: ``import crewai`` alone is 156.8 MB
RSS (744 MB installed) while the backend alone already imports at
102 MB RSS, so the full CrewAI crew cannot run on 512 MB. This runner
calls Groq directly with the SAME role prompts, the SAME workspace
files and the SAME one-fix-loop shape as the demo — same behaviour,
zero new dependencies.

Source of the prompts and stub outputs: ``ai-team-demo/team.py``
(roles, task prompts, STUB_* constants). That file is NOT imported
here — it lives outside ``backend/`` and imports crewai — so the
prompts/stubs are copied below with a citation.

Roles, in order:
    Planner  -> plan.md               (3-4 step plan)
    Coder    -> solution.py           (ONE Python file, stdlib only)
    Tester   -> tests/test_solution.py (pytest, run for real by the conductor)
    Reviewer -> review.md             (SHIP IT or NEEDS FIX, one fix loop max)
    Judge    -> verdict.md            (score 0-1 against the original request)

The conductor (this module) runs pytest for real and owns tasks.md,
so the checklist never lies. All roles use gpt-oss-20b on Groq now;
the judge is the only role that uses JUDGE_MODEL (see the swap point
below). Key comes from the GROQ_API_KEY env var only, via
``app.services.models`` — never put a key in this file.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator

from app.services.models import _generate_cloud_sync, format_model_error

# ---------------------------------------------------------------------------
# JUDGE SWAP POINT — change this ONE line when Credon v1 is ready.
#
# The judge is meant to be Credon v1 (Swapnil's own Granite 4.2 8B
# fine-tune, currently training on Kaggle). Until it exists,
# gpt-oss-20b on Groq stands in. When v1 is served, swap this line to:
#     JUDGE_MODEL = "ollama/credon-v1"
# (the local Ollama model name) and nothing else changes — the judge
# is the only role that uses JUDGE_MODEL.
# ---------------------------------------------------------------------------
JUDGE_MODEL = os.environ.get("AI_TEAM_JUDGE_MODEL", "openai/gpt-oss-20b")

_GROQ_MODEL = "groq:openai/gpt-oss-20b"

# The job the team is asked to do when no task is given — verbatim
# from ai-team-demo/team.py (REQUEST).
DEFAULT_TASK = (
    "Build a study streak tracker command-line app in Python. "
    "It tracks daily study minutes, shows the current streak of consecutive "
    "days studied, stores data in a JSON file, and has four commands: "
    "add <minutes>, streak, total, reset."
)

MAX_TASK_CHARS = 500
LLM_TIMEOUT_SEC = 90          # per LLM call
RUN_DEADLINE_SEC = 600        # whole run, aborted cleanly past this
MAX_LLM_CALLS = 8             # planner/coder/tester/reviewer/judge + fix + re-review
PYTEST_TIMEOUT_SEC = 120

# Same workspace root as app/routes/agent.py — team runs live under the
# session workspace so GET /api/v1/agent/file serves them.
_WORKSPACES = Path(__file__).resolve().parents[2] / "data" / "workspaces"

# Step ids/titles are part of the frozen SSE contract with the frontend.
STEPS: list[tuple[int, str]] = [
    (1, "Planner — plan the build"),
    (2, "Coder — write the code"),
    (3, "Tester — write the tests"),
    (4, "Reviewer — review code + test report"),
    (5, "Judge — score the result"),
]
_STEP_TITLES = dict(STEPS)


class TeamRunError(Exception):
    """An honest, user-facing reason a team run stopped."""


# ---------------------------------------------------------------------------
# Prompts — generalised from ai-team-demo/team.py to any task text.
# Kept short on purpose: Groq's free budget is ~200k tokens/day.
# ---------------------------------------------------------------------------
def _planner_prompt(task: str) -> str:
    return (
        "Read this request and write a build plan of 3-4 steps, nothing more.\n\n"
        f"Request: {task}"
    )


def _coder_prompt(task: str, plan: str) -> str:
    return (
        "Build the request below as ONE Python file named solution.py, "
        "following the plan. Use only the standard library. Output ONLY "
        "the complete Python code in one ```python fenced block, no explanation.\n\n"
        f"Request: {task}\n\nPlan:\n{plan}"
    )


def _tester_prompt(task: str, code: str) -> str:
    return (
        "Write pytest tests for solution.py. Cover the happy path and one "
        "edge case. Use tmp_path so tests never touch real data. Output "
        "ONLY the complete test code in one ```python fenced block.\n\n"
        f"Request: {task}\n\nCode:\n{code}"
    )


def _reviewer_prompt(code: str, test_report: str) -> str:
    return (
        "Review the code and the pytest report below. Start your review "
        "with exactly one line: SHIP IT (code is good) or NEEDS FIX (real "
        "bug found), then list at most 3 issues, or say there are none.\n\n"
        f"Pytest report:\n{test_report}\n\nCode:\n{code}"
    )


def _fix_prompt(review: str, code: str) -> str:
    return (
        "Fix the code in solution.py. Change ONLY what the review below "
        "asks for, nothing else. Output ONLY the complete fixed Python "
        "code in one ```python fenced block.\n\n"
        f"Review:\n{review}\n\nCode:\n{code}"
    )


def _judge_prompt(task: str) -> str:
    return (
        "Score the finished work 0-1 against the original request. "
        "0 = not what was asked, 1 = exactly what was asked. "
        "Give the score first (e.g. Score: 0.9), then one short reason.\n\n"
        f"Original request: {task}"
    )


# ---------------------------------------------------------------------------
# Stub mode — canned outputs copied from ai-team-demo/team.py, so the
# pipeline (files, extraction, pytest, review loop) can be verified
# with no key, no model, no network. The canned code and tests are
# real and must pass pytest. One adaptation: the demo's tests point
# at ``streak_tracker.py``; here the code file is ``solution.py``.
# ---------------------------------------------------------------------------
STUB_PLAN = """# Plan — study streak tracker

1. CLI with add/streak/total/reset, data in streaks.json.
2. Streak counts consecutive days with minutes > 0 ending today.
3. Pytest tests for add, streak, total, reset using tmp_path.
4. Review the code and test report, then score it.
"""

STUB_CODE = '''"""Study streak tracker — small CLI. Data lives in streaks.json."""

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

DATA_FILE = Path("streaks.json")


def load():
    if not DATA_FILE.exists():
        return {"days": {}}
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def save(data):
    DATA_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def add(minutes):
    data = load()
    today = date.today().isoformat()
    data["days"][today] = data["days"].get(today, 0) + minutes
    save(data)
    print(f"Added {minutes} minutes for {today}.")


def streak():
    data = load()
    days = data["days"]
    count = 0
    day = date.today()
    while days.get(day.isoformat(), 0) > 0:
        count += 1
        day -= timedelta(days=1)
    print(f"Current streak: {count} day(s).")
    return count


def total():
    minutes = sum(load()["days"].values())
    print(f"Total studied: {minutes} minutes.")
    return minutes


def reset():
    save({"days": {}})
    print("All data cleared.")


def main():
    parser = argparse.ArgumentParser(description="Study streak tracker")
    sub = parser.add_subparsers(dest="command", required=True)
    add_p = sub.add_parser("add")
    add_p.add_argument("minutes", type=int)
    sub.add_parser("streak")
    sub.add_parser("total")
    sub.add_parser("reset")
    args = parser.parse_args()
    if args.command == "add":
        add(args.minutes)
    elif args.command == "streak":
        streak()
    elif args.command == "total":
        total()
    elif args.command == "reset":
        reset()


if __name__ == "__main__":
    main()
'''

STUB_TESTS = '''"""Tests for the study streak tracker."""

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

TRACKER = Path(__file__).resolve().parent.parent / "solution.py"


def run(*args, cwd):
    return subprocess.run(
        [sys.executable, str(TRACKER), *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    )


def test_add_and_total(tmp_path):
    run("add", "45", cwd=tmp_path)
    out = run("total", cwd=tmp_path)
    assert "45" in out.stdout


def test_streak_counts_today(tmp_path):
    run("add", "30", cwd=tmp_path)
    out = run("streak", cwd=tmp_path)
    assert "1 day" in out.stdout


def test_streak_breaks_on_gap(tmp_path):
    data = {"days": {(date.today() - timedelta(days=2)).isoformat(): 20}}
    (tmp_path / "streaks.json").write_text(json.dumps(data))
    out = run("streak", cwd=tmp_path)
    assert "0 day" in out.stdout


def test_reset_clears_everything(tmp_path):
    run("add", "60", cwd=tmp_path)
    run("reset", cwd=tmp_path)
    out = run("total", cwd=tmp_path)
    assert "0 minutes" in out.stdout
'''

STUB_REVIEW = """SHIP IT

No bugs found. One nit: `reset` clears data without asking — fine for a
demo, worth a confirmation prompt in a real app.
"""

STUB_VERDICT = """Score: 0.9

The tracker does everything asked: add, streak, total, reset, JSON storage.
Docked 0.1 only because reset has no confirmation.
"""


# ---------------------------------------------------------------------------
# Conductor helpers
# ---------------------------------------------------------------------------
def extract_fenced(text: str, lang: str = "python") -> str:
    """Pull the first ```lang fenced block out of a model's raw output.

    Returns the whole text unchanged if there is no fence.
    Copied from ai-team-demo/team.py.
    """
    match = re.search(rf"```{lang}\s*\n(.*?)```", text, re.DOTALL)
    return match.group(1).strip() + "\n" if match else text.strip() + "\n"


def parse_score(text: str) -> float | None:
    """First ``Score: <0-1>`` line in a verdict, else None — never invent one."""
    match = re.search(r"Score:\s*([01](?:\.\d+)?)", text or "", re.I)
    if not match:
        return None
    try:
        return max(0.0, min(1.0, float(match.group(1))))
    except ValueError:
        return None


def _judge_model() -> str:
    """Model string for the judge role. A bare ``ollama/...`` swap value
    is used as-is; anything else is a Groq model id."""
    if JUDGE_MODEL.startswith("ollama/"):
        return JUDGE_MODEL
    return f"groq:{JUDGE_MODEL}"


def _call_llm(messages: list[dict[str, str]], model: str) -> str:
    """One Groq call via the shared helper (round-4.2 token budget +
    reasoning_effort="low" already handled inside models.py)."""
    return _generate_cloud_sync(
        messages, model, timeout=LLM_TIMEOUT_SEC, temperature=0.2
    )


def _write_tasks_md(run_ws: Path, task: str, done: set[str]) -> None:
    """The shared checklist. The conductor owns it, so it never lies."""
    steps = ["plan", "code", "tests", "pytest", "review", "verdict"]
    lines = [f"# Tasks — {task[:80]}", ""]
    for step in steps:
        lines.append(f"- [{'x' if step in done else ' '}] {step}")
    lines += ["", f"Backend: groq (judge model: {JUDGE_MODEL})", ""]
    (run_ws / "tasks.md").write_text("\n".join(lines), encoding="utf-8")


def run_pytest(run_ws: Path) -> tuple[bool, str]:
    """Run the team's pytest suite for real. Returns (passed, report)."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "-q"],
        cwd=run_ws,
        capture_output=True,
        text=True,
        timeout=PYTEST_TIMEOUT_SEC,
    )
    passed = result.returncode == 0
    report = (
        "# Test report\n\n"
        f"Result: {'PASS' if passed else 'FAIL'}\n\n"
        f"```\n{(result.stdout + result.stderr).strip()}\n```\n"
    )
    (run_ws / "test-report.md").write_text(report, encoding="utf-8")
    return passed, report


# ---------------------------------------------------------------------------
# The run — a generator yielding SSE event dicts (the route turns them
# into ``data: {...}`` frames and enriches file objects with download
# URLs). Files only: no deploy, no submit, no external action, and no
# shell beyond the pytest subprocess above.
# ---------------------------------------------------------------------------
LlmFn = Callable[[list[dict[str, str]], str], str]


def run_team(
    user_id: str,
    session_id: str,
    task: str = "",
    stub: bool = False,
    llm: LlmFn | None = None,
    workspace_root: Path | None = None,
) -> Iterator[dict[str, Any]]:
    """Run the team for one task, yielding SSE event dicts.

    ``llm`` is an injectable ``(messages, model) -> str`` callable for
    tests; when None the real Groq call is used. ``workspace_root``
    overrides the workspaces dir (tests use a temp dir).
    """
    task = (task or "").strip() or DEFAULT_TASK
    if len(task) > MAX_TASK_CHARS:
        raise ValueError(f"Task is too long ({len(task)} chars, max {MAX_TASK_CHARS}).")

    run_id = uuid.uuid4().hex[:8]
    root = Path(workspace_root) if workspace_root else _WORKSPACES
    run_ws = root / user_id / session_id / "team" / run_id
    (run_ws / "tests").mkdir(parents=True, exist_ok=True)

    deadline = time.monotonic() + RUN_DEADLINE_SEC
    llm_calls = 0
    files: list[str] = []  # rel paths (to the session workspace), in order

    def rel(path: Path) -> str:
        return str(path.relative_to(run_ws.parent.parent.parent))

    def file_info(path: Path) -> dict[str, Any]:
        text = path.read_text(encoding="utf-8", errors="replace")
        return {
            "path": rel(path),
            "size": path.stat().st_size,
            "preview": text[:1200],
        }

    def write(rel_path: str, content: str) -> Path:
        path = run_ws / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        files.append(rel(path))
        return path

    def call_llm(role: str, prompt: str, model: str) -> str:
        nonlocal llm_calls
        if time.monotonic() > deadline:
            raise TeamRunError(
                "Team run stopped: the 10-minute run deadline was reached "
                "before the run finished."
            )
        if llm_calls >= MAX_LLM_CALLS:
            raise TeamRunError(
                "Team run stopped: the 8-LLM-call limit for one run was reached."
            )
        llm_calls += 1
        fn = llm if llm is not None else _call_llm
        text = (fn([{"role": "user", "content": prompt}], model) or "").strip()
        if not text:
            # Never invent a file or a score from an empty completion.
            detail = format_model_error()
            raise TeamRunError(
                f"The {role} step got no usable answer from the AI model"
                + (f" ({detail})" if detail else
                   " (Groq returned no text — check GROQ_API_KEY and the Groq status)")
                + " — the run stopped with nothing invented."
            )
        return text

    def step_start(step_id: int, title: str | None = None) -> dict[str, Any]:
        return {
            "type": "step_start",
            "step_id": step_id,
            "kind": "code",
            "title": title or _STEP_TITLES[step_id],
        }

    def step_done(step_id: int, terminal: list[str]) -> dict[str, Any]:
        return {
            "type": "step_done",
            "step_id": step_id,
            "terminal": terminal[:3],
        }

    def done_event(
        verdict: dict[str, Any] | None = None,
        error: str | None = None,
        answer: str = "",
    ) -> dict[str, Any]:
        event: dict[str, Any] = {
            "type": "done",
            "run_id": run_id,
            "files": list(dict.fromkeys(files)),
            "answer": answer,
        }
        if error is not None:
            event["error"] = error
        else:
            event["verdict"] = verdict or {"score": None, "text": ""}
        return event

    try:
        yield {
            "type": "plan",
            "goal": task,
            "steps": [
                {"id": sid, "kind": "code", "title": title}
                for sid, title in STEPS
            ],
        }

        # 1 — Planner
        yield step_start(1)
        if stub:
            plan_text = STUB_PLAN
        else:
            plan_text = call_llm("planner", _planner_prompt(task), _GROQ_MODEL)
        plan_path = write("plan.md", plan_text if plan_text.endswith("\n") else plan_text + "\n")
        _write_tasks_md(run_ws, task, {"plan"})
        yield {"type": "file", "step_id": 1, "file": file_info(plan_path)}
        yield step_done(1, ["Plan written to plan.md."])

        # 2 — Coder
        yield step_start(2)
        if stub:
            code_text = extract_fenced(f"```python\n{STUB_CODE}```\n")
        else:
            code_text = extract_fenced(
                call_llm("coder", _coder_prompt(task, plan_text), _GROQ_MODEL)
            )
        code_path = write("solution.py", code_text)
        _write_tasks_md(run_ws, task, {"plan", "code"})
        yield {"type": "file", "step_id": 2, "file": file_info(code_path)}
        yield step_done(2, ["solution.py written."])

        # 3 — Tester
        yield step_start(3)
        if stub:
            tests_text = extract_fenced(f"```python\n{STUB_TESTS}```\n")
        else:
            tests_text = extract_fenced(
                call_llm("tester", _tester_prompt(task, code_text), _GROQ_MODEL)
            )
        tests_path = write("tests/test_solution.py", tests_text)
        _write_tasks_md(run_ws, task, {"plan", "code", "tests"})
        yield {"type": "file", "step_id": 3, "file": file_info(tests_path)}
        yield step_done(3, ["Tests written to tests/test_solution.py."])

        # Conductor — pytest, for real.
        yield {"type": "status", "stage": "working", "message": "Running pytest…"}
        passed, report = run_pytest(run_ws)
        _write_tasks_md(run_ws, task, {"plan", "code", "tests", "pytest"})
        yield {"type": "file", "step_id": 3, "file": file_info(run_ws / "test-report.md")}

        # 4 — Reviewer
        yield step_start(4)
        if stub:
            review_text = STUB_REVIEW
        else:
            review_text = call_llm(
                "reviewer", _reviewer_prompt(code_text, report), _GROQ_MODEL
            )
        review_path = write("review.md", review_text if review_text.endswith("\n") else review_text + "\n")
        yield {"type": "file", "step_id": 4, "file": file_info(review_path)}
        first_line = (review_text.strip().splitlines() or [""])[0]
        yield step_done(4, [f"Review: {first_line}"])

        # One fix loop max.
        if review_text.strip().startswith("NEEDS FIX"):
            yield step_start(2, "Coder — fix the code")
            if stub:
                # Stub review is SHIP IT, so this never runs in stub
                # mode; kept for symmetry with the live path.
                fixed_code = code_text
            else:
                fixed_code = extract_fenced(
                    call_llm("coder", _fix_prompt(review_text, code_text), _GROQ_MODEL)
                )
            code_text = fixed_code
            code_path = write("solution.py", code_text)
            yield {"type": "file", "step_id": 2, "file": file_info(code_path)}
            yield step_done(2, ["Fix applied to solution.py."])
            yield {"type": "status", "stage": "working", "message": "Re-running pytest after the fix…"}
            passed, report = run_pytest(run_ws)
            yield {"type": "file", "step_id": 3, "file": file_info(run_ws / "test-report.md")}
            yield step_start(4)
            review_text = call_llm(
                "reviewer", _reviewer_prompt(code_text, report), _GROQ_MODEL
            )
            review_path = write("review.md", review_text if review_text.endswith("\n") else review_text + "\n")
            yield {"type": "file", "step_id": 4, "file": file_info(review_path)}
            first_line = (review_text.strip().splitlines() or [""])[0]
            yield step_done(4, [f"Re-review: {first_line}"])

        _write_tasks_md(run_ws, task, {"plan", "code", "tests", "pytest", "review"})

        # 5 — Judge
        yield step_start(5)
        if stub:
            verdict_text = STUB_VERDICT
        else:
            verdict_text = call_llm("judge", _judge_prompt(task), _judge_model())
        verdict_path = write("verdict.md", verdict_text if verdict_text.endswith("\n") else verdict_text + "\n")
        yield {"type": "file", "step_id": 5, "file": file_info(verdict_path)}
        score = parse_score(verdict_text)
        reason = ""
        for line in verdict_text.strip().splitlines()[1:]:
            if line.strip():
                reason = line.strip()
                break
        if score is None:
            yield step_done(5, ["Judge finished but gave no parseable score."])
            raise TeamRunError(
                "The judge finished but gave no parseable score "
                "(expected a first line like 'Score: 0.9') — the run "
                "stopped rather than inventing one."
            )
        yield step_done(5, [f"Score: {score}."])
        _write_tasks_md(run_ws, task, {"plan", "code", "tests", "pytest", "review", "verdict"})
        answer = f"Team run done — score {score}/1" + (f": {reason}" if reason else ".")
        yield done_event(
            verdict={"score": score, "text": verdict_text.strip()},
            answer=answer,
        )
    except TeamRunError as exc:
        # tasks.md keeps whatever progress was recorded — the run
        # failed, the checklist must not be rewritten to pretend
        # nothing happened.
        yield done_event(error=str(exc), answer=str(exc))
    except Exception as exc:  # pytest timeout, disk error, ... — honest, no invention
        reason = f"Team run stopped: {type(exc).__name__}: {exc}"
        yield done_event(error=reason, answer=reason)
