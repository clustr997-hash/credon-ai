"""Suggestion relevance: follow-up chips must stay on the answer's topic.

Regression test for the phone-test report (2 Dec 2026): asking about
"Amazon Ergo" (the AI model) produced chips about the "Ergo Stool" and
an "Ergo hair brush" — the model drifted to other senses of the bare
word "Ergo". extract_suggestions must drop those and keep the on-topic
one.
"""

from app.services.answer_validator import extract_suggestions, filter_suggestions

ERGO_ANSWER = """Amazon Ergo is Amazon's AI coding model, built to help developers
write, review and debug code faster. It understands repository context
and can suggest fixes, generate tests and explain code.

**You might also want to know:**
- How to fine-tune Amazon Ergo for a specific coding task?
- The ergonomic benefits of the Ergo Stool compared to traditional office chairs?
- Which Ergo hair brush works best for curly hair?
"""

AI_ANSWER = """**Artificial Intelligence (AI)** is the simulation of human
intelligence by machines. It encompasses machine learning, deep learning,
natural language processing and computer vision. AI also raises ethical
concerns around bias and jobs.

**You might also want to know:**
- What is machine learning vs deep learning?
- How do large language models work?
- What are the ethical concerns around AI?
"""


def test_ergo_drift_dropped_only_on_topic_kept() -> None:
    suggestions = extract_suggestions(ERGO_ANSWER, query="Amazon Ergo")
    assert suggestions == [
        "How to fine-tune Amazon Ergo for a specific coding task?"
    ], suggestions
    assert not any("Stool" in s or "hair brush" in s for s in suggestions)


def test_ergo_drift_dropped_without_query_too() -> None:
    # Body-only grounding (no query passed) must still drop the drift:
    # stool / hair brush share no topical word with the answer body.
    suggestions = extract_suggestions(ERGO_ANSWER)
    assert suggestions == [
        "How to fine-tune Amazon Ergo for a specific coding task?"
    ], suggestions


def test_on_topic_suggestions_survive() -> None:
    suggestions = extract_suggestions(AI_ANSWER, query="What is AI?")
    assert suggestions == [
        "What is machine learning vs deep learning?",
        "How do large language models work?",
        "What are the ethical concerns around AI?",
    ], suggestions


def test_filter_suggestions_keeps_body_specific_term() -> None:
    # A suggestion sharing one body-specific word (chlorophyll) with the
    # answer body is on-topic even without sharing the question's words.
    answer = (
        "Photosynthesis uses chlorophyll in leaves to convert sunlight "
        "into chemical energy.\n\n**You might also want to know:**\n"
        "- How does chlorophyll capture light?\n"
        "- Which chair is most comfortable?\n"
    )
    kept = filter_suggestions(
        ["How does chlorophyll capture light?", "Which chair is most comfortable?"],
        query="What is photosynthesis?",
        answer=answer,
    )
    assert kept == ["How does chlorophyll capture light?"], kept


def test_all_drifted_returns_empty_not_wrong_chips() -> None:
    answer = (
        "Amazon Ergo is Amazon's AI coding model.\n\n"
        "**You might also want to know:**\n"
        "- The ergonomic benefits of the Ergo Stool compared to traditional office chairs?\n"
        "- Which Ergo hair brush works best for curly hair?\n"
    )
    assert extract_suggestions(answer, query="Amazon Ergo") == []
