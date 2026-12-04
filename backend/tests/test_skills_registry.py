"""Skill registry — every SKILL.md package parses and names a real route.

Guards the panel ↔ SKILL.md contract: the skills panel renders one card
per skill, and each card's route must be a live backend endpoint (or a
panel entry point that calls one). A package whose frontmatter is broken
or whose route names nothing real is a dead button for the user.

Run: python3 -m unittest tests.test_skills_registry -v   (from backend/)
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.skills.registry import get_skill, list_skills, match_skill

# Every package the panel (or chat intent matching) can surface.
EXPECTED_SKILLS = {
    "answer-refinery",
    "build-tool",
    "code-review",
    "csv-summarizer",
    "deep-research",
    "docx",
    "exam-prep",
    "expense-calculator",
    "humanizer",
    "last-30-days",
    "pdf",
    "pptx",
    "research-report",
    "security-audit",
    "test-writer",
    "xlsx",
}


class TestSkillRegistry(unittest.TestCase):
    def test_all_expected_packages_parse(self) -> None:
        names = {skill.name for skill in list_skills()}
        self.assertEqual(EXPECTED_SKILLS, names)

    def test_every_skill_has_name_description_and_route(self) -> None:
        for skill in list_skills():
            self.assertTrue(skill.name, "skill with no name")
            self.assertTrue(skill.description, f"{skill.name}: no description")
            self.assertTrue(skill.route, f"{skill.name}: no route in frontmatter")

    def test_every_route_names_a_real_api_path(self) -> None:
        """Each route line must contain a real /api/v1/... path."""
        for skill in list_skills():
            self.assertIn(
                "/api/v1/",
                skill.route,
                f"{skill.name}: route names no real API path: {skill.route!r}",
            )

    def test_document_skills_route_through_panel_documents_card(self) -> None:
        """docx/pptx/xlsx are only reachable via the panel's Documents
        card (the chat composer accepts PDF/images only), so their route
        lines must say so — otherwise the entry point is a dead end."""
        for name, endpoint in (
            ("docx", "/api/v1/documents/docx"),
            ("xlsx", "/api/v1/documents/xlsx"),
            ("pptx", "/api/v1/documents/pptx"),
        ):
            skill = get_skill(name)
            self.assertIsNotNone(skill, f"{name}: package missing")
            assert skill is not None
            self.assertIn("Documents card", skill.route)
            self.assertIn("/api/v1/documents/read", skill.route)
            self.assertIn(endpoint, skill.route)

    def test_agent_skills_route_through_agent_run(self) -> None:
        for name in (
            "exam-prep",
            "research-report",
            "build-tool",
            "expense-calculator",
            "deep-research",
            "code-review",
            "test-writer",
            "security-audit",
        ):
            skill = get_skill(name)
            self.assertIsNotNone(skill, f"{name}: package missing")
            assert skill is not None
            self.assertIn("/api/v1/agent/run", skill.route)

    def test_csv_skill_routes_through_chat(self) -> None:
        skill = get_skill("csv-summarizer")
        self.assertIsNotNone(skill)
        assert skill is not None
        self.assertIn("/api/v1/chat", skill.route)

    def test_refinery_routes_through_refinery_run(self) -> None:
        skill = get_skill("answer-refinery")
        self.assertIsNotNone(skill)
        assert skill is not None
        self.assertIn("/api/v1/refinery/run", skill.route)

    def test_match_skill_still_suggests_csv_and_exam_prep(self) -> None:
        match = match_skill("summarise this csv file for me")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual("csv-summarizer", match.skill.name)
        match = match_skill("make a cheat-sheet and quiz me for the exam")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual("exam-prep", match.skill.name)


if __name__ == "__main__":
    unittest.main()
