"""Attached-document summary grounding — regression tests.

Bug (2 Dec 2026, Swapnil's phone screenshot): attaching a PDF and
asking "Summarise the attached document and list its key points."
listed the attached document as source #1 but ALSO live web results
(AI-summarizer tool pages from paraphraser.io, scribbr.co.uk) as
sources 2-3+. Root causes, all in app/routes/chat.py:

1. The query matched neither the bare-instruction branch
   (_is_document_task: "Answers", "Solve them") nor the
   PDF-reference gate (_is_pdf_reference_query: American
   "summarize … pdf" only), so the general path searched the
   verbatim query on the web.
2. The model prompt truncates every source snippet to 600 chars
   (generation_v2._build_messages), so of the up-to-12000 chars the
   frontend sends, the model saw only the document's first 600 —
   the web snippets supplied 5x more text than the document itself.

Fix: a dedicated document-summary branch (chat + chat/stream) that
answers FROM the attached document only — no web search, no model
call, full text used via a deterministic extractive summary — and
the PDF-reference gate now covers the British spelling + "document".

All offline: model/search are mocked or bypassed; no cloud keys used.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import fastapi  # noqa: F401
except ImportError:  # pragma: no cover - local env without user site on path
    import site

    sys.path.insert(0, site.getusersitepackages())

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg

# retrieval_v2 needs trafilatura/DDGS, which are not installed in every
# local python. Stub it in sys.modules so the import inside chat.py
# resolves to this stub (returning no results) instead of hitting the
# network. Tests patch it with a Mock where they assert on calls.
_retrieval_stub = types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.models.schemas import ChatRequest
from app.routes.chat import (
    _document_summary_intent,
    _document_unreadable_note,
    _is_document_summary_request,
    _is_pdf_reference_query,
    _parse_document,
    _summarise_document,
    _unreadable_document_reply,
    chat,
    chat_stream,
)

# A document long enough that the old model-prompt view (first 600
# chars) could never see its tail: the distinctive mitochondria
# sentence sits past char 900.
DOC = (
    "Photosynthesis is the process by which green plants convert sunlight, water and carbon dioxide "
    "into glucose and oxygen. The light-dependent reactions take place in the thylakoid membranes of "
    "the chloroplast, where water is split and ATP and NADPH are produced. The Calvin cycle then fixes "
    "carbon dioxide into sugar in the stroma, using the ATP and NADPH from the first stage. "
    "Chlorophyll a and b absorb mainly blue and red light, which is why leaves look green. "
    "The overall equation is 6CO2 + 6H2O + light energy -> C6H12O6 + 6O2. "
    "Factors that limit the rate include light intensity, carbon dioxide concentration and temperature. "
    "Farmers in Maharashtra use this knowledge to time irrigation for sugarcane, because a well-watered "
    "crop in full sun fixes carbon fastest in the late morning hours. "
    "Stomata open to let carbon dioxide in, but that also loses water, so plants balance gas exchange "
    "against dehydration on hot dry afternoons. "
    "The mitochondria produce ATP through oxidative phosphorylation, which powers the active transport "
    "of mineral ions from the soil into the root hair cells of the plant."
)
assert len(DOC) > 900, len(DOC)

# Same subject, but as the frontend actually sends it: "Document:
# <filename>" header, "[Page N]" markers, section headings.
DOC_PAGED = (
    "Document: photosynthesis-notes.pdf\n"
    "[Page 1] Introduction\n"
    "Photosynthesis is the process by which green plants convert sunlight, water and carbon dioxide into glucose and oxygen. "
    "The light-dependent reactions take place in the thylakoid membranes of the chloroplast, where water is split and ATP and NADPH are produced. "
    "\n[Page 2] The Calvin Cycle\n"
    "The Calvin cycle fixes carbon dioxide into sugar in the stroma, using the ATP and NADPH from the first stage. "
    "Chlorophyll a and b absorb mainly blue and red light, which is why leaves look green. "
    "The overall equation is 6CO2 + 6H2O + light energy -> C6H12O6 + 6O2. "
    "Factors that limit the rate include light intensity, carbon dioxide concentration and temperature. "
    "Farmers in Maharashtra use this knowledge to time irrigation for sugarcane, because a well-watered crop in full sun fixes carbon fastest in the late morning hours. "
    "Stomata open to let carbon dioxide in, but that also loses water, so plants balance gas exchange against dehydration on hot dry afternoons. "
    "The mitochondria produce ATP through oxidative phosphorylation, which powers the active transport of mineral ions from the soil into the root hair cells of the plant."
)

# Text pages plus a vision-described embedded image, in the exact
# "[Page N image: name]" format ingest.py emits.
DOC_WITH_IMAGE = (
    "Document: lab-notes.pdf\n"
    "[Page 1] Photosynthesis Setup\n"
    "Photosynthesis is the process by which green plants convert sunlight, water and carbon dioxide into glucose and oxygen. "
    "The light-dependent reactions take place in the thylakoid membranes of the chloroplast, where water is split and ATP and NADPH are produced. "
    "The Calvin cycle fixes carbon dioxide into sugar in the stroma, using the ATP and NADPH from the first stage. "
    "\n[Page 2 image: chloroplast-diagram.png]\n"
    "A labelled diagram of a chloroplast showing the thylakoid stacks and the stroma where the Calvin cycle runs. "
    "Arrows show sunlight entering the thylakoids and glucose leaving the stroma into the plant cell. "
    "\n[Page 3] Results\n"
    "Chlorophyll a and b absorb mainly blue and red light, which is why leaves look green. "
    "Factors that limit the rate include light intensity, carbon dioxide concentration and temperature."
)

WEB_SOURCES = [
    {
        "title": "AI Summarizer - paraphraser.io",
        "url": "https://www.paraphraser.io/summarizer",
        "snippet": "Free AI summarizer tool that condenses long text into short summaries online.",
    },
    {
        "title": "Summarising tool - scribbr.co.uk",
        "url": "https://www.scribbr.co.uk/summarising-tool/",
        "snippet": "Summarise your text with our free summarising tool and get key points instantly.",
    },
]

SUMMARY_QUERIES = [
    "Summarise the attached document and list its key points.",
    "Summarize the attached document and list its key points.",
    "Summarise this pdf please",
    "Summarize this document",
    "What is in the attached file?",
    "Describe the attached document",
    "List the key points of the attached document",
    "Give me an overview of the attached document",
    "Summarise this",
]

NOT_SUMMARY_QUERIES = [
    "What is the capital of France?",
    "Summarise the French Revolution",
    "Explain photosynthesis",
    "List the key points of the French Revolution",
    "What is the weather today?",
    "Answers",
]


class TestDocumentSummaryPredicate(unittest.TestCase):
    def test_fires_for_summary_requests(self):
        for q in SUMMARY_QUERIES:
            with self.subTest(query=q):
                self.assertTrue(_is_document_summary_request(q), q)

    def test_does_not_fire_for_other_questions(self):
        for q in NOT_SUMMARY_QUERIES:
            with self.subTest(query=q):
                self.assertFalse(_is_document_summary_request(q), q)

    def test_pdf_reference_gate_now_covers_summarise_document(self):
        # Defense in depth: even if the summary branch were bypassed,
        # the general path must not run web search for this query.
        self.assertTrue(
            _is_pdf_reference_query("Summarise the attached document and list its key points.")
        )
        self.assertTrue(_is_pdf_reference_query("Summarize this pdf"))
        self.assertFalse(_is_pdf_reference_query("What is the capital of France?"))


class TestDocumentParsing(unittest.TestCase):
    def test_page_markers_and_headings_are_tracked(self):
        parsed = _parse_document(DOC_PAGED)
        self.assertEqual(parsed["filename"], "photosynthesis-notes.pdf")
        self.assertEqual([h["name"] for h in parsed["headings"]], ["Introduction", "The Calvin Cycle"])
        self.assertEqual(parsed["headings"][1]["page"], 2)
        pages = {s["page"] for s in parsed["sentences"]}
        self.assertEqual(pages, {1, 2})
        calvin = [s for s in parsed["sentences"] if "Calvin cycle fixes" in s["text"]]
        self.assertEqual(len(calvin), 1)
        self.assertEqual(calvin[0]["page"], 2)
        self.assertEqual(calvin[0]["section"], "The Calvin Cycle")

    def test_image_blocks_are_parsed_not_treated_as_text(self):
        parsed = _parse_document(DOC_WITH_IMAGE)
        self.assertEqual(len(parsed["images"]), 1)
        self.assertEqual(parsed["images"][0]["page"], 2)
        self.assertEqual(parsed["images"][0]["name"], "chloroplast-diagram.png")
        self.assertIn("thylakoid stacks", parsed["images"][0]["description"])
        image_sentences = [s for s in parsed["sentences"] if s["is_image"]]
        self.assertTrue(image_sentences)
        self.assertTrue(all(s["page"] == 2 for s in image_sentences))
        # Text resumes on page 3 after the image block.
        results = [s for s in parsed["sentences"] if "Chlorophyll a and b" in s["text"]]
        self.assertEqual(results[0]["page"], 3)
        self.assertEqual(results[0]["section"], "Results")

    def test_link_context_tail_is_not_document_content(self):
        doc = DOC_PAGED + "\nThe user shared this page (https://example.com/summarizer). Content:\nFree AI summarizer tool that condenses long text into short summaries online."
        summary = _summarise_document(doc, "en")
        self.assertNotIn("paraphraser", summary.lower())
        self.assertNotIn("Free AI summarizer tool", summary)


class TestDocumentCitationsAndStructure(unittest.TestCase):
    def test_key_points_cite_document_pages_and_sections(self):
        summary = _summarise_document(DOC_PAGED, "en", "Summarise the attached document and list its key points.")
        self.assertIn("photosynthesis-notes.pdf", summary)
        # Citations point at the document's own pages/sections, never web URLs.
        self.assertRegex(summary, r"\(p\. 2, § The Calvin Cycle\)")
        self.assertNotIn("http", summary)
        self.assertNotIn("paraphraser", summary.lower())

    def test_structure_lists_headings_in_order(self):
        summary = _summarise_document(DOC_PAGED, "en")
        self.assertIn("**Structure**", summary)
        self.assertLess(summary.index("Introduction"), summary.index("The Calvin Cycle"))

    def test_key_concepts_come_from_the_document(self):
        summary = _summarise_document(DOC_PAGED, "en")
        self.assertIn("**Key concepts**", summary)
        for term in ("photosynthesis", "carbon", "dioxide"):
            self.assertIn(term, summary.lower())

    def test_sections_connection_is_derived_not_invented(self):
        summary = _summarise_document(DOC_PAGED, "en")
        # Both sections share carbon-dioxide vocabulary, so a
        # connection line is derived; it must name real sections.
        if "**How the sections connect**" in summary:
            self.assertIn("The Calvin Cycle", summary)

    def test_image_section_lists_vision_described_images(self):
        summary = _summarise_document(DOC_WITH_IMAGE, "en", "Summarise the attached document.")
        self.assertIn("**Images in the document**", summary)
        self.assertIn("chloroplast-diagram.png", summary)
        self.assertIn("p. 2", summary)


class TestDocumentSummaryIntent(unittest.TestCase):
    def test_intent_detection(self):
        self.assertEqual(_document_summary_intent("Summarise the attached document and list its key points."), "summary")
        self.assertEqual(_document_summary_intent("Summarise this"), "summary")
        self.assertEqual(_document_summary_intent("List the key points of the attached document"), "key_points")
        self.assertEqual(_document_summary_intent("What is in the attached file?"), "describe")
        self.assertEqual(_document_summary_intent("Describe the attached document"), "describe")

    def test_key_points_intent_leads_with_key_points(self):
        summary = _summarise_document(DOC_PAGED, "en", "List the key points of the attached document")
        self.assertLess(summary.index("**Key points**"), summary.index("**Summary**"))

    def test_describe_intent_leads_with_what_is_in_it(self):
        summary = _summarise_document(DOC_PAGED, "en", "What is in the attached file?")
        self.assertIn("**What's in this document**", summary)
        self.assertLess(summary.index("**What's in this document**"), summary.index("**Summary**"))

    def test_summary_intent_leads_with_summary(self):
        summary = _summarise_document(DOC_PAGED, "en", "Summarise the attached document and list its key points.")
        self.assertLess(summary.index("**Summary**"), summary.index("**Key points**"))


class TestExtractiveSummary(unittest.TestCase):
    def test_grounds_on_full_document_text_not_first_600_chars(self):
        summary = _summarise_document(DOC, "en")
        # The mitochondria sentence sits past char 1500 — the old
        # model-prompt view (first 600 chars) could never contain it.
        self.assertIn("mitochondria produce ATP through oxidative phosphorylation", summary)
        self.assertIn("Photosynthesis", summary)

    def test_never_mentions_web_summarizer_tools(self):
        summary = _summarise_document(DOC, "en")
        for junk in ("paraphraser", "scribbr", "summarizer tool"):
            self.assertNotIn(junk, summary.lower())

    def test_has_summary_and_key_points_sections(self):
        summary = _summarise_document(DOC, "en")
        self.assertIn("**Summary**", summary)
        self.assertIn("**Key points**", summary)
        self.assertIn("- ", summary)

    def test_short_document_still_answered_from_its_text(self):
        short = "The powerhouse of the cell is the mitochondria, which generates most of the ATP."
        out = _summarise_document(short, "en")
        self.assertIn("mitochondria", out)

    def test_empty_document_returns_empty(self):
        self.assertEqual(_summarise_document("", "en"), "")
        self.assertEqual(_summarise_document("   ", "en"), "")

    def test_vision_transcription_of_an_image_survives_summarising(self):
        # Round 4 (image OCR/vision): the transcription the ingest
        # path returns as vision_text rides to chat as document_context
        # ("Document: <name>\n<vision_text>"). The summary branch
        # answers from that text, so the image's words must survive
        # summarising — the answer can then use them.
        doc = (
            "Document: notes.png\n"
            "Photosynthesis Notes\n"
            "Photosynthesis is the process by which green plants make Glucose "
            "from Sunlight, Carbon dioxide and water.\n"
            "Mitochondria | Respiration releases energy\n"
            "Chlorophyll | Traps Sunlight\n\n"
            "[Image context:]\n"
            "A study-notes page with a table. The table lists cell parts in "
            "the left column and their jobs in the right column."
        )
        out = _summarise_document(doc, "en")
        for word in ("Photosynthesis", "Glucose", "Mitochondria", "Chlorophyll"):
            self.assertIn(word, out)


class TestUnreadableDocument(unittest.TestCase):
    def test_scanned_pdf_note_is_detected(self):
        note = "The user attached notes.pdf (pdf), but no readable text could be extracted from it — it is probably a scanned or image-based file."
        parsed = _document_unreadable_note(note)
        self.assertEqual(parsed, {"name": "notes.pdf", "kind": "pdf"})

    def test_unreadable_reply_names_ocr_as_the_fix(self):
        reply = _unreadable_document_reply({"name": "notes.pdf", "kind": "pdf"}, "en")
        self.assertIn("notes.pdf", reply)
        self.assertIn("OCR", reply)
        self.assertNotIn("paraphraser", reply.lower())

    def test_unreadable_image_reply_no_longer_claims_no_vision_model(self):
        # Groq vision is wired at ingest level now: an image ingest
        # failure must not claim "I don't have a vision model". The
        # reply says the image WAS sent to be read and nothing came
        # back, and points at a clearer re-upload as the next step.
        reply = _unreadable_document_reply({"name": "photo.png", "kind": "image"}, "en")
        self.assertIn("photo.png", reply)
        self.assertIn("couldn't read the text in it just now", reply)
        self.assertIn("sent to be read", reply)
        self.assertIn("clearer, well-lit photo", reply)
        self.assertNotIn("don't have a vision model", reply)
        self.assertNotIn("can't read pictures", reply)
        self.assertNotIn("vision service didn't return a description", reply)
        hinglish = _unreadable_document_reply({"name": "photo.png", "kind": "image"}, "hinglish")
        self.assertNotIn("koi vision model nahi hai", hinglish)
        self.assertIn("dobara upload", hinglish)


class TestChatEndpointSummaryGrounding(unittest.TestCase):
    """End-to-end through chat(): a document-summary request must be
    answered from document_context only — web search is never
    consulted and no model is called."""

    def _payload(self, **overrides):
        data = {
            "user_id": "test-user",
            "session_id": "test-session",
            "query": "Summarise the attached document and list its key points.",
            "document_context": DOC,
        }
        data.update(overrides)
        return ChatRequest(**data)

    def test_summary_grounds_on_document_and_never_searches_web(self):
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.retrieve_sources") as mock_search,
            patch("app.routes.chat.retrieve_knowledge_context", return_value=[]),
            patch("app.routes.chat.generate_grounded_answer") as mock_model,
            patch("app.routes.chat.learn_from_conversation"),
            patch("app.routes.chat._response_cache_set"),
        ):
            mock_search.side_effect = AssertionError("web search must not run for a document summary")
            mock_model.side_effect = AssertionError("no model call for a document summary")
            resp = chat(self._payload(document_context=DOC_PAGED))

        self.assertEqual(resp.metadata["routing"]["selected_route"], "document_summary")
        self.assertEqual(resp.confidence, "high")
        # Only the attached document is listed — no web sources.
        self.assertEqual([(s.title, s.url) for s in resp.sources], [("Attached document", "")])
        # Grounded on the FULL document, including its tail past 600 chars.
        self.assertIn("mitochondria produce ATP through oxidative phosphorylation", resp.answer)
        self.assertIn("Photosynthesis", resp.answer)
        # Citations point at the document's own pages/sections.
        self.assertIn("photosynthesis-notes.pdf", resp.answer)
        self.assertRegex(resp.answer, r"\(p\. \d")
        self.assertIn("**Structure**", resp.answer)
        # No web-summarizer content leaked in.
        for junk in ("paraphraser", "scribbr"):
            self.assertNotIn(junk, resp.answer.lower())
        mock_search.assert_not_called()
        mock_model.assert_not_called()

    def test_scanned_pdf_summary_request_says_so_plainly(self):
        unreadable = (
            "The user attached notes.pdf (pdf), but no readable text could be extracted from it — "
            "it is probably a scanned or image-based file."
        )
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.retrieve_sources") as mock_search,
        ):
            mock_search.side_effect = AssertionError("web search must not run for an unreadable document")
            resp = chat(self._payload(document_context=unreadable))

        self.assertEqual(resp.metadata["routing"]["selected_route"], "document_unreadable")
        self.assertIn("notes.pdf", resp.answer)
        self.assertIn("OCR", resp.answer)
        mock_search.assert_not_called()

    def test_unrelated_query_without_a_document_answers_from_knowledge(self):
        # Control: the branch is doc-gated, and the mocks are
        # meaningful — an ordinary question with no attachment takes
        # the general path, NOT the document branch.
        #
        # Round-4 Order 1 changed the second half of the old control:
        # there is no user-facing web-search toggle anymore, and a
        # stable knowledge question ("What is the capital of France?")
        # is answered from knowledge WITHOUT a web search — the
        # backend only searches for fresh/external facts, explicit
        # requests, research reports, or head-to-head comparisons.
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.retrieve_sources", return_value=WEB_SOURCES[:1]) as mock_search,
            patch("app.routes.chat.retrieve_knowledge_context", return_value=[]),
            patch("app.routes.chat.generate_grounded_answer", return_value="canned model answer"),
            patch("app.routes.chat.learn_from_conversation"),
            patch("app.routes.chat._response_cache_set"),
        ):
            resp = chat(self._payload(query="What is the capital of France?", document_context="", deep_think=False))

        mock_search.assert_not_called()
        self.assertEqual(resp.answer, "canned model answer")
        self.assertNotEqual(resp.metadata["routing"]["selected_route"], "document_summary")


class TestChatStreamSummaryGrounding(unittest.TestCase):
    def test_stream_summary_grounds_on_document(self):
        import asyncio

        payload = ChatRequest(
            user_id="test-user",
            session_id="test-session",
            query="Summarise the attached document and list its key points.",
            document_context=DOC,
        )
        with (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat.retrieve_sources") as mock_search,
        ):
            mock_search.side_effect = AssertionError("web search must not run for a document summary")
            response = chat_stream(payload)

            async def _collect():
                chunks = []
                async for chunk in response.body_iterator:
                    chunks.append(chunk if isinstance(chunk, str) else chunk.decode())
                return "".join(chunks)

            body = asyncio.run(_collect())

        mock_search.assert_not_called()
        self.assertIn("document_summary", body)
        self.assertIn("mitochondria produce ATP through oxidative phosphorylation", body)
        self.assertIn("Attached document", body)
        self.assertNotIn("paraphraser", body.lower())
        self.assertNotIn("scribbr", body.lower())


if __name__ == "__main__":
    unittest.main()
