"""PDF generator quality: layout guards + content sanity pass.

Regression tests for the shipped HVAC cheat-sheet.pdf defects:

1. The "Quiz" heading was glued to the last cheat-sheet bullet
   ("...environmental management. Quiz" on one line).
2. Quiz Q7's question was on page 1 but its answer on page 2.
3. "refrigeration cycle based on the Rankine ..." — Rankine is a
   power cycle, not a refrigeration cycle.
4. Odd term "SEER-EIR" (not a real rating).
5. Plain bullets only — no tables or visual hierarchy.

Run: python -m unittest tests.test_doc_generator -v   (from backend/)
Needs pypdf (a declared backend dependency) for text extraction.
"""

from __future__ import annotations

import io
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfReader

from app.services.content_sanity import sanitize_text
from app.services.doc_generator import (
    generate_cheat_sheet_pdf,
    generate_notes_pdf,
    generate_pyq_pdf,
)

HVAC_POINTS = [
    "HVAC stands for Heating, Ventilation, and Air Conditioning - a multidisciplinary field combining mechanical, electrical, and environmental engineering.",
    "Core thermodynamic principles: heat transfer by conduction, convection, and radiation; refrigeration cycle based on the Rankine and vapor compression processes.",
    "Key components: boilers, furnaces, heat exchangers, chillers, air handling units (AHU), fans, dampers, and controls (DHW, VAV, PLC).",
    "Sizing calculations: determine heating/cooling load using ASHRAE Standard 90.1; compute airflow (CFM) and refrigerant flow (lb/hr) for chillers.",
    "Duct design: balance static pressure, minimize pressure drop, choose appropriate materials and duct geometry; use the Darcy-Weisbach equation for loss calculations.",
    "Energy efficiency tools: SEER, EER, COP, and SEER-EIR for evaluating air conditioners; ENERGY STAR ratings; variable speed drives; smart thermostats.",
    "Ventilation: maintain indoor air quality by controlling outdoor air intake, filtration (MERV rating), and exhaust; use CO2 sensors for demand based ventilation.",
    "Environmental impacts: refrigerant selection (R-410A, HFCs vs natural refrigerants like CO2, ammonia), life cycle emissions, and compliance with EPA phase out schedules.",
    "Safety considerations: proper grounding, explosion proof enclosures for refrigerants, and compliance with NFPA 90A/90B codes.",
    "Maintenance best practices: regular filter changes, coil cleaning, refrigerant charge checks, and leak detection with electronic leak detectors.",
    "Emerging trends: integration with building automation systems (BAS), use of IoT sensors, and predictive maintenance algorithms.",
    "Standard reference documents: ASHRAE 62.1 for ventilation, AHRI standards for equipment performance, and ISO 14001 for environmental management.",
]

HVAC_QUIZ = [
    {"question": "What does HVAC stand for?", "answer": "Heating, Ventilation, and Air Conditioning."},
    {"question": "Name the three modes of heat transfer used in HVAC systems.", "answer": "Conduction, convection, and radiation."},
    {"question": "Which refrigerant is commonly used in modern commercial air conditioners and has a global warming potential (GWP) of 2088?", "answer": "R-410A."},
    {"question": "What is the primary purpose of an air handling unit (AHU)?", "answer": "To condition and circulate air within a building."},
    {"question": "Which ASHRAE standard is most commonly referenced for HVAC design of commercial buildings?", "answer": "ASHRAE Standard 90.1."},
    {"question": "What equation is used to calculate pressure loss in ductwork?", "answer": "The Darcy-Weisbach equation."},
    {"question": "Which rating system is used to evaluate the efficiency of air conditioners?", "answer": "SEER (Seasonal Energy Efficiency Ratio) and EER (Energy Efficiency Ratio)."},
    {"question": "What is the purpose of a CO2 sensor in ventilation systems?", "answer": "To provide demand based ventilation by monitoring CO2 levels."},
    {"question": "Name one safety code that applies to HVAC equipment installation.", "answer": "NFPA 90A (Standard for the Installation of Air Conditioning and Ventilating Equipment)."},
    {"question": "What tool is used to detect refrigerant leaks electronically?", "answer": "Electronic leak detector."},
]


def _pages(pdf_bytes: bytes) -> list[str]:
    """Extracted text of each page, as a list of lines."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return [(page.extract_text() or "") for page in reader.pages]


def _page_of(pages: list[str], pattern: str) -> int | None:
    for idx, text in enumerate(pages):
        if re.search(pattern, text, re.MULTILINE):
            return idx
    return None


def _page_of_normalized(pages: list[str], fragment: str) -> int | None:
    """Find a page containing ``fragment``, ignoring line-wrap breaks
    in the extracted text (pypdf inserts newlines at wraps)."""
    for idx, text in enumerate(pages):
        if re.search(re.escape(fragment), " ".join(text.split())):
            return idx
    return None


class TestSanityPass(unittest.TestCase):
    def test_rankine_refrigeration_slip_corrected(self):
        text, notes = sanitize_text(
            "Core thermodynamic principles: refrigeration cycle based on "
            "the Rankine and vapor compression processes."
        )
        self.assertNotIn("Rankine", text)
        self.assertIn("vapor-compression", text)
        self.assertTrue(any("Rankine" in n for n in notes))

    def test_seer_eir_list_member_dropped(self):
        text, notes = sanitize_text(
            "Energy efficiency tools: SEER, EER, COP, and SEER-EIR for "
            "evaluating air conditioners."
        )
        self.assertNotIn("SEER-EIR", text)
        self.assertIn("SEER, EER, COP", text)
        self.assertTrue(any("SEER-EIR" in n for n in notes))

    def test_legitimate_rankine_power_cycle_left_alone(self):
        # Rankine IS a real power cycle — only the refrigeration
        # claim is wrong. A correct power-plant sentence must pass
        # through untouched.
        original = "The Rankine cycle drives the turbine in a thermal power plant."
        text, notes = sanitize_text(original)
        self.assertEqual(text, original)
        self.assertEqual(notes, [])

    def test_lone_seer_eir_flagged_not_guessed(self):
        # "SEER-EIR" as the whole answer: the intended term cannot be
        # verified, so it is flagged and left unchanged, not guessed.
        text, notes = sanitize_text("SEER-EIR")
        self.assertEqual(text, "SEER-EIR")
        self.assertTrue(any("flagged" in n for n in notes))


class TestCheatSheetPdf(unittest.TestCase):
    def test_rankine_and_seer_eir_slips_gone(self):
        pdf = generate_cheat_sheet_pdf("HVAC Fundamentals", HVAC_POINTS, "HVAC")
        text = "\n".join(_pages(pdf))
        self.assertNotIn("Rankine", text)
        self.assertNotIn("SEER-EIR", text)
        self.assertIn("vapor-compression", text)
        self.assertIn("SEER, EER, COP", text)

    def test_no_key_terms_table_duplicate(self):
        # Round 4, Worker 13: the "Key terms at a glance" table was
        # REMOVED — it was capped at 8 rows (4 of 12 terms missing)
        # and its "What it means" column repeated each point's
        # explanation verbatim, so it added nothing the numbered list
        # does not already say. The list itself must still carry
        # every point.
        pdf = generate_cheat_sheet_pdf("HVAC Fundamentals", HVAC_POINTS, "HVAC")
        text = "\n".join(_pages(pdf))
        self.assertNotIn("Key terms at a glance", text)
        self.assertIn("Sizing calculations", text)
        self.assertIn("Duct design", text)

    def test_no_table_when_no_term_shaped_points(self):
        pdf = generate_cheat_sheet_pdf(
            "Plain", ["First plain sentence.", "Second plain sentence."], ""
        )
        text = "\n".join(_pages(pdf))
        self.assertNotIn("Key terms at a glance", text)

    def test_section_headings_present(self):
        pdf = generate_cheat_sheet_pdf("HVAC Fundamentals", HVAC_POINTS, "HVAC")
        text = "\n".join(_pages(pdf))
        self.assertIn("Key points", text)


class TestQuizPdfKeepTogether(unittest.TestCase):
    def _quiz_with_fill(self, fill: int) -> list[dict[str, str]]:
        target_q = (
            "Which rating system is used to evaluate the efficiency of air "
            "conditioners in a large commercial building with multiple zones "
            "and variable loads?"
        )
        target_a = (
            "SEER (Seasonal Energy Efficiency Ratio) and EER (Energy "
            "Efficiency Ratio). SEER measures seasonal cooling efficiency "
            "while EER measures efficiency at a single rated condition."
        )
        quiz = [
            {"question": f"Filler question number {i + 1} about HVAC basics?",
             "answer": f"Filler answer number {i + 1}."}
            for i in range(fill)
        ]
        quiz.append({"question": target_q, "answer": target_a})
        quiz += [
            {"question": f"Trailing question number {i + 1}?",
             "answer": f"Trailing answer number {i + 1}."}
            for i in range(6)
        ]
        return quiz

    def test_no_question_answer_split_across_pages(self):
        # Sweep the filler count so the page break lands at many
        # different points inside the quiz, including the exact
        # fill=5 case that split Q12 from its answer before the fix.
        for fill in range(0, 16):
            quiz = self._quiz_with_fill(fill)
            pages = _pages(generate_pyq_pdf("HVAC - Quiz", quiz, "HVAC"))
            for i, item in enumerate(quiz, 1):
                q_page = _page_of(pages, rf"\bQ{i}\.")
                a_page = _page_of_normalized(pages, item["answer"][:30])
                self.assertIsNotNone(q_page, f"fill={fill}: Q{i} missing")
                self.assertIsNotNone(a_page, f"fill={fill}: Q{i} answer missing")
                self.assertEqual(
                    q_page, a_page,
                    f"fill={fill}: Q{i} on page {q_page + 1} but its "
                    f"answer on page {a_page + 1}",
                )

    def test_hvac_quiz_sanity_pass_applied(self):
        quiz = [
            {"question": "Which ratings evaluate air conditioners?",
             "answer": "SEER, EER, COP, and SEER-EIR."},
        ]
        pages = _pages(generate_pyq_pdf("HVAC - Quiz", quiz, "HVAC"))
        text = "\n".join(pages)
        self.assertNotIn("SEER-EIR", text)
        self.assertIn("SEER, EER, COP", text)


class TestNotesQuizSectionBreak(unittest.TestCase):
    def test_quiz_heading_on_own_line_on_fresh_page(self):
        bullets = "\n".join(
            f"- Cheat-sheet point number {i + 1} about HVAC fundamentals."
            for i in range(10)
        )
        content = (
            "# HVAC Fundamentals\n\n## Cheat Sheet\n\n"
            f"{bullets}\n\n## Quiz\n\n"
            "Question\nWhat does HVAC stand for?\n"
            "Answer\nHeating, Ventilation, and Air Conditioning.\n"
        )
        pages = _pages(generate_notes_pdf("HVAC Fundamentals", content, "HVAC"))
        self.assertGreaterEqual(len(pages), 2)
        quiz_page = _page_of(pages, r"^Quiz$")
        self.assertIsNotNone(quiz_page, "Quiz heading not found on its own line")
        # The Quiz section starts a fresh page: no cheat-sheet bullet
        # shares the Quiz heading's page above the heading.
        quiz_lines = [ln.strip() for ln in pages[quiz_page].splitlines()]
        quiz_idx = quiz_lines.index("Quiz")
        above = [ln for ln in quiz_lines[:quiz_idx] if ln and "Generated by" not in ln]
        self.assertEqual(above, [], f"text above Quiz heading on its page: {above}")
        # And no line anywhere glues the heading to a bullet.
        for text in pages:
            for line in text.splitlines():
                if "Quiz" in line:
                    self.assertEqual(line.strip(), "Quiz", f"glued Quiz line: {line!r}")

    def test_no_orphan_heading_at_page_bottom(self):
        # Sweep bullet counts so section headings land at many
        # different distances from the page break; a heading must
        # never be the last content line of a page. Sections are
        # non-empty (the agent pipeline only builds a Quiz section
        # when it extracted >= 3 points / >= 5 questions); an empty
        # "## Cheat Sheet" directly followed by "## Quiz" is a
        # degenerate input where the first heading has no body to
        # keep it company, and is out of scope here.
        headings = {"Cheat Sheet", "Quiz", "Section Two"}
        for n_bullets in range(3, 30, 3):
            bullets = "\n".join(
                f"- Bullet number {i + 1} about HVAC fundamentals and duct design."
                for i in range(n_bullets)
            )
            content = (
                "# HVAC Fundamentals\n\n## Cheat Sheet\n\n"
                f"{bullets}\n\n## Quiz\n\n"
                "Question\nWhat does HVAC stand for?\n"
                "Answer\nHeating, Ventilation, and Air Conditioning.\n\n"
                "## Section Two\n\nSome trailing body text here.\n"
            )
            for page in _pages(generate_notes_pdf("T", content, "")):
                lines = [
                    ln.strip()
                    for ln in page.splitlines()
                    if ln.strip() and "Generated by" not in ln
                ]
                if lines:
                    self.assertNotIn(
                        lines[-1], headings,
                        f"n_bullets={n_bullets}: orphan heading {lines[-1]!r} "
                        "is the last line of a page",
                    )


class TestMarkdownTable(unittest.TestCase):
    def test_markdown_table_renders_as_cells_not_pipes(self):
        content = (
            "# Notes: Photosynthesis\n\n"
            "## Stages\n\n"
            "| Stage | Location | Output |\n"
            "|---|---|---|\n"
            "| Light reactions | Thylakoid | ATP, NADPH |\n"
            "| Calvin cycle | Stroma | Glucose |\n\n"
            "After the table, a plain paragraph.\n"
        )
        from app.services.doc_generator import generate_notes_pdf

        pages = _pages(generate_notes_pdf("Notes: Photosynthesis", content))
        text = "\n".join(pages)
        self.assertIn("Light reactions", text)
        self.assertIn("Calvin cycle", text)
        self.assertIn("Glucose", text)
        # No literal pipe characters survive in the content — the only
        # "|" in the file is the footer's "Generated by Credon AI | Page".
        content_lines = [ln for ln in text.splitlines() if "Generated by" not in ln]
        self.assertNotIn("|", "\n".join(content_lines))

    def test_lone_pipe_line_is_not_a_table(self):
        content = "# Notes\n\nA line with a pipe | in the middle.\n\n| not a table row\n\nMore text.\n"
        from app.services.doc_generator import generate_notes_pdf

        pages = _pages(generate_notes_pdf("Notes", content))
        text = "\n".join(pages)
        self.assertIn("More text.", text)


class TestConsistency(unittest.TestCase):
    def test_sanity_pass_preserves_item_counts(self):
        # Cheat-sheet and quiz PDFs are built from the same extraction
        # in agent.py; the sanity pass must not drop items from either.
        from app.services.content_sanity import sanitize_points, sanitize_quiz

        points, _ = sanitize_points(HVAC_POINTS)
        quiz, _ = sanitize_quiz(HVAC_QUIZ)
        self.assertEqual(len(points), len(HVAC_POINTS))
        self.assertEqual(len(quiz), len(HVAC_QUIZ))


if __name__ == "__main__":
    unittest.main()
