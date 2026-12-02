"""Approval-reuse regression test (Patch A, 2 Dec 2026).

Live failure: goal "Run a Python script that prints today's date and
writes hello-credon.txt, then list workspace files". Run 1 created a
run_code approval card; after approving and re-sending, the regenerated
plan had different code text, so APPROVALS.consume (exact-dict
equality) never matched — a NEW card every time, forever. And the
first run's done answer fabricated terminal output for a step that
never ran.

The fix: the executor looks up the approved code for this
(step, goal, session) via APPROVALS.find_approved and runs THAT code,
so consume() matches exactly.

This test drives _agent_stream twice with _build_plan patched to
return DIFFERENT python_code on the second run, approves the first
run's card in between, and asserts:
  - run 2 emits NO second approval card, and
  - output-1.txt exists with the FIRST run's real stdout
    ("hello run 1"), proving the approved code ran, not the
    regenerated text.

Run from backend/:
  PYTHONPATH=$HOME/.local/lib/python3.12/site-packages \
  python3 -m unittest tests.test_agent_approval_reuse -v
"""
from __future__ import annotations

import asyncio
import json as _json
import shutil
import sys
import types as _types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)

import app.services as _services_pkg  # noqa: E402

_services_pkg.retrieval_v2 = _retrieval_stub

import app.routes.agent as agent  # noqa: E402
from app.routes.agent import AgentRunRequest, _agent_stream  # noqa: E402
from app.services.decision_policy import APPROVALS  # noqa: E402

GOAL = "Run a Python script that prints today's date and writes hello-credon.txt, then list workspace files"
USER_ID = "test-approval-reuse-user"
SESSION_ID = "test-approval-reuse-session"


def _plan(code: str) -> list[dict]:
    return [{
        "id": 1, "kind": "code", "title": "Run the script",
        "detail": "Run the approved Python script.",
        "python_code": code,
    }]


def _collect(req: AgentRunRequest) -> list[dict]:
    async def _run() -> list[str]:
        return [chunk async for chunk in _agent_stream(req)]

    events = []
    for chunk in asyncio.run(_run()):
        text = chunk.removeprefix("data: ").strip()
        try:
            events.append(_json.loads(text))
        except _json.JSONDecodeError:
            continue
    return events


def _approval_cards(events: list[dict]) -> list[str]:
    ids: list[str] = []
    for e in events:
        if e.get("type") == "tool" and e.get("name") == "approval_required":
            try:
                ids.append(_json.loads(e.get("output") or "{}")["approval_id"])
            except (KeyError, _json.JSONDecodeError):
                continue
    return ids


class ApprovalReuseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = agent._WORKSPACES / USER_ID / SESSION_ID
        shutil.rmtree(self.ws, ignore_errors=True)

    def tearDown(self) -> None:
        shutil.rmtree(agent._WORKSPACES / USER_ID, ignore_errors=True)

    def test_approve_once_then_resend_runs_approved_code(self) -> None:
        req = AgentRunRequest(user_id=USER_ID, session_id=SESSION_ID, goal=GOAL)
        plans = [_plan("print('hello run 1')"), _plan("print('hello run 2')")]
        with (
            patch.object(agent, "_build_plan", side_effect=plans),
            patch.object(agent, "generate_agent_sync",
                         return_value="Done. The script ran and printed its output."),
        ):
            run1 = _collect(req)
            cards1 = _approval_cards(run1)
            self.assertEqual(len(cards1), 1,
                             "first run must ask exactly once via an approval card")
            self.assertFalse((self.ws / "output-1.txt").exists(),
                             "nothing may run before approval")

            APPROVALS.decide(cards1[0], "approved")

            run2 = _collect(req)

        self.assertEqual(_approval_cards(run2), [],
                         "re-send after approval must NOT create a second card")
        output_file = self.ws / "output-1.txt"
        self.assertTrue(output_file.exists(),
                        "the approved code must have run and saved its stdout")
        self.assertIn("hello run 1", output_file.read_text(),
                      "the APPROVED code ran — not the regenerated text")
        self.assertNotIn("hello run 2", output_file.read_text())


if __name__ == "__main__":
    unittest.main()
