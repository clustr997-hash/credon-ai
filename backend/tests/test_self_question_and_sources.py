"""Bug 1 + Bug 2 regression tests — self-questions and source titles.

Bug 1: "What do you do" must never go to web search (search engines
return a Jess Glynne song of that name). The deterministic guard in
credon_brain.answer_self_question must fire for self-referential
questions and NOT fire for different questions that merely contain
the same words.

Bug 2: sources must render their real title as a clickable link —
never the literal word "Source". A source with no usable title renders
its domain. Covers the Brain synthesis, the models.py fallback parser
(including an empty title, which used to swallow the URL line), and
the generation_v2 fallback.

All offline: model/search are mocked or bypassed; no cloud keys used.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg
import types as _types

# retrieval_v2 needs trafilatura/DDGS, which are not installed in every
# local python. Stub it in sys.modules so the lazy
# `from .retrieval_v2 import retrieve_sources` inside the fallbacks
# resolves to this stub (returning no results) instead of hitting the
# network. Tests patch it with a Mock where they assert on calls.
_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.services.credon_brain import (
    answer_self_question,
    credon_answer,
    _answer_from_sources_improved,
    _source_display_title,
)
from app.services.generation_v2 import _build_messages, _fallback_answer
from app.services.models import _fallback_builtin_answer

SONG_SOURCES = [
    {
        "title": "What Do You Do? - Jess Glynne song",
        "url": "https://example.com/jess-glynne-what-do-you-do",
        "snippet": (
            "What Do You Do? is a House-influenced song by Jess Glynne, "
            "released on July 14, 2023 as a popular summer dance track."
        ),
    },
]

PARIS_SOURCES = [
    {
        "title": "Paris - Wikipedia",
        "url": "https://en.wikipedia.org/wiki/Paris",
        "snippet": (
            "Paris is the capital and most populous city of France, "
            "located in the north of the country on the river Seine."
        ),
    },
    {
        "title": "Paris | France Capital, History & Facts - Britannica",
        "url": "https://www.britannica.com/place/Paris",
        "snippet": (
            "Paris, the capital of France, is one of the great cities of "
            "the world, known for the Eiffel Tower and its museums."
        ),
    },
]


class TestSelfQuestionGuard(unittest.TestCase):
    FIRES = [
        "What do you do",
        "What do you do?",
        "What can you do?",
        "What can you do for me",
        "What can credon do",
        "What does Credon do?",
        "Who are you",
        "What are you",
        "What is Credon",
        "What's Credon?",
        "Who is Credon",
        "tell me about yourself",
        "Tell me about Credon",
        "How do you work",
        "How does Credon work?",
        "Introduce yourself",
        "What are your capabilities?",
    ]

    NOT_FIRES = [
        "What do you do when love is not enough?",
        "What do transformers do?",
        "Who is Ronaldo",
        "What is Credon AI used for?",
        "What do you do when you're sad?",
        "Who are you voting for?",
        "What can you do with Python?",
    ]

    def test_guard_fires_for_self_questions(self):
        for q in self.FIRES:
            with self.subTest(q=q):
                answer = answer_self_question(q)
                self.assertIsNotNone(answer, f"guard should fire for {q!r}")
                assert answer is not None
                self.assertIn("Swapnil", answer)
                self.assertIn("Agent mode", answer)
                self.assertIn("cheat-sheet", answer)
                self.assertIn("PDF", answer)
                self.assertIn("can't verify", answer)
                self.assertNotIn("Jess Glynne", answer)
                self.assertNotIn("song", answer.lower())

    def test_guard_does_not_fire_for_other_questions(self):
        for q in self.NOT_FIRES:
            with self.subTest(q=q):
                self.assertIsNone(answer_self_question(q), f"guard must NOT fire for {q!r}")

    def test_brain_path_answers_self_question(self):
        answer = credon_answer("What do you do")
        self.assertIsNotNone(answer)
        assert answer is not None
        self.assertIn("Swapnil's own AI", answer)
        self.assertNotIn("Jess Glynne", answer)

    def test_generation_v2_fallback_never_searches_song(self):
        # Even handed song sources, the fallback must answer about Credon.
        with patch("app.services.retrieval_v2.retrieve_sources", return_value=[]) as search:
            answer = _fallback_answer("What do you do", SONG_SOURCES, "en")
        search.assert_not_called()
        self.assertIn("Swapnil's own AI", answer)
        self.assertNotIn("Jess Glynne", answer)
        self.assertNotIn("Sources:", answer)

    def test_models_fallback_never_searches_song(self):
        messages = [
            {"role": "system", "content": "You are Credon AI."},
            {
                "role": "user",
                "content": (
                    "Question: What do you do\n\n--- Sources ---\n"
                    "Source 1: What Do You Do? - Jess Glynne song\n"
                    "URL: https://example.com/jess-glynne-what-do-you-do\n"
                    "Content: What Do You Do? is a House-influenced song by "
                    "Jess Glynne, released on July 14, 2023."
                ),
            },
        ]
        with patch("app.services.retrieval_v2.retrieve_sources", return_value=[]) as search:
            answer = _fallback_builtin_answer(messages)
        search.assert_not_called()
        self.assertIn("Swapnil's own AI", answer)
        self.assertNotIn("Jess Glynne", answer)
        self.assertNotIn("Sources:", answer)


class TestSourceTitles(unittest.TestCase):
    def test_display_title_prefers_real_title(self):
        self.assertEqual(
            _source_display_title({"title": "Paris - Wikipedia", "url": "https://en.wikipedia.org/wiki/Paris"}),
            "Paris - Wikipedia",
        )

    def test_display_title_falls_back_to_domain(self):
        cases = (
            ({"title": "Source", "url": "https://en.wikipedia.org/wiki/Paris"}, "en.wikipedia.org"),
            ({"title": "", "url": "https://www.britannica.com/place/Paris"}, "britannica.com"),
            ({"title": "Untitled", "url": "https://example.com/some-page"}, "example.com"),
            ({"url": "https://www.britannica.com/place/Paris"}, "britannica.com"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(_source_display_title(source), expected)

    def test_synthesis_uses_real_titles_never_bare_source(self):
        answer = _answer_from_sources_improved("capital of France", PARIS_SOURCES, "en")
        self.assertIn("[Paris - Wikipedia](https://en.wikipedia.org/wiki/Paris)", answer)
        self.assertIn("Britannica", answer)
        self.assertNotIn("[Source](", answer)
        self.assertNotIn("\n- [Source]", answer)

    def test_synthesis_renders_domain_when_title_is_bare(self):
        sources = [
            {
                "title": "Source",
                "url": "https://en.wikipedia.org/wiki/Paris",
                "snippet": (
                    "Paris is the capital and most populous city of France, "
                    "located in the north of the country on the river Seine."
                ),
            },
        ]
        answer = _answer_from_sources_improved("capital of France", sources, "en")
        self.assertIn("[en.wikipedia.org](https://en.wikipedia.org/wiki/Paris)", answer)
        self.assertNotIn("[Source](", answer)

    def test_models_parser_empty_title_does_not_swallow_url(self):
        # "Source 1:" with an empty title used to capture the next line
        # ("URL: ...") as the title via \s* eating the newline.
        messages = [
            {"role": "system", "content": "You are Credon AI."},
            {
                "role": "user",
                "content": (
                    "Question: capital of France\n\n--- Sources ---\n"
                    "Source 1: \n"
                    "URL: https://en.wikipedia.org/wiki/Paris\n"
                    "Content: Paris is the capital and most populous city of "
                    "France, located in the north of the country."
                ),
            },
        ]
        with patch("app.services.retrieval_v2.retrieve_sources", return_value=[]):
            answer = _fallback_builtin_answer(messages)
        self.assertIn("Paris", answer)
        self.assertIn("[en.wikipedia.org](https://en.wikipedia.org/wiki/Paris)", answer)
        self.assertNotIn("[Source](", answer)
        self.assertNotIn("URL:", answer)


class TestDocumentSourceWindow(unittest.TestCase):
    def test_knowledge_source_keeps_6000_chars_web_keeps_600(self):
        # Regression: the old 600-char cap meant a model-based answer
        # about an attached file saw only its first 600 chars while web
        # snippets supplied 5x more text (2 Dec 2026 summary bug).
        long_doc = "D" * 5000
        long_web = "W" * 5000
        messages = _build_messages(
            "What is in the attached document?",
            [
                {"title": "Attached document", "url": "", "snippet": long_doc, "source_type": "knowledge"},
                {"title": "Web page", "url": "https://example.org", "snippet": long_web, "source_type": "web"},
            ],
            "en",
        )
        user_msg = messages[1]["content"]
        self.assertIn("D" * 1000, user_msg)
        self.assertNotIn("W" * 1000, user_msg)


if __name__ == "__main__":
    unittest.main()
