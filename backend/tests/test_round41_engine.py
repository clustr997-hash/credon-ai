"""Round 4.1 engine regressions (Worker A).

Bug 1 (3 Dec 2026 live bug hunt): "What is 2 + 2? Answer in one
short sentence." failed twice in Chat mode and "What is 5 + 3?"
failed in Think mode while its own Think box showed "5 + 3 = 8.",
both ending in "I couldn't verify an answer...". Four compounding
causes, all covered here: the stream path discarded any answer
shorter than 20 chars; the arithmetic router never recognised a
question with a trailing "?" or instruction clause; the Brain's
fuzzy knowledge match answered "What is 5 + 3?" with a Python
essay before math ran; and the [USER_PROFILE] block in the shaped
query defeated the deterministic fallback (length + stray digits).

Bug 9: the same "2 + 2" question fetched 7 sources about writing
sentences — the instruction words survived into the search query.

Follow-ups: the "put together from web sources only" note fired
even when the answer came from the attached document; suggestion
chips drifted off-topic on follow-up turns; the chat make-PDF path
dropped quiz explanations.

All offline: no cloud keys, no network. Search engines are stubbed
to fail if called where they must not be.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The real retrieval module, loaded from its file under a private name:
# test_make_pdf.py stubs app.services.retrieval_v2 in sys.modules, so a
# normal import here would get the stub depending on collection order.
_BACKEND = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "_real_retrieval_v2_for_round41", _BACKEND / "app" / "services" / "retrieval_v2.py"
)
assert _spec is not None and _spec.loader is not None
real_retrieval = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(real_retrieval)

# Mirror test_make_pdf.py: stub retrieval for the chat router import.
import app.services as _services_pkg  # noqa: E402

_retrieval_stub = types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.models.schemas import ChatRequest  # noqa: E402
from app.routes.chat import (  # noqa: E402
    _is_arithmetic_query,
    _is_degenerate_answer,
    _model_failure_note,
    _rescue_math_answer,
    _routing_intent,
    _should_try_brain_first,
    chat_stream,
)
from app.services.answer_validator import extract_suggestions, filter_suggestions  # noqa: E402
from app.services.credon_brain import (  # noqa: E402
    _answer_from_sources_improved,
    _try_math,
    clean_fallback_query,
    credon_answer,
    subject_search_query,
)
from app.services.generation_v2 import _fallback_answer  # noqa: E402

PROFILE_QUERY = (
    "[USER_PROFILE]\n"
    "Name: Swapnil Shinde\n"
    "Role/goal: 3rd year engineering student\n"
    "Subjects/topics: DBMS, ML\n"
    "[/USER_PROFILE]\n\n"
    "User request: What is 2 + 2? Answer in one short sentence."
)

DOC_TEXT = (
    "Photosynthesis is the process by which green plants convert sunlight, "
    "water and carbon dioxide into glucose and oxygen. "
    "It takes place in the chloroplasts of leaves."
)
DOC_SOURCE = {
    "title": "Attached document",
    "url": "",
    "snippet": DOC_TEXT,
    "source_type": "knowledge",
}
WEB_PHOTO_SOURCE = {
    "title": "Photosynthesis - Wikipedia",
    "url": "https://en.wikipedia.org/wiki/Photosynthesis",
    "snippet": (
        "Photosynthesis is a system of biological processes by which "
        "phototrophs convert light energy into chemical energy. "
        "It takes place in chloroplasts and produces glucose and oxygen."
    ),
}


def _collect_events(resp):
    async def _drain():
        events = []
        async for chunk in resp.body_iterator:
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            for line in text.splitlines():
                if line.startswith("data: "):
                    events.append(json.loads(line[len("data: "):]))
        return events

    return asyncio.run(_drain())


class TestBug1MathDeterministic(unittest.TestCase):
    def test_short_math_not_answered_with_python_essay(self):
        # The exact Think-mode question: the knowledge-base fuzzy match
        # used to return the Python entry for it ("what is" overlap).
        answer = credon_answer("What is 5 + 3?")
        assert answer is not None
        self.assertIn("5+3 = 8", answer)
        self.assertNotIn("Python", answer)

    def test_math_with_instruction_suffix(self):
        answer = credon_answer("What is 2 + 2? Answer in one short sentence.")
        assert answer is not None
        self.assertIn("2+2 = 4", answer)

    def test_try_math_ignores_digits_in_instruction(self):
        # "in 2 sentences" carries a digit of its own; the old
        # whole-string strip turned "2 + 2" into unevaluatable "2 + 2 2".
        answer = _try_math("What is 2 + 2? Answer in 2 sentences.")
        assert answer is not None
        self.assertIn("2+2 = 4", answer)

    def test_try_math_parenthesised_expression(self):
        answer = _try_math("What is (2 + 3) * 4?")
        assert answer is not None
        self.assertIn("(2+3)*4 = 20", answer)

    def test_try_math_profile_laden_query(self):
        # Digits in the profile block ("3rd year") used to pollute the
        # expression and make the sum unevaluatable.
        answer = _try_math(PROFILE_QUERY)
        assert answer is not None
        self.assertIn("2+2 = 4", answer)

    def test_try_math_non_math_returns_none(self):
        self.assertIsNone(_try_math("What is the capital of France?"))
        self.assertIsNone(_try_math("Calculate 15% of 200"))

    def test_clean_fallback_query_strips_profile_block(self):
        cleaned = clean_fallback_query(
            "Question: " + PROFILE_QUERY + "\n\n--- Sources ---\nSource 1: x"
        )
        self.assertEqual(
            cleaned, "What is 2 + 2? Answer in one short sentence."
        )

    def test_fallback_answer_math_with_profile(self):
        # The no-model fallback path: profile-laden shaped query must
        # still take the deterministic math answer, not the honest
        # "couldn't verify" refusal.
        answer = _fallback_answer(PROFILE_QUERY, [], "en")
        self.assertIn("2+2 = 4", answer)
        self.assertNotIn("couldn't verify", answer.lower())


class TestBug1Routing(unittest.TestCase):
    def test_is_arithmetic_query(self):
        for q in (
            "What is 5 + 3?",
            "What is 2 + 2?",
            "What is 2 + 2? Answer in one short sentence.",
            "2 + 2",
        ):
            self.assertTrue(_is_arithmetic_query(q), q)
        for q in (
            "What is the capital of France?",
            "Calculate 15% of 200",
            "Tell me about Amazon Ergo",
        ):
            self.assertFalse(_is_arithmetic_query(q), q)

    def test_routing_intent_is_arithmetic(self):
        self.assertEqual(_routing_intent("What is 5 + 3?"), "arithmetic")
        self.assertEqual(
            _routing_intent("What is 2 + 2? Answer in one short sentence."),
            "arithmetic",
        )
        self.assertTrue(_should_try_brain_first("What is 5 + 3?"))

    def test_rescue_math_answer(self):
        rescued = _rescue_math_answer("What is 5 + 3?")
        assert rescued is not None
        self.assertIn("5+3 = 8", rescued)
        # From the Think trace when the question itself cannot be used.
        rescued = _rescue_math_answer(
            "something went wrong", thinking="Let me work it out: 5 + 3 = 8."
        )
        assert rescued is not None
        self.assertIn("5+3 = 8", rescued)
        self.assertIsNone(_rescue_math_answer("What is the capital of France?"))

    def test_is_degenerate_answer(self):
        # A short real answer is NOT degenerate.
        for good in ("4.", "2 + 2 = 4.", "Yes.", "8"):
            self.assertFalse(_is_degenerate_answer(good), good)
        # Empty / punctuation-only is.
        for bad in ("", "   ", ".", "...", "—"):
            self.assertTrue(_is_degenerate_answer(bad), repr(bad))

    def test_model_failure_note_names_configured_providers(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIn("No model key", _model_failure_note())
        with patch.dict(
            os.environ, {"GROQ_API_KEY": "test-key"}, clear=True
        ):
            note = _model_failure_note()
            self.assertIn("Groq", note)
            self.assertNotIn("DeepSeek", note)


class TestBug1Stream(unittest.TestCase):
    WS_ROOT = _BACKEND / "data" / "workspaces" / "test-round41"

    def tearDown(self):
        shutil.rmtree(self.WS_ROOT, ignore_errors=True)

    def _run_stream(self, payload, extra_patches=()):
        patches = (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat._response_cache_get", return_value=None),
            patch(
                "app.services.conversation_health.enforce_three_turn_rule_if_applicable",
                return_value=None,
            ),
            patch(
                "app.routes.chat.retrieve_knowledge_context", return_value=[]
            ),
        ) + tuple(extra_patches)
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        return _collect_events(chat_stream(payload))

    def test_think_mode_math_answered_without_model(self):
        # DeepThink on: the old code routed to the model pipeline and,
        # when it failed, refused — even though the Think trace had
        # already computed the answer. The deterministic Brain route
        # must answer first, so the model pipeline is never reached.
        payload = ChatRequest(
            user_id="test-round41",
            session_id="test-session-41",
            query="What is 5 + 3?",
            deep_think=True,
        )
        events = self._run_stream(
            payload,
            extra_patches=(
                patch(
                    "app.routes.chat.generate_pipeline_stream",
                    side_effect=AssertionError("model pipeline must not run"),
                ),
            ),
        )
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        tokens = "".join(
            e.get("content", "") for e in events if e.get("type") == "token"
        )
        self.assertIn("5+3 = 8", tokens)
        self.assertNotIn("couldn't verify", tokens.lower())

    def test_chat_mode_instant_rescue_when_model_fails(self):
        # DeepThink off, no web: instant mode. The model returns the
        # honest fallback; the deterministic rescue must replace it
        # with the computed sum instead of delivering the refusal.
        payload = ChatRequest(
            user_id="test-round41",
            session_id="test-session-41",
            query="What is 2 + 2? Answer in one short sentence.",
            deep_think=False,
        )
        events = self._run_stream(
            payload,
            extra_patches=(
                patch(
                    "app.routes.chat.generate_grounded_answer",
                    return_value=(
                        "I couldn't verify an answer for this right now — "
                        "the model wasn't available and I found no reliable sources."
                    ),
                ),
            ),
        )
        tokens = "".join(
            e.get("content", "") for e in events if e.get("type") == "token"
        )
        self.assertIn("2+2 = 4", tokens)
        self.assertNotIn("couldn't verify", tokens.lower())


class TestBug9SearchQuery(unittest.TestCase):
    def test_subject_search_query_strips_instruction_clause(self):
        self.assertEqual(
            subject_search_query("What is 2 + 2? Answer in one short sentence."),
            "2 2",
        )
        self.assertEqual(
            subject_search_query(
                "Explain photosynthesis in one short sentence with sources"
            ),
            "photosynthesis",
        )

    def test_subject_search_query_keeps_genuine_sentence_question(self):
        # "sentence" as the actual subject must survive via the raw
        # fallback when shaping leaves nothing.
        self.assertEqual(
            subject_search_query("What is a sentence?"), "What is a sentence?"
        )

    def test_subject_search_query_regressions(self):
        self.assertIn(
            "deep learning",
            subject_search_query("Explain deep learning in simple words").lower(),
        )
        self.assertEqual(
            subject_search_query("Deep research: Photosynthesis"),
            "Photosynthesis",
        )

    def test_retrieve_sources_skips_digit_only_query(self):
        # The engines must never be called for a shaped query with no
        # alphabetic subject: that is what returned sentence-writing
        # pages for an arithmetic question.
        failing = patch.multiple(
            real_retrieval,
            _ddg_search=unittest.mock.Mock(
                side_effect=AssertionError("DDG must not run")
            ),
            _langsearch_search=unittest.mock.Mock(
                side_effect=AssertionError("LangSearch must not run")
            ),
            _serper_search=unittest.mock.Mock(
                side_effect=AssertionError("Serper must not run")
            ),
            _google_scrape_search=unittest.mock.Mock(
                side_effect=AssertionError("Google scrape must not run")
            ),
            _wikipedia_fallback=unittest.mock.Mock(
                side_effect=AssertionError("Wikipedia fallback must not run")
            ),
        )
        with failing:
            self.assertEqual(
                real_retrieval.retrieve_sources(
                    "What is 2 + 2? Answer in one short sentence.",
                    max_results=4,
                ),
                [],
            )

    def test_retrieve_sources_still_searches_real_subjects(self):
        with (
            patch.object(
                real_retrieval,
                "_ddg_search",
                return_value=[
                    {
                        "title": "Photosynthesis",
                        "href": "https://example.org/photo",
                        "body": "Photosynthesis converts light into chemical energy.",
                    }
                ],
            ),
            patch.object(real_retrieval, "_langsearch_search", return_value=[]),
            patch.object(real_retrieval, "_serper_search", return_value=[]),
        ):
            results = real_retrieval.retrieve_sources(
                "Explain photosynthesis", max_results=4
            )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], "https://example.org/photo")


class TestDocumentNote(unittest.TestCase):
    def test_doc_only_note_names_the_document(self):
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [DOC_SOURCE], "en"
        )
        self.assertIn("from your attached document", answer)
        self.assertNotIn("web sources only", answer)
        # The document renders as a plain label, never a broken link.
        self.assertIn("- Attached document", answer)
        self.assertNotIn("[Attached document]()", answer)

    def test_web_only_note_unchanged(self):
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [WEB_PHOTO_SOURCE], "en"
        )
        self.assertIn("put together from web sources only", answer)
        self.assertIn(
            "[Photosynthesis - Wikipedia](https://en.wikipedia.org/wiki/Photosynthesis)",
            answer,
        )

    def test_doc_source_is_actually_used(self):
        # Before the fix the document source was dropped (no URL) and
        # synthesis returned "" for a doc-only call.
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [DOC_SOURCE], "en"
        )
        self.assertIn("Photosynthesis is the process", answer)

    def test_mixed_doc_and_web_note(self):
        # Ambiguous term with a note set and both a document and a web
        # source used: the note must name both, not "web sources only".
        doc = {
            "title": "Attached document",
            "url": "",
            "snippet": (
                "The transformer is a neural network model that uses attention "
                "to process language. Transformers are used in chatbots and "
                "in translation systems worldwide."
            ),
            "source_type": "knowledge",
        }
        web_ai = {
            "title": "Transformer (deep learning) - Wikipedia",
            "url": "https://en.wikipedia.org/wiki/Transformer_(deep_learning)",
            "snippet": (
                "The transformer neural network is a deep learning architecture "
                "based on attention mechanisms. It powers large language models "
                "for translation and text generation."
            ),
        }
        web_elec = {
            "title": "Transformer - Wikipedia",
            "url": "https://en.wikipedia.org/wiki/Transformer",
            "snippet": (
                "A transformer is a passive component that transfers electrical "
                "energy between circuits through electromagnetic induction. "
                "It changes voltage levels in power grids."
            ),
        }
        answer = _answer_from_sources_improved(
            "What is a transformer neural network?",
            [doc, web_ai, web_elec],
            "en",
        )
        self.assertIn("attached document and web sources", answer)
        self.assertNotIn("web sources only", answer)


class TestSuggestionsFollowUp(unittest.TestCase):
    FOLLOWUP_ANSWER = (
        "Amazon Ergo is an AI model for enterprise search. "
        "It answers questions from your documents and costs $20 per user per month.\n\n"
        "**You might also want to know:**\n"
        "- Ergo stool price?\n"
        "- How much does Amazon Ergo cost?\n"
        "- Ergo hair brush price?\n"
        "- What is Amazon Ergo used for?\n"
    )

    def test_followup_drift_dropped_on_topic_kept(self):
        # Follow-up turn: the question ("What about its price?")
        # carries no subject — the bare word "Ergo" plus the question's
        # own word "price" used to count as two shared words and let
        # the stool / hair brush chips through.
        suggestions = extract_suggestions(
            self.FOLLOWUP_ANSWER, query="What about its price?"
        )
        self.assertIn("How much does Amazon Ergo cost?", suggestions)
        self.assertIn("What is Amazon Ergo used for?", suggestions)
        self.assertNotIn("Ergo stool price?", suggestions)
        self.assertNotIn("Ergo hair brush price?", suggestions)

    def test_same_subject_case_still_works(self):
        ergo_answer = (
            "Amazon Ergo is Amazon's AI coding model, built to help developers\n"
            "write, review and debug code faster. It understands repository context\n"
            "and can suggest fixes, generate tests and explain code.\n\n"
            "**You might also want to know:**\n"
            "- How to fine-tune Amazon Ergo for a specific coding task?\n"
            "- The ergonomic benefits of the Ergo Stool compared to traditional office chairs?\n"
            "- Which Ergo hair brush works best for curly hair?\n"
        )
        suggestions = extract_suggestions(ergo_answer, query="Amazon Ergo")
        self.assertEqual(
            suggestions,
            ["How to fine-tune Amazon Ergo for a specific coding task?"],
        )

    def test_body_specific_term_still_kept(self):
        answer = (
            "Photosynthesis uses chlorophyll in leaves to convert sunlight "
            "into chemical energy.\n\n**You might also want to know:**\n"
            "- How does chlorophyll capture light?\n"
            "- Which chair is most comfortable?\n"
        )
        kept = filter_suggestions(
            ["How does chlorophyll capture light?", "Which chair is most comfortable?"],
            query="What is photosynthesis?",
            answer=answer,
        )
        self.assertEqual(kept, ["How does chlorophyll capture light?"])


QUIZ_JSON = json.dumps(
    {
        "cheat_sheet_points": [
            "Photosynthesis converts light energy into chemical energy.",
            "It takes place in chloroplasts, in the thylakoid membranes.",
            "Light reactions produce ATP and NADPH.",
            "The Calvin cycle fixes carbon dioxide into sugars.",
            "Chlorophyll a absorbs red and blue light.",
            "Water is split, releasing oxygen as a byproduct.",
            "It is the basis of nearly all food chains on Earth.",
            "Factors: light intensity, CO2 concentration, temperature.",
        ],
        "quiz": [
            {
                "question": "Where does photosynthesis take place?",
                "answer": "In chloroplasts.",
                "explanation": "Chloroplasts hold the chlorophyll that captures light.",
            },
            {
                "question": "What gas is released during photosynthesis?",
                "answer": "Oxygen.",
                "explanation": "Water is split in the light reactions, freeing oxygen.",
            },
            {
                "question": "What is the main pigment?",
                "answer": "Chlorophyll.",
                "explanation": "Chlorophyll absorbs red and blue light for the reactions.",
            },
            {
                "question": "What does the Calvin cycle fix?",
                "answer": "Carbon dioxide.",
                "explanation": "The cycle builds sugars from carbon dioxide.",
            },
            {
                "question": "Name one product of the light reactions.",
                "answer": "ATP.",
                "explanation": "Light energy is stored as ATP for the Calvin cycle.",
            },
            {
                "question": "Which organelle hosts the Calvin cycle?",
                "answer": "The chloroplast stroma.",
                "explanation": "The stroma is where carbon fixation happens.",
            },
            {
                "question": "What provides energy for photosynthesis?",
                "answer": "Sunlight.",
                "explanation": "Light reactions are powered by sunlight.",
            },
            {
                "question": "What is split to release oxygen?",
                "answer": "Water.",
                "explanation": "Splitting water releases oxygen as a byproduct.",
            },
            {
                "question": "Name a factor affecting the rate.",
                "answer": "Light intensity.",
                "explanation": "More light means faster light reactions, up to a limit.",
            },
            {
                "question": "What sugar is the main product?",
                "answer": "Glucose.",
                "explanation": "The Calvin cycle produces glucose from carbon dioxide.",
            },
        ],
    }
)


class TestQuizExplanations(unittest.TestCase):
    WS_ROOT = _BACKEND / "data" / "workspaces" / "test-round41"

    def tearDown(self):
        shutil.rmtree(self.WS_ROOT, ignore_errors=True)

    def _run_quiz_stream(self, model_text):
        import app.services.doc_generator as doc_generator

        captured: dict[str, object] = {}
        real_pyq = doc_generator.generate_pyq_pdf

        def _recording_pyq(title, questions, subject="", year=""):
            captured["quiz"] = list(questions)
            return real_pyq(title, questions, subject, year)

        def _fake_grounded(*a, **k):
            captured["prompt"] = a[0] if a else ""
            return model_text

        patches = (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat._response_cache_get", return_value=None),
            patch(
                "app.services.conversation_health.enforce_three_turn_rule_if_applicable",
                return_value=None,
            ),
            patch(
                "app.routes.chat.retrieve_sources",
                return_value=[
                    {
                        "title": "Photosynthesis",
                        "url": "https://example.org/photo",
                        "snippet": "Photosynthesis is how plants make food.",
                    }
                ],
            ),
            patch(
                "app.routes.chat.generate_grounded_answer",
                side_effect=_fake_grounded,
            ),
            patch(
                "app.services.doc_generator.generate_pyq_pdf",
                side_effect=_recording_pyq,
            ),
        )
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        payload = ChatRequest(
            user_id="test-round41",
            session_id="test-session-quiz",
            query="Make a PDF quiz on Photosynthesis",
        )
        events = _collect_events(chat_stream(payload))
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        files = done[0].get("files") or []
        self.assertTrue(
            any(f["path"].startswith("quiz-") for f in files),
            f"no quiz file in {files}",
        )
        return captured

    def test_quiz_instruction_asks_for_explanations(self):
        captured = self._run_quiz_stream(QUIZ_JSON)
        prompt = str(captured.get("prompt") or "")
        self.assertIn(
            '"explanation": "One line: why this is the answer."', prompt
        )

    def test_quiz_explanations_captured_primary_branch(self):
        captured = self._run_quiz_stream(QUIZ_JSON)
        quiz = captured.get("quiz")
        assert isinstance(quiz, list)
        self.assertEqual(len(quiz), 10)
        for item in quiz:
            self.assertTrue(str(item.get("explanation") or "").strip(), item)
        self.assertEqual(
            quiz[0]["explanation"],
            "Chloroplasts hold the chlorophyll that captures light.",
        )

    def test_quiz_why_alias_captured(self):
        data = json.loads(QUIZ_JSON)
        for item in data["quiz"]:
            item["why"] = item.pop("explanation")
        captured = self._run_quiz_stream(json.dumps(data))
        quiz = captured.get("quiz")
        assert isinstance(quiz, list)
        self.assertEqual(
            quiz[0]["explanation"],
            "Chloroplasts hold the chlorophyll that captures light.",
        )

    def test_quiz_explanations_captured_tolerant_branch(self):
        # Trailing comma: the strict extractor fails, the tolerant one
        # repairs it — the quiz must still carry its explanations.
        tolerant_raw = QUIZ_JSON[:-1] + ",}"
        captured = self._run_quiz_stream(tolerant_raw)
        quiz = captured.get("quiz")
        assert isinstance(quiz, list)
        self.assertEqual(len(quiz), 10)
        self.assertEqual(
            quiz[0]["explanation"],
            "Chloroplasts hold the chlorophyll that captures light.",
        )


if __name__ == "__main__":
    unittest.main()
