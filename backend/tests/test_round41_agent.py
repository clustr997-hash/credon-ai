"""Round 4.1 agent fixes (3 Dec 2026 live bug hunt).

Regression tests for Worker B's items, all offline — model + web calls
are mocked, no keys used. The bugs, and what each test pins:

1. BUG 2 — Research / Deep research dead-end at plan approval. A
   4-step plan printed "approve it once in the card above", there was
   no reachable Approve control, and re-sending looped back to the
   same message. Root causes fixed in agent.py / decision_policy.py:
   (a) APPROVALS.consume() matches the EXACT goal text, so a re-typed
   goal (different case/whitespace, or the skill's "Research report: "
   prefix dropped) never matched and minted a fresh card every time —
   fixed by find_approved_plan(), which matches the same session's
   approved plan for the same (loosely matched) goal, and by nothing
   else; (b) the approval card lived only in the live SSE tool
   events, so a reload wiped it while the approval was still valid —
   fixed by persisting the plan_approval event with the turn, so the
   card re-renders after reload.
2. BUG 3 — Fabricated "run reports" ("Sample Run Report … Assuming
   the budget.json above is present", "10 passed, 0 failed" with a
   canned pytest header). The skill prompts now carry the exact
   "Not executed — … run it yourself" label and forbid sample output;
   the final-answer writer already refuses to invent terminal output
   (round 4). Pinned here so the wording cannot silently regress.
3. BUG 5 — False "did not finish cleanly" banner after EVERY agent
   run, and the Plan panel showing step 2 ✕ "Empty — model returned
   no usable analysis" under a complete review. The banner's `stuck`
   check is a frontend rule (workspace.tsx handleRunSkill now treats
   a paused run as paused, not failed); the panel contradiction is
   fixed at the source — a reason step retries once on a transient
   model miss before reporting empty. Pinned here: the retry.
4. BUG 6 — Agent runs never saved as chats (sidebar "No chats yet"
   after five runs). Round 4 added _persist_agent_turn; pinned here
   end-to-end through the real chat store: a completed agent run
   appears in list_sessions with its transcript.
5. BUG 10 — Raw internal JSON dumped in the Terminal
   ("tool:plan_approval ask" + the full payload). The Terminal fix is
   frontend (workspace.tsx humanToolLine); pinned here is the backend
   half of the contract: the plan_approval event output parses as JSON
   with kind / approval_id / steps, which is what the approval card
   reads — the Terminal must never need the raw form.
6. FOLLOW-UP — _done() carries "paused": true for runs that stopped
   on the user (plan approval / send approval), false for a completed
   run, so the frontend can tell paused apart from finished/failed.

Run:  python -m pytest backend/tests/test_round41_agent.py -q
(with the test venv; retrieval_v2 is stubbed like
tests/test_agent_build_tool.py).
"""
from __future__ import annotations

import asyncio
import json as _json
import shutil
import sys
import tempfile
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
import app.services.chat_store as cs  # noqa: E402
from app.routes.agent import AgentRunRequest, _agent_stream  # noqa: E402
from app.services import decision_policy as dp  # noqa: E402
from app.services.decision_policy import APPROVALS  # noqa: E402

USER_ID = "test-round41-user"
SESSION_ID = "test-round41-session"
GOAL = "Research report: AI agents in farming"

FOUR_STEP_PLAN = [
    {"id": 1, "kind": "research", "title": "Search AI agents in farming",
     "detail": "Find how AI agents are used on farms.", "search_query": "AI agents farming"},
    {"id": 2, "kind": "research", "title": "Search costs and adoption",
     "detail": "Find costs and adoption.", "search_query": "AI agents farming cost"},
    {"id": 3, "kind": "reason", "title": "Compare the findings",
     "detail": "Compare costs against benefits."},
    {"id": 4, "kind": "reason", "title": "Write up the report",
     "detail": "Write the final report."},
]

SOURCES = [
    {"title": "AI agents on farms", "url": "https://example.com/farms",
     "snippet": "Agents schedule irrigation."},
    {"title": "Farm automation costs", "url": "https://example.com/costs",
     "snippet": "Costs fell 20% in a year."},
]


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


def _tool_events(events: list[dict], name: str) -> list[dict]:
    out = []
    for e in events:
        if e.get("type") == "tool" and e.get("name") == name:
            try:
                out.append(_json.loads(e.get("output") or "{}"))
            except _json.JSONDecodeError:
                out.append({})
    return out


def _done_event(events: list[dict]) -> dict:
    return next(e for e in events if e.get("type") == "done")


class _AgentCase(unittest.TestCase):
    def setUp(self) -> None:
        APPROVALS.clear()
        self.ws = agent._WORKSPACES / USER_ID / SESSION_ID
        shutil.rmtree(self.ws, ignore_errors=True)
        # Isolate the runtime stores: _agent_stream saves turns to the
        # chat store and logs decisions to decisions.jsonl. Without
        # this, test runs pollute the repo's own runtime files
        # (backend/data/chat_store.json, backend/data/decisions.jsonl).
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_file = cs._LOCAL_STORE_FILE
        self._orig_store = dict(cs._LOCAL_STORE)
        self._orig_meta = dict(cs._SESSION_META)
        self._orig_log_path = dp._log_path
        cs._LOCAL_STORE_FILE = Path(self._tmp.name) / "chat_store.json"
        cs._LOCAL_STORE.clear()
        cs._SESSION_META.clear()
        dp.configure_paths(log_path=Path(self._tmp.name) / "decisions.jsonl")

    def tearDown(self) -> None:
        shutil.rmtree(agent._WORKSPACES / USER_ID, ignore_errors=True)
        APPROVALS.clear()
        cs._LOCAL_STORE_FILE = self._orig_file
        cs._LOCAL_STORE.clear()
        cs._LOCAL_STORE.update(self._orig_store)
        cs._SESSION_META.clear()
        cs._SESSION_META.update(self._orig_meta)
        dp.configure_paths(log_path=self._orig_log_path)
        self._tmp.cleanup()

    def _run(self, goal: str, session_id: str = SESSION_ID) -> list[dict]:
        req = AgentRunRequest(user_id=USER_ID, session_id=session_id,
                              goal=goal, max_steps=4)
        with patch.object(agent, "_build_plan", return_value=[dict(s) for s in FOUR_STEP_PLAN]), \
                patch.object(agent, "retrieve_sources", return_value=list(SOURCES)), \
                patch.object(agent, "generate_agent_sync",
                             side_effect=["First analysis, specific and complete.",
                                          "Second analysis, specific and complete.",
                                          "Final report: AI agents in farming."]):
            return _collect(req)


class PlanApprovalFlowTest(_AgentCase):
    def test_first_run_pauses_with_approval_event_and_paused_done(self) -> None:
        saves: list[dict] = []

        def _record(user_id: str, session_id: str, role: str, text: str, **kwargs) -> None:
            saves.append({"role": role, "text": text, "metadata": kwargs.get("metadata")})

        with patch.object(agent, "save_message", side_effect=_record):
            events = self._run(GOAL)
        approvals = _tool_events(events, "plan_approval")
        self.assertEqual(len(approvals), 1)
        card = approvals[0]
        # Bug 10 contract: the card's input is structured JSON, not a
        # raw string the Terminal has to print.
        self.assertEqual(card.get("kind"), "plan_approval")
        self.assertTrue(str(card.get("approval_id") or ""))
        self.assertEqual(len(card.get("steps") or []), 4)
        # Nothing ran yet: no step finished, and done says paused.
        self.assertEqual([e for e in events if e.get("type") == "step_done"], [])
        self.assertTrue(_done_event(events).get("paused"))
        # Bug 2(b): the approval event is persisted with the turn, so
        # the Approve card re-renders after a reload.
        assistant_saves = [s for s in saves if s["role"] == "assistant"]
        self.assertEqual(len(assistant_saves), 1)
        tool_events = (assistant_saves[0]["metadata"] or {}).get("agent", {}).get("toolEvents") or []
        persisted = [e for e in tool_events if e.get("name") == "plan_approval"]
        self.assertEqual(len(persisted), 1)
        self.assertEqual(
            _json.loads(persisted[0]["output"]).get("approval_id"), card.get("approval_id"))

    def test_approve_then_exact_resend_executes(self) -> None:
        events1 = self._run(GOAL)
        approval_id = _tool_events(events1, "plan_approval")[0]["approval_id"]
        APPROVALS.decide(approval_id, "approved")
        events2 = self._run(GOAL)
        # No second card: the approved plan ran instead of looping.
        self.assertEqual(_tool_events(events2, "plan_approval"), [])
        done_steps = [e for e in events2 if e.get("type") == "step_done"]
        self.assertEqual(len(done_steps), 4)
        self.assertTrue(all(e.get("ok") for e in done_steps))
        done = _done_event(events2)
        self.assertFalse(done.get("paused"))
        self.assertIn("Final report", done.get("answer") or "")

    def test_approve_then_retyped_resend_executes(self) -> None:
        """Bug 2(a): re-typing the goal (lowercase, skill prefix
        dropped) must still consume the approval, not mint a fresh
        card forever."""
        events1 = self._run(GOAL)
        approval_id = _tool_events(events1, "plan_approval")[0]["approval_id"]
        APPROVALS.decide(approval_id, "approved")
        events2 = self._run("research ai agents in farming")
        self.assertEqual(_tool_events(events2, "plan_approval"), [])
        self.assertEqual(len([e for e in events2 if e.get("type") == "step_done"]), 4)
        self.assertIn("Final report", _done_event(events2).get("answer") or "")

    def test_unrelated_goal_does_not_consume_approval(self) -> None:
        events1 = self._run(GOAL)
        approval_id = _tool_events(events1, "plan_approval")[0]["approval_id"]
        APPROVALS.decide(approval_id, "approved")
        events2 = self._run("Explain quantum computing basics")
        # A wholly different goal gets its own fresh card and runs
        # nothing — the loose match must not authorise another job.
        self.assertEqual(len(_tool_events(events2, "plan_approval")), 1)
        self.assertEqual([e for e in events2 if e.get("type") == "step_done"], [])
        # The original approval is still there, unconsumed.
        self.assertIsNotNone(APPROVALS.get(approval_id))
        self.assertFalse(APPROVALS.get(approval_id).consumed)

    def test_find_approved_plan_matching(self) -> None:
        payload = {"goal": GOAL, "user_id": USER_ID, "session_id": SESSION_ID}
        approval = APPROVALS.create("plan", payload)
        APPROVALS.decide(approval.id, "approved")
        self.assertIsNotNone(APPROVALS.find_approved_plan(USER_ID, SESSION_ID, GOAL))
        self.assertIsNotNone(APPROVALS.find_approved_plan(
            USER_ID, SESSION_ID, "research report:  ai agents in farming "))
        self.assertIsNotNone(APPROVALS.find_approved_plan(
            USER_ID, SESSION_ID, "AI agents in farming"))
        self.assertIsNone(APPROVALS.find_approved_plan(
            USER_ID, SESSION_ID, "Explain quantum computing basics"))
        self.assertIsNone(APPROVALS.find_approved_plan(
            USER_ID, SESSION_ID, "farming"))
        self.assertIsNone(APPROVALS.find_approved_plan(
            USER_ID, "other-session", GOAL))
        APPROVALS.consume("plan", payload)
        self.assertIsNone(APPROVALS.find_approved_plan(USER_ID, SESSION_ID, GOAL))

    def test_find_approved_plan_ignores_expired(self) -> None:
        from datetime import datetime, timedelta, timezone

        payload = {"goal": GOAL, "user_id": USER_ID, "session_id": SESSION_ID}
        approval = APPROVALS.create("plan", payload)
        APPROVALS.decide(approval.id, "approved")
        approval.expires_at = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        self.assertIsNone(APPROVALS.find_approved_plan(USER_ID, SESSION_ID, GOAL))


class ReasonStepRetryTest(_AgentCase):
    def test_transient_model_miss_is_retried_not_reported_empty(self) -> None:
        """Bug 5 (panel half): a reason step whose first model call
        fails must retry once; only a second failure reports empty."""
        plan = [
            {"id": 1, "kind": "reason", "title": "Analyse the code",
             "detail": "Find the bugs."},
            {"id": 2, "kind": "reason", "title": "Rank the findings",
             "detail": "Rank by impact."},
        ]
        req = AgentRunRequest(user_id=USER_ID, session_id=SESSION_ID,
                              goal="Code review: def f(x): return x + 1", max_steps=4)
        with patch.object(agent, "_build_plan", return_value=[dict(s) for s in plan]), \
                patch.object(agent, "generate_agent_sync",
                             side_effect=["",
                                          "Real analysis of the code, specific and complete.",
                                          "Second analysis, also real.",
                                          "Final review: two findings."]) as gen:
            events = _collect(req)
        self.assertEqual(gen.call_count, 4)
        done_steps = {e["step_id"]: e for e in events if e.get("type") == "step_done"}
        self.assertTrue(done_steps[1].get("ok"))
        self.assertIn("analysis written", done_steps[1].get("produced") or "")
        self.assertNotIn("no usable analysis", done_steps[1].get("missing") or "")
        self.assertIn("Final review", _done_event(events).get("answer") or "")

    def test_double_failure_stays_honestly_empty(self) -> None:
        plan = [{"id": 1, "kind": "reason", "title": "Analyse the code",
                 "detail": "Find the bugs."}]
        req = AgentRunRequest(user_id=USER_ID, session_id=SESSION_ID,
                              goal="Code review: def f(x): return x + 1", max_steps=4)
        with patch.object(agent, "_build_plan", return_value=[dict(s) for s in plan]), \
                patch.object(agent, "generate_agent_sync", return_value=""):
            events = _collect(req)
        done_steps = [e for e in events if e.get("type") == "step_done"]
        self.assertEqual(len(done_steps), 1)
        self.assertFalse(done_steps[0].get("ok"))
        self.assertEqual(done_steps[0].get("missing"), "model returned no usable analysis")


class HonestRunReportTest(unittest.TestCase):
    """Bug 3: no invented execution output may come from the prompts."""

    def test_skill_prompts_label_unexecuted_work_and_forbid_samples(self) -> None:
        root = Path(__file__).resolve().parents[1] / "app" / "skills"
        for name in ("build-tool", "test-writer", "code-review"):
            text = (root / name / "SKILL.md").read_text(encoding="utf-8")
            for banned in ("Sample Run Report", "Sample output", "10 passed",
                           "pytest-7.4.0", "platform linux",
                           "Assuming the budget.json"):
                self.assertNotIn(banned, text, f"{name}/SKILL.md still has {banned!r}")
        self.assertIn("Not executed — code only, run it yourself",
                      " ".join((root / "build-tool" / "SKILL.md").read_text(encoding="utf-8").split()))
        self.assertIn("Not executed — tests only, run them yourself",
                      " ".join((root / "test-writer" / "SKILL.md").read_text(encoding="utf-8").split()))

    def test_final_answer_prompt_forbids_invented_terminal_output(self) -> None:
        source = (Path(__file__).resolve().parents[1] / "app" / "routes" / "agent.py").read_text(encoding="utf-8")
        self.assertIn("Never invent terminal output", source)


class AgentPersistenceTest(unittest.TestCase):
    """Bug 6: a completed agent run must be saved as a chat (round 4
    added _persist_agent_turn; this pins it through the real store)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_file = cs._LOCAL_STORE_FILE
        self._orig_store = dict(cs._LOCAL_STORE)
        self._orig_meta = dict(cs._SESSION_META)
        self._orig_log_path = dp._log_path
        cs._LOCAL_STORE_FILE = Path(self._tmp.name) / "chat_store.json"
        cs._LOCAL_STORE.clear()
        cs._SESSION_META.clear()
        dp.configure_paths(log_path=Path(self._tmp.name) / "decisions.jsonl")
        self.ws = agent._WORKSPACES / USER_ID / SESSION_ID
        shutil.rmtree(self.ws, ignore_errors=True)

    def tearDown(self) -> None:
        cs._LOCAL_STORE_FILE = self._orig_file
        cs._LOCAL_STORE.clear()
        cs._LOCAL_STORE.update(self._orig_store)
        cs._SESSION_META.clear()
        cs._SESSION_META.update(self._orig_meta)
        dp.configure_paths(log_path=self._orig_log_path)
        shutil.rmtree(agent._WORKSPACES / USER_ID, ignore_errors=True)
        self._tmp.cleanup()

    def test_completed_agent_run_appears_in_sidebar_and_transcript(self) -> None:
        req = AgentRunRequest(user_id=USER_ID, session_id=SESSION_ID,
                              goal="Build a small tool: Calculator", max_steps=4)
        with patch.object(cs, "_firebase_client", return_value=None), \
                patch.object(agent, "generate_agent_sync", return_value=""):
            events = _collect(req)
        self.assertIn("Done — your build is ready",
                      _done_event(events).get("answer") or "")
        sessions = cs.list_sessions(USER_ID)
        self.assertEqual([s["session_id"] for s in sessions], [SESSION_ID])
        transcript = cs.get_transcript(USER_ID, SESSION_ID)
        roles = [m["role"] for m in transcript]
        self.assertIn("user", roles)
        self.assertIn("assistant", roles)
        assistant = next(m for m in transcript if m["role"] == "assistant")
        agent_state = (assistant.get("metadata") or {}).get("agent") or {}
        self.assertTrue(agent_state.get("steps"), "saved agent state has no steps")
        self.assertTrue(all(s.get("status") == "done" for s in agent_state["steps"]))


if __name__ == "__main__":
    unittest.main()
