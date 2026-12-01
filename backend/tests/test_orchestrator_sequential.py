"""Sequential provider fallback in orchestrate_sync.

The old parallel fan-out called every candidate at once, burning the
free-tier fallbacks' quota (Gemini ~20 requests/day) even when DeepSeek
was healthy. orchestrate_sync must now try candidates in order —
DeepSeek, then Groq, then Gemini — and stop at the first usable answer.

All offline: generate_cloud_sync and the single-model fallback are
mocked; no cloud keys used. Run with pytest from backend/.
"""
from __future__ import annotations

import sys
import types as _types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg

# retrieval_v2 needs trafilatura/DDGS, which are not installed in every
# local python. Stub it so importing app.services.models never touches
# the network (same pattern as test_free_model_fallback.py).
_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.services.orchestrator import orchestrate_sync

MESSAGES = [{"role": "user", "content": "What is the capital of France?"}]
QUERY = "What is the capital of France?"
CANDIDATES = ["deepseek-reasoner", "groq:openai/gpt-oss-20b", "gem:gemini-2.5-flash"]
DEEPSEEK_ANSWER = "The capital of France is Paris, a major European city."
GROQ_ANSWER = "Groq says the capital of France is Paris."
GEMINI_ANSWER = "Gemini says the capital of France is Paris."


class TestSequentialFallback(unittest.TestCase):
    def _run(self, cloud_side_effect, candidates=None, single_return="single-model fallback"):
        """Run orchestrate_sync with mocked cloud + single-model paths.

        Returns (answer, cloud_mock, single_mock).
        """
        cloud_mock = MagicMock(side_effect=cloud_side_effect)
        single_mock = MagicMock(return_value=single_return)
        patches = [
            patch("app.services.orchestrator.cloud_retry_candidates",
                  return_value=list(CANDIDATES if candidates is None else candidates)),
            patch("app.services.orchestrator.generate_cloud_sync", cloud_mock),
            patch("app.services.orchestrator._single_model_sync", single_mock),
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        answer = orchestrate_sync(MESSAGES, QUERY, model_hint="credon")
        return answer, cloud_mock, single_mock

    @staticmethod
    def _called_models(cloud_mock):
        return [c.args[1] for c in cloud_mock.call_args_list]

    def test_deepseek_hit_never_calls_groq_or_gemini(self):
        answer, cloud_mock, single_mock = self._run(
            lambda messages, model, timeout=None: DEEPSEEK_ANSWER
        )
        self.assertEqual(answer, DEEPSEEK_ANSWER)
        self.assertEqual(self._called_models(cloud_mock), ["deepseek-reasoner"])
        single_mock.assert_not_called()

    def test_deepseek_empty_falls_to_groq_only(self):
        def _fake(messages, model, timeout=None):
            return "" if model == "deepseek-reasoner" else GROQ_ANSWER

        answer, cloud_mock, single_mock = self._run(_fake)
        self.assertEqual(answer, GROQ_ANSWER)
        self.assertEqual(
            self._called_models(cloud_mock),
            ["deepseek-reasoner", "groq:openai/gpt-oss-20b"],
        )
        single_mock.assert_not_called()

    def test_deepseek_and_groq_empty_falls_to_gemini(self):
        def _fake(messages, model, timeout=None):
            return GEMINI_ANSWER if model == "gem:gemini-2.5-flash" else ""

        answer, cloud_mock, single_mock = self._run(_fake)
        self.assertEqual(answer, GEMINI_ANSWER)
        self.assertEqual(self._called_models(cloud_mock), CANDIDATES)
        single_mock.assert_not_called()

    def test_all_empty_falls_back_to_single_model(self):
        answer, cloud_mock, single_mock = self._run(lambda *a, **k: "")
        self.assertEqual(answer, "single-model fallback")
        self.assertEqual(self._called_models(cloud_mock), CANDIDATES)
        single_mock.assert_called_once()

    def test_short_answer_counts_as_unusable(self):
        # 20 chars or fewer must not be accepted, even if non-empty.
        def _fake(messages, model, timeout=None):
            return "Paris." if model == "deepseek-reasoner" else GROQ_ANSWER

        answer, cloud_mock, single_mock = self._run(_fake)
        self.assertEqual(answer, GROQ_ANSWER)
        self.assertEqual(
            self._called_models(cloud_mock),
            ["deepseek-reasoner", "groq:openai/gpt-oss-20b"],
        )

    def test_post_evaluate_failure_moves_to_next_candidate(self):
        # Long but wholly unrelated to the query -> _post_evaluate fails.
        def _fake(messages, model, timeout=None):
            if model == "deepseek-reasoner":
                return "Banana purple monkey dishwasher quantum zebra"
            return GROQ_ANSWER

        answer, cloud_mock, single_mock = self._run(_fake)
        self.assertEqual(answer, GROQ_ANSWER)
        self.assertEqual(
            self._called_models(cloud_mock),
            ["deepseek-reasoner", "groq:openai/gpt-oss-20b"],
        )

    def test_candidate_exception_moves_to_next_candidate(self):
        def _fake(messages, model, timeout=None):
            if model == "deepseek-reasoner":
                raise RuntimeError("boom")
            return GROQ_ANSWER

        answer, cloud_mock, single_mock = self._run(_fake)
        self.assertEqual(answer, GROQ_ANSWER)
        self.assertEqual(
            self._called_models(cloud_mock),
            ["deepseek-reasoner", "groq:openai/gpt-oss-20b"],
        )

    def test_per_attempt_timeout_respects_30s_budget(self):
        answer, cloud_mock, _ = self._run(
            lambda messages, model, timeout=None: DEEPSEEK_ANSWER
        )
        self.assertEqual(answer, DEEPSEEK_ANSWER)
        timeout = cloud_mock.call_args.kwargs["timeout"]
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 30)

    def test_single_candidate_uses_single_model_path(self):
        answer, cloud_mock, single_mock = self._run(
            lambda *a, **k: DEEPSEEK_ANSWER, candidates=["deepseek-reasoner"]
        )
        self.assertEqual(answer, "single-model fallback")
        cloud_mock.assert_not_called()
        single_mock.assert_called_once()

    def test_no_candidates_uses_single_model_path(self):
        answer, cloud_mock, single_mock = self._run(
            lambda *a, **k: DEEPSEEK_ANSWER, candidates=[]
        )
        self.assertEqual(answer, "single-model fallback")
        cloud_mock.assert_not_called()
        single_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
