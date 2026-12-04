"""Ponytail discipline folded into code-review and test-writer (4 Dec 2026).

Ponytail (github.com/DietrichGebert/ponytail, MIT) is one SKILL.md that
makes a coding agent write less code: a reuse-first ladder, never cut
validation/security, one small test per risky logic branch, plus
review/audit discipline. Credon has no slash commands and no third
skill package for it — the discipline lives inside the two existing
skills, in their own voice, and a 2-line pointer in build-tool.

Guards: both packages still parse via the registry with names and
descriptions intact, the new Ponytail rules are present in the loaded
instructions, the old honesty rules survived, and routing is unchanged.

Run: python -m pytest backend/tests/test_ponytail_skills.py -q
  (from the repo root, with the test venv)
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.skills.registry import get_skill, match_skill


class TestPonytailPackagesLoad(unittest.TestCase):
    def test_code_review_loads_with_name_and_description_intact(self) -> None:
        skill = get_skill("code-review")
        self.assertIsNotNone(skill, "code-review package missing")
        assert skill is not None
        self.assertEqual("code-review", skill.name)
        self.assertTrue(
            skill.description.startswith("Review pasted code for bugs"),
            f"code-review description changed: {skill.description!r}",
        )
        self.assertIn("/api/v1/agent/run", skill.route)

    def test_test_writer_loads_with_name_and_description_intact(self) -> None:
        skill = get_skill("test-writer")
        self.assertIsNotNone(skill, "test-writer package missing")
        assert skill is not None
        self.assertEqual("test-writer", skill.name)
        self.assertTrue(
            skill.description.startswith("Write unit tests for pasted code"),
            f"test-writer description changed: {skill.description!r}",
        )
        self.assertIn("/api/v1/agent/run", skill.route)


class TestPonytailCodeReviewRules(unittest.TestCase):
    def setUp(self) -> None:
        skill = get_skill("code-review")
        self.assertIsNotNone(skill)
        assert skill is not None
        self.instructions = skill.instructions

    def test_reuse_first_ladder_present(self) -> None:
        for phrase in (
            "Reuse first",
            "already in this codebase",
            "standard library",
            "smallest new code that works",
            "Prefer deleting code to adding it",
        ):
            self.assertIn(phrase, self.instructions, f"missing: {phrase!r}")

    def test_never_cut_validation_security_present(self) -> None:
        self.assertIn(
            "Never cut validation, error handling, security",
            self.instructions,
        )

    def test_over_engineered_checklist_item_present(self) -> None:
        self.assertIn("over-engineered or duplicated code", self.instructions)
        self.assertIn("smaller version", self.instructions)

    def test_review_discipline_present(self) -> None:
        self.assertIn("gets paged when it breaks", self.instructions)
        self.assertIn("what happens if you don't", self.instructions)

    def test_old_honesty_rules_survived(self) -> None:
        self.assertIn("never invent bugs to fill a list", self.instructions)
        self.assertIn("Never include a sample run", self.instructions)
        self.assertIn("If no model is live, say so", self.instructions)


class TestPonytailTestWriterRules(unittest.TestCase):
    def setUp(self) -> None:
        skill = get_skill("test-writer")
        self.assertIsNotNone(skill)
        assert skill is not None
        self.instructions = skill.instructions

    def test_one_small_test_per_risky_branch_present(self) -> None:
        self.assertIn(
            "One small test per risky logic branch", self.instructions)
        for phrase in ("validation, money/math, auth", "error paths"):
            self.assertIn(phrase, self.instructions, f"missing: {phrase!r}")
        self.assertIn("not every line", self.instructions)

    def test_audit_discipline_present(self) -> None:
        self.assertIn("After writing tests, audit them", self.instructions)
        self.assertIn("every risky branch has a test", self.instructions)
        self.assertIn("asserts behaviour", self.instructions)
        self.assertIn(
            "just calling the function", self.instructions)

    def test_review_and_audit_as_plain_words_not_commands(self) -> None:
        self.assertIn(
            "When the user asks for a review or an audit", self.instructions)
        self.assertIn("no slash commands", self.instructions)
        self.assertIn("most important first", self.instructions)

    def test_old_honesty_rules_survived(self) -> None:
        self.assertIn(
            "Not executed — tests only, run them yourself", self.instructions)
        self.assertIn("do not quietly weaken the test", self.instructions)
        self.assertIn("If no model is live, say so", self.instructions)


class TestPonytailBuildToolPointer(unittest.TestCase):
    def test_build_tool_has_reuse_first_pointer(self) -> None:
        skill = get_skill("build-tool")
        self.assertIsNotNone(skill, "build-tool package missing")
        assert skill is not None
        self.assertIn("reuse first", skill.instructions)
        self.assertIn("smallest change that works", skill.instructions)


class TestPonytailRoutingUnchanged(unittest.TestCase):
    def test_review_my_code_routes_to_code_review(self) -> None:
        match = match_skill("review my code")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual("code-review", match.skill.name)

    def test_write_tests_routes_to_test_writer(self) -> None:
        match = match_skill("write tests for my code")
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual("test-writer", match.skill.name)


if __name__ == "__main__":
    unittest.main()
