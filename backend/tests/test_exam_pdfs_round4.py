"""Round-4 Worker 13: quiz + cheat-sheet PDF layout regressions.

The shipped Sustainable Happiness quiz.pdf / cheat-sheet__1.pdf (3 Dec
2026 ~22:08 IST) had:
  1. raw user goal as the title, truncated mid-sentence at 80 chars;
  2. quiz answers as bare one-word phrases with no explanation;
  3. no worked example / How-to-use / Common-mistakes in the sheet,
     even though the renderer supports them;
  4. literal "**" markers printed in the "Key terms" table;
  5. a "Key terms" table that repeated the list verbatim and covered
     only 8 of 12 terms (hard cap);
  6. point 6's explanation folded into its bold title line.

Run: python -m unittest tests.test_exam_pdfs_round4 -v   (from backend/)
"""

from __future__ import annotations

import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfReader

from app.routes.agent import (
    AgentRunRequest,
    _derive_quiz_explanations,
    _extract_exam_structured,
    _extract_exam_structured_full,
    _make_exam_pdfs,
)
from app.services.doc_generator import (
    build_cheat_sheet_prompt,
    clean_document_title,
    generate_cheat_sheet_pdf,
    generate_pyq_pdf,
    strip_markdown_markers,
)

GOAL = (
    "Exam prep: Sustainable happiness. Make a cheat-sheet "
    "(8-12 key points) and a 10-question quiz."
)

SHEET_POINTS = [
    {"title": "Inner vs. Outer Dimensions",
     "explanation": "Sustainable happiness balances internal well-being (mindset, emotions) with external actions (lifestyle, community).",
     "example": "Start the day with a five-minute breathing exercise."},
    {"title": "Gratitude Practice",
     "explanation": "Regularly noting what you're thankful for strengthens positive emotions and resilience.",
     "example": "Write down three things you are thankful for every night."},
    # Shipped defect: explanation folded into the title, with markers.
    {"title": "Optimism Cultivation **– Reframing challenges positively enhances long-term satisfaction.**",
     "explanation": "", "example": ""},
    {"title": "Kindness Actions",
     "explanation": "Small, intentional acts (e.g., helping a neighbor) boost both giver and receiver's happiness.",
     "example": "Help a neighbour carry groceries."},
]

QUIZ = [
    {"question": "What are the two main dimensions of sustainable happiness?",
     "answer": "Inner and outer dimensions",
     "explanation": "Happiness has an inner side (mindset, emotions) and an outer side (lifestyle, community)."},
    {"question": "Which practice involves noting what you're thankful for?",
     "answer": "Gratitude",
     "explanation": "Gratitude is the practice of noting what you are thankful for."},
    {"question": "Name one act that can increase both the giver's and receiver's happiness.",
     "answer": "Kindness",
     "explanation": "A small intentional act of kindness boosts happiness for both the giver and the receiver."},
    {"question": "What term describes the deliberate focus on pleasant moments to extend their emotional impact?",
     "answer": "Savoring",
     "explanation": "Savoring means deliberately focusing on pleasant moments to prolong their impact."},
    {"question": "Which mindset helps reframe challenges positively?",
     "answer": "Optimism",
     "explanation": "Optimism reframes challenges positively, which enhances long-term satisfaction."},
]


def _text(pdf_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def _pages(pdf_bytes: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return [(p.extract_text() or "") for p in reader.pages]


class TestCleanDocumentTitle(unittest.TestCase):
    def test_raw_goal_becomes_topic_only(self):
        self.assertEqual(clean_document_title(GOAL), "Sustainable Happiness")

    def test_cheat_sheet_prefix_not_duplicated(self):
        title = clean_document_title("Cheat Sheet: Photosynthesis")
        self.assertEqual(title, "Cheat Sheet: Photosynthesis")
        pdf_text = _text(generate_cheat_sheet_pdf(title, SHEET_POINTS))
        self.assertNotIn("Cheat Sheet: Cheat Sheet", pdf_text)

    def test_long_topic_truncates_at_word_boundary_with_ellipsis(self):
        title = clean_document_title(
            "Exam prep: The complete history of the Roman Empire from its founding "
            "through the republic and into the imperial period and beyond."
        )
        self.assertEqual(
            title, "The Complete History of the Roman Empire From Its Founding…"
        )
        self.assertNotIn("Exam prep", title)

    def test_instruction_topic_survives(self):
        # A topic that IS an instruction must not be cut to "How to".
        self.assertEqual(
            clean_document_title("How to make a cheat-sheet quickly"),
            "How to Make a Cheat-Sheet Quickly",
        )

    def test_markdown_markers_and_acronyms(self):
        self.assertEqual(
            clean_document_title("**SWLS** and PANAS scales"),
            "SWLS and PANAS Scales",
        )
        self.assertEqual(clean_document_title(""), "Exam Prep")


class TestStripMarkdownMarkers(unittest.TestCase):
    def test_bold_italics_code_links_stripped(self):
        self.assertEqual(strip_markdown_markers("**Kindness Actions**"), "Kindness Actions")
        self.assertEqual(strip_markdown_markers("a `code` span"), "a code span")
        self.assertEqual(strip_markdown_markers("[text](https://example.com)"), "text")
        self.assertEqual(strip_markdown_markers("## Heading"), "Heading")

    def test_maths_and_identifiers_survive(self):
        self.assertEqual(strip_markdown_markers("2 * 3 = 6"), "2 * 3 = 6")
        self.assertEqual(strip_markdown_markers("my_var is set"), "my_var is set")

    def test_unmatched_bold_marker_dropped(self):
        self.assertNotIn("**", strip_markdown_markers("a lone ** marker"))


class TestCheatSheetPdfRound4(unittest.TestCase):
    def test_no_leaked_markers_and_no_terms_table(self):
        pdf = generate_cheat_sheet_pdf(
            GOAL, SHEET_POINTS, "",
            how_to_use="Read one point a day and try its example.",
            common_mistakes=["Mistake: treating happiness as only a mindset."],
        )
        text = _text(pdf)
        self.assertNotIn("**", text)
        self.assertNotIn("`", text)
        self.assertNotIn("Key terms at a glance", text)
        self.assertNotIn("Exam prep:", text)
        self.assertIn("Cheat Sheet: Sustainable Happiness", text)

    def test_point_six_explanation_is_its_own_line(self):
        pdf = generate_cheat_sheet_pdf("Sustainable Happiness", SHEET_POINTS)
        lines = [ln.strip() for ln in _text(pdf).splitlines() if ln.strip()]
        self.assertIn("3. Optimism Cultivation", lines)
        # The explanation is a separate body line, not glued to the title.
        self.assertIn(
            "Reframing challenges positively enhances long-term satisfaction.", lines
        )

    def test_best_explanation_sections_render(self):
        pdf = generate_cheat_sheet_pdf(
            "Sustainable Happiness", SHEET_POINTS, "",
            how_to_use="Read one point a day and try its example.",
            common_mistakes=["Mistake: treating happiness as only a mindset."],
        )
        text = _text(pdf)
        self.assertIn("Example:", text)
        self.assertIn("How to use this sheet", text)
        self.assertIn("Common mistakes", text)
        self.assertIn("Mistake: treating happiness as only a mindset.", text)

    def test_all_points_render_without_a_cap(self):
        points = [
            {"title": f"Point {i}", "explanation": f"Explanation number {i} with enough words to count as explained text here.", "example": ""}
            for i in range(1, 13)
        ]
        text = _text(generate_cheat_sheet_pdf("Topic", points))
        for i in range(1, 13):
            self.assertIn(f"Point {i}", text)

    def test_notes_table_cells_do_not_leak_markers(self):
        from app.services.doc_generator import generate_notes_pdf

        content = (
            "# Notes\n\n| Term | What it means |\n|---|---|\n"
            "| **Gratitude** | Noting what you are **thankful** for |\n"
        )
        text = _text(generate_notes_pdf("Topic", content))
        self.assertNotIn("**", text)
        self.assertIn("Gratitude", text)


class TestQuizPdfRound4(unittest.TestCase):
    def test_explanation_renders_as_why_line(self):
        text = _text(generate_pyq_pdf("Sustainable Happiness", QUIZ))
        self.assertIn("Sustainable Happiness — Quiz", text)
        self.assertIn("Ans: Inner and outer dimensions", text)
        self.assertIn(
            "Why: Happiness has an inner side (mindset, emotions) and an outer side (lifestyle, community).",
            text,
        )

    def test_why_alias_and_no_markers(self):
        quiz = [{"question": "What is **gratitude**?", "answer": "Thankfulness", "why": "It `strengthens` resilience."}]
        text = _text(generate_pyq_pdf("Topic", quiz))
        self.assertNotIn("**", text)
        self.assertNotIn("`", text)
        self.assertIn("Why: It strengthens resilience.", text)

    def test_question_answer_and_why_stay_on_one_page(self):
        fill = [
            {"question": f"Filler question number {i}?", "answer": "Filler answer."}
            for i in range(30)
        ]
        target = {
            "question": "Which rating system is used to evaluate the efficiency of air "
            "conditioners in a large commercial building with multiple zones?",
            "answer": "SEER and EER ratings are used for air conditioners.",
            "explanation": "SEER measures seasonal efficiency and EER measures peak-load efficiency.",
        }
        quiz = fill + [target]
        pages = _pages(generate_pyq_pdf("Topic", quiz))
        joined = [" ".join(p.split()) for p in pages]
        page = next(i for i, p in enumerate(joined) if "Which rating system" in p)
        self.assertIn("SEER and EER ratings are used", joined[page])
        self.assertIn("SEER measures seasonal efficiency", joined[page])

    def test_each_question_starts_its_own_line(self):
        quiz = [
            {"question": f"Question number {i}?", "answer": f"Answer {i}.",
             "explanation": f"Because reason {i} explains it."}
            for i in range(1, 6)
        ]
        lines = [ln.strip() for ln in _text(generate_pyq_pdf("Topic", quiz)).splitlines()]
        q_lines = [ln for ln in lines if re.match(r"^Q\d+\.", ln)]
        self.assertEqual(len(q_lines), 5)
        self.assertEqual(_text(generate_pyq_pdf("Topic", quiz)).count("Why:"), 5)


class TestExtractExamStructuredFull(unittest.TestCase):
    def test_json_payload_round_trips_everything(self):
        payload = json.dumps({
            "cheat_sheet_points": SHEET_POINTS,
            "how_to_use": "Read one point a day.",
            "common_mistakes": ["Mistake: stopping after one list."],
            "quiz": QUIZ,
        })
        data = _extract_exam_structured_full(payload)
        self.assertEqual(len(data["cheat_sheet_points"]), 4)
        self.assertEqual(data["how_to_use"], "Read one point a day.")
        self.assertEqual(data["common_mistakes"], ["Mistake: stopping after one list."])
        self.assertEqual(data["quiz"][0]["explanation"],
                         "Happiness has an inner side (mindset, emotions) and an outer side (lifestyle, community).")

    def test_markdown_sections_captured(self):
        text = (
            "## Cheat Sheet\n\n"
            "- Gratitude Practice Regularly noting what you're thankful for strengthens resilience.\n"
            "  Example: Write three things nightly.\n\n"
            "## How to use this sheet\n\n"
            "Read one point a day and try its example.\n\n"
            "## Common mistakes\n\n"
            "- Stopping after a single gratitude list.\n\n"
            "## Quiz\n\n"
            "Q1. Which practice involves noting what you're thankful for?\n"
            "Ans: Gratitude\n"
            "Why: Gratitude is the practice of noting what you are thankful for.\n"
        )
        data = _extract_exam_structured_full(text)
        self.assertEqual(data["how_to_use"], "Read one point a day and try its example.")
        self.assertEqual(data["common_mistakes"], ["Stopping after a single gratitude list."])
        self.assertEqual(len(data["quiz"]), 1)
        self.assertEqual(data["quiz"][0]["answer"], "Gratitude")
        self.assertIn("noting what you are thankful for", data["quiz"][0]["explanation"])
        point = data["cheat_sheet_points"][0]
        self.assertEqual(point.get("example"), "Write three things nightly.")

    def test_single_paragraph_quiz_parses_into_items(self):
        one_line = (
            "## Quiz\n\n"
            "Q1. First question? Ans: First answer **Q2. Second question? "
            "Ans: Second answer **Q3. Third question? Ans: Third answer "
            "**Q4. Fourth question? Ans: Fourth answer **Q5. Fifth question? "
            "Ans: Fifth answer"
        )
        data = _extract_exam_structured_full(one_line)
        self.assertEqual(len(data["quiz"]), 5)
        self.assertEqual(data["quiz"][1]["question"], "Second question?")
        self.assertEqual(data["quiz"][1]["answer"], "Second answer")
        self.assertEqual(data["quiz"][4]["answer"], "Fifth answer")

    def test_wrapper_keeps_two_tuple_shape(self):
        points, quiz = _extract_exam_structured(
            json.dumps({"cheat_sheet_points": SHEET_POINTS, "quiz": QUIZ})
        )
        self.assertEqual(len(points), 4)
        self.assertEqual(len(quiz), 5)


class TestDeriveQuizExplanations(unittest.TestCase):
    def test_bare_answers_get_whys_from_the_sheet(self):
        bare = [
            {"question": "Which practice involves noting what you're thankful for?",
             "answer": "Gratitude", "explanation": ""},
            {"question": "What are the two main dimensions of sustainable happiness?",
             "answer": "Inner and outer dimensions", "explanation": ""},
        ]
        out = _derive_quiz_explanations(bare, SHEET_POINTS)
        self.assertIn("thankful", out[0]["explanation"])
        # "Inner vs." must not cut the first sentence short.
        self.assertIn("balances internal well-being", out[1]["explanation"])

    def test_existing_explanations_untouched_and_no_match_stays_bare(self):
        quiz = [
            {"question": "Which practice involves noting what you're thankful for?",
             "answer": "Gratitude", "explanation": "Already written."},
            {"question": "What is the capital of France?",
             "answer": "Paris", "explanation": ""},
        ]
        out = _derive_quiz_explanations(quiz, SHEET_POINTS)
        self.assertEqual(out[0]["explanation"], "Already written.")
        self.assertEqual(out[1]["explanation"], "")


class _StubTools:
    def __init__(self, ws: Path):
        self.ws = ws

    def write_file_bytes(self, path: str, data: bytes) -> dict:
        p = self.ws / path
        p.write_bytes(data)
        return {"path": path, "size": len(data)}


class TestMakeExamPdfsEndToEnd(unittest.TestCase):
    def _run(self, final_answer: str):
        ws = Path(tempfile.mkdtemp(prefix="credon-exam-test-"))
        req = AgentRunRequest(user_id="test", session_id="s1", goal=GOAL)
        infos, note = _make_exam_pdfs(req, final_answer, _StubTools(ws), ws)
        return ws, infos, note

    def test_json_final_answer_regenerates_both_pdfs(self):
        payload = json.dumps({
            "cheat_sheet_points": SHEET_POINTS,
            "how_to_use": "Read one point a day and try its example.",
            "common_mistakes": ["Mistake: treating happiness as only a mindset."],
            "quiz": QUIZ,
        })
        ws, infos, note = self._run(payload)
        self.assertEqual(len(infos), 2, note)
        sheet = _text((ws / "cheat-sheet.pdf").read_bytes())
        quiz = _text((ws / "quiz.pdf").read_bytes())
        self.assertIn("Cheat Sheet: Sustainable Happiness", sheet)
        self.assertIn("Sustainable Happiness — Quiz", quiz)
        self.assertNotIn("Exam prep:", sheet + quiz)
        self.assertIn("How to use this sheet", sheet)
        self.assertIn("Common mistakes", sheet)
        self.assertIn("Example:", sheet)
        self.assertNotIn("Key terms at a glance", sheet)
        self.assertNotIn("**", sheet + quiz)
        self.assertEqual(quiz.count("Why:"), 5)

    def test_markdown_final_answer_gets_clean_title_and_derived_whys(self):
        md = (
            "## Cheat Sheet\n\n"
            "- Inner vs. Outer Dimensions Sustainable happiness balances internal well-being (mindset, emotions) with external actions (lifestyle, community).\n"
            "- Gratitude Practice Regularly noting what you're thankful for strengthens positive emotions and resilience.\n"
            "- Kindness Actions Small, intentional acts (e.g., helping a neighbor) boost both giver and receiver's happiness.\n"
            "- Optimism Cultivation – Reframing challenges positively enhances long-term satisfaction.\n"
            "- Measurement Tools Subjective well-being scales (e.g., PANAS, SWLS) assess happiness levels over time.\n\n"
            "## Quiz\n\n"
            "Q1. What are the two main dimensions of sustainable happiness?\nAns: Inner and outer dimensions\n"
            "Q2. Which practice involves noting what you're thankful for?\nAns: Gratitude\n"
            "Q3. Name one act that can increase both the giver's and receiver's happiness?\nAns: Kindness\n"
            "Q4. Which mindset helps reframe challenges positively?\nAns: Optimism\n"
            "Q5. What is a common tool used to measure subjective well-being?\nAns: Subjective well-being scales (e.g., PANAS, SWLS)\n"
        )
        ws, infos, note = self._run(md)
        self.assertEqual(len(infos), 2, note)
        sheet = _text((ws / "cheat-sheet.pdf").read_bytes())
        quiz = _text((ws / "quiz.pdf").read_bytes())
        self.assertIn("Cheat Sheet: Sustainable Happiness", sheet)
        self.assertIn("Sustainable Happiness — Quiz", quiz)
        self.assertNotIn("**", sheet + quiz)
        self.assertEqual(quiz.count("Why:"), 5)
        self.assertIn("Reframing challenges positively enhances long-term satisfaction.", sheet)


class TestExamPromptsAskForExplanations(unittest.TestCase):
    def test_cheat_sheet_prompt_asks_for_quiz_explanations(self):
        prompt = build_cheat_sheet_prompt("Sustainable happiness")
        self.assertIn("explanation", prompt.lower())
        self.assertIn("How to use this sheet", prompt)
        self.assertIn("Common mistakes", prompt)

    def test_system_prompt_quiz_rule(self):
        from app.services.generation_v2 import _system_prompt

        system = _system_prompt()
        self.assertIn("every answer carries a one-line explanation of WHY", system)


if __name__ == "__main__":
    unittest.main()
