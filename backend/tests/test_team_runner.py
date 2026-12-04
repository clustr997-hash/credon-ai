"""Credon AI Team — lean runner + route tests.

All offline: LLM calls are faked (an injected callable or a patched
module function — never the live network), but pytest runs for real
inside the run workspace, so the files the tests assert on are the
files a real run would produce.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import team_runner as tr

USER_ID = "test-team-user"
SESSION_ID = "test-team-session"


class FakeLLM:
    """Returns canned responses in call order, recording every prompt."""

    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.prompts: list[str] = []
        self.models: list[str] = []

    def __call__(self, messages, model):
        self.prompts.append(messages[0]["content"])
        self.models.append(model)
        if not self.responses:
            raise AssertionError("FakeLLM ran out of canned responses")
        return self.responses.pop(0)


def _fenced(code: str) -> str:
    return f"```python\n{code}```\n"


def _collect_events(events):
    return list(events)


def _events_of_type(events, type_):
    return [e for e in events if e.get("type") == type_]


class StubRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="team-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_stub_run_produces_all_seven_files_pytest_pass_verdict_09(self):
        events = _collect_events(
            tr.run_team(USER_ID, SESSION_ID, stub=True, workspace_root=self.tmp)
        )
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        self.assertNotIn("error", done[0])
        self.assertEqual(done[0]["verdict"]["score"], 0.9)
        self.assertIn("Score: 0.9", done[0]["verdict"]["text"])

        run_id = done[0]["run_id"]
        run_ws = self.tmp / USER_ID / SESSION_ID / "team" / run_id
        expected = [
            "plan.md",
            "solution.py",
            "tests/test_solution.py",
            "test-report.md",
            "review.md",
            "verdict.md",
            "tasks.md",
        ]
        for rel in expected:
            self.assertTrue((run_ws / rel).is_file(), f"missing {rel}")
        self.assertIn("Result: PASS", (run_ws / "test-report.md").read_text())
        self.assertIn("4 passed", (run_ws / "test-report.md").read_text())
        self.assertIn("SHIP IT", (run_ws / "review.md").read_text())
        tasks = (run_ws / "tasks.md").read_text()
        for step in ("plan", "code", "tests", "pytest", "review", "verdict"):
            self.assertIn(f"- [x] {step}", tasks)

        # Event order: plan, then step_start/step_done per role in order.
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "plan")
        self.assertEqual(types[-1], "done")
        starts = [e["step_id"] for e in _events_of_type(events, "step_start")]
        self.assertEqual(starts, [1, 2, 3, 4, 5])
        dones = [e["step_id"] for e in _events_of_type(events, "step_done")]
        self.assertEqual(dones, [1, 2, 3, 4, 5])
        # One fix loop NOT taken on SHIP IT: the coder ran exactly once.
        self.assertEqual(starts.count(2), 1)
        # Plan event shape matches the frozen contract.
        plan = events[0]
        self.assertEqual(plan["goal"], tr.DEFAULT_TASK)
        self.assertEqual(
            [s["title"] for s in plan["steps"]],
            [title for _, title in tr.STEPS],
        )
        # Every step_done carries 1-3 short terminal lines.
        for e in _events_of_type(events, "step_done"):
            self.assertTrue(1 <= len(e["terminal"]) <= 3)

    def test_needs_fix_triggers_exactly_one_fix_turn_then_judges(self):
        fake = FakeLLM([
            "# Plan\n\n1. Build it.\n2. Test it.\n3. Review it.",
            _fenced(tr.STUB_CODE),
            _fenced(tr.STUB_TESTS),
            "NEEDS FIX\n\n- reset clears data without asking.",
            _fenced(tr.STUB_CODE),  # the fix turn
            "SHIP IT\n\nFixed: reset now asks first.",
            "Score: 0.8\n\nDoes everything asked; reset still basic.",
        ])
        events = _collect_events(
            tr.run_team(USER_ID, SESSION_ID, task="Build the tracker.", llm=fake,
                        workspace_root=self.tmp)
        )
        done = [e for e in events if e.get("type") == "done"][0]
        self.assertNotIn("error", done)
        self.assertEqual(done["verdict"]["score"], 0.8)
        fix_prompts = [p for p in fake.prompts if p.startswith("Fix the code")]
        self.assertEqual(len(fix_prompts), 1)
        self.assertEqual(len(fake.prompts), 7)  # 5 roles + fix + re-review
        starts = [e["step_id"] for e in _events_of_type(events, "step_start")]
        self.assertEqual(starts, [1, 2, 3, 4, 2, 4, 5])
        # The judge is the only role on the judge model.
        self.assertEqual(fake.models[-1], tr._judge_model())
        self.assertTrue(all(m == tr._GROQ_MODEL for m in fake.models[:-1]))

    def test_needs_fix_twice_still_only_one_fix_turn(self):
        fake = FakeLLM([
            "# Plan\n\n1. Build it.",
            _fenced(tr.STUB_CODE),
            _fenced(tr.STUB_TESTS),
            "NEEDS FIX\n\n- bug one.",
            _fenced(tr.STUB_CODE),
            "NEEDS FIX\n\n- still a nit.",
            "Score: 0.6\n\nWorks, review still unhappy.",
        ])
        events = _collect_events(
            tr.run_team(USER_ID, SESSION_ID, task="Build the tracker.", llm=fake,
                        workspace_root=self.tmp)
        )
        done = [e for e in events if e.get("type") == "done"][0]
        self.assertNotIn("error", done)
        self.assertEqual(done["verdict"]["score"], 0.6)
        fix_prompts = [p for p in fake.prompts if p.startswith("Fix the code")]
        self.assertEqual(len(fix_prompts), 1)
        self.assertEqual(len(fake.prompts), 7)

    def test_empty_llm_response_fails_honestly_with_no_invented_score_or_file(self):
        fake = FakeLLM([""])  # planner returns nothing
        events = _collect_events(
            tr.run_team(USER_ID, SESSION_ID, task="Build the tracker.", llm=fake,
                        workspace_root=self.tmp)
        )
        done = [e for e in events if e.get("type") == "done"][0]
        self.assertIn("error", done)
        self.assertNotIn("verdict", done)
        self.assertIn("no usable answer", done["error"])
        run_id = done["run_id"]
        run_ws = self.tmp / USER_ID / SESSION_ID / "team" / run_id
        self.assertFalse((run_ws / "plan.md").exists())
        self.assertFalse((run_ws / "verdict.md").exists())
        self.assertFalse((run_ws / "solution.py").exists())

    def test_judge_without_parseable_score_fails_honestly(self):
        fake = FakeLLM([
            "# Plan\n\n1. Build it.",
            _fenced(tr.STUB_CODE),
            _fenced(tr.STUB_TESTS),
            "SHIP IT\n\nFine.",
            "Looks great, well done!",  # no "Score: ..." line
        ])
        events = _collect_events(
            tr.run_team(USER_ID, SESSION_ID, task="Build the tracker.", llm=fake,
                        workspace_root=self.tmp)
        )
        done = [e for e in events if e.get("type") == "done"][0]
        self.assertIn("error", done)
        self.assertIn("no parseable score", done["error"])
        self.assertNotIn("verdict", done)

    def test_task_too_long_raises_before_any_work(self):
        with self.assertRaises(ValueError):
            list(tr.run_team(USER_ID, SESSION_ID, task="x" * 501,
                             workspace_root=self.tmp))

    def test_parse_score(self):
        self.assertEqual(tr.parse_score("Score: 0.9\n\nGood."), 0.9)
        self.assertEqual(tr.parse_score("score: 1"), 1.0)
        self.assertIsNone(tr.parse_score("Looks great!"))


class RouteTests(unittest.TestCase):
    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.routes.team import router

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        # The route writes under the real workspaces dir.
        from app.routes.agent import _WORKSPACES

        shutil.rmtree(_WORKSPACES / USER_ID, ignore_errors=True)

    def _parse_sse(self, text):
        events = []
        for chunk in text.split("\n\n"):
            for line in chunk.splitlines():
                if line.startswith("data: "):
                    events.append(json.loads(line[len("data: "):]))
        return events

    def test_stub_run_streams_contract_events_in_order(self):
        resp = self.client.post(
            "/api/v1/team/run",
            json={"user_id": USER_ID, "session_id": SESSION_ID,
                  "task": "", "auth_email": "", "stub": True},
        )
        self.assertEqual(resp.status_code, 200)
        events = self._parse_sse(resp.text)
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "plan")
        self.assertEqual(types[-1], "done")
        self.assertIn("step_start", types)
        self.assertIn("step_done", types)
        self.assertIn("file", types)
        starts = [e["step_id"] for e in events if e["type"] == "step_start"]
        self.assertEqual(starts, [1, 2, 3, 4, 5])
        done = events[-1]
        self.assertEqual(done["verdict"]["score"], 0.9)
        self.assertEqual(len(done["files"]), 7)
        for info in done["files"]:
            self.assertIn("path", info)
            self.assertIn("size", info)
            self.assertIn("preview", info)
            self.assertTrue(info["download_url"].startswith("/api/v1/agent/file?"))
            self.assertTrue(info["path"].startswith(f"team/{done['run_id']}/"))
        file_events = [e for e in events if e["type"] == "file"]
        self.assertTrue(all("download_url" in e["file"] for e in file_events))

        # GET /team/files lists the same run's files.
        resp2 = self.client.get(
            "/api/v1/team/files",
            params={"user_id": USER_ID, "session_id": SESSION_ID,
                    "run_id": done["run_id"]},
        )
        self.assertEqual(resp2.status_code, 200)
        listed = resp2.json()["files"]
        self.assertEqual(len(listed), 7)
        self.assertEqual(
            {f["path"] for f in listed}, {f["path"] for f in done["files"]}
        )

        # Unknown run → empty list, not an error.
        resp3 = self.client.get(
            "/api/v1/team/files",
            params={"user_id": USER_ID, "session_id": SESSION_ID,
                    "run_id": "deadbeef"},
        )
        self.assertEqual(resp3.status_code, 200)
        self.assertEqual(resp3.json()["files"], [])

    def test_route_rejects_task_over_500_chars(self):
        resp = self.client.post(
            "/api/v1/team/run",
            json={"user_id": USER_ID, "session_id": SESSION_ID,
                  "task": "x" * 501, "stub": True},
        )
        self.assertEqual(resp.status_code, 422)

    def test_route_rejects_empty_user_id(self):
        # user_id is min_length=1, so an empty one fails validation
        # before the 401 check (same as /agent/run).
        resp = self.client.post(
            "/api/v1/team/run",
            json={"user_id": "", "session_id": SESSION_ID, "stub": True},
        )
        self.assertEqual(resp.status_code, 422)  # empty user_id fails validation


if __name__ == "__main__":
    unittest.main()
