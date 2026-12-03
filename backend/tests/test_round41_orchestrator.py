"""Round 4.1 regression tests: orchestrator short-answer rules (bug 1 family).

A correct short answer ("2 + 2 = 4.") must never be scored 0 or rejected
as "no usable text" by the sync path's scoring layer.
"""

from app.services.orchestrator import _post_evaluate, _score_response

Q = "What is 2 + 2? Answer in one short sentence."


def test_short_arithmetic_answer_scores_above_zero():
    assert _score_response(Q, "2 + 2 = 4.") > 0.0


def test_empty_or_punctuation_only_still_scores_zero():
    assert _score_response(Q, "") == 0.0
    assert _score_response(Q, "...") == 0.0
    assert _score_response(Q, "   ") == 0.0


def test_post_evaluate_accepts_short_numeric_answer():
    answer, ok = _post_evaluate(Q, "2 + 2 = 4.")
    assert ok is True
    assert answer == "2 + 2 = 4."


def test_post_evaluate_still_rejects_empty_and_unrelated():
    _, ok_empty = _post_evaluate(Q, "")
    assert ok_empty is False
    _, ok_unrelated = _post_evaluate(
        "Explain quantum computing in detail please",
        "The capital of France is Paris.",
    )
    assert ok_unrelated is False


def test_post_evaluate_still_rejects_thin_answer_to_complex_query():
    _, ok = _post_evaluate("Explain quantum computing in detail please", "I do not know.")
    assert ok is False
