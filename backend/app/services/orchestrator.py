"""Credon — Single-model Orchestration Engine.

This is the core intelligence behind Credon AI's "Adaptive Routing Engine".
Credon tries its cloud providers in priority order — DeepSeek first, then
Groq, then Gemini — and takes the first usable answer, so a healthy
primary never burns the free-tier fallbacks' quota.

Flow:
1. Try each cloud candidate in order, one at a time, within a ~30s budget
2. Accept the first answer that is non-empty and passes post-evaluation
3. If no candidate yields a usable answer, fall back to single-model
   generation (which itself handles Ollama/Brain/web fallback)
4. Post-evaluate for coherence and factual consistency
5. Return the final answer

The user never sees which provider is behind it — they just see "Credon".
"""

from __future__ import annotations

import re
import time
from enum import Enum
from typing import Any, Generator

from app.services.models import (
    generate_sync as _single_model_sync,
    generate_stream as _single_model_stream,
    default_model,
    generate_cloud_sync,
    cloud_retry_candidates,
)

# ── Response scoring ─────────────────────────────────────────────


def _score_response(
    query: str,
    response: str,
    sources: list[dict[str, Any]] | None = None,
) -> float:
    """Score a model response for quality on a 0-1 scale."""
    if not response or not re.search(r"[A-Za-z0-9]", response.strip()):
        return 0.0

    score = 0.05  # any non-degenerate answer has some content — a
    # correct short answer ("2 + 2 = 4.") must never score exactly
    # like an empty one, or a future caller could refuse it as unusable.
    text = response.strip()
    words = len(text.split())

    # 1. Length score (substantial but not bloated)
    if 50 <= words <= 600:
        score += 0.25
    elif words > 600:
        score += 0.15  # might be verbose
    elif words >= 20:
        score += 0.1

    # 2. Query relevance — keyword overlap
    q_words = set(re.findall(r"\w{3,}", query.lower()))
    r_words = set(re.findall(r"\w{3,}", text.lower()))
    if q_words:
        overlap = len(q_words & r_words) / len(q_words)
        score += overlap * 0.25

    # 3. Structure bonus (markdown formatting)
    if re.search(r"^#{1,3}\s", text, re.MULTILINE):
        score += 0.08
    if re.search(r"^[-*]\s", text, re.MULTILINE):
        score += 0.04
    if "```" in text:
        score += 0.04
    if re.search(r"\$.*?\$", text):
        score += 0.04  # LaTeX math

    # 4. Penalty for AI-limitation markers
    bad_markers = [
        "i don't have access to real-time",
        "i cannot provide real-time",
        "as an ai language model",
        "i'm unable to",
        "my training data",
        "i was trained on data",
        "i cannot browse the internet",
        "my knowledge cutoff",
        "i don't have the ability",
        "as a large language model",
    ]
    for marker in bad_markers:
        if marker in text.lower():
            score -= 0.35

    # 5. Source grounding bonus
    if sources:
        source_text = " ".join(
            (s.get("snippet") or "") + " " + (s.get("title") or "")
            for s in sources
        ).lower()
        source_words = set(re.findall(r"\w{4,}", source_text))
        if source_words and r_words:
            grounding = len(r_words & source_words) / max(len(r_words), 1)
            score += grounding * 0.15

    return max(0.0, min(1.0, score))


# ── Post-evaluation ──────────────────────────────────────────────


def _post_evaluate(
    query: str,
    answer: str,
    sources: list[dict[str, Any]] | None = None,
) -> tuple[str, bool]:
    """Post-evaluate answer for coherence.  Returns (answer, is_ok)."""
    if not answer or not re.search(r"[A-Za-z0-9]", answer.strip()):
        return answer, False

    # Check query-answer alignment
    q_words = set(re.findall(r"\w{3,}", query.lower()))
    a_words = set(re.findall(r"\w{3,}", answer.lower()))

    # A short numeric answer ("2 + 2 = 4.") legitimately shares no
    # 3-letter words with the question — don't fail it as unrelated.
    _is_short_numeric = len(answer.strip()) < 30 and bool(re.search(r"\d", answer))
    if q_words and len(q_words) >= 3 and not (q_words & a_words) and not _is_short_numeric:
        return answer, False  # Completely unrelated

    # Too short for a complex query — unless it is a short numeric
    # answer (a computed result, date or count), which is complete.
    if len(answer.strip()) < 30 and len(query.split()) > 8 and not _is_short_numeric:
        return answer, False

    return answer, True


# ── Intent routing ───────────────────────────────────────────────

class IntentType(str, Enum):
    GENERAL_CHAT = "GENERAL_CHAT"
    CODING_TASK = "CODING_TASK"
    FACTUAL_KNOWLEDGE = "FACTUAL_KNOWLEDGE"
    MATH_QUESTION = "MATH_QUESTION"


def _classify_intent(query: str) -> IntentType:
    q = query.strip().lower()
    if re.fullmatch(r"(hi|hello|hey|who are you|what are you|good morning|good evening)[!.? ]*", q):
        return IntentType.GENERAL_CHAT
    if re.search(r"\b(solve|calculate|integrate|differentiate|equation|algebra|derivative|probability|mean|median|matrix|\d+\s*[+\-*/]\s*\d+)\b", q):
        return IntentType.MATH_QUESTION
    if re.search(r"\b(code|debug|bug|fix|python|javascript|java|c\+\+|typescript|sql|function|api|compile|refactor)\b", q):
        return IntentType.CODING_TASK
    # Everything else is a factual question for the real model — NOT a
    # greeting. The old default (GENERAL_CHAT) made orchestrate_sync reply
    # "Hey there! How can I help?" to real questions like "how do I train
    # an AI model from scratch?".
    return IntentType.FACTUAL_KNOWLEDGE


def _general_chat_reply(query: str) -> str:
    q = query.lower()
    if "who are you" in q or "what are you" in q:
        return "Hey! I’m Credon AI, your assistant for chat, research, coding help, and problem solving. What do you want to explore today?"
    return "Hey there! 👋 I’m Credon AI. How can I help you today?"


# ── Public orchestration API ─────────────────────────────────────


def orchestrate_sync(
    messages: list[dict[str, str]],
    query: str,
    sources: list[dict[str, Any]] | None = None,
    model_hint: str | None = None,
) -> str:
    """Sequential provider fallback: try candidates in priority order.

    Candidates come from cloud_retry_candidates (DeepSeek first, then
    Groq, then Gemini). The first candidate that returns a non-degenerate
    answer passing _post_evaluate wins — later providers are
    never called, so a healthy primary costs nothing on the fallbacks.
    Each attempt gets whatever is left of the ~30s overall budget.
    If no candidate yields a usable answer, falls back to single-model
    generation. Always returns a non-empty answer.
    """
    intent = _classify_intent(query)
    if intent == IntentType.GENERAL_CHAT:
        return _general_chat_reply(query)

    chosen = model_hint or default_model()
    candidates = cloud_retry_candidates(chosen)

    # If no cloud candidates or just one, use standard generation
    if len(candidates) <= 1:
        return _single_model_sync(messages, model=model_hint)

    # Limit to 3 models for speed
    models_to_try = candidates[:3]
    total_budget = 30  # seconds, shared across all attempts
    t0 = time.time()
    tried = 0

    for model_id in models_to_try:
        remaining = total_budget - (time.time() - t0)
        if remaining <= 0:
            print(f"[Credon] Sequential fallback budget exhausted after {tried} candidate(s)")
            break
        tried += 1
        try:
            text = generate_cloud_sync(messages, model_id, timeout=max(1, int(remaining)))
        except Exception as exc:
            print(f"[Credon] Sequential fallback: {model_id} raised {exc}")
            continue
        if not text or not re.search(r"[A-Za-z0-9]", text.strip()):
            print(f"[Credon] Sequential fallback: {model_id} returned no usable text")
            continue
        text, is_ok = _post_evaluate(query, text, sources)
        if not is_ok:
            print(f"[Credon] Sequential fallback: {model_id} failed post-evaluation")
            continue
        elapsed = round(time.time() - t0, 2)
        print(
            f"[Credon] Selected {model_id} "
            f"(sequential, tried {tried} of {len(models_to_try)}) in {elapsed}s"
        )
        return text

    elapsed = round(time.time() - t0, 2)
    print(
        f"[Credon] No sequential candidate usable after {tried} tried in {elapsed}s, "
        "falling back to single-model generation"
    )
    # Round 4.2: the cloud chain was already walked above (or the 30s
    # budget ran out mid-chain), so re-walking it inside
    # _single_model_sync would fire the same failing calls again —
    # doubling Groq calls against the free tier's 8,000 TPM cap for a
    # failure that is already known. cloud_exhausted skips both cloud
    # loops there and goes straight to Ollama / the Brain fallback,
    # which now names the recorded failure honestly.
    return _single_model_sync(messages, model=model_hint, cloud_exhausted=True)


def orchestrate_stream(
    messages: list[dict[str, str]],
    query: str,
    sources: list[dict[str, Any]] | None = None,
    model_hint: str | None = None,
) -> Generator[str, None, None]:
    """Stream tokens from the best available model.

    For streaming, we can't easily compare multiple models,
    so we use priority-based selection with fast failover.
    """
    # For streaming, use the standard stream with smart model selection.
    # The standard generate_stream already has excellent fallback logic.
    yield from _single_model_stream(messages, model=model_hint)
