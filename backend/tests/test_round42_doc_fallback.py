"""Round 4.2 — coordinator follow-ups: ungated web search in the no-model
fallbacks (flagged by Worker B after the model/attachment workers finished).

Three gaps, all in the path a question takes when the model is down:

1. models._fallback_builtin_answer step 2 dropped URL-less sources — so
   the Attached document (url "") was discarded even when the caller had
   passed it into the model messages — and step 3 then web-searched
   unconditionally. The live quiz-PDF failure: a doc question got an
   IDIS-user snippet / a stranger's TCS profile instead of the file.
2. generation_v2._fallback_answer Priority 2 called should_search_web
   without has_pdf, so a doc-content question that reached it could
   still web-search.
3. generation_v2._followup_depth_answer added web depth to follow-ups
   even when the previous answer was document-grounded (its topic terms
   come from the file, so web sentences about them are off-topic).

All offline: retrieval is stubbed; no cloud keys used.
"""
from __future__ import annotations

import sys
import types as _types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg

# NOTE on stubbing: several round-4.2 test modules install their own
# app.services.retrieval_v2 stub via sys.modules.setdefault — whichever
# module imports first wins. So tests below MUST patch by string path
# ("app.services.retrieval_v2.retrieve_sources"), which resolves the
# attribute on whatever stub object is actually registered, never by
# patching this file's own stub object (that silently patches a module
# the code under test never resolves — the control test passed vacuously
# that way until the full suite exposed it).
_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.services import generation_v2 as _gen2  # noqa: E402
from app.services import models as _models  # noqa: E402

# Prose form of the real Sustainable Happiness quiz (~/workspace/user/files/quiz.pdf):
# Q3 asks which act increases both the giver's and receiver's happiness — Ans: Kindness.
DOC_TEXT = (
    "The Sustainable Happiness quiz asks which act can increase both the giver's "
    "and receiver's happiness. The answer is kindness: one act of kindness "
    "increases happiness for both the giver and the receiver. "
    "The quiz also asks which positive psychology practice involves noting what "
    "you are thankful for. The answer is gratitude."
)
DOC_SOURCE = {
    "title": "Attached document",
    "url": "",
    "snippet": DOC_TEXT,
    "source_type": "knowledge",
}


def _doc_message(question: str) -> list[dict[str, str]]:
    """A shaped model-call message exactly as _build_messages renders it:
    the question, then a Sources block with the URL-less Attached document."""
    return [
        {
            "role": "user",
            "content": (
                f"{question}\n--- Sources ---\n"
                f"Source 1: Attached document\nURL: \nContent:\n{DOC_TEXT}"
            ),
        }
    ]


class DocFallbackTests(unittest.TestCase):
    def test_doc_source_kept_and_answers_specific_question(self):
        """Step 2 keeps the URL-less doc; step 3 never web-searches."""
        with patch(
            "app.services.retrieval_v2.retrieve_sources",
            side_effect=AssertionError("web search ran for a doc question"),
        ):
            answer = _models._fallback_builtin_answer(
                _doc_message(
                    "Name one act that can increase both the giver's and "
                    "receiver's happiness."
                )
            )
        self.assertIn("kindness", answer.lower())
        self.assertNotIn("IDIS", answer)

    def test_vague_doc_question_gets_honest_fallback_not_snippet(self):
        """'tell me about it' has no specific terms: synthesis returns '',
        step 3 is skipped for the doc, and the honest fallback runs."""
        with patch(
            "app.services.retrieval_v2.retrieve_sources",
            side_effect=AssertionError("web search ran for a doc question"),
        ):
            answer = _models._fallback_builtin_answer(_doc_message("tell me about it"))
        self.assertNotIn("IDIS", answer)
        self.assertIn("wasn't able to find a strong answer", answer)

    def test_generation_v2_priority2_skips_web_for_doc(self):
        """_fallback_answer with a doc source never reaches retrieve_sources."""
        with patch(
            "app.services.retrieval_v2.retrieve_sources",
            side_effect=AssertionError("web search ran for a doc question"),
        ):
            answer = _gen2._fallback_answer(
                "Name one act that can increase both the giver's and "
                "receiver's happiness.",
                [dict(DOC_SOURCE)],
                "en",
            )
        self.assertIn("kindness", answer.lower())
        self.assertNotIn("IDIS", answer)

    def test_followup_depth_skips_doc_cited_context(self):
        """A previous answer citing the document ('(p. 1)') gets no web depth."""
        context = (
            "The quiz covers gratitude (p. 1, \u00a7 Questions in this document). "
            "Gratitude is noting what you are thankful for."
        )
        with patch(
            "app.services.retrieval_v2.retrieve_sources",
            side_effect=AssertionError("web search ran for a doc-grounded follow-up"),
        ):
            self.assertEqual(_gen2._followup_depth_answer(context, "en"), "")

    def test_followup_depth_still_searches_for_non_doc_context(self):
        """Control: without doc citations the web-depth path still runs."""
        context = "The quiz covers gratitude and kindness in daily life."
        with patch(
            "app.services.retrieval_v2.retrieve_sources",
            return_value=[
                {
                    "title": "Gratitude practice",
                    "url": "https://example.invalid/gratitude",
                    "snippet": "Practicing gratitude daily improves well-being and life satisfaction.",
                    "source_type": "web",
                }
            ],
        ) as retrieve:
            result = _gen2._followup_depth_answer(context, "en")
        retrieve.assert_called_once()
        self.assertIn("gratitude", result.lower())


if __name__ == "__main__":
    unittest.main()
