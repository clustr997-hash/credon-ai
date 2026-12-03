"""Round-3 phone-test fixes: best explanation + anti-hallucination.

(a) Cheat-sheet generation must produce explanations per point, not
    bare bullets — regression is the shipped "How to create a
    cheat-sheet quickly" PDF: 10 one-line fragments, zero
    explanations, zero examples, zero structure.
(b) The validator must catch invented model names/specs — regression
    is the "You vs opus 5.5" answer inventing "GPT-6.2 Astra" with
    fake benchmark scores (58.0 vs 57.8, "4 out of 4 benchmark
    wins") — and must NOT fire on a grounded comparison.

Run: python -m pytest tests/test_best_explanation_and_antihallucination.py -v
(from backend/)
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.answer_validator import (
    detect_unverified_model_claims,
    sanitize_unverified_model_claims,
    validate_answer,
)
from app.services.doc_generator import (
    assess_cheat_sheet_points,
    build_cheat_sheet_prompt,
    generate_cheat_sheet_pdf,
    is_bare_bullet_list,
    point_has_explanation,
)
from app.services.generation_v2 import _system_prompt

# The exact 10 points from the shipped failure PDF
# (~/workspace/user/files/cheat-sheet-How-to-create-a-cheat-sheet-qu.pdf).
EVIDENCE_POINTS = [
    "Start with a clear, focused topic statement",
    "List the essential points or steps you need to cover",
    "Keep the information concise but complete for easy reading",
    "Use an AI cheat sheet generator to auto-format the content",
    "Choose a clean design template that fits the subject matter",
    "Leverage AI to extract key concepts from PDFs or videos",
    "Include automatic quizzes or flashcards for active recall",
    "Export the final sheet as a PDF for easy sharing",
    "Keep the cheat sheet one-sided if required by exam rules",
    "Review and tweak the layout to maximize space usage",
]

EXPLAINED_POINTS = [
    {
        "title": "Photosynthesis",
        "explanation": (
            "Photosynthesis is how green plants make food using sunlight, water "
            "and carbon dioxide. It matters because nearly all life on Earth "
            "depends on the oxygen and energy it produces."
        ),
        "example": "A sunflower turning sunlight into glucose in its leaves.",
    },
    {
        "title": "Light reactions",
        "explanation": (
            "Light reactions happen in the thylakoid membrane and split water "
            "to release oxygen. They produce ATP and NADPH, the energy carriers "
            "the next stage needs."
        ),
        "example": "Water splitting releases the oxygen you breathe.",
    },
    {
        "title": "Calvin cycle",
        "explanation": (
            "The Calvin cycle runs in the stroma and uses ATP and NADPH to fix "
            "carbon dioxide into glucose. Without it, the energy from light "
            "would have nowhere to go."
        ),
        "example": "Three turns of the cycle build one small sugar molecule.",
    },
]

# The shipped hallucination, as shown in
# Screenshot_20261203_200831.jpg: "Claude Opus 5.5 vs. 'You'
# (GPT - 6.2 Astra)" with fake scores 58.0 vs 57.8 and "4 out of 4
# benchmark wins".
HALLUCINATED_COMPARISON = """Claude Opus 5.5 vs. "You" (GPT - 6.2 Astra)
(based on the latest public comparisons)

| Feature | Claude Opus 5.5 | GPT - 6.2 Astra |
|---|---|---|
| Overall LLM-Stats score | 58.0 | 57.8 |
| Benchmark wins | 4 out of 4 (closes head-to-head) | 0 out of 4 |
| Pricing (input + output) | ~2x cheaper per token | Higher cost per token |"""

OPUS_SOURCES = [
    {
        "title": "Claude Opus 5.5 benchmarks",
        "url": "https://example.com/opus-5-5",
        "snippet": "Claude Opus 5.5 scores well on coding benchmarks and agentic tasks.",
    }
]


def _pdf_text(pdf_bytes: bytes) -> str:
    return "\n".join(
        (page.extract_text() or "") for page in PdfReader(io.BytesIO(pdf_bytes)).pages
    )


# ── (a) Best explanation, not bare bullets ───────────────────────


def test_prompt_demands_explanations_not_bare_bullets():
    prompt = build_cheat_sheet_prompt("Photosynthesis")
    lowered = prompt.lower()
    assert "1-3 sentence explanation" in lowered
    assert "why it matters" in lowered
    assert "worked example" in lowered
    assert "define every key term" in lowered
    assert "how to use this sheet" in lowered
    assert "common mistakes" in lowered
    assert "bare bullet list" in lowered
    assert "not acceptable" in lowered
    # The old prompt asked for "one per line" short points — gone.
    assert "one per line" not in lowered
    assert "one-liner" not in lowered


def test_prompt_requests_structured_points_with_example_field():
    prompt = build_cheat_sheet_prompt("HVAC", subject="Mechanical")
    assert '"title"' in prompt
    assert '"explanation"' in prompt
    assert '"example"' in prompt
    assert '"how_to_use"' in prompt
    assert '"common_mistakes"' in prompt
    assert "HVAC" in prompt
    assert "Mechanical" in prompt


def test_evidence_pdf_points_are_flagged_as_bare_bullets():
    # The shipped 10-point list: every point bare, list flagged.
    assert all(not point_has_explanation(p) for p in EVIDENCE_POINTS)
    report = assess_cheat_sheet_points(EVIDENCE_POINTS)
    assert report == {
        "total": 10,
        "explained": 0,
        "bare": list(range(10)),
        "bare_bullet_list": True,
    }
    assert is_bare_bullet_list(EVIDENCE_POINTS)


def test_explained_points_pass_the_gate():
    assert all(point_has_explanation(p) for p in EXPLAINED_POINTS)
    report = assess_cheat_sheet_points(EXPLAINED_POINTS)
    assert report["explained"] == 3
    assert report["bare"] == []
    assert not is_bare_bullet_list(EXPLAINED_POINTS)


def test_long_plain_string_points_still_count_as_explained():
    # Genuine one-sentence explanations (the HVAC points) must not be
    # flagged just because they are single sentences.
    assert point_has_explanation(
        "Safety considerations: proper grounding, explosion proof enclosures "
        "for refrigerants, and compliance with NFPA 90A/90B codes."
    )
    assert not is_bare_bullet_list(
        [
            "HVAC stands for Heating, Ventilation, and Air Conditioning - a "
            "multidisciplinary field combining mechanical, electrical, and "
            "environmental engineering.",
            "Duct design: balance static pressure, minimize pressure drop, "
            "choose appropriate materials and duct geometry; use the "
            "Darcy-Weisbach equation for loss calculations.",
        ]
    )


def test_cheat_sheet_pdf_renders_explanations_examples_and_sections():
    pdf = generate_cheat_sheet_pdf(
        "Photosynthesis",
        EXPLAINED_POINTS,
        "Biology",
        how_to_use=(
            "Read one point, cover the explanation, and say it back in your "
            "own words before moving on."
        ),
        common_mistakes=[
            "Mixing up the thylakoid and the stroma: light reactions happen "
            "in the thylakoid, the Calvin cycle in the stroma.",
            "Forgetting that oxygen comes from water, not from carbon dioxide.",
        ],
    )
    text = _pdf_text(pdf)
    assert "Key points" in text
    # Every explanation sentence and example survives into the PDF.
    assert "nearly all life on Earth depends on the oxygen" in text
    assert "Example: A sunflower turning sunlight into glucose" in text
    assert "Example: Water splitting releases the oxygen you breathe." in text
    # The new sections render as their own headings, on their own lines.
    assert "How to use this sheet" in text
    assert "say it back in your own words" in text
    assert "Common mistakes" in text
    assert "Mixing up the thylakoid and the stroma" in text
    for line in text.splitlines():
        if "How to use this sheet" in line:
            assert line.strip() == "How to use this sheet", f"glued heading: {line!r}"
        if "Common mistakes" in line:
            assert line.strip() == "Common mistakes", f"glued heading: {line!r}"


def test_cheat_sheet_pdf_keeps_each_point_together():
    # Many long explained points: no point's title may end up as the
    # last line of a page with its explanation on the next.
    points = [
        {
            "title": f"Concept {i + 1}",
            "explanation": (
                f"This is concept number {i + 1} in the topic, explained in "
                "plain language over two sentences so it reads like a real "
                "explanation and not a bare fragment. It matters because "
                "understanding it unlocks the next idea in the chain."
            ),
            "example": f"For example, concept {i + 1} shows up whenever the topic is applied in practice.",
        }
        for i in range(14)
    ]
    pages = [
        (page.extract_text() or "")
        for page in PdfReader(io.BytesIO(generate_cheat_sheet_pdf("Topic", points))).pages
    ]
    assert len(pages) >= 2
    for i, point in enumerate(points, 1):
        title_page = next(
            (idx for idx, text in enumerate(pages) if f"{i}. Concept {i}" in text),
            None,
        )
        expl_page = next(
            (
                idx
                for idx, text in enumerate(pages)
                if f"concept number {i}" in " ".join(text.split())
            ),
            None,
        )
        assert title_page is not None, f"point {i} title missing"
        assert expl_page is not None, f"point {i} explanation missing"
        assert title_page == expl_page, (
            f"point {i} title on page {title_page + 1} but explanation "
            f"on page {expl_page + 1}"
        )


def test_system_prompt_carries_best_explanation_rule():
    prompt = _system_prompt()
    assert "BEST EXPLANATION, NOT BARE BULLETS" in prompt
    assert "1–3 sentence explanation" in prompt or "1-3 sentence explanation" in prompt
    assert "bare bullet list" in prompt


# ── (b) Anti-hallucination guard for models / specs ─────────────


def test_regression_gpt_62_astra_is_caught_with_score():
    claims = detect_unverified_model_claims(
        HALLUCINATED_COMPARISON, OPUS_SOURCES, query="You vs opus 5.5"
    )
    models = [c["model"] for c in claims]
    assert models == ["GPT-6.2 Astra"], f"claims: {claims}"
    assert claims[0]["has_score"] is True
    # "Opus 5.5" / "Claude Opus 5.5" is in the query and the sources —
    # the user asked about it, so it is not an invention.
    assert not any("Opus" in m for m in models)


def test_regression_spaced_hyphen_variant_is_caught():
    claims = detect_unverified_model_claims(
        'You are GPT - 6.2 Astra, the newest model, scoring 58.0 on benchmarks.',
        OPUS_SOURCES,
        query="You vs opus 5.5",
    )
    assert [c["model"] for c in claims] == ["GPT-6.2 Astra"]
    assert claims[0]["has_score"] is True


def test_sanitize_removes_the_invented_model_and_its_scores():
    cleaned, removed = sanitize_unverified_model_claims(
        HALLUCINATED_COMPARISON, OPUS_SOURCES, query="You vs opus 5.5"
    )
    assert len(removed) == 1
    assert removed[0]["model"] == "GPT-6.2 Astra"
    assert "Astra" not in cleaned
    assert "GPT-6.2" not in cleaned
    # The invented scores went with the comparison table, whole.
    assert "57.8" not in cleaned
    assert "58.0" not in cleaned
    assert "4 out of 4" not in cleaned
    # The honest note replaces the removed claim; the real model stays.
    assert "couldn't verify" in cleaned
    assert "Claude Opus 5.5" in cleaned


def test_grounded_comparison_does_not_fire():
    answer = (
        "Claude Opus 4.5 scores 72.0 on the coding benchmark, "
        "while GPT-5.1 scores 70.5."
    )
    sources = [
        {
            "title": "Opus 4.5 vs GPT-5.1",
            "url": "https://example.com/compare",
            "snippet": "Claude Opus 4.5 scores 72.0 and GPT-5.1 scores 70.5 on the coding benchmark.",
        }
    ]
    assert detect_unverified_model_claims(answer, sources, query="opus 4.5 vs gpt 5.1") == []
    cleaned, removed = sanitize_unverified_model_claims(
        answer, sources, query="opus 4.5 vs gpt 5.1"
    )
    assert removed == []
    assert cleaned == answer


def test_model_named_only_in_the_query_is_not_an_invention():
    # The user asked about Opus 5.5; the answer echoing it needs no
    # source to mention it.
    answer = "Claude Opus 5.5 is strong at agentic coding tasks."
    assert detect_unverified_model_claims(answer, [], query="You vs opus 5.5") == []


def test_guard_stays_silent_with_nothing_to_ground_against():
    # No sources and no query: the guard cannot check, so it must not
    # block — the system-prompt rule is the defence there.
    answer = "GPT-6.2 Astra scores 99.9 on every benchmark."
    assert detect_unverified_model_claims(answer, [], query="") == []
    cleaned, removed = sanitize_unverified_model_claims(answer, [], query="")
    assert (cleaned, removed) == (answer, [])


def test_ordinary_software_versions_do_not_fire():
    assert detect_unverified_model_claims(
        "Ubuntu 24.04 LTS is supported until 2029.",
        [{"title": "Ubuntu 24.04 LTS", "url": "https://ubuntu.com", "snippet": "Ubuntu 24.04 LTS release notes."}],
        query="ubuntu version",
    ) == []
    assert detect_unverified_model_claims(
        "This code needs Python 3.12 or newer to run.",
        [{"title": "Python 3.12", "url": "https://python.org", "snippet": "Python 3.12 release notes."}],
        query="python version",
    ) == []


def test_validate_answer_fails_the_hallucination_and_passes_grounded():
    bad = validate_answer("You vs opus 5.5", HALLUCINATED_COMPARISON, OPUS_SOURCES)
    assert bad["valid"] is False
    assert bad["confidence"] == "low"
    assert bad["needs_grounded_rewrite"] is True
    assert [c["model"] for c in bad["unverified_model_claims"]] == ["GPT-6.2 Astra"]
    assert any("GPT-6.2 Astra" in f for f in bad["hallucination_flags"])

    good_answer = (
        "Claude Opus 4.5 scores 72.0 on the coding benchmark, "
        "while GPT-5.1 scores 70.5."
    )
    good_sources = [
        {
            "title": "Opus 4.5 vs GPT-5.1",
            "url": "https://example.com/compare",
            "snippet": "Claude Opus 4.5 scores 72.0 and GPT-5.1 scores 70.5 on the coding benchmark.",
        }
    ]
    good = validate_answer("opus 4.5 vs gpt 5.1", good_answer, good_sources)
    assert good["valid"] is True
    assert good["needs_grounded_rewrite"] is False
    assert good["unverified_model_claims"] == []


def test_system_prompt_carries_anti_hallucination_rule():
    prompt = _system_prompt()
    assert "NEVER INVENT MODEL FACTS" in prompt
    assert "never invent a model name, version, release date, or benchmark score" in prompt
    assert "say clearly what is unknown" in prompt
