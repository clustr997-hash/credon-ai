"""Round 4.2 — attached document ignored (Worker B: attachment path).

Live bug (3 Dec 2026 ~23:20-23:26 IST, desktop + Swapnil's phone):
attaching quiz.pdf ("quiz.pdf ready — 1,193 characters read") and asking
"tell me about it" answered from a random web snippet ("An IDIS user can
be searched by using either Username or Name.") — on the phone, from a
same-name stranger ("Swapnil Shinde, System Administrator at TCS /
Associate Technical Support Engineer at SAS, Cary NC"). The answers were
web fragments, not model answers, so the failure was non-deterministic.

Root causes, all in app/routes/chat.py (the drop is in the chat path,
not in extraction — the 1,193 chars WERE read):

1. The deictic phrasing missed every document gate. "tell me about it"
   is neither a bare document task ("Answers") nor a summary request
   the old patterns recognised (they all need a document noun: "this
   pdf", "the attached document"). So it fell through to the follow-up
   / model path with the file still attached.
2. Instant mode dropped the document. In the default chat mode (web
   off, Think off — every normal message) chat() and chat_stream()
   called generate_grounded_answer(working_query, []) — the attached
   document never reached any answer builder. Only the narrow
   task/summary branches above ever saw the file.
3. The summary misread Q&A documents. _looks_like_heading promoted
   every "Ans: Gratitude" line to a section, so the summary's structure
   list read "CREDON AI, Ans: Gratitude, Ans: Kindness, ..." instead of
   the quiz's real structure — its questions.

Fix (same file): deictic about-asks ("tell me about it", "what is it
about?", "describe it", ...) now match _is_document_summary_request
and are answered deterministically FROM the document; instant mode
passes the attached document as its first source (and reports it);
the summary lists a Q&A document's questions with their answers and
no longer treats "Ans:" lines as headings; a follow-up asked after
the attach message recovers the file from the knowledge store when
it is the user's only stored document (the frontend clears
attachments after every send, so the second message carries no
document_context).

The downstream web search that produced the live snippets lives in
Worker A's region and is NOT fixed here — see the round-4.2 report:
app/services/models.py _fallback_builtin_answer step 3 searches the
web unconditionally when no model is available, and
app/services/generation_v2.py _followup_depth_answer does the same
for follow-ups. These tests assert the chat path never reaches them
for a document question: retrieve_sources raises if called at all.

All offline: web search is stubbed to fail if called, the model call
is stubbed where the test asserts on its inputs, no cloud keys used.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg

# Web search must never run for a document question: stub retrieval_v2
# so any retrieve_sources call fails the test loudly instead of hitting
# the network (the model-fallback paths swallow the error, the chat
# route does not — which is exactly the asymmetry under test).
_retrieval_stub = types.ModuleType("app.services.retrieval_v2")


def _no_web_search(*args, **kwargs):  # pragma: no cover - failure path
    raise AssertionError(f"web search must not run for a document question: {args!r}")


_retrieval_stub.retrieve_sources = _no_web_search
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.models.schemas import ChatRequest  # noqa: E402
from app.routes.chat import (  # noqa: E402
    _extract_document_questions,
    _is_document_summary_request,
    _looks_like_heading,
    _parse_document,
    _recent_attached_document,
    _summarise_document,
    chat,
    chat_stream,
)

# The Sustainable Happiness exam quiz, exactly as the backend's own
# extractor reads ~/workspace/user/files/quiz.pdf (1,214 chars; the
# frontend reported 1,193 — same text, slightly different trim).
QUIZ_TEXT = (
    "CREDON AI\n"
    "Exam prep: Sustainable happiness. Make a cheat-sheet (8-12 key points) and a 10- Quiz\n"
    "Q1. What are the two main dimensions of sustainable happiness?\n"
    "Ans: Inner and outer dimensions\n"
    "Q2. Which positive psychology practice involves noting what you re thankful for?\n"
    "Ans: Gratitude\n"
    "Q3. Name one act that can increase both the giver s and receiver s happiness.\n"
    "Ans: Kindness\n"
    "Q4. What term describes the deliberate focus on pleasant moments to extend their emotional\n"
    "impact?\n"
    "Ans: Savoring\n"
    "Q5. Which mindset helps reframe challenges positively?\n"
    "Ans: Optimism\n"
    "Q6. How does sustainable living relate to happiness according to the research?\n"
    "Ans: It reinforces purpose and contentment\n"
    "Q7. What is a common tool used to measure subjective well being?\n"
    "Ans: Subjective well being scales (e.g., PANAS, SWLS)\n"
    "Q8. What long term benefit is associated with consistent happiness practices?\n"
    "Ans: Enduring life satisfaction, better health, stronger relationships\n"
    "Q9. What is one practical step to implement sustainable happiness daily?\n"
    "Ans: Set a daily gratitude list\n"
    "Q10. How does community engagement contribute to sustainable happiness?\n"
    "Ans: It amplifies personal and collective well being\n"
    "Generated by Credon AI | Page 1/1\n"
)
QUIZ_DOC = "Document: quiz.pdf\n" + QUIZ_TEXT

# The live failure's fingerprints: a random web snippet, and a
# same-name stranger's profiles. Neither may appear in an answer about
# the attached file.
FORBIDDEN_FRAGMENTS = ("IDIS", "Swapnil Shinde", "Tata Consultancy", "TCS", "SAS, Cary")

DEICTIC_ABOUT_QUERIES = [
    "tell me about it",
    "Tell me about it",
    "what is it about?",
    "what's it about",
    "describe it",
    "explain it",
    "what does it say",
    "what's in it",
    "Ok i gave you quiz pdf tell me about it",
]

NOT_ABOUT_THE_DOCUMENT = [
    "What is the capital of France?",
    "Summarise the French Revolution",
    "Explain photosynthesis",
    "List the key points of the French Revolution",
    "What is the weather today?",
    "What is 2 + 2?",
    "Answers",
]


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


def _stream_answer_and_done(payload):
    events = _collect_events(chat_stream(payload))
    done = [e for e in events if e.get("type") == "done"]
    assert done, f"no done event for {payload.query!r}: {events!r}"
    answer = done[0].get("answer") or "".join(
        str(e.get("content") or "") for e in events if e.get("type") == "token"
    )
    return answer, done[0]


def _payload(query, doc=QUIZ_DOC, deep_think=False):
    return ChatRequest(
        user_id=f"round42-{uuid.uuid4().hex[:8]}",
        session_id=f"s-{uuid.uuid4().hex[:6]}",
        query=query,
        language="auto",
        deep_think=deep_think,
        document_context=doc,
        metadata={},
    )


class TestDeicticAboutAsksAreDocumentQuestions(unittest.TestCase):
    def test_fires_for_tell_me_about_it_forms(self):
        for q in DEICTIC_ABOUT_QUERIES:
            with self.subTest(query=q):
                self.assertTrue(_is_document_summary_request(q), q)

    def test_does_not_fire_without_a_document_referent(self):
        for q in NOT_ABOUT_THE_DOCUMENT:
            with self.subTest(query=q):
                self.assertFalse(_is_document_summary_request(q), q)


class TestQuizSummaryDescribesTheQuiz(unittest.TestCase):
    def test_questions_listed_with_answers_not_fake_sections(self):
        summary = _summarise_document(QUIZ_DOC, "en", "tell me about it")
        self.assertIn("sustainable happiness", summary.lower())
        self.assertIn("**Questions in this document**", summary)
        for n in range(1, 11):
            self.assertIn(f"Q{n}.", summary)
        self.assertIn("Inner and outer dimensions", summary)
        self.assertIn("Gratitude", summary)
        self.assertIn("Savoring", summary)
        # No generator footer riding along as Q10's answer.
        self.assertNotIn("Generated by Credon AI", summary)
        # No fake "structure" built from answer lines.
        self.assertNotIn("Ans: Gratitude", summary.split("**Questions in this document**")[0])
        self.assertNotIn("What's in this document", summary)

    def test_answer_lines_are_not_headings(self):
        self.assertFalse(_looks_like_heading("Ans: Gratitude"))
        self.assertFalse(_looks_like_heading("Ans: Inner and outer dimensions"))
        self.assertFalse(_looks_like_heading("Answer: Kindness"))
        parsed = _parse_document(QUIZ_DOC)
        heading_names = [h["name"] for h in parsed["headings"]]
        self.assertNotIn("Ans: Gratitude", heading_names)
        self.assertNotIn("Ans: Kindness", heading_names)

    def test_question_extraction_covers_all_ten(self):
        questions = _extract_document_questions(QUIZ_DOC)
        self.assertEqual(len(questions), 10)
        self.assertIn("two main dimensions", questions[0]["text"])
        self.assertNotIn("Generated by", questions[9]["text"])


class TestLiveVerificationCase(unittest.TestCase):
    """The exact live case: quiz.pdf attached, "tell me about it"."""

    def test_stream_default_mode_answers_from_the_quiz(self):
        answer, done = _stream_answer_and_done(_payload("tell me about it", deep_think=False))
        route = (done.get("metadata") or {}).get("routing", {})
        self.assertEqual(route.get("selected_route"), "document_summary")
        self.assertIn("sustainable happiness", answer.lower())
        self.assertIn("Q1.", answer)
        self.assertIn("Gratitude", answer)
        for fragment in FORBIDDEN_FRAGMENTS:
            self.assertNotIn(fragment, answer)
        sources = done.get("sources") or []
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["title"], "Attached document")

    def test_stream_think_mode_answers_from_the_quiz(self):
        answer, done = _stream_answer_and_done(_payload("tell me about it", deep_think=True))
        route = (done.get("metadata") or {}).get("routing", {})
        self.assertEqual(route.get("selected_route"), "document_summary")
        self.assertIn("sustainable happiness", answer.lower())
        self.assertIn("Q10.", answer)

    def test_sync_answers_from_the_quiz(self):
        response = chat(_payload("tell me about it", deep_think=False))
        self.assertEqual(
            response.metadata.get("routing", {}).get("selected_route"), "document_summary"
        )
        self.assertIn("sustainable happiness", response.answer.lower())
        self.assertIn("Q1.", response.answer)
        self.assertEqual([s.title for s in response.sources], ["Attached document"])
        for fragment in FORBIDDEN_FRAGMENTS:
            self.assertNotIn(fragment, response.answer)

    def test_other_deictic_forms_answer_from_the_quiz(self):
        for q in ["what is it about?", "describe it", "what does it say"]:
            with self.subTest(query=q):
                answer, done = _stream_answer_and_done(_payload(q, deep_think=False))
                self.assertEqual(
                    (done.get("metadata") or {}).get("routing", {}).get("selected_route"),
                    "document_summary",
                    q,
                )
                self.assertIn("sustainable happiness", answer.lower(), q)

    def test_real_quiz_pdf_file_routes_the_same(self):
        pdf_path = Path(__file__).resolve().parents[3] / "user" / "files" / "quiz.pdf"
        if not pdf_path.exists():
            self.skipTest(f"quiz.pdf not present at {pdf_path}")
        from app.services.ocr_ingest import extract_text_from_pdf_bytes

        parsed = extract_text_from_pdf_bytes(pdf_path.read_bytes())
        doc = "Document: quiz.pdf\n" + parsed["text"]
        answer, done = _stream_answer_and_done(_payload("tell me about it", doc=doc))
        self.assertEqual(
            (done.get("metadata") or {}).get("routing", {}).get("selected_route"),
            "document_summary",
        )
        self.assertIn("sustainable happiness", answer.lower())
        self.assertIn("Q1.", answer)


class TestInstantModeKeepsTheDocument(unittest.TestCase):
    """A content question about the file ("What is Q3's answer?") must
    also reach the answer builder WITH the document — the old code
    passed [] here in the default chat mode."""

    def test_document_is_first_source_of_the_model_call(self):
        seen: dict[str, object] = {}

        def _spy(query, sources, target_language, **kwargs):
            seen["sources"] = sources
            return "Kindness — from the attached document."

        with patch("app.routes.chat.generate_grounded_answer", side_effect=_spy):
            response = chat(_payload("What is the answer to Q3?", deep_think=False))
        sources = seen.get("sources") or []
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["title"], "Attached document")
        self.assertIn("Kindness", sources[0]["snippet"])
        self.assertIn("sustainable happiness", sources[0]["snippet"].lower())
        self.assertEqual(
            response.metadata.get("routing", {}).get("selected_route"), "instant_mode"
        )
        self.assertEqual([s.title for s in response.sources], ["Attached document"])
        self.assertIn("Kindness", response.answer)


class TestFollowUpRecovery(unittest.TestCase):
    """A follow-up sent AFTER the attach message carries no
    document_context (the frontend clears attachments on send). The
    file was ingested with the attach message, so the backend can
    still answer from it — but only when it is unambiguous."""

    def test_recovers_the_only_stored_document(self):
        stored = [
            {"document_id": "pdf-1", "title": "quiz.pdf", "text": QUIZ_TEXT, "source_type": "pdf"}
        ]
        payload = _payload("tell me about it", doc="", deep_think=False)
        with patch(
            "app.services.knowledge_store.list_user_documents", return_value=stored
        ):
            answer, done = _stream_answer_and_done(payload)
        self.assertEqual(
            (done.get("metadata") or {}).get("routing", {}).get("selected_route"),
            "document_summary",
        )
        self.assertIn("sustainable happiness", answer.lower())
        self.assertIn("Q1.", answer)

    def test_no_recovery_when_nothing_stored(self):
        with patch("app.services.knowledge_store.list_user_documents", return_value=[]):
            self.assertEqual(_recent_attached_document("u-no-docs"), "")

    def test_no_recovery_when_several_documents_stored(self):
        stored = [
            {"document_id": "pdf-1", "title": "quiz.pdf", "text": QUIZ_TEXT, "source_type": "pdf"},
            {"document_id": "pdf-2", "title": "notes.pdf", "text": "Other notes.", "source_type": "pdf"},
        ]
        with patch(
            "app.services.knowledge_store.list_user_documents", return_value=stored
        ):
            self.assertEqual(_recent_attached_document("u-two-docs"), "")

    def test_no_recovery_without_a_document_ask(self):
        stored = [
            {"document_id": "pdf-1", "title": "quiz.pdf", "text": QUIZ_TEXT, "source_type": "pdf"}
        ]
        payload = _payload("What is the capital of France?", doc="", deep_think=False)
        with (
            patch(
                "app.services.knowledge_store.list_user_documents", return_value=stored
            ),
            patch(
                "app.routes.chat.generate_grounded_answer",
                return_value="I couldn't verify an answer for this right now.",
            ),
        ):
            response = chat(payload)
        self.assertNotEqual(
            response.metadata.get("routing", {}).get("selected_route"),
            "document_summary",
        )
        self.assertNotIn("sustainable happiness", response.answer.lower())


if __name__ == "__main__":
    unittest.main()
