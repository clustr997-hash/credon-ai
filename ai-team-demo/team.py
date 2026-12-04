"""Credon AI Team demo — free open-source AIs working like a developer group.

Five agents, one shared workspace, one conductor (this file) passing work
between them. CrewAI runs the team; the conductor runs the real tools
(pytest) and keeps the checklist honest.

    Planner  -> plan.md          (what to build, 3-4 steps)
    Coder    -> streak_tracker.py (the app)
    Tester   -> tests/ + test-report.md (pytest, run by the conductor)
    Reviewer -> review.md        (SHIP IT or NEEDS FIX, one fix loop max)
    Judge    -> verdict.md       (score 0-1 against the original request)

Run it:
    GROQ_API_KEY=... python team.py            # Groq free tier (default)
    AI_TEAM_BACKEND=ollama python team.py      # Ollama on your laptop, no key
    python team.py --stub                      # no key, no model: canned
                                               # outputs prove the pipeline
    python team.py --check                     # build the crews, don't run

The Groq key is read from the GROQ_API_KEY env var ONLY. Never put a key
in this file, in the workspace, or in any commit.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# One setting: which backend runs the models. "groq" (default) or "ollama".
# ---------------------------------------------------------------------------
BACKEND = os.environ.get("AI_TEAM_BACKEND", "groq").strip().lower()
if BACKEND not in ("groq", "ollama"):
    raise SystemExit('AI_TEAM_BACKEND must be "groq" or "ollama".')

# ---------------------------------------------------------------------------
# Role -> model map. The map differs per backend, honestly:
#
# Ollama (local, no key): the exact research pick.
#   Planner / Reviewer / Judge : qwen3:8b
#   Coder / Tester             : qwen3-coder:8b
#
# Groq (free tier, checked 4 Dec 2026 on console.groq.com/docs/models):
#   Qwen3 8B is NOT hosted on Groq, qwen/qwen3-32b was retired in July 2026,
#   and llama-3.3-70b / llama-3.1-8b are Enterprise now. The free production
#   models are openai/gpt-oss-20b (fast, reasoning, good at agentic work)
#   and openai/gpt-oss-120b. So on Groq every role defaults to gpt-oss-20b.
#   Override with AI_TEAM_GROQ_MODEL / AI_TEAM_GROQ_CODER_MODEL if you want
#   e.g. qwen/qwen3.8-27b (preview) for the coder.
# ---------------------------------------------------------------------------
MODELS = {
    "groq": {
        "planner": os.environ.get("AI_TEAM_GROQ_MODEL", "openai/gpt-oss-20b"),
        "coder": os.environ.get("AI_TEAM_GROQ_CODER_MODEL", "openai/gpt-oss-20b"),
        "tester": os.environ.get("AI_TEAM_GROQ_CODER_MODEL", "openai/gpt-oss-20b"),
        "reviewer": os.environ.get("AI_TEAM_GROQ_MODEL", "openai/gpt-oss-20b"),
        "judge": os.environ.get("AI_TEAM_GROQ_MODEL", "openai/gpt-oss-20b"),
    },
    "ollama": {
        "planner": "qwen3:8b",
        "coder": "qwen3-coder:8b",
        "tester": "qwen3-coder:8b",
        "reviewer": "qwen3:8b",
        "judge": "qwen3:8b",
    },
}

# ---------------------------------------------------------------------------
# JUDGE SWAP POINT — change this ONE line when Credon v1 is ready.
#
# The judge is meant to be Credon v1 (Swapnil's own Granite 4.2 8B fine-tune,
# currently training on Kaggle). Until it exists, Qwen3 8B (Ollama) /
# gpt-oss-20b (Groq) stands in. When v1 is served, swap this line to:
#     JUDGE_MODEL = "ollama/credon-v1"
# (the local Ollama model name) and nothing else changes.
# ---------------------------------------------------------------------------
JUDGE_MODEL = MODELS[BACKEND]["judge"]

# The job the team is asked to do.
REQUEST = (
    "Build a study streak tracker command-line app in Python. "
    "It tracks daily study minutes, shows the current streak of consecutive "
    "days studied, stores data in a JSON file, and has four commands: "
    "add <minutes>, streak, total, reset."
)

WORKSPACE = Path(__file__).resolve().parent / "workspace"
RAW = WORKSPACE / "_raw"

# Short backstories on purpose: long backstories add ~500-1200 prompt tokens
# per turn and overwhelm 7-8B models. Keep every prompt short and every task
# small — Groq's free budget is about 200k tokens/day per model.
MAX_ITER = 3                # no agent loops forever
MAX_EXECUTION_TIME = 600    # seconds per agent
CREW_MAX_RPM = 20           # stay inside Groq's free-tier rate limits


# ---------------------------------------------------------------------------
# LLM wiring (CrewAI LLM class, LiteLLM underneath)
# ---------------------------------------------------------------------------
def make_llm(role):
    """One LLM per role. Groq reads GROQ_API_KEY from the env var only."""
    from crewai import LLM

    model_id = JUDGE_MODEL if role == "judge" else MODELS[BACKEND][role]
    if BACKEND == "groq":
        key = os.environ.get("GROQ_API_KEY")
        if not key:
            raise SystemExit(
                "GROQ_API_KEY is not set.\n"
                "Get a free key at https://console.groq.com/keys (no card) and run:\n"
                "    GROQ_API_KEY=<your key> python team.py\n"
                "Or use the local backend instead (no key at all):\n"
                "    AI_TEAM_BACKEND=ollama python team.py"
            )
        return LLM(
            model=f"groq/{model_id}",
            api_key=key,
            temperature=0.2,
            max_tokens=2048,
        )
    return LLM(
        model=f"ollama/{model_id}",
        base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        temperature=0.2,
        max_tokens=2048,
        num_ctx=16384,  # small models silently drop instructions on short ctx
    )


# ---------------------------------------------------------------------------
# The team
# ---------------------------------------------------------------------------
def build_agents():
    from crewai import Agent

    def agent(role, goal, backstory, llm_role):
        return Agent(
            role=role,
            goal=goal,
            backstory=backstory,
            llm=make_llm(llm_role),
            max_iter=MAX_ITER,
            max_execution_time=MAX_EXECUTION_TIME,
            allow_delegation=False,
            verbose=False,
        )

    planner = agent(
        "Study App Planner",
        "Turn a short request into a build plan of 3-4 steps, nothing more.",
        "You plan small Python CLI apps. You write short plans, never long documents.",
        "planner",
    )
    coder = agent(
        "Python Developer",
        "Write small, correct, readable Python from the plan.",
        "You write small Python CLIs. You write complete files, no placeholders, no TODOs.",
        "coder",
    )
    tester = agent(
        "Python Tester",
        "Write pytest tests that prove the app works.",
        "You test small Python CLIs with pytest. You cover the happy path and one edge case.",
        "tester",
    )
    reviewer = agent(
        "Code Reviewer",
        "Read the code and the test report, call out real issues or say ship it.",
        "You review small Python code. You are strict about bugs, calm about style.",
        "reviewer",
    )
    judge = agent(
        "Credon Judge",
        "Score the finished work 0-1 against the original request.",
        "You judge finished work against the original ask, honestly. "
        "0 = not what was asked, 1 = exactly what was asked.",
        "judge",
    )
    return planner, coder, tester, reviewer, judge


def build_crews(agents):
    """Two crews. Build (plan -> code -> tests), then review (review -> judge).

    The reviewer must see the pytest report, and the report only exists after
    the conductor runs pytest — so the report is passed in at kickoff time
    via {test_report}, not baked into the task at build time.
    """
    from crewai import Crew, Process, Task

    planner, coder, tester, reviewer, judge = agents

    plan_task = Task(
        description="Read this request and write a build plan of 3-4 steps, nothing more.\n\nRequest: {request}",
        expected_output="A markdown plan with 3-4 numbered steps, each one short sentence.",
        agent=planner,
        output_file=str(RAW / "plan.md"),
    )
    code_task = Task(
        description=(
            "Build the study streak tracker as ONE Python file, following the plan. "
            "Data lives in a JSON file named streaks.json in the current folder. "
            "Commands: add <minutes> (adds minutes for today), streak (consecutive days "
            "with minutes > 0 ending today), total (sum of all minutes), reset (clear all data). "
            "Use only the standard library. Output ONLY the complete Python code in one "
            "```python fenced block, no explanation."
        ),
        expected_output="The complete Python code in a single ```python fenced block.",
        agent=coder,
        context=[plan_task],
        output_file=str(RAW / "code.md"),
    )
    test_task = Task(
        description=(
            "Write pytest tests for the tracker. Cover: adding minutes, the streak "
            "count, the total, and reset. Use tmp_path so tests never touch real data. "
            "Output ONLY the complete test code in one ```python fenced block."
        ),
        expected_output="Complete pytest code in a single ```python fenced block.",
        agent=tester,
        context=[plan_task, code_task],
        output_file=str(RAW / "tests.md"),
    )
    build_crew = Crew(
        agents=[planner, coder, tester],
        tasks=[plan_task, code_task, test_task],
        process=Process.sequential,
        max_rpm=CREW_MAX_RPM,
        verbose=False,
    )

    review_task = Task(
        description=(
            "Review the tracker code and the pytest report below. Start your review "
            "with exactly one line: SHIP IT (code is good) or NEEDS FIX (real bug found), "
            "then list at most 3 issues, or say there are none.\n\n"
            "Pytest report:\n{test_report}"
        ),
        expected_output="First line SHIP IT or NEEDS FIX, then at most 3 short issues.",
        agent=reviewer,
        context=[code_task, test_task],
        output_file=str(RAW / "review.md"),
    )
    judge_task = Task(
        description=(
            "Score the finished tracker 0-1 against the original request. "
            "0 = not what was asked, 1 = exactly what was asked. "
            "Give the score first (e.g. Score: 0.9), then one short reason.\n\n"
            "Original request: {request}"
        ),
        expected_output="First line 'Score: <0-1>', then one short reason.",
        agent=judge,
        context=[plan_task, code_task, test_task, review_task],
        output_file=str(RAW / "verdict.md"),
    )
    review_crew = Crew(
        agents=[reviewer, judge],
        tasks=[review_task, judge_task],
        process=Process.sequential,
        max_rpm=CREW_MAX_RPM,
        verbose=False,
    )
    return build_crew, review_crew, plan_task, code_task, test_task, review_task, judge_task


def build_fix_crew(coder, review_task):
    """One fix turn: the coder fixes exactly what the reviewer flagged.

    One fix loop max, then the team moves on regardless — the judge scores
    whatever exists after the fix.
    """
    from crewai import Crew, Process, Task

    fix_task = Task(
        description=(
            "Fix the tracker code. Change ONLY what the review below asks for, "
            "nothing else. Output ONLY the complete fixed Python code in one "
            "```python fenced block.\n\nReview:\n{review}"
        ),
        expected_output="The complete fixed Python code in a single ```python fenced block.",
        agent=coder,
        context=[review_task],
        output_file=str(RAW / "code.md"),
    )
    return Crew(
        agents=[coder],
        tasks=[fix_task],
        process=Process.sequential,
        max_rpm=CREW_MAX_RPM,
        verbose=False,
    )


# ---------------------------------------------------------------------------
# Conductor helpers: files, extraction, pytest, checklist
# ---------------------------------------------------------------------------
def extract_fenced(text, lang="python"):
    """Pull the first ```lang fenced block out of an agent's raw output.

    Agents wrap code in fences; the file on disk must be clean code.
    Returns the whole text unchanged if there is no fence.
    """
    match = re.search(rf"```{lang}\s*\n(.*?)```", text, re.DOTALL)
    return match.group(1).strip() + "\n" if match else text.strip() + "\n"


def read_raw(name):
    path = RAW / name
    return path.read_text(encoding="utf-8") if path.exists() else ""


def write_tasks_md(done):
    """The shared checklist. The conductor owns it, so it never lies."""
    steps = ["plan", "code", "tests", "pytest", "review", "verdict"]
    lines = ["# Tasks — study streak tracker", ""]
    for step in steps:
        lines.append(f"- [{'x' if step in done else ' '}] {step}")
    lines += ["", f"Backend: {BACKEND} (judge model: {JUDGE_MODEL})", ""]
    (WORKSPACE / "tasks.md").write_text("\n".join(lines), encoding="utf-8")


def run_pytest():
    """Run the tracker's pytest suite for real. Returns (passed, report)."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "-q"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
        timeout=120,
    )
    passed = result.returncode == 0
    report = (
        "# Test report\n\n"
        f"Result: {'PASS' if passed else 'FAIL'}\n\n"
        f"```\n{(result.stdout + result.stderr).strip()}\n```\n"
    )
    (WORKSPACE / "test-report.md").write_text(report, encoding="utf-8")
    return passed, report


def materialise():
    """Turn the agents' raw outputs into the real workspace files."""
    (WORKSPACE / "tests").mkdir(parents=True, exist_ok=True)
    (WORKSPACE / "plan.md").write_text(read_raw("plan.md"), encoding="utf-8")
    (WORKSPACE / "streak_tracker.py").write_text(
        extract_fenced(read_raw("code.md")), encoding="utf-8"
    )
    (WORKSPACE / "tests" / "test_streak_tracker.py").write_text(
        extract_fenced(read_raw("tests.md")), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Stub mode: canned outputs, same conductor steps. No key, no model, no
# network — it proves the pipeline (files, extraction, pytest, review loop)
# end to end. The canned code and tests are real and must pass pytest.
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

TRACKER = Path(__file__).resolve().parent.parent / "streak_tracker.py"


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


def run_stub():
    """Full pipeline with canned outputs. No model, no network."""
    (WORKSPACE / "tests").mkdir(parents=True, exist_ok=True)
    (RAW / "plan.md").write_text(STUB_PLAN, encoding="utf-8")
    (RAW / "code.md").write_text(f"```python\n{STUB_CODE}```\n", encoding="utf-8")
    (RAW / "tests.md").write_text(f"```python\n{STUB_TESTS}```\n", encoding="utf-8")
    materialise()
    write_tasks_md({"plan", "code", "tests"})
    passed, _report = run_pytest()
    write_tasks_md({"plan", "code", "tests", "pytest"})
    (WORKSPACE / "review.md").write_text(STUB_REVIEW, encoding="utf-8")
    (WORKSPACE / "verdict.md").write_text(STUB_VERDICT, encoding="utf-8")
    write_tasks_md({"plan", "code", "tests", "pytest", "review", "verdict"})
    print(f"Stub run done. Pytest: {'PASS' if passed else 'FAIL'}.")
    print(f"Workspace: {WORKSPACE}")
    return 0 if passed else 1


# ---------------------------------------------------------------------------
# Live run
# ---------------------------------------------------------------------------
def run_live():
    os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
    RAW.mkdir(parents=True, exist_ok=True)
    (WORKSPACE / "tests").mkdir(parents=True, exist_ok=True)
    write_tasks_md(set())

    agents = build_agents()
    planner, coder, tester, reviewer, judge = agents
    build_crew, review_crew, _p, _c, _t, review_task, _j = build_crews(agents)

    print(f"Backend: {BACKEND} | judge: {JUDGE_MODEL}")
    print("Step 1/3: plan -> code -> tests ...")
    build_crew.kickoff(inputs={"request": REQUEST})
    materialise()
    write_tasks_md({"plan", "code", "tests"})

    print("Step 2/3: pytest ...")
    passed, report = run_pytest()
    print(f"  pytest: {'PASS' if passed else 'FAIL'}")
    write_tasks_md({"plan", "code", "tests", "pytest"})

    print("Step 3/3: review -> judge ...")
    review_crew.kickoff(inputs={"request": REQUEST, "test_report": report})

    # One fix loop max: if the reviewer found a real bug, the coder gets one
    # more turn, then we re-test, re-review, and move on regardless.
    if read_raw("review.md").strip().startswith("NEEDS FIX"):
        print("Reviewer asked for a fix — one fix turn, then re-test ...")
        fix_crew = build_fix_crew(coder, review_task)
        fix_crew.kickoff(
            inputs={"request": REQUEST, "review": read_raw("review.md")}
        )
        materialise()
        passed, report = run_pytest()
        print(f"  pytest after fix: {'PASS' if passed else 'FAIL'}")
        review_crew.kickoff(inputs={"request": REQUEST, "test_report": report})

    (WORKSPACE / "review.md").write_text(read_raw("review.md"), encoding="utf-8")
    (WORKSPACE / "verdict.md").write_text(read_raw("verdict.md"), encoding="utf-8")
    write_tasks_md({"plan", "code", "tests", "pytest", "review", "verdict"})
    print(f"Done. Workspace: {WORKSPACE}")
    return 0


def check():
    """Build the crews with the configured backend and print the shape.

    No kickoff, no network. On Groq it needs GROQ_API_KEY set (the LLM
    constructor reads it); on Ollama no key is needed at all.
    """
    os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
    agents = build_agents()
    build_crew, review_crew, *_tasks = build_crews(agents)
    fix_crew = build_fix_crew(agents[1], _tasks[3])
    print(f"Backend: {BACKEND}")
    print(f"Judge model (swap point): {JUDGE_MODEL}")
    for agent in agents:
        print(f"  agent: {agent.role} -> {agent.llm.model}")
    print(f"  build crew: {len(build_crew.tasks)} tasks, sequential")
    print(f"  review crew: {len(review_crew.tasks)} tasks, sequential")
    print(f"  fix crew: {len(fix_crew.tasks)} task (one fix loop max)")
    print("Crew construction OK.")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Credon AI Team demo")
    parser.add_argument("--stub", action="store_true",
                        help="run the pipeline with canned outputs (no key, no model)")
    parser.add_argument("--check", action="store_true",
                        help="build the crews and print the shape, don't run")
    args = parser.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    if args.check:
        return check()
    if args.stub:
        return run_stub()
    return run_live()


if __name__ == "__main__":
    raise SystemExit(main())
