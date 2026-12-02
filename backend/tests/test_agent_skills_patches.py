"""Skills-worker patches (2 Dec 2026) + Patch B anti-fabrication guard.

- _search_topic strips the panel's instruction wrappers ("Exam prep:",
  "Research report: …") so search engines see the topic, never the
  wrapper ("prep" matched HIV PrEP pages).
- _build_plan fallback step 2 is kind "reason" (the old code step
  carried no python_code, so it always failed).
- _SEARCH_DROP_WORDS drops instruction/skill words from shaped search
  queries; "deep learning" stays intact as a subject term.
- _is_agent_failure treats a short refusal as failure so the
  short-prompt retry runs instead of the PDF step extracting 0/0.
- Patch B: _agent_final_answer's general-goal prompt carries the
  verified step outcomes and forbids inventing terminal output for
  steps that never ran (e.g. still waiting for approval).

Run from backend/:
  PYTHONPATH=$HOME/.local/lib/python3.12/site-packages \
  python3 -m unittest tests.test_agent_skills_patches -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import types as _types

# retrieval_v2 needs trafilatura — stub it (same pattern as the other
# agent tests) before importing the agent route.
_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)

import app.services as _services_pkg  # noqa: E402

_services_pkg.retrieval_v2 = _retrieval_stub

import app.routes.agent as agent  # noqa: E402
from app.routes.agent import _agent_final_answer, _build_plan, _is_agent_failure, _search_topic  # noqa: E402
from app.services.credon_brain import subject_search_query  # noqa: E402


class SearchTopicTest(unittest.TestCase):
    def test_strips_exam_prep_wrapper(self) -> None:
        self.assertEqual(
            _search_topic("Exam prep: Photosynthesis. Write a cheat-sheet and quiz."),
            "Photosynthesis",
        )

    def test_strips_research_report_wrapper(self) -> None:
        self.assertEqual(
            _search_topic("Research report: Photosynthesis"),
            "Photosynthesis",
        )

    def test_plain_topic_unchanged(self) -> None:
        self.assertEqual(_search_topic("Photosynthesis"), "Photosynthesis")
        self.assertEqual(_search_topic(""), "")


class BuildPlanFallbackTest(unittest.TestCase):
    def test_fallback_write_up_is_reason_not_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(agent, "generate_agent_sync", return_value=""):
                plan = _build_plan(
                    "Research report: Photosynthesis", 4, "", Path(tmp), False)
        self.assertEqual(plan[0]["search_query"], "Photosynthesis")
        self.assertEqual(plan[1]["kind"], "reason")
        self.assertEqual(plan[1]["title"], "Write up the result")
        self.assertIn("Photosynthesis", plan[1]["detail"])


class DropWordsTest(unittest.TestCase):
    def test_skill_wrapper_words_dropped(self) -> None:
        shaped = subject_search_query(
            "Research report photosynthesis Write sourced report")
        self.assertEqual(shaped, "photosynthesis")

    def test_exam_prep_drops_prep_not_topic(self) -> None:
        shaped = subject_search_query("Exam prep: Photosynthesis revision quiz")
        self.assertEqual(shaped, "Photosynthesis")

    def test_deep_learning_kept_as_subject(self) -> None:
        shaped = subject_search_query("Explain deep learning in simple words")
        self.assertIn("deep learning", shaped.lower())
        self.assertNotEqual(shaped.strip().lower(), "learning")

    def test_deep_research_still_drops_deep(self) -> None:
        shaped = subject_search_query("Deep research: Photosynthesis")
        self.assertEqual(shaped, "Photosynthesis")


class AgentFailureTest(unittest.TestCase):
    def test_short_refusal_is_failure(self) -> None:
        self.assertTrue(_is_agent_failure("I'm sorry, but I can't provide that."))
        self.assertTrue(_is_agent_failure("I can't provide information on that topic."))

    def test_long_apology_is_not_auto_failure(self) -> None:
        long_text = ("I'm sorry, but I can't provide that. " * 6).strip()
        self.assertGreater(len(long_text), 160)
        self.assertFalse(_is_agent_failure(long_text))

    def test_normal_answer_is_not_failure(self) -> None:
        self.assertFalse(_is_agent_failure(
            "## Cheat Sheet\n- Photosynthesis converts light to energy."))
        # Empty is a failure by design (nothing usable was produced).
        self.assertTrue(_is_agent_failure(""))


class FinalAnswerGuardTest(unittest.TestCase):
    def test_prompt_carries_step_outcomes_and_no_invention_rule(self) -> None:
        captured: list[str] = []

        def fake_generate(messages):
            captured.append(messages[1]["content"])
            return "Done. The script was approved and ran."

        req = agent.AgentRunRequest(
            user_id="u", session_id="s",
            goal="Run a Python script that prints hello")
        summary = {"steps": [
            {"id": 1, "kind": "code", "title": "Run the script",
             "ok": False, "produced": "",
             "missing": "Waiting for approval to run this code — preview shown above, nothing executed.",
             "deferred": False, "status": "empty"},
        ]}
        with patch.object(agent, "generate_agent_sync", side_effect=fake_generate):
            _agent_final_answer(req, ["### Code step: Run the script\nStatus: failed\n"],
                                "You are the final writer.", summary)
        prompt = captured[0]
        self.assertIn("Waiting for approval", prompt)
        self.assertIn("did NOT run", prompt)
        self.assertIn("Never invent terminal output", prompt)
        self.assertIn("$ python3", prompt)


if __name__ == "__main__":
    unittest.main()
