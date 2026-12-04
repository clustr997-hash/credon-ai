"""Humanizer: deterministic rewrite of stock AI phrasing.

Covers backend/app/services/answer_validator.py::humanize_answer —
the trimmed, deterministic Credon version of blader/humanizer
(github.com/blader/humanizer, MIT), built on Wikipedia's "Signs of
AI writing" (26 patterns). One test per pattern family, plus the
safety guarantees: no-op on clean text, code/tables/math/citations/
quotes pass through untouched, idempotence, and wiring into
clean_final_answer + the chat sanitizer (_clean_answer) + the skill
registry.

Run: python -m pytest tests/test_humanizer.py -q
(from backend/)
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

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

from app.routes.chat import _clean_answer
from app.services.answer_validator import clean_final_answer, humanize_answer
from app.skills.registry import get_skill

# A slop-heavy paragraph that exercises several families at once,
# used by the idempotence test.
SLOP_HEAVY = (
    "Great question! Let's dive in. At its core, what really matters is "
    "the fee. It's not just a charge, it's a whole new way to pay. "
    "We need to delve into the portal, a testament to good design. "
    "The launch was a success, marking a pivotal moment for the team. "
    "Let that sink in."
)


# ── A. Staging instead of stating ────────────────────────────────


class TestFamilyAStaging(unittest.TestCase):
    def test_not_x_but_y_states_the_point(self):
        self.assertEqual(
            humanize_answer(
                "It's not just a feature, it's a whole new way to collaborate."
            ),
            "It's a whole new way to collaborate.",
        )

    def test_doesnt_mean_drops_the_setup_sentence(self):
        self.assertEqual(
            humanize_answer(
                "This doesn't mean it's slow. It means it's steady."
            ),
            "It means it's steady.",
        )

    def test_one_line_closer_is_cut(self):
        self.assertEqual(
            humanize_answer("The team shipped on time. Let that sink in."),
            "The team shipped on time.",
        )

    def test_closer_that_explains_the_example_is_cut(self):
        self.assertEqual(
            humanize_answer(
                "The team shipped on time. This shows the importance of planning."
            ),
            "The team shipped on time.",
        )

    def test_deep_saying_becomes_the_specific_claim(self):
        self.assertEqual(
            humanize_answer("At its core, what really matters is the fee."),
            "The fee.",
        )

    def test_staged_runup_is_removed(self):
        self.assertEqual(
            humanize_answer("Let's dive in. The fee is ₹500."),
            "The fee is ₹500.",
        )
        self.assertEqual(
            humanize_answer("Honestly? It depends on the portal."),
            "It depends on the portal.",
        )
        self.assertEqual(
            humanize_answer("The hard part is getting the data."),
            "Getting the data.",
        )

    def test_arguing_with_no_one(self):
        self.assertEqual(
            humanize_answer(
                "This isn't mainly about speed, it's about accuracy."
            ),
            "It's about accuracy.",
        )
        self.assertEqual(
            humanize_answer("I'm not saying it's bad, but it's slow."),
            "It's slow.",
        )


# ── B. Rhythm by rule ────────────────────────────────────────────


class TestFamilyBRhythm(unittest.TestCase):
    def test_repeated_openings_are_merged(self):
        self.assertEqual(
            humanize_answer(
                "She noted the cost. She noted the delay. "
                "She filed the report."
            ),
            "She noted the cost, noted the delay, and filed the report.",
        )

    def test_repeated_the_does_not_merge(self):
        # "The" opens most sentences in ordinary prose — merging those
        # would mangle clean text.
        text = "The fee is ₹500. The deadline is Friday. The portal is slow."
        self.assertEqual(humanize_answer(text), text)

    def test_stacked_qualifiers_keep_one_hedge(self):
        out = humanize_answer("It could potentially possibly be delayed.")
        self.assertEqual(out, "It could potentially be delayed.")
        self.assertNotIn("possibly", out)


# ── C. Inflation and borrowed authority ──────────────────────────


class TestFamilyCInflation(unittest.TestCase):
    def test_overused_ai_words_become_plain_words(self):
        out = humanize_answer(
            "We need to delve into the data, a testament to our process, "
            "showcasing the results."
        )
        self.assertEqual(
            out,
            "We need to look into the data, proof of our process, "
            "showing the results.",
        )

    def test_inflated_significance_keeps_the_fact(self):
        self.assertEqual(
            humanize_answer(
                "The launch was a success, marking a pivotal moment for "
                "the team. The future looks bright."
            ),
            "The launch was a success.",
        )

    def test_vague_connection_is_named(self):
        self.assertEqual(
            humanize_answer(
                "The project, associated with the leadership of Sharma, "
                "shipped on time."
            ),
            "The project, led by Sharma, shipped on time.",
        )
        self.assertEqual(
            humanize_answer("The note was issued in connection with the audit."),
            "The note was issued about the audit.",
        )

    def test_borrowed_authority_is_dropped_claim_kept(self):
        self.assertEqual(
            humanize_answer("Experts believe that the fee is ₹500."),
            "The fee is ₹500.",
        )

    def test_serves_as_and_features_become_is_and_has(self):
        self.assertEqual(
            humanize_answer(
                "The portal serves as the gateway. It features a dashboard."
            ),
            "The portal is the gateway. It has a dashboard.",
        )

    def test_boasts_about_and_noun_features_are_untouched(self):
        # "boasts" only swaps before an article; the noun "features"
        # never swaps — a rewrite must not break a real sentence.
        text = "He boasts about his car. The new features are live."
        self.assertEqual(humanize_answer(text), text)


# ── D. Formatting by rule ────────────────────────────────────────


class TestFamilyDFormatting(unittest.TestCase):
    def test_bold_label_becomes_prose(self):
        self.assertEqual(
            humanize_answer("**Performance:** Speed improved."),
            "Performance: Speed improved.",
        )

    def test_plain_bold_is_not_a_label(self):
        text = "**Important** — read this first."
        self.assertEqual(humanize_answer(text), text)

    def test_decorative_heading_becomes_sentence_case(self):
        self.assertEqual(
            humanize_answer(
                "## Strategic Negotiations And Partnerships\n\nBody text."
            ),
            "## Strategic negotiations and partnerships\n\nBody text.",
        )

    def test_heading_emoji_is_stripped(self):
        self.assertEqual(
            humanize_answer("## 🚀 Launch Phase\n\nBody text."),
            "## Launch Phase\n\nBody text.",
        )

    def test_heading_with_acronym_is_untouched(self):
        text = "## MahaDBT Hall Ticket Guide\n\nBody text."
        self.assertEqual(humanize_answer(text), text)

    def test_curly_quotes_become_straight(self):
        self.assertEqual(
            humanize_answer("He said \u201cthe fee is \u20b9500\u201d."),
            'He said "the fee is \u20b9500".',
        )


# ── E. Leftovers from the chat and the draft ─────────────────────


class TestFamilyELeftovers(unittest.TestCase):
    def test_chatbot_residue_is_removed(self):
        self.assertEqual(
            humanize_answer("Great question! The fee is ₹500."),
            "The fee is ₹500.",
        )

    def test_disclaimer_and_hedge_are_removed_claim_kept(self):
        self.assertEqual(
            humanize_answer(
                "While details are limited in available sources, it "
                "appears that the fee is ₹500."
            ),
            "The fee is ₹500.",
        )

    def test_heading_echo_is_removed(self):
        self.assertEqual(
            humanize_answer(
                "## Performance\n\nPerformance matters. Speed improved by 20%."
            ),
            "## Performance\n\nSpeed improved by 20%.",
        )

    def test_document_meta_becomes_subject(self):
        self.assertEqual(
            humanize_answer("The table below compares the plans."),
            "The table compares the plans.",
        )


# ── F. Writing for the wrong reader ──────────────────────────────


class TestFamilyFWrongReader(unittest.TestCase):
    def test_re_explaining_prefix_is_removed(self):
        self.assertEqual(
            humanize_answer(
                "To answer your question about fees, the charge is ₹500."
            ),
            "The charge is ₹500.",
        )


# ── Safety guarantees ────────────────────────────────────────────


class TestHumanizerSafety(unittest.TestCase):
    def test_noop_on_clean_text(self):
        text = (
            "The fee is ₹500. Pay it on the portal before Friday. "
            "The receipt arrives by email."
        )
        self.assertEqual(humanize_answer(text), text)

    def test_noop_on_empty_and_blank(self):
        self.assertEqual(humanize_answer(""), "")
        self.assertEqual(humanize_answer("   \n"), "   \n")

    def test_code_blocks_pass_through_untouched(self):
        text = (
            "We need to delve into the data.\n\n"
            "```python\n"
            "# delve into the data — let that sink in\n"
            "print('not just a feature, it is a shift')\n"
            "```\n\n"
            "The fee is ₹500."
        )
        out = humanize_answer(text)
        # The prose around the fence is humanized …
        self.assertIn("We need to look into the data.", out)
        self.assertIn("The fee is ₹500.", out)
        # … but every line inside the fence is byte for byte.
        self.assertIn("# delve into the data — let that sink in", out)
        self.assertIn("print('not just a feature, it is a shift')", out)

    def test_tables_math_citations_quotes_pass_through(self):
        text = (
            "| Item | Note |\n"
            "|---|---|\n"
            "| Fee | delve into the details |\n\n"
            "The value is $x + y$ and the total is $5$ to $10$ [1]. "
            "She said \"It's not just a feature, it's a shift.\"\n\n"
            "> Let that sink in.\n\n"
            "The fee is ₹500 [2]."
        )
        out = humanize_answer(text)
        self.assertIn("| Fee | delve into the details |", out)
        self.assertIn("$x + y$", out)
        self.assertIn("$5$ to $10$ [1]", out)
        self.assertIn(
            '"It\'s not just a feature, it\'s a shift."', out
        )
        self.assertIn("> Let that sink in.", out)
        self.assertIn("The fee is ₹500 [2].", out)

    def test_inline_code_is_untouched(self):
        out = humanize_answer(
            "Run `delve into the data` to see the output. The fee is ₹500."
        )
        self.assertIn("`delve into the data`", out)
        self.assertNotIn("`look into the data`", out)

    def test_idempotent(self):
        once = humanize_answer(SLOP_HEAVY)
        twice = humanize_answer(once)
        self.assertEqual(twice, once)
        self.assertNotIn("delve", once)
        self.assertNotIn("Let that sink in", once)
        self.assertNotIn("Great question", once)

    def test_facts_are_kept_not_removed(self):
        out = humanize_answer(
            "Experts believe that the fee is ₹500 and the deadline is Friday."
        )
        self.assertIn("₹500", out)
        self.assertIn("Friday", out)


# ── Wiring ───────────────────────────────────────────────────────


class TestHumanizerWiring(unittest.TestCase):
    def test_clean_final_answer_humanizes(self):
        cleaned, _claims = clean_final_answer(
            "Great question! It's not just a feature, it's a whole new "
            "way to work.",
            [],
            query="",
        )
        self.assertEqual(cleaned, "It's a whole new way to work.")

    def test_clean_final_answer_noop_on_clean_text(self):
        text = "The fee is ₹500. Pay it on the portal before Friday."
        cleaned, _claims = clean_final_answer(text, [], query="")
        self.assertEqual(cleaned, text)

    def test_chat_clean_answer_humanizes(self):
        self.assertEqual(
            _clean_answer(
                "Great question! It's not just a feature, it's a whole "
                "new way to work."
            ),
            "It's a whole new way to work.",
        )

    def test_generation_v2_filler_gates_humanize(self):
        # Both filler-gate blocks in generation_v2 (cognitive engine +
        # document summaries) run the humanizer between strip_filler
        # and strip_empty_sections.
        import app.services.generation_v2 as gen2

        source = Path(gen2.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count("result = humanize_answer(result)"), 2)

    def test_skill_package_loads_via_registry(self):
        skill = get_skill("humanizer")
        self.assertIsNotNone(skill)
        assert skill is not None
        self.assertEqual(skill.name, "humanizer")
        self.assertIn("humanize", skill.description.lower())
        self.assertIn("26", skill.instructions)
        self.assertIn("Not X but Y", skill.instructions)


if __name__ == "__main__":
    unittest.main()
