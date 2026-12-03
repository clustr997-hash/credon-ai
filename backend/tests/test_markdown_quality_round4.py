"""Round-4 phone fixes: markdown + answer quality.

(a) Empty sections: a heading with nothing under it ("## Key points"
    as the last line, one heading straight after another) must not
    render — in chat answers (_clean_answer), in cheat-sheet PDFs
    ("Key points" with no points), or in notes PDFs (bare headings
    and a "Sources:" block with no citations).
(b) Truncation: when the stream's token-time budget fires
    mid-generation, the final answer must not end mid-sentence — it
    is trimmed to the last complete line, unclosed code fences are
    closed, and an honest note is appended.
(c) Stream-path guard: the round-3 anti-hallucination sanitizer ran
    only in generate_grounded_answer, but the phone's main path
    streams through generate_pipeline_stream — an invented model
    comparison streamed live was saved and shown as-is. The stream
    path now sanitizes the final text (the `done` event replaces the
    accumulated tokens with it), and reports low confidence when it
    removed a claim.
(d) _clean_answer's citation strip `[(\\d+)]` also ate code ("a[0]"
    became "a") and years ("[2024]") — it now strips citation-style
    markers only.
(e) Follow-up answers go through generate_sync directly, so nothing
    sanitized them either — they are now sanitized, grounded on the
    question plus the previous answer.

Run: python -m pytest tests/test_markdown_quality_round4.py -v
(from backend/)
"""

from __future__ import annotations

import io
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader

try:
    import fastapi  # noqa: F401
except ImportError:  # pragma: no cover - local env without user site on path
    import site

    sys.path.insert(0, site.getusersitepackages())

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg

_retrieval_stub = types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.services.answer_validator import (
    finalize_truncated_answer,
    strip_empty_sections,
)
from app.services.doc_generator import (
    build_cheat_sheet_prompt,
    cheat_sheet_data_to_markdown,
    generate_cheat_sheet_pdf,
    generate_notes_pdf,
    parse_cheat_sheet_json,
)
from app.services.generation_v2 import generate_followup_from_context
from app.models.schemas import ChatRequest
from app.routes.chat import _clean_answer, _pdf_request_topic, chat_stream

# The round-3 shipped hallucination, as shown in
# Screenshot_20261203_200831.jpg.
HALLUCINATED_COMPARISON = """Claude Opus 5.5 vs. "You" (GPT - 6.2 Astra)
(based on the latest public comparisons)

| Feature | Claude Opus 5.5 | GPT - 6.2 Astra |
|---|---|---|
| Overall LLM-Stats score | 58.0 | 57.8 |
| Benchmark wins | 4 out of 4 (closes head-to-head) | 0 out of 4 |
| Pricing (input + output) | ~2x cheaper per token | Higher cost per token |"""


def _pdf_text(pdf_bytes: bytes) -> str:
    return "\n".join(
        (page.extract_text() or "") for page in PdfReader(io.BytesIO(pdf_bytes)).pages
    )


def _collect_events(resp):
    import asyncio

    async def _drain():
        events = []
        async for chunk in resp.body_iterator:
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            for line in text.splitlines():
                if line.startswith("data: "):
                    events.append(json.loads(line[len("data: "):]))
        return events

    return asyncio.run(_drain())


# ── (a) Empty sections ───────────────────────────────────────────


class TestStripEmptySections(unittest.TestCase):
    def test_trailing_heading_is_dropped(self):
        self.assertEqual(
            strip_empty_sections("Intro text.\n\n## Key points\n"),
            "Intro text.",
        )

    def test_heading_followed_by_heading_is_dropped(self):
        self.assertEqual(
            strip_empty_sections("Intro\n\n## Key points\n\n## Next\n\nBody here."),
            "Intro\n\n## Next\n\nBody here.",
        )

    def test_heading_with_content_is_kept(self):
        text = "## A\n\nSome text.\n\n## B\n\n- one\n- two"
        self.assertEqual(strip_empty_sections(text), text)

    def test_heading_with_table_or_list_counts_as_content(self):
        text = "## Data\n\n| A | B |\n|---|---|\n| 1 | 2 |"
        self.assertEqual(strip_empty_sections(text), text)

    def test_heading_with_only_a_rule_is_empty(self):
        self.assertEqual(
            strip_empty_sections("Text.\n\n## Section\n\n---\n"),
            "Text.",
        )

    def test_heading_inside_a_code_fence_is_not_a_heading(self):
        text = "```\n## not a heading\n```\n\n## Real\n\nText."
        self.assertEqual(strip_empty_sections(text), text)

    def test_no_headings_returns_answer_unchanged(self):
        text = "Plain text, no headings at all."
        self.assertIs(strip_empty_sections(text), text)

    def test_clean_answer_drops_empty_sections(self):
        self.assertEqual(
            _clean_answer("## Head\n\nBody text here.\n\n## Tail\n"),
            "## Head\n\nBody text here.",
        )


class TestDocGeneratorEmptySections(unittest.TestCase):
    def test_cheat_sheet_with_no_points_has_no_key_points_heading(self):
        pdf = generate_cheat_sheet_pdf("Topic", ["", "   ", {"title": "", "explanation": ""}])
        self.assertNotIn("Key points", _pdf_text(pdf))

    def test_cheat_sheet_with_points_still_has_the_heading(self):
        pdf = generate_cheat_sheet_pdf(
            "Topic",
            [{"title": "Term", "explanation": "A real explanation of the term here.", "example": "Used in practice."}],
        )
        self.assertIn("Key points", _pdf_text(pdf))

    def test_notes_pdf_drops_trailing_empty_heading(self):
        pdf = generate_notes_pdf(
            "Notes", "## Intro\n\nSome text here.\n\n## Empty tail\n"
        )
        text = _pdf_text(pdf)
        self.assertIn("Intro", text)
        self.assertNotIn("Empty tail", text)

    def test_notes_pdf_drops_sources_block_with_no_citations(self):
        pdf = generate_notes_pdf(
            "Notes", "Some text.\n\nSources:\n\nSome other line.\n"
        )
        self.assertNotIn("Sources", _pdf_text(pdf))

    def test_notes_pdf_keeps_sources_block_with_citations(self):
        pdf = generate_notes_pdf(
            "Notes",
            "Some text.\n\nSources:\n- Example Title: https://example.com/page\n",
        )
        text = _pdf_text(pdf)
        self.assertIn("Sources", text)
        self.assertIn("Example Title", text)


# ── (b) Truncation ───────────────────────────────────────────────


class TestFinalizeTruncatedAnswer(unittest.TestCase):
    def test_mid_sentence_fragment_is_trimmed(self):
        out = finalize_truncated_answer(
            "First sentence complete. Second sentence got cut mid-"
        )
        self.assertTrue(out.startswith("First sentence complete."))
        self.assertNotIn("got cut mid-", out)
        self.assertIn("cut short", out)
        self.assertIn("ask me to continue", out)

    def test_clean_ending_only_gains_the_note(self):
        out = finalize_truncated_answer("First sentence. Second sentence.")
        self.assertTrue(out.startswith("First sentence. Second sentence."))
        self.assertIn("cut short", out)

    def test_unclosed_code_fence_is_closed(self):
        out = finalize_truncated_answer("Here is code:\n```python\nx = 1\ny = 2")
        self.assertIn("x = 1", out)
        self.assertIn("y = 2", out)
        # Fences balanced again, so the rest of the page is not code.
        self.assertEqual(out.count("```"), 2)
        self.assertIn("cut short", out)

    def test_trailing_table_row_fragment_is_dropped(self):
        out = finalize_truncated_answer(
            "Comparison:\n\n| A | B |\n|---|---|\n| 1 | 2 |\n| 3 |"
        )
        self.assertIn("| 1 | 2 |", out)
        self.assertNotIn("| 3 |", out)
        self.assertIn("cut short", out)

    def test_complete_table_row_is_kept(self):
        out = finalize_truncated_answer(
            "Comparison:\n\n| A | B |\n|---|---|\n| 1 | 2 |"
        )
        self.assertIn("| 1 | 2 |", out)
        self.assertIn("cut short", out)

    def test_single_fragment_is_kept_whole(self):
        out = finalize_truncated_answer("Only one fragment with no end")
        self.assertTrue(out.startswith("Only one fragment with no end"))
        self.assertIn("cut short", out)

    def test_earlier_list_items_survive_a_cut_last_item(self):
        out = finalize_truncated_answer("- item one\n- item tw")
        self.assertIn("- item one", out)
        self.assertNotIn("item tw", out)
        self.assertIn("cut short", out)

    def test_empty_input_stays_empty(self):
        self.assertEqual(finalize_truncated_answer(""), "")
        self.assertEqual(finalize_truncated_answer("   "), "   ")


# ── (d) Citation strip must not eat code or years ───────────────


class TestCleanAnswerCitationStrip(unittest.TestCase):
    def test_array_indices_are_preserved(self):
        self.assertEqual(
            _clean_answer("The first element is a[0] and arr[1][2] holds more."),
            "The first element is a[0] and arr[1][2] holds more.",
        )

    def test_citation_markers_are_stripped(self):
        self.assertEqual(
            _clean_answer("Paris is the capital [1]. It is old [2]."),
            "Paris is the capital . It is old .",
        )

    def test_line_leading_citation_is_stripped(self):
        self.assertEqual(
            _clean_answer("[1] Source note at line start."),
            "Source note at line start.",
        )

    def test_years_and_three_digit_brackets_are_preserved(self):
        self.assertEqual(
            _clean_answer("In [2024] the value rose. See [100] for details."),
            "In [2024] the value rose. See [100] for details.",
        )


# ── (c) Stream path sanitizes invented models ───────────────────


class TestStreamSanitizesUnverifiedModels(unittest.TestCase):
    def _run_stream(self, query, tokens):
        patches = (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat._response_cache_get", return_value=None),
            patch("app.routes.chat._response_cache_set"),
            patch("app.routes.chat.learn_from_conversation"),
            patch(
                "app.services.conversation_health.enforce_three_turn_rule_if_applicable",
                return_value=None,
            ),
            patch("app.routes.chat.retrieve_sources", return_value=[]),
            patch("app.routes.chat.retrieve_knowledge_context", return_value=[]),
            patch(
                "app.routes.chat.generate_pipeline_stream",
                return_value=iter(tokens),
            ),
        )
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        payload = ChatRequest(
            user_id="test-stream-guard",
            session_id="test-session-guard",
            query=query,
            deep_think=False,
        )
        return _collect_events(chat_stream(payload))

    def test_streamed_hallucination_is_removed_from_done_answer(self):
        # Tokens as the pipeline yields them: the invented comparison,
        # split into small chunks.
        tokens = [HALLUCINATED_COMPARISON[i : i + 25] for i in range(0, len(HALLUCINATED_COMPARISON), 25)]
        events = self._run_stream("You vs opus 5.5", tokens)
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1, f"expected exactly one done event, got {events}")
        final = str(done[0].get("answer") or "")
        # The invented model and its fake scores are gone from the
        # final text — the text the frontend commits and a refresh shows.
        self.assertNotIn("Astra", final)
        self.assertNotIn("GPT-6.2", final)
        self.assertNotIn("57.8", final)
        self.assertNotIn("58.0", final)
        self.assertNotIn("4 out of 4", final)
        # ...and the removal is disclosed honestly.
        self.assertIn("couldn't verify", final)
        # The grounded model the user asked about survives.
        self.assertIn("Claude Opus 5.5", final)
        # A doctored answer is never reported as confident.
        self.assertEqual(done[0].get("confidence"), "low")

    def test_grounded_streamed_answer_passes_through(self):
        answer = (
            "Claude Opus 4.5 scores 72.0 on the coding benchmark, "
            "while GPT-5.1 scores 70.5."
        )
        tokens = [answer[i : i + 20] for i in range(0, len(answer), 20)]
        events = self._run_stream("opus 4.5 vs gpt 5.1", tokens)
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(str(done[0].get("answer")), answer)
        self.assertNotIn("couldn't verify", str(done[0].get("answer")))


# ── (e) Follow-up answers are sanitized too ─────────────────────


class TestFollowupSanitizesUnverifiedModels(unittest.TestCase):
    def test_invented_model_in_followup_is_stripped(self):
        context = (
            "Claude Opus 4.5 is strong at coding. It scores well on benchmarks."
        )
        model_reply = (
            "Claude Opus 4.5 is a strong coding model, and GPT-5.1 is close behind. "
            "But the new GPT-9.9 Zeta beats both with a score of 99.9 on every benchmark."
        )
        with patch(
            "app.services.generation_v2.generate_sync", return_value=model_reply
        ):
            out = generate_followup_from_context(
                "How does it compare to GPT-5.1?", context, "en"
            )
        self.assertNotIn("Zeta", out)
        self.assertNotIn("99.9", out)
        self.assertIn("Claude Opus 4.5", out)
        self.assertIn("GPT-5.1", out)
        self.assertIn("couldn't verify", out)

    def test_grounded_followup_passes_through_unchanged(self):
        context = "Claude Opus 4.5 is strong at coding."
        model_reply = (
            "Claude Opus 4.5 handles long agentic tasks well because it keeps "
            "more context in mind while it works through each step."
        )
        with patch(
            "app.services.generation_v2.generate_sync", return_value=model_reply
        ):
            out = generate_followup_from_context(
                "Tell me more about its coding.", context, "en"
            )
        self.assertEqual(out, model_reply)


if __name__ == "__main__":
    unittest.main()


# ── Defect A (follow-up): raw JSON must never print in a PDF ────
#
# Shipped notes-how-to-create-quickly.pdf printed the model's raw
# JSON literally — {"cheatsheetpoints":[{"title":... — on both pages.
# The model used the key "cheatsheetpoints" (no underscores) and a
# trailing comma, so the strict extractor failed and the raw text
# fell through to a notes PDF.

# The shipped shape: alias key, trailing comma after the last point.
SHIPPED_JSON = (
    '{"cheatsheetpoints": ['
    '{"title": "Pick one topic", '
    '"explanation": "A focused topic keeps the sheet usable and quick to revise.", '
    '"example": "Photosynthesis, not all of biology."},'
    '{"title": "List the must-know points", '
    '"explanation": "Write down only the points you must remember for the exam or task.", '
    '"example": "Five formulas you always forget."},'
    '{"title": "Keep it to one page", '
    '"explanation": "A cheat sheet you cannot scan in a minute is just notes.", '
    '"example": "One A4 page, front side only."},], '
    '"how_to_use": "Read one point, cover it, and say it back in your own words.", '
    '"common_mistakes": ["Trying to cover everything.", "Copying whole paragraphs.", '
    '"No examples to anchor the ideas.", "Never revising the sheet after making it."]}'
)


class TestParseCheatSheetJson(unittest.TestCase):
    def test_alias_key_and_trailing_comma_parse(self):
        parsed = parse_cheat_sheet_json(SHIPPED_JSON)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(len(parsed["cheat_sheet_points"]), 3)
        self.assertEqual(parsed["cheat_sheet_points"][0]["title"], "Pick one topic")
        self.assertEqual(
            parsed["how_to_use"],
            "Read one point, cover it, and say it back in your own words.",
        )
        self.assertEqual(len(parsed["common_mistakes"]), 4)

    def test_prose_wrapped_and_fenced_json_parse(self):
        self.assertIsNotNone(
            parse_cheat_sheet_json("Here is your sheet:\n" + SHIPPED_JSON + "\nHope it helps!")
        )
        self.assertIsNotNone(
            parse_cheat_sheet_json("```json\n" + SHIPPED_JSON + "\n```")
        )

    def test_plain_prose_and_unrelated_json_return_none(self):
        self.assertIsNone(parse_cheat_sheet_json("Just some notes, no JSON here."))
        self.assertIsNone(parse_cheat_sheet_json('{"theme": "dark", "size": 12}'))
        self.assertIsNone(parse_cheat_sheet_json(""))
        self.assertIsNone(parse_cheat_sheet_json("{not json at all"))


class TestNotesPdfNeverPrintsRawJson(unittest.TestCase):
    def test_shipped_json_renders_as_formatted_points(self):
        pdf = generate_notes_pdf("Study Notes", SHIPPED_JSON)
        text = _pdf_text(pdf)
        # The regression itself: no raw JSON anywhere in the document.
        self.assertNotIn('{"', text)
        self.assertNotIn("cheatsheetpoints", text)
        self.assertNotIn("cheat_sheet_points", text)
        # ...and the content itself is all there, formatted.
        self.assertIn("Pick one topic", text)
        self.assertIn("A focused topic keeps the sheet usable", text)
        self.assertIn("Photosynthesis, not all of biology", text)
        self.assertIn("How to use this sheet", text)
        self.assertIn("Read one point, cover it", text)
        self.assertIn("Common mistakes", text)
        self.assertIn("Trying to cover everything", text)

    def test_prose_around_json_is_kept(self):
        pdf = generate_notes_pdf(
            "Notes", "Intro prose here.\n\n" + SHIPPED_JSON + "\n\nClosing line."
        )
        text = _pdf_text(pdf)
        self.assertNotIn('{"', text)
        self.assertIn("Intro prose here", text)
        self.assertIn("Closing line", text)
        self.assertIn("Pick one topic", text)

    def test_unrelated_json_renders_as_code_not_prose(self):
        pdf = generate_notes_pdf(
            "Notes", 'Config: {"theme": "dark", "size": 12} and more text.'
        )
        text = _pdf_text(pdf)
        self.assertIn("Config:", text)
        self.assertIn("dark", text)
        self.assertIn("and more text", text)

    def test_cheat_sheet_data_to_markdown(self):
        parsed = parse_cheat_sheet_json(SHIPPED_JSON)
        assert parsed is not None
        md = cheat_sheet_data_to_markdown(parsed)
        self.assertIn("**Pick one topic:**", md)
        self.assertIn("Example: Photosynthesis, not all of biology.", md)
        self.assertIn("## How to use this sheet", md)
        self.assertIn("## Common mistakes", md)
        self.assertNotIn('{"', md)


# ── Defect B (follow-up): cheat-sheet must stay on its topic ────
#
# The shipped sheet drifted: asked about creating a CHEAT-SHEET
# quickly, it covered creating websites and Minecraft builds. Root
# cause was the topic extractor: _pdf_request_topic stripped the
# word "cheat-sheet" as a format word even when it was the subject,
# leaving the topic "how to create quickly".


class TestCheatSheetStaysOnTopic(unittest.TestCase):
    def test_topic_keeps_topical_format_words(self):
        self.assertEqual(
            _pdf_request_topic("Make a cheat-sheet on how to create a cheat-sheet quickly"),
            "how to create a cheat-sheet quickly",
        )
        self.assertEqual(
            _pdf_request_topic("Make a cheat-sheet on cheat-sheets"),
            "cheat-sheets",
        )

    def test_topic_extraction_still_strips_real_format_words(self):
        self.assertEqual(
            _pdf_request_topic("Make a PDF cheat-sheet on Photosynthesis"),
            "Photosynthesis",
        )
        self.assertEqual(
            _pdf_request_topic("Create a PDF cheat sheet for HVAC systems"),
            "HVAC systems",
        )
        self.assertEqual(
            _pdf_request_topic("Create a quiz for me on Thermodynamics"),
            "Thermodynamics",
        )
        self.assertEqual(_pdf_request_topic("make pdf"), "")
        self.assertEqual(_pdf_request_topic("make a pdf for me"), "")
        self.assertEqual(_pdf_request_topic("Make a PDF of that"), "")

    def test_prompt_pins_the_subject(self):
        prompt = build_cheat_sheet_prompt("how to create a cheat-sheet quickly")
        self.assertIn("STAY ON TOPIC", prompt)
        self.assertIn("how to create a cheat-sheet quickly", prompt)
        self.assertIn("do not drift", prompt.lower())
