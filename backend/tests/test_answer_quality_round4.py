"""Round 4, Track 2 — anti-slop quality gates.

(a) strip_filler removes vacuous openers/closers and nothing else.
(b) detect_ungrounded_specific_claims flags prices / benchmark scores /
    release dates stated with no sources attached, and stays silent
    when sources exist or the number lives in code/maths.
(c) clean_final_answer composes the sanitizer + filler + empty-section
    gates for answers that bypass the chat paths (agent final answers).
(d) The gates are wired into generation_v2's grounded + follow-up
    paths — a model answer that arrives wrapped in filler comes out
    clean.

Run: python -m pytest tests/test_answer_quality_round4.py -v
(from backend/)
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.answer_validator import (
    clean_final_answer,
    detect_slop_phrasing,
    detect_ungrounded_specific_claims,
    strip_filler,
    validate_answer,
)
from app.services.generation_v2 import (
    _system_prompt,
    generate_followup_from_context,
    generate_grounded_answer,
)


# ── (a) strip_filler ─────────────────────────────────────────────

def test_strips_ai_language_model_opener():
    answer = (
        "As an AI language model, I don't have real-time data. "
        "The capital of France is Paris."
    )
    assert strip_filler(answer) == "The capital of France is Paris."


def test_strips_fast_paced_world_opener():
    answer = (
        "In today's fast-paced world, everyone needs good notes. "
        "Here is a method that works: write one page per topic."
    )
    assert strip_filler(answer) == "Here is a method that works: write one page per topic."


def test_strips_trailing_hope_and_let_me_know():
    answer = (
        "The capital of France is Paris. "
        "I hope this helps! Let me know if you have any questions!"
    )
    assert strip_filler(answer) == "The capital of France is Paris."


def test_strips_vacuous_in_conclusion_but_keeps_real_one():
    vacuous = (
        "The capital of France is Paris. "
        "In conclusion, it is important to note that Paris is the capital."
    )
    assert strip_filler(vacuous) == "The capital of France is Paris."
    real = (
        "Paris is the capital. Lyon is the food capital. "
        "In conclusion, both cities matter for different reasons."
    )
    assert strip_filler(real) == real


def test_prefix_cut_keeps_the_content():
    answer = "It is important to note that the fee is ₹500 per month."
    assert strip_filler(answer) == "The fee is ₹500 per month."


def test_filler_under_a_heading_is_still_stripped():
    answer = "## Answer\n\nAs a language model, I can help. The fee is ₹500."
    assert strip_filler(answer) == "## Answer\n\nThe fee is ₹500."


def test_clean_answer_passes_through_unchanged():
    answer = (
        "## Photosynthesis\n\n"
        "Plants make food using sunlight, water and carbon dioxide.\n\n"
        "- Light reactions happen in the thylakoid.\n"
        "- The Calvin cycle fixes carbon in the stroma."
    )
    assert strip_filler(answer) == answer


def test_code_answer_is_left_alone():
    answer = "```python\nprint('As an AI language model')\n```"
    assert strip_filler(answer) == answer


def test_all_filler_answer_is_kept_not_emptied():
    answer = "As an AI language model, I am here to help."
    assert strip_filler(answer) == answer


def test_empty_and_blank_are_no_ops():
    assert strip_filler("") == ""
    assert strip_filler("   \n  ") == "   \n  "


# ── (b) ungrounded specific claims ───────────────────────────────

def test_price_with_no_sources_is_flagged():
    flags = detect_ungrounded_specific_claims(
        "The iPhone 16 costs $999 and the Pro is ₹1,19,900.", []
    )
    assert len(flags) == 2
    assert any("price/amount ($999)" in f for f in flags)
    assert any("₹1,19,900" in f for f in flags)


def test_price_with_sources_is_not_flagged():
    flags = detect_ungrounded_specific_claims(
        "The iPhone 16 costs $999.",
        [{"title": "iPhone 16 price", "url": "https://example.com", "snippet": "iPhone 16 costs $999."}],
    )
    assert flags == []


def test_benchmark_score_with_no_sources_is_flagged():
    flags = detect_ungrounded_specific_claims(
        "Model X scores 58.0 out of 100 on the coding benchmark.", []
    )
    assert len(flags) == 1
    assert "benchmark score" in flags[0]


def test_release_date_with_no_sources_is_flagged():
    flags = detect_ungrounded_specific_claims(
        "The new model was launched in March 2025.", []
    )
    assert len(flags) == 1
    assert "release date" in flags[0]


def test_numbers_in_code_and_maths_are_not_claims():
    answer = (
        "```python\nprice = 999  # dollars\ntotal = price * 2\n```\n\n"
        "Substitute $x$ into the equation to solve it."
    )
    assert detect_ungrounded_specific_claims(answer, []) == []


def test_plain_year_in_a_history_answer_is_not_flagged():
    # A year on its own is knowledge, not a release claim — the gate
    # is narrow on purpose, so ordinary answers are not punished.
    assert detect_ungrounded_specific_claims(
        "India became independent in 1947.", []
    ) == []


def test_validate_answer_flags_ungrounded_price_and_drops_confidence():
    report = validate_answer(
        "how much is the phone", "The phone costs $999.", [], model_used="credon"
    )
    assert any("price/amount ($999)" in f for f in report["hallucination_flags"])
    assert report["valid"] is False
    assert report["confidence"] == "low"


def test_validate_answer_with_sources_stays_clean():
    report = validate_answer(
        "how much is the phone",
        "The phone costs $999.",
        [{"title": "Price", "url": "https://example.com", "snippet": "The phone costs $999."}],
        model_used="credon",
    )
    assert not any("price/amount" in f for f in report["hallucination_flags"])


# ── (c) clean_final_answer composition ───────────────────────────

def test_clean_final_answer_composes_all_three_gates():
    answer = (
        "As an AI language model, here is the comparison. "
        "GPT-6.2 Astra scores 58.0 out of 100. "
        "Claude Opus 5.5 scores 57.8 on the coding benchmark. "
        "I hope this helps!"
    )
    sources = [
        {
            "title": "Claude Opus 5.5 benchmarks",
            "url": "https://example.com/opus",
            "snippet": "Claude Opus 5.5 scores 57.8 on the benchmark.",
        }
    ]
    cleaned, claims = clean_final_answer(answer, sources, query="you vs opus 5.5")
    assert [c["model"] for c in claims] == ["GPT-6.2 Astra"]
    assert "GPT-6.2 Astra" not in cleaned
    assert "As an AI language model" not in cleaned
    assert "I hope this helps" not in cleaned
    assert "Claude Opus 5.5 scores 57.8" in cleaned


def test_clean_final_answer_is_a_no_op_on_clean_input():
    answer = "Claude Opus 5.5 scores 57.8 on the benchmark."
    sources = [
        {
            "title": "Opus 5.5",
            "url": "https://example.com",
            "snippet": "Claude Opus 5.5 scores 57.8 on the benchmark.",
        }
    ]
    cleaned, claims = clean_final_answer(answer, sources, query="opus 5.5")
    assert (cleaned, claims) == (answer, [])


# ── (d) generation_v2 wiring ─────────────────────────────────────

def test_grounded_answer_strips_filler_end_to_end():
    model_text = (
        "As an AI language model, I can help with that. "
        "The capital of France is Paris. I hope this helps!"
    )
    with patch(
        "app.services.orchestrator.orchestrate_sync", return_value=model_text
    ):
        result = generate_grounded_answer("capital of France", [], "en")
    assert result == "The capital of France is Paris."


def test_followup_answer_strips_filler_end_to_end():
    model_text = (
        "As an AI language model, I can explain more. "
        "Photosynthesis also needs water and carbon dioxide, "
        "and it produces oxygen as a byproduct. "
        "Let me know if you have any questions!"
    )
    context = "Photosynthesis is how plants make food using sunlight."
    with patch(
        "app.services.generation_v2.generate_sync", return_value=model_text
    ):
        result = generate_followup_from_context(
            "tell me more", context, "en"
        )
    assert result == (
        "Photosynthesis also needs water and carbon dioxide, "
        "and it produces oxygen as a byproduct."
    )


# ── (e) Taste / Impeccable: slop phrasing + ranked findings ─────

def test_slop_phrasing_finds_cliches_in_order():
    answer = (
        "Let us delve into the vibrant tapestry of AI. "
        "This seamless tool is a testament to cutting-edge design."
    )
    assert detect_slop_phrasing(answer) == [
        "delve into",
        "vibrant",
        "tapestry",
        "seamless",
        "a testament to",
        "cutting-edge",
    ]


def test_slop_phrasing_longer_match_wins_and_dedupes():
    answer = "Delve into this. Then delve into that again."
    assert detect_slop_phrasing(answer) == ["delve into"]


def test_slop_phrasing_skips_code_and_clean_text():
    code = "```python\n# delve into the tapestry\nprint('seamless')\n```"
    assert detect_slop_phrasing(code) == []
    clean = (
        "Photosynthesis uses sunlight, water and carbon dioxide. "
        "The fee is ₹500 per month, paid at the college office."
    )
    assert detect_slop_phrasing(clean) == []


def test_slop_phrasing_does_not_flag_ordinary_words():
    # "moreover", "crucial" and "landscape" are ordinary English, not
    # tells — the list stays tight on purpose.
    answer = (
        "Moreover, the landscape here is crucial to the result: "
        "rainfall matters more than soil."
    )
    assert detect_slop_phrasing(answer) == []


def test_validate_answer_ranks_findings_p0_p1_p3():
    answer = (
        "GPT-6.2 Astra scores 58.0 out of 100. "
        "The phone costs $999. "
        "Let us delve into this seamless tool."
    )
    sources = [
        {
            "title": "Phone price",
            "url": "https://example.com",
            "snippet": "The phone costs $999.",
        }
    ]
    # Sources ground the price (so no P1 for it) but not the model;
    # the query names no model either, so the model claim is P0.
    report = validate_answer("you vs opus 5.5", answer, sources)
    findings = report["quality_findings"]
    assert [f["severity"] for f in findings] == ["P0", "P3", "P3"]
    assert "GPT-6.2 Astra" in findings[0]["message"]
    assert report["slop_markers"] == ["delve into", "seamless"]
    assert report["valid"] is False  # P0 blocks, as before


def test_slop_markers_never_change_valid_or_confidence():
    good_answer = (
        "Photosynthesis is a testament to how plants work. "
        "They use sunlight, water and carbon dioxide."
    )
    sources = [
        {
            "title": "Photosynthesis",
            "url": "https://example.com",
            "snippet": "Photosynthesis uses sunlight, water and carbon dioxide.",
        }
    ]
    report = validate_answer("what is photosynthesis", good_answer, sources)
    assert report["slop_markers"] == ["a testament to"]
    assert [f["severity"] for f in report["quality_findings"]] == ["P3"]
    assert report["valid"] is True
    assert report["confidence"] == "high"


def test_system_prompt_carries_plain_copy_rule():
    prompt = _system_prompt()
    assert "PLAIN COPY, NO AI CLICHÉS" in prompt
    assert "delve" in prompt
    assert "Specific and plain beats generic and grand" in prompt
