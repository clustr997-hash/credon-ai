"""Answer validation and cross-checking module.

Multi-parameter cross-check before presenting answer to user:
1. Relevancy check — does the answer actually address the question?
2. Source consistency — does the answer align with provided sources?
3. Hallucination detection — flag unsupported claims
4. Confidence calibration — adjust confidence based on evidence quality
5. Length appropriateness — simple questions get simple answers
"""

from __future__ import annotations

import re
from typing import Any


def _word_overlap(text_a: str, text_b: str) -> float:
    """Jaccard similarity between two texts."""
    words_a = set(re.findall(r"\w+", text_a.lower()))
    words_b = set(re.findall(r"\w+", text_b.lower()))
    if not words_a or not words_b:
        return 0.0
    intersection = words_a & words_b
    union = words_a | words_b
    return len(intersection) / len(union)


def _source_coverage(answer: str, sources: list[dict[str, Any]]) -> float:
    """How much of the answer is grounded in sources (0-1)."""
    if not sources:
        return 0.0
    source_text = " ".join(
        s.get("snippet", "") + " " + s.get("title", "") for s in sources
    ).lower()
    answer_sentences = [s.strip() for s in re.split(r"[.!?\n]", answer) if len(s.strip()) > 15]
    if not answer_sentences:
        return 0.5
    grounded = sum(1 for s in answer_sentences if _word_overlap(s, source_text) > 0.15)
    return grounded / len(answer_sentences)


def _detect_hallucination_markers(answer: str) -> list[str]:
    """Detect phrases that may indicate hallucination."""
    markers: list[str] = []
    hallucination_patterns = [
        (r"as of \d{4}", "Contains specific date claims — verify"),
        (r"\b\d{1,3}(\.\d+)?%\b", "Contains percentage claims — verify with sources"),
        (r"according to .{5,50}(said|stated|reported)", "Attribution claim — check source"),
    ]
    for pattern, msg in hallucination_patterns:
        if re.search(pattern, answer, re.IGNORECASE):
            markers.append(msg)
    return markers


def _is_answer_relevant(query: str, answer: str) -> float:
    """Score 0-1 for how relevant the answer is to the query."""
    query_keywords = set(re.findall(r"\w{3,}", query.lower()))
    answer_lower = answer.lower()
    if not query_keywords:
        return 0.5
    hits = sum(1 for kw in query_keywords if kw in answer_lower)
    return min(1.0, hits / max(len(query_keywords), 1))


# ── Anti-hallucination guard: invented model names / specs ──────
#
# Regression: the "You vs opus 5.5" answer invented a fake model
# "GPT-6.2 Astra" with fake benchmark scores (58.0 vs 57.8, "4 out of
# 4 benchmark wins"). No such model exists. The guard below is narrow
# and deterministic on purpose:
#   * it only runs when there is something to ground against — the
#     retrieved sources (plus the user's own query: a model the user
#     named, e.g. "Opus 5.5", is not an invention);
#   * a model-like name is "verified" when every token of the name
#     (family, version, codename) appears in that grounding text;
#   * with no sources and no query there is nothing to check against,
#     so the guard stays silent and the system-prompt rule is the only
#     defence — the guard must never block a legitimate answer it
#     cannot check.
# A benchmark score only counts as part of the claim when it appears
# next to the unverified model (same sentence, or the same comparison
# table), so ordinary numbers elsewhere in an answer never trip it.

_MODEL_FAMILIES = (
    "ChatGPT", "GPT", "Claude", "Gemini", "Grok", "Llama", "Mistral",
    "DeepSeek", "Qwen", "Gemma", "Phi", "Copilot", "Opus", "Sonnet",
    "Haiku", "PaLM", "Bard",
)
_FAMILY_ALT = "|".join(_MODEL_FAMILIES)

# Family + version, optional sub-family ("Claude Opus 5.5") and
# optional codename ("GPT-6.2 Astra", "GPT-5.1 Turbo"). The separator
# between family and version may be a hyphen with spaces around it —
# the shipped hallucination was written "GPT - 6.2 Astra".
_MODEL_FAMILY_RE = re.compile(
    rf"\b(?:{_FAMILY_ALT})(?:\s+(?:Opus|Sonnet|Haiku))?"
    rf"[\s\-–—]*\d+(?:\.\d+){{0,2}}(?:\s+[A-Z][A-Za-z0-9][A-Za-z0-9\-]*)?"
)

# Any other "Name + version + Codename" shape ("Nova 6.2 Astra").
# Fires only inside a model-comparison context (see
# _MODEL_CONTEXT_CUES): without that, "Ubuntu 24.04 LTS" and friends
# are ordinary software versions, not invented models.
_MODEL_CODENAME_RE = re.compile(
    r"\b[A-Z][A-Za-z]{2,}[\s\-–—]+\d+\.\d+(?:\.\d+)?\s+[A-Z][A-Za-z]{2,}\b"
)
_MODEL_CONTEXT_CUES = ("vs", "versus", "compared", "benchmark", "score", "model", "llm")

# A capitalised word after a version number is only a codename when
# it is not just the next sentence's ordinary word.
_CODENAME_STOPWORDS = frozenset(
    "is the a an it this that with for and of vs in on to by as at or".split()
)

_SCORE_PATTERNS = (
    re.compile(r"\d+(?:\.\d+)?\s+out of\s+\d+", re.IGNORECASE),
    re.compile(r"\b\d+(?:\.\d+)?%"),
    re.compile(r"\bscores?\b[^0-9\n]{0,20}\d", re.IGNORECASE),
)


def _canonical_model_name(match: str) -> str:
    """Collapse whitespace and normalise "GPT - 6.2 Astra" to "GPT-6.2 Astra"."""
    name = re.sub(r"\s+", " ", match).strip()
    name = re.sub(r"\s*[\-–—]\s*", "-", name)
    return name


def _model_tokens(name: str) -> list[str]:
    """Lowercased tokens of a model name, minus filler words.

    For a sub-family name the vendor word is not distinctive: the
    user asking about "Opus 5.5" has named "Claude Opus 5.5", so the
    leading family token ("claude") is dropped and only the
    sub-family + version ground it. ("GPT-6.2 Astra" keeps all three
    tokens — family, version, codename — so an invented codename
    still fails grounding.)
    """
    tokens = re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", name.lower())
    tokens = [t for t in tokens if t not in _CODENAME_STOPWORDS]
    if (
        len(tokens) >= 3
        and tokens[0] in {f.lower() for f in _MODEL_FAMILIES}
        and tokens[1] in {"opus", "sonnet", "haiku"}
    ):
        tokens = tokens[1:]
    return tokens


def _strip_model_name(unit: str, name: str) -> str:
    """Remove the model name itself from a unit, so the version
    number ("5.5" in "Claude Opus 5.5") is not mistaken for a
    benchmark score when checking the rest of the sentence."""
    parts = re.findall(r"[A-Za-z0-9]+(?:\.[0-9]+)?", name)
    if not parts:
        return unit
    pattern = r"[\s\-–—]*".join(re.escape(p) for p in parts)
    return re.sub(pattern, "", unit, flags=re.IGNORECASE)


def _grounding_tokens(sources: list[dict[str, Any]], query: str = "") -> set[str]:
    """Every word/number token in the grounding text: the retrieved
    sources (title + snippet + URL) plus the user's query."""
    corpus = " ".join(
        [query]
        + [
            str(s.get("title", "")) + " " + str(s.get("snippet", "")) + " " + str(s.get("url", ""))
            for s in (sources or [])
        ]
    )
    return set(re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", corpus.lower()))


def _split_units(answer: str) -> list[str]:
    """Split an answer into checkable units: one sentence, or one
    Markdown table row (table rows have no sentence-ending punctuation,
    so they must not be glued to the next row)."""
    units: list[str] = []
    for line in (answer or "").split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("|"):
            units.append(stripped)
            continue
        for sent in re.split(r"(?<=[.!?])\s+", stripped):
            if sent.strip():
                units.append(sent.strip())
    return units


def _table_blocks(lines: list[str]) -> list[list[str]]:
    """Runs of consecutive Markdown table rows, for block-level checks
    (a comparison table's header names the model, its rows carry the
    scores — neither half alone tells the whole story)."""
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.strip().startswith("|"):
            current.append(line.strip())
        else:
            if current:
                blocks.append(current)
                current = []
    if current:
        blocks.append(current)
    return blocks


def _unit_has_score(unit: str, mentions_model: bool = False) -> bool:
    """True when a unit states a benchmark-style score."""
    low = unit.lower()
    for rx in _SCORE_PATTERNS:
        if rx.search(unit):
            return True
    # A bare decimal next to a model name in a comparison row is a
    # score ("| Overall LLM-Stats score | 58.0 | 57.8 |"); a bare
    # decimal anywhere else is just a number.
    if mentions_model and re.search(r"\b\d+\.\d+\b", unit):
        return True
    if "benchmark" in low and re.search(r"\b\d+\b", unit):
        return True
    return False


def detect_unverified_model_claims(
    answer: str,
    sources: list[dict[str, Any]],
    query: str = "",
) -> list[dict[str, Any]]:
    """Find model names / specs in ``answer`` that nothing grounds.

    Each claim is {"model": str, "unit": str, "has_score": bool,
    "reason": str}. Returns [] when there is nothing to ground
    against (no sources and no query) — the guard cannot check then
    and stays silent rather than blocking legitimate answers.
    """
    if not answer or not answer.strip():
        return []
    if not sources and not query.strip():
        return []
    grounded = _grounding_tokens(sources, query)
    units = _split_units(answer)
    lines = [ln.strip() for ln in answer.split("\n") if ln.strip()]
    blocks = _table_blocks(lines)

    # Candidate names, in order of appearance, deduped by canonical name.
    candidates: dict[str, str] = {}
    for unit in units:
        for m in _MODEL_FAMILY_RE.finditer(unit):
            name = _canonical_model_name(m.group(0))
            candidates.setdefault(name, unit)
        # Generic Name + version + Codename only inside a comparison
        # context — the unit itself, or the table block it belongs to.
        context = unit.lower()
        for block in blocks:
            if unit in block:
                context += " " + " ".join(block).lower()
        if any(cue in context for cue in _MODEL_CONTEXT_CUES):
            for m in _MODEL_CODENAME_RE.finditer(unit):
                name = _canonical_model_name(m.group(0))
                candidates.setdefault(name, unit)

    claims: list[dict[str, Any]] = []
    for name, first_unit in candidates.items():
        tokens = _model_tokens(name)
        if tokens and all(t in grounded for t in tokens):
            continue  # every part of the name is in the sources/query
        # Score? Any unit naming this model that carries a score, or
        # any comparison-table block that names it and carries one.
        has_score = False
        for unit in units:
            if tokens and all(t in unit.lower() for t in tokens):
                # Score the sentence without the model name itself:
                # its own version number must not read as a score.
                if _unit_has_score(_strip_model_name(unit, name), mentions_model=True):
                    has_score = True
                    break
        if not has_score:
            for block in blocks:
                block_text = " ".join(block)
                if all(t in block_text.lower() for t in tokens) and any(
                    _unit_has_score(row, mentions_model=True) for row in block
                ):
                    has_score = True
                    break
        claims.append(
            {
                "model": name,
                "unit": first_unit,
                "has_score": has_score,
                "reason": (
                    f"Model '{name}' does not appear in the retrieved sources"
                    + (" or the question" if query.strip() else "")
                    + (" and is stated with a benchmark score" if has_score else "")
                    + " — it may be invented."
                ),
            }
        )
    return claims


def sanitize_unverified_model_claims(
    answer: str,
    sources: list[dict[str, Any]],
    query: str = "",
) -> tuple[str, list[dict[str, Any]]]:
    """Strip sentences/table blocks that state an unverified model
    claim, and say so honestly. Returns (cleaned_answer, claims).

    A comparison table whose header names an unverified model is
    dropped whole — its rows carry that model's invented scores even
    though the rows never name it. When nothing is unverified the
    answer is returned unchanged.
    """
    claims = detect_unverified_model_claims(answer, sources, query=query)
    if not claims:
        return answer, []
    token_sets = [_model_tokens(c["model"]) for c in claims]

    def _mentions_unverified(text: str) -> bool:
        low = text.lower()
        return any(
            tokens and all(t in low for t in tokens) for tokens in token_sets
        )

    kept_lines: list[str] = []
    lines = answer.split("\n")
    i = 0
    removed = False
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("|"):
            # Whole table block goes if any of its rows names an
            # unverified model (usually the header row does).
            block = [line]
            j = i + 1
            while j < len(lines) and lines[j].strip().startswith("|"):
                block.append(lines[j])
                j += 1
            if any(_mentions_unverified(row) for row in block):
                removed = True
                i = j
                continue
            kept_lines.extend(block)
            i = j
            continue
        if _mentions_unverified(line):
            # Drop only the offending sentence(s), not the whole line.
            kept = [
                s
                for s in re.split(r"(?<=[.!?])\s+", line)
                if s.strip() and not _mentions_unverified(s)
            ]
            if kept:
                kept_lines.append(" ".join(kept))
            removed = True
            i += 1
            continue
        kept_lines.append(line)
        i += 1

    cleaned = "\n".join(kept_lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if removed:
        cleaned += (
            "\n\n> Note: I removed a model comparison I couldn't verify — "
            "the model name or score wasn't in the sources I retrieved. "
            "Share a source that names the model and I'll compare it properly."
        )
    return cleaned, claims


def _appropriate_length(query: str, answer: str) -> bool:
    """Check if answer length matches query complexity."""
    query_words = len(query.split())
    answer_words = len(answer.split())
    # Simple question (<=5 words) should get concise answer
    if query_words <= 5 and answer_words > 500:
        return False
    # Very long query probably needs detailed answer
    if query_words >= 20 and answer_words < 30:
        return False
    return True


def validate_answer(
    query: str,
    answer: str,
    sources: list[dict[str, Any]],
    thinking: str = "",
    model_used: str = "",
) -> dict[str, Any]:
    """Cross-check answer quality and return validation report.

    Returns:
        {
            "valid": bool,
            "confidence": "low" | "medium" | "high",
            "relevancy_score": float,
            "source_coverage": float,
            "hallucination_flags": list[str],
            "unverified_model_claims": list[dict] (model names/specs
                with no grounding in the retrieved sources — see
                detect_unverified_model_claims; any entry makes the
                answer invalid and asks for a grounded rewrite),
            "needs_grounded_rewrite": bool,
            "length_ok": bool,
            "diagnostics": {
                "model": str,
                "source_count": int,
                "thinking_present": bool,
            }
        }
    """
    relevancy = _is_answer_relevant(query, answer)
    coverage = _source_coverage(answer, sources)
    hallucination_flags = _detect_hallucination_markers(answer)
    length_ok = _appropriate_length(query, answer)

    # Invented-model guard (regression: "GPT-6.2 Astra" with fake
    # benchmark scores in a "You vs Opus 5.5" comparison). A model
    # name/spec the retrieved sources never mention is not a vague
    # "verify this" flag — it fails validation outright and asks for a
    # grounded rewrite.
    unverified_models = detect_unverified_model_claims(answer, sources, query=query)
    for claim in unverified_models:
        hallucination_flags.append(
            f"Unverified model claim: '{claim['model']}' — not in the retrieved sources"
            + (" (stated with a benchmark score)" if claim["has_score"] else "")
        )

    # Confidence calibration
    if relevancy >= 0.5 and coverage >= 0.4 and not hallucination_flags:
        confidence = "high"
    elif relevancy >= 0.3 and (coverage >= 0.2 or not sources):
        confidence = "medium"
    else:
        confidence = "low"

    # Override: if plenty of sources and good relevancy, always high
    if len(sources) >= 4 and relevancy >= 0.4:
        confidence = "high"

    valid = relevancy >= 0.2 and (not hallucination_flags or coverage >= 0.3)
    if unverified_models:
        # An invented model is never a pass, however well the rest of
        # the answer covers the sources.
        valid = False
        confidence = "low"

    return {
        "valid": valid,
        "confidence": confidence,
        "relevancy_score": round(relevancy, 3),
        "source_coverage": round(coverage, 3),
        "hallucination_flags": hallucination_flags,
        "unverified_model_claims": unverified_models,
        "needs_grounded_rewrite": bool(unverified_models),
        "length_ok": length_ok,
        "diagnostics": {
            "model": model_used,
            "source_count": len(sources),
            "thinking_present": bool(thinking),
        },
    }


def extract_suggestions(answer: str, query: str = "") -> list[str]:
    """Extract follow-up suggestions from the answer text.

    Looks for patterns like:
    - **You might also want to know:**
    - numbered or bullet list items after that heading

    The raw list comes from the model, so every item is relevance-checked
    against the question + answer body before it is returned (see
    filter_suggestions): a suggestion that only shares a bare word with
    the question — e.g. "Ergo stool" / "Ergo hair brush" when the
    conversation is about Amazon Ergo the AI model — is dropped.
    """
    suggestions: list[str] = []
    lines = answer.split("\n")
    in_section = False

    for line in lines:
        if re.search(
            r"want to explore|follow.?up|dig deeper|learn more|also want to know|might also|you might want",
            line,
            re.IGNORECASE,
        ):
            in_section = True
            continue
        if in_section:
            match = re.match(r"^(?:\d+\.|[-*])\s*\**(.+?)\**\s*$", line.strip())
            if match:
                text = match.group(1).replace("**", "").strip()
                # Remove trailing question marks duplicated
                text = text.rstrip("?") + "?"
                if len(text) > 5:
                    suggestions.append(text)
            elif line.strip() == "" and suggestions:
                break

    return filter_suggestions(suggestions, query, answer)[:3]


# Words too generic to prove a suggestion is on-topic. A suggestion must
# share a real topical word (not just "what"/"best"/"how") with the
# question or the answer body.
_SUGGESTION_STOPWORDS = frozenset(
    "what how why when where which who whom whose does doing done is are was were "
    "be been being the a an and or but for with from about into over after before "
    "between through during under per via can could should would will shall may "
    "might must not you your our their his her its this that these those there "
    "here than then also more most best works work use used using get make show "
    "tell give explain compare compared versus vs".split()
)

_SUGGESTION_HEADING_RE = re.compile(
    r"want to explore|follow.?up|dig deeper|learn more|also want to know|might also|you might want",
    re.IGNORECASE,
)


def _content_words(text: str) -> set[str]:
    """Lowercased words (>=3 chars) minus generic stopwords."""
    return {
        w
        for w in re.findall(r"[a-z0-9]{3,}", text.lower())
        if w not in _SUGGESTION_STOPWORDS
    }


def _answer_body(answer: str) -> str:
    """The answer text before any follow-up-suggestions section."""
    for i, line in enumerate(answer.split("\n")):
        if _SUGGESTION_HEADING_RE.search(line):
            return "\n".join(answer.split("\n")[:i])
    return answer


def _suggestion_is_relevant(suggestion: str, query: str, answer_body: str) -> bool:
    """True if a follow-up stays on the question/answer's topic.

    A suggestion passes when ANY of these hold:
    (a) it names the question's full multi-word subject
        ("Amazon Ergo" — not just the bare word "Ergo");
    (b) it shares >= 2 topical words with the question + answer body;
    (c) it shares >= 1 topical word with the answer body that is not
        in the question (a body-specific term like "coding").

    Sharing only one bare word from the question fails all three, which
    is exactly the "Ergo stool / Ergo hair brush" drift: those share
    only "ergo" with a conversation about Amazon Ergo the AI model.
    """
    sugg_words = _content_words(suggestion)
    if not sugg_words:
        return False
    query_words = _content_words(query)
    body_words = _content_words(answer_body)
    # (a) full multi-word subject of the question, in order
    query_phrase_words = [
        w for w in re.findall(r"[a-z0-9]{3,}", query.lower())
        if w not in _SUGGESTION_STOPWORDS
    ]
    if len(query_phrase_words) >= 2:
        phrase = " ".join(query_phrase_words)
        if phrase in suggestion.lower():
            return True
    # (b) >= 2 topical words shared with question + answer body
    if len(sugg_words & (query_words | body_words)) >= 2:
        return True
    # (c) >= 1 body-specific topical word (not in the question). Only
    # meaningful when a question was given: with no question at all,
    # every body word would count as "body-specific" and a single shared
    # word like the bare "ergo" would pass — exactly the drift this
    # filter exists to stop — so (c) needs a question to define "not in
    # it". (A question whose only content word is short, e.g. "AI", still
    # counts as given: its content-word set is just empty.)
    if query.strip() and sugg_words & (body_words - query_words):
        return True
    return False


def filter_suggestions(suggestions: list[str], query: str, answer: str) -> list[str]:
    """Drop follow-up suggestions that drifted off the actual topic.

    `answer` is the full answer text (the suggestions section itself is
    excluded from the grounding body). Returns the survivors in order.
    """
    body = _answer_body(answer)
    return [s for s in suggestions if _suggestion_is_relevant(s, query, body)]


def trim_answer_suggestions(answer: str) -> str:
    """Remove the 'You might also want to know' section from the answer body.

    We extract suggestions separately and send them as structured data,
    so they don't need to appear in the markdown text."""
    lines = answer.split("\n")
    cut_idx = len(lines)

    for i, line in enumerate(lines):
        if re.search(
            r"\*?\*?you might also want to know\*?\*?|"
            r"\*?\*?you might want to know\*?\*?|"
            r"\*?\*?follow.?up suggestions?\*?\*?",
            line,
            re.IGNORECASE,
        ):
            cut_idx = i
            break

    trimmed = "\n".join(lines[:cut_idx]).rstrip()
    return trimmed if trimmed else answer
