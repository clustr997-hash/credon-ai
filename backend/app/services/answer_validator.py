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


_FALSE_IDENTITY_RE = re.compile(
    r"(?i)\b(?:gpt|deepseek)[\s-]*(?:derived|based|powered)|"
    r"built on (?:gpt|deepseek)|powered by (?:gpt|deepseek)|"
    r"derived from (?:gpt|deepseek)"
)


def _strip_false_identity_claims(answer: str) -> tuple[str, bool]:
    """Strip sentences that falsely describe Credon as GPT/DeepSeek-
    derived. Credon is its own AI; Groq/DeepSeek are only temporary
    compute engines (round-4 live test: the model called itself a
    'GPT-derived engine from DeepSeek'). Returns (cleaned, removed)."""
    removed = False
    kept: list[str] = []
    for line in answer.split("\n"):
        if line.strip().startswith("|"):
            # Table cell: drop only the offending sentence fragment.
            cells = line.split("|")
            new_cells = []
            for cell in cells:
                if _FALSE_IDENTITY_RE.search(cell):
                    removed = True
                    cell = _FALSE_IDENTITY_RE.sub("", cell).strip()
                new_cells.append(cell)
            kept.append("|".join(new_cells))
            continue
        sentences = re.split(r"(?<=[.!?])\s+", line)
        kept_sentences = [s for s in sentences if s.strip() and not _FALSE_IDENTITY_RE.search(s)]
        if len(kept_sentences) != len([s for s in sentences if s.strip()]):
            removed = True
        if kept_sentences:
            kept.append(" ".join(kept_sentences))
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return cleaned, removed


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
    answer, identity_removed = _strip_false_identity_claims(answer)
    claims = detect_unverified_model_claims(answer, sources, query=query)
    if not claims:
        if identity_removed:
            answer += (
                "\n\n> Note: I removed a false claim about what Credon is "
                "built on — Credon is its own AI."
            )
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


# ── Filler stripping + ungrounded specific claims (round 4, Track 2) ──
#
# Two small, honest shape gates. Neither judges quality and neither
# invents anything:
#   * strip_filler removes vacuous openers/closers the model emits
#     ("As an AI language model…", "I hope this helps!") — sentences
#     that carry no information. It is deterministic, only touches a
#     leading/trailing sentence, and returns the answer unchanged when
#     nothing matches.
#   * detect_ungrounded_specific_claims flags prices, benchmark scores
#     and release dates stated with NO sources attached. With sources
#     it stays silent (the sources are the grounding); without sources
#     a specific number is an unverified claim, not knowledge.
# What is deliberately NOT here: a "quality score". A numeric score
# that always says 9/10 would be slop with a badge on it, so there
# is none — the gates either remove vacuous text or flag a concrete,
# checkable problem.

# Leading sentences that are pure filler: the whole sentence goes.
# Anchored at the start of the answer (after an optional single
# heading + blank lines — a filler opener under a title is still a
# filler opener). Each pattern consumes exactly one sentence.
_FILLER_OPENER_RES = (
    re.compile(r"as an ai language model\b[^.!?\n]*[.!?]", re.IGNORECASE),
    re.compile(r"as a language model\b[^.!?\n]*[.!?]", re.IGNORECASE),
    re.compile(r"in today'?s (?:fast-paced world|digital age|world)\b[^.!?\n]*[.!?]", re.IGNORECASE),
    re.compile(r"in this (?:article|blog post|post)\b[^.!?\n]*[.!?]", re.IGNORECASE),
)

# Trailing sentences that add nothing: the whole sentence goes. A
# plain "In conclusion, …" is NOT in this list — it can be real
# structure (the Research Paper style asks for a Conclusion); only
# the vacuous "in conclusion, it is important to note that…" is.
_FILLER_CLOSER_RES = (
    re.compile(r"in conclusion,?\s+it is important to note that\b[^.!?\n]*[.!?]\s*$", re.IGNORECASE),
    re.compile(r"i hope this helps( you)?!?\s*$", re.IGNORECASE),
    re.compile(r"hope this helps!?\s*$", re.IGNORECASE),
    re.compile(r"let me know if you have any( more)? questions?!?\s*$", re.IGNORECASE),
    re.compile(r"feel free to ask( if you have any( more)? questions?)?!?\s*$", re.IGNORECASE),
    re.compile(
        r"if you have any( more)? questions,?\s+(?:feel free to|don't hesitate to|do not hesitate to)\s+"
        r"(?:ask|reach out)[^.!?\n]*[.!?]\s*$",
        re.IGNORECASE,
    ),
)

# Prefixes that pad a sentence without adding meaning: only the
# prefix goes, the content after it stays (and is re-capitalised).
# "It is important to note that the fee is ₹500." -> "The fee is ₹500."
_FILLER_PREFIX_RE = re.compile(
    r"^(?:it is important to note that|it's important to note that|"
    r"it should be noted that|please note that)\s+",
    re.IGNORECASE,
)

_ATX_HEADING_LINE_RE = re.compile(r"^#{1,6}\s+\S.*$")


def _split_leading_heading(text: str) -> tuple[str, str]:
    """Split off a leading heading block (blank lines + one ATX heading
    + blank lines) so a filler opener sitting under a title is still
    found. Returns (prefix, body)."""
    lines = text.split("\n")
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and _ATX_HEADING_LINE_RE.match(lines[i].strip()):
        i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1
    # Join keeps the trailing newline of the last prefix line, so the
    # blank line between heading and body survives the round trip.
    return ("\n".join(lines[:i]) + "\n") if i else "", "\n".join(lines[i:])


def strip_filler(answer: str) -> str:
    """Remove vacuous filler openers/closers from an answer.

    Only a leading sentence (after an optional heading) or a trailing
    sentence is ever removed, and only when it matches a known-vacuous
    pattern in full; a "please note that" prefix is cut while keeping
    the sentence's content. Code-fenced answers are left alone, and
    stripping never empties the answer — if the whole answer is one
    filler sentence, it is kept. Returns the answer unchanged,
    byte for byte, when nothing matches.
    """
    if not answer or not answer.strip():
        return answer
    # A code-first answer has no prose opener/closer to strip.
    if answer.lstrip().startswith("```"):
        return answer
    # Never strip a closer from inside an unclosed code fence: the
    # "last sentence" there is code, not prose.
    fence_open = answer.count("```") % 2 == 1

    prefix, body = _split_leading_heading(answer)
    text = body
    changed = False

    # Leading filler sentences (a model can stack two).
    for _ in range(2):
        stripped = text.lstrip()
        leading_ws = text[: len(text) - len(stripped)]
        for rx in _FILLER_OPENER_RES:
            m = rx.match(stripped)
            if m and stripped[m.end() :].strip():
                text = leading_ws + stripped[m.end() :].lstrip()
                changed = True
                break
        else:
            break

    # Vacuous prefix on the (new) first sentence — content stays.
    m = _FILLER_PREFIX_RE.match(text.lstrip())
    if m:
        rest = text.lstrip()[m.end() :]
        if rest.strip():
            text = rest[:1].upper() + rest[1:]
            changed = True

    # Trailing filler sentences.
    if not fence_open:
        # A trailing "> Note:" blockquote (e.g. the sanitizer's
        # removal note) is transparent: a filler closer sitting just
        # before it is still the answer's last real sentence.
        note_tail = ""
        m_note = re.search(r"\n\n(> Note:.*)$", text, re.DOTALL)
        if m_note:
            note_tail = "\n\n" + m_note.group(1)
            text = text[: m_note.start()]
        for _ in range(2):
            for rx in _FILLER_CLOSER_RES:
                m = rx.search(text)
                if m and text[: m.start()].strip():
                    text = text[: m.start()].rstrip()
                    changed = True
                    break
            else:
                break
        if note_tail:
            text = text.rstrip() + note_tail

    if not changed:
        return answer
    out = (prefix + text).strip()
    return out if out else answer


# ── Humanizer (Credon trim of blader/humanizer, MIT) ─────────────
#
# The upstream skill (github.com/blader/humanizer) rewrites AI-written
# text to sound human, built on Wikipedia's "Signs of AI writing" — 26
# named patterns. This is a trimmed, deterministic Credon version of
# it: the patterns with a safe, mechanical rewrite live here as
# regexes; the ones that need judgement (forced triads, dash rhythm,
# shallow -ing clauses, re-explaining the reader) live only in the
# humanizer skill package (backend/app/skills/humanizer/SKILL.md),
# where the model applies them with the full text in view.
#
# It is explicitly NOT a detector-evader: it rewrites stock AI
# phrasing, never changes a claim, and detectors still flag most of
# its output. It COMPLEMENTS the round-4 gates (detect_slop_phrasing
# reports, strip_filler cuts vacuous openers/closers) — detect, then
# rewrite — and never replaces them.
#
# Safety rules, in order:
#   * Fenced code blocks, tables, blockquotes, maths and quoted text
#     are never touched: they are split out / masked before any
#     rewrite runs and restored byte for byte afterwards.
#   * Every rewrite is a rephrase of stock phrasing only. No claim is
#     added, removed or renumbered; a sentence is only dropped when it
#     is a vacuous closer, a run-up, or a disclaimer that carries no
#     information of its own.
#   * Idempotent: every rewrite's output matches none of its own
#     patterns, so a second run changes nothing.
#   * No-op on clean text: when nothing matches, the input is
#     returned unchanged, byte for byte.

_MASK_PLACEHOLDER = "\ue000{idx}\ue001"

# Spans masked out of prose before any rewrite runs: inline code,
# LaTeX maths (a "$5 and $10" range is masked too — it is restored
# byte for byte, so the worst case is a price the humanizer skips),
# and double-quoted spans (quoted text is never rephrased).
_MASK_RES = (
    re.compile(r"`[^`\n]+`"),
    re.compile(r"\$\$[^$\n]+\$\$"),
    re.compile(r"\$[^$\n]{1,80}\$"),
    re.compile(r'"[^"\n]{1,200}"'),
)


def _mask_spans(text: str) -> tuple[str, list[str]]:
    spans: list[str] = []

    def _repl(m: re.Match[str]) -> str:
        spans.append(m.group(0))
        return _MASK_PLACEHOLDER.format(idx=len(spans) - 1)

    for rx in _MASK_RES:
        text = rx.sub(_repl, text)
    return text, spans


def _unmask_spans(text: str, spans: list[str]) -> str:
    for i, span in enumerate(spans):
        text = text.replace(_MASK_PLACEHOLDER.format(idx=i), span)
    return text


def _prefix_re(prefix: str) -> re.Pattern[str]:
    """A sentence-leading stock phrase. Group 1 is the sentence
    boundary, group 2 the first lowercase letter of what follows —
    so _drop_sentence_prefix can re-capitalise it. Every group inside
    `prefix` itself must be non-capturing."""
    return re.compile(r"(^|[.!?]\s+)(?:" + prefix + r")([a-z])", re.IGNORECASE)


def _drop_sentence_prefix(text: str, prefix_re: re.Pattern[str]) -> str:
    """Drop a stock phrase that opens a sentence, re-capitalising the
    word that follows it. Only fires at a sentence start — a
    mid-sentence "at its core" stays put, because cutting it there
    would break the sentence."""
    return prefix_re.sub(lambda m: m.group(1) + m.group(2).upper(), text)


def _swap_case(m: re.Match[str], replacement: str) -> str:
    """Apply a word swap, keeping the original's capitalisation."""
    text = m.expand(replacement)
    if m.group(0)[:1].isupper():
        return text[:1].upper() + text[1:]
    return text


# Pattern 1 — "not X but Y": state the point directly.
_NOT_JUST_RE = re.compile(
    r"\b(?:it'?s|it is|this is|that is) not just ([^,;.!?]+?),?\s+"
    r"(?:it'?s|it is|this is|that is)\s+",
    re.IGNORECASE,
)
_DOESNT_MEAN_RE = re.compile(
    r"\bthis (?:doesn'?t|does not) mean [^.!?]+[.!?]\s+(?=[Ii]t means )",
    re.IGNORECASE,
)
# Pattern 5 — arguing with no one.
_ISNT_ABOUT_SENTENCE_RE = re.compile(
    r"\b[Tt]his (?:isn'?t|is not) (?:mainly |just )?about [^.!?]+[.!?]\s+"
    r"(?=[Ii]t'?s about )",
)
_ISNT_ABOUT_COMMA_RE = re.compile(
    r"\b[Tt]his (?:isn'?t|is not) (?:mainly |just )?about [^,;.!?]+,?\s+"
    r"(?:it'?s|it is) about\s+",
    re.IGNORECASE,
)
_TEMPTING_APPROACH_RE = re.compile(
    r"\b[Aa] tempting (?:approach|option|idea) would be [^.!?]+[.!?]\s*",
)
_NOT_SAYING_RE = _prefix_re(r"i'?m not saying [^,;]+,?\s+but\s+")

# Pattern 2 — one-line closers, at the end of a paragraph. Only the
# vacuous ones: a closer that states a real fact is not in this list.
_CLOSER_RES = (
    re.compile(r"\blet that sink in[.!]?\s*$", re.IGNORECASE),
    re.compile(r"\bthat'?s the real (?:win|takeaway|point)[.!]?\s*$", re.IGNORECASE),
    re.compile(r"\bthat says it all[.!]?\s*$", re.IGNORECASE),
    re.compile(r"\bthis shows the importance of [^.!?]+[.!]?\s*$", re.IGNORECASE),
    re.compile(r"\bhappy to help[.!]?\s*$", re.IGNORECASE),
)

# Pattern 4 — a staged run-up as the leading sentence. Each pattern
# consumes the run-up sentence only when a real sentence follows it.
_RUNUP_SENTENCE_RES = (
    re.compile(
        r"^(?:let'?s dive in|let'?s jump in|let'?s get started)[.!]?\s+",
        re.IGNORECASE,
    ),
    re.compile(r"^let'?s dive into [^.!?]+[.!?]\s+", re.IGNORECASE),
    re.compile(r"^here'?s the thing[.:]?\s+", re.IGNORECASE),
    re.compile(r"^honestly\?\s+", re.IGNORECASE),
)

# Pattern 22 — chatbot residue at the edges.
_GREAT_QUESTION_RE = re.compile(
    r"^(?:great|excellent|good) question![.!]?\s+", re.IGNORECASE
)

# Sentence-leading stock prefixes, in the order they must run: "at its
# core, what really matters is…" needs the "at its core" cut first, and
# "while details are limited…, it appears that…" needs the disclaimer
# cut before the hedge. The comma is required in the disclaimer forms
# so a real qualifier ("based on the information in the report") is
# never eaten. "It appears" needs "that" — a bare "It appears on the
# screen" is a real sentence, not a hedge.
_SENTENCE_PREFIX_RES = (
    # Pattern 3 — sayings that sound deep.
    _prefix_re(r"at its core,?\s+"),
    _prefix_re(r"what (?:really )?matters is\s+"),
    _prefix_re(r"at the end of the day,?\s+"),
    _prefix_re(r"when all is said and done,?\s+"),
    # Pattern 4 — staged run-up ("the hard part is…").
    _prefix_re(r"(?:the hard part|the tricky part) is\s+"),
    # Pattern 13 — inflated significance ("Despite challenges, …").
    _prefix_re(r"despite (?:the )?challenges,?\s+"),
    # Pattern 17 — borrowed authority.
    _prefix_re(r"experts (?:believe|say|agree|claim) that\s+"),
    _prefix_re(r"studies show that\s+"),
    # Pattern 23 — knowledge-limit disclaimers and hedged guesses.
    _prefix_re(r"while details are limited[^,]*,\s+"),
    _prefix_re(
        r"based on (?:the )?(?:available )?(?:information|data|sources)"
        r"[^,]{0,40},\s+"
    ),
    _prefix_re(r"it appears that\s+"),
    # Pattern 26 — re-explaining what the reader knows.
    _prefix_re(r"to answer your question(?: about [^,]{1,40})?,\s+"),
    _prefix_re(r"as requested,?\s+"),
    # Pattern 22 — chatbot residue ("Sure! …").
    _prefix_re(r"sure!?\s+"),
)

# Pattern 9 — stacked qualifiers: two hedges in a row keep the first.
_STACKED_MODAL_RE = re.compile(
    r"\b((?:could|might|may|would)\s+)"
    r"(potentially|possibly|perhaps|arguably)\s+"
    r"(?:potentially|possibly|perhaps|arguably)\b",
    re.IGNORECASE,
)
_STACKED_HEDGE_RE = re.compile(
    r"\b(potentially|possibly|perhaps|arguably)\s+"
    r"(?:potentially|possibly|perhaps|arguably)\b",
    re.IGNORECASE,
)

# Patterns 12, 16, 18 — overused AI words, sales language, and
# avoiding "is / are / has". Longest first, so "delve into" wins over
# "delve" and "a plethora of" over "plethora". Every swap is a plain
# word for a stock phrase; "boasts" and "features" only swap when an
# article follows, so "he boasts about…" and the noun "features"
# are never touched.
_WORD_SWAPS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), replacement)
    for pattern, replacement in (
        (r"\bdelve into\b", "look into"),
        (r"\bdelve\b", "explore"),
        (r"\bdiving into\b", "looking at"),
        (r"\bdive into\b", "look at"),
        (r"\bshowcasing\b", "showing"),
        (r"\bin the realm of\b", "in"),
        (r"\ba testament to\b", "proof of"),
        (r"\btapestry of\b", "mix of"),
        (r"\bnestled (?:within|in)\b", "in"),
        (r"\bboasts\s+(a|an|the)\b", r"has \1"),
        (r"\bbustling\b", "busy"),
        (r"\bvibrant\b", "lively"),
        (r"\bembark on\b", "begin"),
        (r"\bseamless\b", "smooth"),
        (r"\bcutting-edge\b", "latest"),
        (r"\bgame-changer\b", "major change"),
        (r"\bgame changer\b", "major change"),
        (r"\bever-evolving\b", "changing"),
        (r"\ba myriad of\b", "many"),
        (r"\ba plethora of\b", "a lot of"),
        (r"\bplethora\b", "a lot"),
        (r"\bunlock the potential of\b", "make the most of"),
        (r"\bplays a (?:pivotal|crucial) role in\b", "is important to"),
        (r"\bplays a (?:pivotal|crucial) role\b", "matters"),
        (r"\bserves as\b", "is"),
        (r"\bfeatures\s+(a|an|the)\b", r"has \1"),
        (r"\bbreathtaking\b", "beautiful"),
        (r"\bhidden gem\b", "lesser-known spot"),
        (r"\bmust-see\b", "worth seeing"),
    )
)

# Pattern 13 — inflated significance.
_PIVOTAL_CLAUSE_RE = re.compile(
    r",\s*marking a pivotal moment[^.!?,]*", re.IGNORECASE
)
_PIVOTAL_SENTENCE_RE = re.compile(
    r"\b[Tt]his marks a pivotal moment[.!?]\s*", re.IGNORECASE
)
_FUTURE_BRIGHT_RE = re.compile(
    r"\b[Tt]he future looks bright[.!?]\s*", re.IGNORECASE
)
_THRIVE_RE = re.compile(r"\bcontinues to thrive\b", re.IGNORECASE)

# Pattern 14 — vague connection or association.
_LEADERSHIP_RE = re.compile(
    r"\bassociated with the leadership of\s+", re.IGNORECASE
)
_CONNECTION_RE = re.compile(r"\bin connection with\b", re.IGNORECASE)

# Pattern 25 — writing about the document instead of its subject.
_TABLE_BELOW_RE = re.compile(
    r"\b[Tt]he (table|figure|section|list) below\b", re.IGNORECASE
)
_AS_BELOW_RE = re.compile(
    r"\bas (shown|described|discussed|mentioned) below\b", re.IGNORECASE
)

# Pattern 21 — curly quotation marks become straight ones.
_CURLY_QUOTES = str.maketrans(
    {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"}
)

# Pattern 19 — bold as decoration on a line-leading label:
# "**Performance:** …" becomes "Performance: …". A bold span that is
# not a label (no colon) is left alone.
_BOLD_LABEL_RE = re.compile(r"^(\s*)\*\*([^*]{1,80}?):\*\*\s+", re.MULTILINE)
_BOLD_LABEL_COLON_OUT_RE = re.compile(
    r"^(\s*)\*\*([^*]{1,80}?)\*\*:\s+", re.MULTILINE
)

# Pattern 20 — decorative headings: leading/trailing emoji and arrows.
_EMOJI_RUN_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\u2190-\u21FF\u2600-\u27BF\uFE0F]+"
)
_TITLE_WORD_RE = re.compile(r"[A-Z][a-z]+")

# Pattern 7 — repeated sentence openings. First words that repeat in
# ordinary prose (articles, "it", "this", "there") never merge; a run
# of 3+ sentences opening on the same other word does.
_REPEATED_OPENING_SKIP = {
    "the", "a", "an", "it", "this", "that", "there", "i", "we", "you",
    "he", "they", "and", "but", "so", "for", "in", "on", "at", "to",
    "of", "with", "by", "as", "is", "are", "was", "were",
}


def _first_word(sentence: str) -> str:
    m = re.match(r"[A-Za-z']+", sentence.strip())
    return m.group(0).lower() if m else ""


def _merge_run(run: list[str]) -> str:
    """Merge a run of sentences that all open on the same word:
    "She noted the cost. She noted the delay. She filed the report."
    becomes "She noted the cost, noted the delay, and filed the
    report." The repeated opener is dropped, never the content."""
    bodies: list[str] = []
    term = "."
    for idx, sentence in enumerate(run):
        body = sentence.strip()
        m_term = re.search(r"[.!?]$", body)
        if m_term:
            term = m_term.group(0)
            body = body[:-1]
        if idx:
            m_word = re.match(r"[A-Za-z']+\s+", body)
            if m_word:
                body = body[m_word.end() :]
            if body:
                body = body[:1].lower() + body[1:]
        bodies.append(body)
    merged = bodies[0]
    if len(bodies) == 2:
        merged += " and " + bodies[1]
    else:
        merged += ", " + ", ".join(bodies[1:-1]) + ", and " + bodies[-1]
    return merged + term


def _merge_repeated_openings(text: str) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) < 3:
        return text
    out: list[str] = []
    i = 0
    changed = False
    while i < len(sentences):
        first_word = _first_word(sentences[i])
        j = i + 1
        while j < len(sentences) and _first_word(sentences[j]) == first_word:
            j += 1
        if first_word and first_word not in _REPEATED_OPENING_SKIP and j - i >= 3:
            out.append(_merge_run(sentences[i:j]))
            changed = True
            i = j
        else:
            out.append(sentences[i])
            i += 1
    return " ".join(out) if changed else text


def _fix_heading_line(line: str) -> str:
    """Patterns 20/21 for headings: drop leading/trailing emoji and
    arrows, straighten curly quotes, and put an all-title-case heading
    into sentence case. Anything else — a heading that is already
    sentence case, or one carrying a proper noun or acronym — is left
    alone."""
    m = re.match(r"^(\s*#{1,6}\s+)(.*)$", line)
    if not m:
        return line
    lead, title = m.group(1), m.group(2)
    title = _EMOJI_RUN_RE.sub("", title).strip()
    title = title.translate(_CURLY_QUOTES)
    words = title.split()
    if len(words) >= 3 and all(_TITLE_WORD_RE.fullmatch(w) for w in words):
        title = words[0] + " " + " ".join(w.lower() for w in words[1:])
    return lead + title


def _humanize_paragraph(text: str, heading: str = "") -> str:
    """Apply the sentence-level rewrites to one paragraph. Spans are
    masked first (see _MASK_RES) and restored at the end, so no
    rewrite can ever reach inside code, maths or quoted text."""
    masked, spans = _mask_spans(text)
    out = masked

    # Pattern 2 — one-line closers at the end of the paragraph.
    for _ in range(2):
        for rx in _CLOSER_RES:
            m = rx.search(out)
            if m and out[: m.start()].strip():
                out = out[: m.start()].rstrip()
                break
        else:
            break

    # Pattern 22 — leading chatbot residue.
    m = _GREAT_QUESTION_RE.match(out)
    if m and out[m.end() :].strip():
        out = out[m.end() :]

    # Pattern 4 — staged run-up sentences at the start.
    for _ in range(2):
        for rx in _RUNUP_SENTENCE_RES:
            m = rx.match(out)
            if m and out[m.end() :].strip():
                out = out[m.end() :]
                break
        else:
            break

    # Pattern 24 — the first sentence just repeats the heading.
    if heading:
        echo_re = re.compile(
            r"^" + re.escape(heading.strip())
            + r"\s+(?:matters|is important|is key)[.!?]\s+",
            re.IGNORECASE,
        )
        m = echo_re.match(out)
        if m and out[m.end() :].strip():
            out = out[m.end() :]

    # Pattern 1 — "not X but Y" (state the point directly).
    out = _NOT_JUST_RE.sub(
        lambda m: ("It" if m.group(0)[0].isupper() else "it") + "'s ", out
    )
    out = _DOESNT_MEAN_RE.sub("", out)

    # Pattern 5 — arguing with no one.
    out = _ISNT_ABOUT_SENTENCE_RE.sub("", out)
    out = _ISNT_ABOUT_COMMA_RE.sub(
        lambda m: ("It" if m.group(0)[0].isupper() else "it") + "'s about ",
        out,
    )
    m = _TEMPTING_APPROACH_RE.search(out)
    if m and (out[: m.start()].strip() or out[m.end() :].strip()):
        out = out[: m.start()] + out[m.end() :]
    out = _drop_sentence_prefix(out, _NOT_SAYING_RE)

    # Sentence-leading stock prefixes (patterns 3, 4, 13, 17, 23, 26).
    for rx in _SENTENCE_PREFIX_RES:
        out = _drop_sentence_prefix(out, rx)

    # Pattern 7 — repeated sentence openings, merged.
    out = _merge_repeated_openings(out)

    # Pattern 9 — stacked qualifiers keep the first hedge only.
    out = _STACKED_MODAL_RE.sub(lambda m: m.group(1) + m.group(2), out)
    out = _STACKED_HEDGE_RE.sub(lambda m: m.group(1), out)

    # Patterns 12, 16, 18 — overused AI words, sales language,
    # and "serves as / features" for "is / has".
    for rx, replacement in _WORD_SWAPS:
        out = rx.sub(lambda m, r=replacement: _swap_case(m, r), out)

    # Pattern 13 — inflated significance.
    out = _PIVOTAL_CLAUSE_RE.sub("", out)
    for rx in (_PIVOTAL_SENTENCE_RE, _FUTURE_BRIGHT_RE):
        m = rx.search(out)
        if m and (out[: m.start()].strip() or out[m.end() :].strip()):
            out = out[: m.start()] + out[m.end() :]
    out = _THRIVE_RE.sub("continues", out)

    # Pattern 14 — vague connection or association.
    out = _LEADERSHIP_RE.sub("led by ", out)
    out = _CONNECTION_RE.sub("about", out)

    # Pattern 15 — shallow -ing phrases: model-only (see SKILL.md).
    # Pattern 25 — writing about the document, not its subject.
    out = _TABLE_BELOW_RE.sub(
        lambda m: _swap_case(m, "the " + m.group(1)), out
    )
    out = _AS_BELOW_RE.sub(lambda m: "as " + m.group(1), out)

    # Pattern 21 — curly quotation marks become straight ones.
    out = out.translate(_CURLY_QUOTES)

    # Pattern 19 — bold as decoration on a line-leading label.
    out = _BOLD_LABEL_RE.sub(r"\1\2: ", out)
    out = _BOLD_LABEL_COLON_OUT_RE.sub(r"\1\2: ", out)

    out = _unmask_spans(out, spans)
    return out.strip()


def _humanize_prose_block(block: str) -> str:
    """Humanize one fence-free chunk: headings get the heading fixes,
    table rows, blockquotes and indented code pass through untouched,
    and every other run of lines is one paragraph that gets the
    sentence rewrites."""
    lines = block.split("\n")
    out: list[str] = []
    para: list[str] = []
    heading = ""

    def _flush() -> None:
        nonlocal para
        if para:
            out.append(_humanize_paragraph("\n".join(para), heading=heading))
            para = []

    for line in lines:
        stripped = line.strip()
        if _ATX_HEADING_LINE_RE.match(stripped):
            _flush()
            fixed = _fix_heading_line(line)
            out.append(fixed)
            heading = re.sub(r"^#{1,6}\s+", "", fixed.strip())
        elif not stripped:
            _flush()
            out.append(line)
        elif (
            stripped.startswith("|")
            or stripped.startswith(">")
            or line.startswith("    ")
            or line.startswith("\t")
        ):
            _flush()
            out.append(line)
        else:
            para.append(line)
    _flush()
    return "\n".join(out)


def humanize_answer(answer: str) -> str:
    """Rewrite stock AI phrasing so an answer reads like a person
    wrote it — the 26-pattern Humanizer, trimmed to the rewrites that
    are safe to do mechanically (see the section header above).

    Fenced code blocks pass through untouched; inside the prose,
    tables, blockquotes, indented code, inline code, maths and quoted
    text are protected the same way. When nothing matches, the answer
    is returned unchanged, byte for byte. Running it twice changes
    nothing the second time.
    """
    if not answer or not answer.strip():
        return answer
    # Odd indices are the fenced blocks themselves (re.split with a
    # capturing group alternates prose / fence / prose …).
    parts = re.split(r"(```.*?```)", answer, flags=re.DOTALL)
    out: list[str] = []
    for i, part in enumerate(parts):
        if i % 2 == 1 or not part.strip():
            out.append(part)
            continue
        out.append(_humanize_prose_block(part))
    return "".join(out)


def _strip_code_spans(text: str) -> str:
    """Remove fenced code blocks and inline code / LaTeX spans so a
    number inside code or maths is never read as a factual claim."""
    out = re.sub(r"(?s)```.*?```", " ", text)
    out = re.sub(r"`[^`\n]+`", " ", out)
    # Paired $...$ is LaTeX maths ("$5$"), not a price: a real price
    # ("$5") has no closing $. A "$5-$10" range loses its first half
    # to this — accepted, documented limit.
    out = re.sub(r"\$[^$\n]{1,60}\$", " ", out)
    return out


# A price/amount stated as fact ("costs ₹499", "$999", "Rs 2,000").
_MONEY_RE = re.compile(
    r"(?:[₹$€£¥]\s?\d[\d,]*(?:\.\d+)?"
    r"|\bRs\.?\s?\d[\d,]*(?:\.\d+)?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:rupees|dollars|USD|INR|EUR)\b)",
    re.IGNORECASE,
)
# A benchmark-style score ("72.0 out of 100", "scores 58.0",
# "benchmark … 57.8"). Bare percentages are NOT here — the existing
# hallucination marker already flags those.
_SCORE_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:out of\s+\d+|/\s*100)\b"
    r"|\bbenchmark\b[^.!?\n]{0,50}?\b\d+(?:\.\d+)?\b",
    re.IGNORECASE,
)
# A release/founding date stated as fact ("launched in March 2025").
_RELEASE_RE = re.compile(
    r"\b(?:launched|released|founded|announced|published|introduced)\b"
    r"[^.!?\n]{0,60}?\b(?:January|February|March|April|May|June|July|"
    r"August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|"
    r"Jul|Aug|Sep|Oct|Nov|Dec|(?:19|20)\d{2})\b",
    re.IGNORECASE,
)


def detect_ungrounded_specific_claims(
    answer: str, sources: list[dict[str, Any]]
) -> list[str]:
    """Flag specific claims (prices, benchmark scores, release dates)
    made with no sources attached.

    Returns [] when sources exist — the sources are the grounding, and
    the per-claim model guard + hallucination markers cover the rest —
    and when the answer is code/math (numbers inside fences, inline
    code or LaTeX are not claims). Each flag names the matched claim
    so a human can check it; no flag is ever a verdict on its own,
    it only says "nothing here backs this number up".
    """
    if not answer or not answer.strip() or sources:
        return []
    prose = _strip_code_spans(answer)
    if not prose.strip():
        return []
    flags: list[str] = []
    seen: set[str] = set()

    def _add(kind: str, match: str) -> None:
        snippet = re.sub(r"\s+", " ", match).strip()
        if len(snippet) > 40:
            snippet = snippet[:37] + "…"
        key = (kind, snippet.lower())
        if key in seen:
            return
        seen.add(key)
        flags.append(
            f"States a {kind} ({snippet}) with no sources attached — "
            "verify before trusting it"
        )

    for m in _MONEY_RE.finditer(prose):
        _add("price/amount", m.group(0))
    for m in _SCORE_RE.finditer(prose):
        _add("benchmark score", m.group(0))
    for m in _RELEASE_RE.finditer(prose):
        _add("release date", m.group(0))
    return flags


# ── Slop phrasing (round 4, Track 2 — Taste / Impeccable) ───────
#
# Taste is specific, intentional and distinctive; slop is generic,
# templated and impressive-sounding. These phrases are the tells:
# near-always filler when they appear in an answer, almost never
# the most specific way to say the thing. The list is deliberately
# tight — ordinary formal words ("moreover", "crucial", "landscape")
# are NOT in it, so a flag means something.
#
# detect_slop_phrasing only REPORTS, in order of appearance, deduped,
# skipping code/math. It never edits text (cutting a word mid-sentence
# breaks grammar) and never affects valid/confidence: a cliché is a
# P3 polish finding, not a P0/P1 correctness failure. The matching
# prompt rule lives in generation_v2._system_prompt ("PLAIN COPY, NO
# AI CLICHÉS") — the detector is the check that the rule held.
_SLOP_PHRASES = (
    "delve into",
    "delve",
    "in the realm of",
    "a testament to",
    "plays a pivotal role",
    "plays a crucial role",
    "in today's digital age",
    "it is worth noting",
    "it's worth noting",
    "tapestry",
    "nestled",
    "boasts",
    "bustling",
    "vibrant",
    "embark on a journey",
    "embark",
    "seamless",
    "cutting-edge",
    "game-changer",
    "game changer",
    "ever-evolving",
    "a myriad of",
    "plethora",
    "dive into",
    "let's dive in",
    "diving into",
    "unlock the potential",
)


def detect_slop_phrasing(answer: str) -> list[str]:
    """Find generic AI-cliché phrases in an answer.

    Returns the matched phrases in order of first appearance,
    deduped. Code and maths are skipped (a variable named `tapestry`
    is not slop). When a short phrase sits inside a longer match
    ("delve" inside "delve into") only the longer one is reported.
    Returns [] for clean text. Informational only — see the P3 note
    in validate_answer.
    """
    if not answer or not answer.strip():
        return []
    prose = _strip_code_spans(answer)
    if not prose.strip():
        return []
    # Every match as (start, end, phrase), longest phrase first so a
    # longer match claims its span before a shorter one inside it.
    matches: list[tuple[int, int, str]] = []
    for phrase in sorted(_SLOP_PHRASES, key=len, reverse=True):
        pattern = re.compile(r"\b" + re.escape(phrase) + r"\b", re.IGNORECASE)
        for m in pattern.finditer(prose):
            matches.append((m.start(), m.end(), phrase.lower()))
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    found: list[str] = []
    claimed: list[tuple[int, int]] = []
    for start, end, phrase in matches:
        if any(s <= start and end <= e for s, e in claimed):
            continue  # inside an already-claimed longer match
        claimed.append((start, end))
        if phrase not in found:
            found.append(phrase)
    return found


def clean_final_answer(
    answer: str,
    sources: list[dict[str, Any]],
    query: str = "",
) -> tuple[str, list[dict[str, Any]]]:
    """One-call final polish for answers that bypass the chat paths.

    The agent's final answer (routes/agent.py) is composed straight
    from generate_agent_sync and never passes through the chat
    sanitizer, so it needs this: filler first (so a trailing "I hope
    this helps!" is still trailing when it is stripped — the
    sanitizer's note would otherwise land after it), then the
    humanizer rewrite (stock AI phrasing → plain words; a no-op on
    clean text), then strip unverified model claims, then headings
    left empty by either strip. Returns (cleaned_answer,
    removed_model_claims). Each step is a no-op when there is nothing
    to remove, so a clean answer passes through unchanged.
    """
    cleaned = strip_filler(answer)
    cleaned = humanize_answer(cleaned)
    cleaned, claims = sanitize_unverified_model_claims(cleaned, sources or [], query=query)
    cleaned = strip_empty_sections(cleaned)
    return cleaned, claims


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
            "slop_markers": list[str] (generic AI-cliché phrases found
                in the answer — see detect_slop_phrasing; informational
                only, never affects valid/confidence),
            "quality_findings": list[dict] (every finding ranked by
                severity, Impeccable-style: P0 invented model — blocks;
                P1 specific claim with no sources — blocks; P3 slop
                phrasing — polish only),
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

    # Specific numbers with no sources at all: a price, a benchmark
    # score or a release date stated as fact when nothing was
    # retrieved is unverified, not knowledge. With sources this stays
    # silent — the sources are the grounding.
    ungrounded_specific = detect_ungrounded_specific_claims(answer, sources)
    hallucination_flags.extend(ungrounded_specific)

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
    if ungrounded_specific:
        # Same stance for a specific number stated with nothing
        # backing it: never report it as confident.
        valid = False
        confidence = "low"

    # Slop phrasing (Taste / Impeccable): generic AI clichés. P3 —
    # polish only. They never change valid/confidence: a "delve" does
    # not make an answer wrong, it makes it generic, and a gate that
    # failed answers for style would teach the model to game the
    # wording instead of the facts.
    slop_markers = detect_slop_phrasing(answer)

    # Ranked findings, Impeccable-style: the caller fixes P0 first.
    # P0 invented model (blocks), P1 ungrounded specific claim
    # (blocks), P3 slop phrasing (polish). hallucination_flags is
    # kept unchanged for existing callers.
    quality_findings: list[dict[str, Any]] = [
        {
            "severity": "P0",
            "message": (
                f"Invented model '{claim['model']}' — not in the retrieved sources"
                + (" (stated with a benchmark score)" if claim["has_score"] else "")
            ),
        }
        for claim in unverified_models
    ] + [
        {"severity": "P1", "message": flag} for flag in ungrounded_specific
    ] + [
        {
            "severity": "P3",
            "message": (
                f"Slop phrasing: '{phrase}' — generic AI cliché; "
                "say it specifically or cut it"
            ),
        }
        for phrase in slop_markers
    ]

    return {
        "valid": valid,
        "confidence": confidence,
        "relevancy_score": round(relevancy, 3),
        "source_coverage": round(coverage, 3),
        "hallucination_flags": hallucination_flags,
        "unverified_model_claims": unverified_models,
        "needs_grounded_rewrite": bool(unverified_models),
        "length_ok": length_ok,
        "slop_markers": slop_markers,
        "quality_findings": quality_findings,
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


_CAPITALISED_PHRASE_RE = re.compile(r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})+)\b")


def _body_subject_phrases(body: str) -> list[str]:
    """Multi-word subjects the answer body itself names ("Amazon
    Ergo"): adjacent capitalised words, each a real content word.
    Sentence-initial "The Amazon" does not qualify — "the" is a
    stopword. A suggestion must name the whole phrase to claim it;
    one word of it ("Ergo") is the bare-word drift this filter
    exists to stop."""
    phrases: list[str] = []
    for m in _CAPITALISED_PHRASE_RE.finditer(body or ""):
        words = [w.lower() for w in m.group(1).split()]
        if any(w in _SUGGESTION_STOPWORDS for w in words):
            continue
        phrase = " ".join(words)
        if phrase not in phrases:
            phrases.append(phrase)
    return phrases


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
    (a2) it names a full multi-word subject the ANSWER BODY names
        (same phrase — this is what grounds a follow-up turn, where
        the question itself carries no subject);
    (b) it shares >= 2 topical words with the question + answer body
        (on a follow-up, where the question has < 2 content words,
        the two must both come from the answer body — the bare subject
        word plus one question word is not two);
    (c) it shares >= 1 topical word with the answer body that is not
        in the question (a body-specific term like "coding") — a bare
        word of a multi-word subject ("Ergo" without "Amazon") does
        not count on its own.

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
    # (a2) the same, for the subject the ANSWER BODY names. On a
    # follow-up turn ("What about its price?") the question carries no
    # subject at all — the subject lives in the previous answer
    # ("Amazon Ergo is an AI model..."), so a suggestion naming the
    # full body subject ("Amazon Ergo") passes here even though the
    # question cannot supply the phrase.
    body_phrases = _body_subject_phrases(answer_body)
    if any(phrase in suggestion.lower() for phrase in body_phrases):
        return True
    subject_words = {w for phrase in body_phrases for w in phrase.split()}
    # (b) >= 2 topical words shared with question + answer body — but
    # on a follow-up the question is (near-)empty, so the bare subject
    # word plus one question word ("Ergo" + "price") used to count as
    # two and let "Ergo stool price?" through. With fewer than 2
    # content words in the question, count shared words against the
    # BODY only: the suggestion must share two words with what was
    # actually said, not one word plus the question's own word.
    if len(query_words) < 2:
        if len(sugg_words & body_words) >= 2:
            return True
    elif len(sugg_words & (query_words | body_words)) >= 2:
        return True
    # (c) >= 1 body-specific topical word (not in the question). Only
    # meaningful when a question was given: with no question at all,
    # every body word would count as "body-specific" and a single shared
    # word like the bare "ergo" would pass — exactly the drift this
    # filter exists to stop — so (c) needs a question to define "not in
    # it". (A question whose only content word is short, e.g. "AI", still
    # counts as given: its content-word set is just empty.) A bare word
    # of a multi-word subject ("Ergo" without "Amazon") does not count
    # on its own — that is the same drift shape, and a suggestion
    # naming the full phrase already passed at (a2) above.
    if query.strip() and sugg_words & (body_words - query_words) - subject_words:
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


# ── Empty sections + truncated answers (round 4) ─────────────────
#
# Two shapes the model produces that read as broken on the phone:
# a heading with nothing under it ("## Key points" as the last line,
# or one heading straight after another), and an answer cut off
# mid-sentence when the stream's token-time budget fires.

_ATX_HEADING_RE = re.compile(r"^#{1,6}\s+\S")
_HR_ONLY_RE = re.compile(r"^(---|\*\*\*|___)\s*$")


def strip_empty_sections(answer: str) -> str:
    """Drop Markdown headings whose section has no content.

    A heading is empty when everything under it — up to the next
    heading or the end of the text — is blank (a lone horizontal rule
    does not count as content). Headings inside fenced code blocks
    are not headings and are left alone. When nothing is dropped the
    answer is returned unchanged, byte for byte.
    """
    if not answer or "#" not in answer:
        return answer
    lines = answer.split("\n")

    # Fence-aware heading scan: a "#" line inside ``` is code.
    heading_idx: list[int] = []
    in_fence = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and _ATX_HEADING_RE.match(stripped):
            heading_idx.append(i)
    if not heading_idx:
        return answer

    empty: set[int] = set()
    for pos, h in enumerate(heading_idx):
        end = heading_idx[pos + 1] if pos + 1 < len(heading_idx) else len(lines)
        has_content = False
        inner_fence = False
        for body in lines[h + 1 : end]:
            stripped = body.strip()
            if stripped.startswith("```"):
                inner_fence = not inner_fence
                continue
            if not stripped or _HR_ONLY_RE.match(stripped):
                continue
            # Any other line — paragraph, list item, table row, code —
            # is content, even inside a fence.
            has_content = True
            break
        if not has_content:
            empty.add(h)
            # The section is only blanks / rules: drop those lines
            # too, or a dangling "---" is left behind where the
            # heading was.
            for j in range(h + 1, end):
                if not lines[j].strip() or _HR_ONLY_RE.match(lines[j].strip()):
                    empty.add(j)

    if not empty:
        return answer
    kept = [line for i, line in enumerate(lines) if i not in empty]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip() or answer


_TRUNCATION_NOTE = (
    "\n\n> Note: this answer was cut short — ask me to continue "
    "and I'll pick up where it stopped."
)


def _last_line_complete(text: str) -> bool:
    """True when the last non-blank line reads as a finished unit:
    a sentence end, a heading, a table row, a closed code fence, or
    a horizontal rule. Anything else is a fragment cut mid-thought."""
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return True
    last = lines[-1].strip()
    if _ATX_HEADING_RE.match(last):
        return True
    if last.startswith("|"):
        # A table row is complete only when it closes with "|" AND
        # carries as many cells as the header — a cut row may close
        # early ("| 3 |" in a 2-column table) or lose its closing pipe.
        if not last.endswith("|"):
            return False
        block = []
        for ln in reversed(lines):
            s = ln.strip()
            if s.startswith("|"):
                block.append(s)
            else:
                break
        if len(block) >= 2:
            header_cells = len([c for c in block[-1].strip().strip("|").split("|")])
            last_cells = len([c for c in last.strip().strip("|").split("|")])
            if last_cells < header_cells:
                return False
        return True
    if last in {"```"} or last.startswith("```"):
        return True
    if _HR_ONLY_RE.match(last):
        return True
    return bool(re.search(r"[.!?][\"'”’)\]]*\s*$", last))


# Split after a sentence terminator that starts a new sentence
# (capital, quote, paren — not a digit, so "5.5" never splits, and
# not a lowercase letter, so "e.g." and "vs." never split).
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])")


def _trim_line_to_last_sentence(line: str) -> str:
    """Cut a cut-off line back to its last complete sentence.

    "First sentence complete. Second sentence got cut mid-" becomes
    "First sentence complete.". Returns "" when the line holds no
    complete sentence at all (a lone fragment).
    """
    parts = _SENTENCE_SPLIT_RE.split(line)
    if len(parts) <= 1:
        return ""
    return " ".join(parts[:-1])


def finalize_truncated_answer(answer: str) -> str:
    """Finish an answer the stream cut off mid-generation.

    The caller knows the model was still generating (the token-time
    budget fired) — this only repairs the shape, it never invents
    content:
    - an unclosed fenced code block is closed, so the rest of the
      page does not render as code;
    - a trailing fragment cut mid-sentence is dropped back to the
      last complete line, so the user never reads a dangling
      half-sentence (if the whole answer is one fragment, it is kept
      whole — showing something beats showing nothing);
    - a short honest note is appended, so the cut is visible and the
      user knows to ask to continue.
    An answer that already ends cleanly only gains the note.
    """
    if not answer or not answer.strip():
        return answer
    text = answer.rstrip()

    # Cut inside a code block: close the fence, do not trim code
    # lines (their last line may legitimately lack punctuation).
    if text.count("```") % 2 == 1:
        return text + "\n```" + _TRUNCATION_NOTE

    # Drop at most the last line when it is a fragment: the budget
    # cut can only break the final line — every line before it was
    # fully generated, including period-less list items, so they stay.
    # Within that line, cut back to the last complete sentence first
    # ("First sentence complete. Second sentence got cut mid-" keeps
    # its first sentence); only when the line holds no complete
    # sentence is the whole line dropped. A list item without a full
    # stop is dropped too: a cut list item is indistinguishable from
    # a finished one, and a dangling half-item is the worse failure.
    trimmed = text
    if not _last_line_complete(trimmed):
        lines = trimmed.split("\n")
        while lines and not lines[-1].strip():
            lines.pop()
        if lines:
            cut = _trim_line_to_last_sentence(lines[-1])
            if cut:
                lines[-1] = cut
            else:
                lines.pop()
        candidate = "\n".join(lines).rstrip()
        trimmed = candidate if candidate.strip() else text
    return trimmed + _TRUNCATION_NOTE
