"""Content sanity pass for model-generated exam material.

The PDF generator renders model output verbatim, so a confident-sounding
slip in the model text (a wrong cycle, a nonsense efficiency rating)
used to land in the PDF unchanged. This module runs over the structured
points / quiz items *before* rendering and fixes only slips that can be
verified from general engineering knowledge. It is deliberately narrow:

* Each rule names the exact wrong pattern and the exact correction.
* A rule only fires in the context where the claim is wrong. "Rankine"
  is a real power cycle, so it is touched ONLY when the same sentence
  claims it is part of a refrigeration cycle.
* If a correction would leave a sentence empty or ungrammatical, the
  original text is kept and the item is reported instead of guessed at.

Nothing here invents facts: corrections remove or replace a wrong term
with the standard one; no new claims are added.

Public API:
  sanitize_text(text) -> (cleaned_text, corrections)
  sanitize_points(points) -> (cleaned_points, corrections)
  sanitize_quiz(questions) -> (cleaned_questions, corrections)
where ``corrections`` is a list of human-readable notes describing
what changed, so callers (and tests) can see the pass did something.
"""

from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Rule 1 — Rankine is a power cycle, not a refrigeration cycle.
# ---------------------------------------------------------------------------
#
# Wrong:   "refrigeration cycle based on the Rankine and vapor
#           compression processes"
# Right:   "refrigeration cycle based on the vapor-compression process"
# (the refrigeration cycle *is* the vapor-compression cycle; the
# Rankine cycle is the power cycle used in steam plants.)
#
# Also wrong: "the refrigeration system uses the Rankine cycle" — same
# confusion, corrected to the vapor-compression cycle.
#
# Rankine mentioned WITHOUT any refrigeration context is left alone:
# e.g. "the Rankine cycle drives the turbine in a thermal plant" is
# correct and must not be touched.


def _fix_rankine_in_sentence(sentence: str) -> tuple[str, bool]:
    """Fix a Rankine-as-refrigeration slip inside one sentence."""
    if "rankine" not in sentence.lower():
        return sentence, False
    if "refrigerat" not in sentence.lower():
        return sentence, False

    fixed = sentence
    # "uses the Rankine cycle for refrigeration" -> vapor-compression.
    new = re.sub(
        r"\bthe\s+Rankine\s+cycle\b",
        "the vapor-compression cycle",
        fixed,
        flags=re.IGNORECASE,
    )
    # "based on the Rankine and vapor compression processes" -> drop
    # the Rankine half of the list, keep the real one.
    new = re.sub(
        r"\bthe\s+Rankine\s+and\s+",
        "the ",
        new,
        flags=re.IGNORECASE,
    )
    new = re.sub(
        r"\bRankine\s+and\s+",
        "",
        new,
        flags=re.IGNORECASE,
    )
    new = re.sub(
        r"\s+and\s+Rankine\b",
        "",
        new,
        flags=re.IGNORECASE,
    )
    new = re.sub(
        r"\bRankine,?\s*",
        "",
        new,
        flags=re.IGNORECASE,
    )
    if new != fixed:
        fixed = new
        # "based on the vapor compression processes" (left over after
        # the Rankine half is removed) reads better singular.
        fixed = re.sub(
            r"based on the vapor compression processes\b",
            "based on the vapor-compression process",
            fixed,
            flags=re.IGNORECASE,
        )
        fixed = re.sub(r"\s{2,}", " ", fixed).strip()
        return fixed, True
    return sentence, False


# ---------------------------------------------------------------------------
# Rule 2 — "SEER-EIR" is not a real rating.
# ---------------------------------------------------------------------------
#
# The real efficiency ratings are SEER, EER and COP. "SEER-EIR"
# (also written "SEER EIR" / "SEER/EIR") looks like a blend of SEER
# and EER and appears in model output next to the real ones, e.g.
# "SEER, EER, COP, and SEER-EIR for evaluating air conditioners".
# The fix is to drop the nonsense token; the genuine ratings already
# in the sentence stay. If the token is the ONLY content, the text is
# left unchanged (a lone wrong term with no context to repair).

_SEER_EIR_RE = re.compile(r"\bSEER[\s\-/]*EIR\b", re.IGNORECASE)


def _fix_seer_eir_in_sentence(sentence: str) -> tuple[str, bool, bool]:
    """Drop a nonsense 'SEER-EIR' token, but only where it sits in a
    list of ratings (", and SEER-EIR" / ", SEER-EIR," / trailing
    ", SEER-EIR") — there the removal leaves a grammatical sentence
    and the real ratings (SEER, EER, COP) are already present.

    Returns (text, changed, flagged): ``flagged`` is True when the
    token is present but NOT in a list position (e.g. it is the
    subject: "SEER-EIR is the answer"). There the intent cannot be
    verified, so the text is left unchanged and flagged instead of
    guessed at.
    """
    if not _SEER_EIR_RE.search(sentence):
        return sentence, False, False
    fixed = sentence
    # Trailing list member: "SEER, EER, COP, and SEER-EIR for ..." ->
    # "SEER, EER, COP for ..."
    fixed = re.sub(
        r",\s*and\s+SEER[\s\-/]*EIR\b", "", fixed, flags=re.IGNORECASE
    )
    # Middle list member: "SEER, SEER-EIR, EER" -> "SEER, EER".
    fixed = re.sub(
        r",\s*SEER[\s\-/]*EIR\s*,", ",", fixed, flags=re.IGNORECASE
    )
    # Trailing list member without "and": "SEER, EER, SEER-EIR." ->
    # "SEER, EER."
    fixed = re.sub(
        r",\s*SEER[\s\-/]*EIR\b(?=[\s.,;:!?]|$)", "", fixed, flags=re.IGNORECASE
    )
    # Leading list member: "SEER-EIR, and EER" -> "and EER".
    fixed = re.sub(
        r"\bSEER[\s\-/]*EIR\s*,\s*and\b", "and", fixed, flags=re.IGNORECASE
    )
    # Leading list member followed by another rating: "SEER-EIR, EER"
    # -> "EER".
    fixed = re.sub(
        r"\bSEER[\s\-/]*EIR\s*,\s*(?=[A-Z])", "", fixed, flags=re.IGNORECASE
    )
    fixed = re.sub(r"\s{2,}", " ", fixed)
    fixed = re.sub(r"\s+([,.])", r"\1", fixed).strip()
    if fixed != sentence:
        return fixed, True, False
    # Token present but not removable as a list member: leave it and
    # flag it rather than guessing what the model meant.
    return sentence, False, True


# Sentence splitter: keep it simple — split on ". " / "! " / "? " while
# keeping the terminator, so a rule only ever fires inside the sentence
# that actually makes the wrong claim.
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")


def sanitize_text(text: str) -> tuple[str, list[str]]:
    """Apply the sanity rules to one string.

    Returns (cleaned_text, corrections). ``corrections`` lists what
    changed, e.g. ["removed 'Rankine' from a refrigeration-cycle claim"].
    Text with no matching slip is returned unchanged with no notes.
    """
    if not isinstance(text, str):
        text = str(text)
    corrections: list[str] = []
    sentences = _SENTENCE_RE.split(text)
    out: list[str] = []
    for sentence in sentences:
        fixed, changed_rankine = _fix_rankine_in_sentence(sentence)
        fixed, changed_seer, flagged_seer = _fix_seer_eir_in_sentence(fixed)
        if changed_rankine:
            corrections.append(
                "removed 'Rankine' from a refrigeration-cycle claim "
                "(Rankine is a power cycle; the refrigeration cycle is "
                "vapor-compression)"
            )
        if changed_seer:
            corrections.append(
                "removed nonsense rating 'SEER-EIR' "
                "(real ratings are SEER, EER, COP)"
            )
        if flagged_seer:
            corrections.append(
                "flagged nonsense rating 'SEER-EIR' but left it unchanged "
                "(not in a list of ratings, so the intended term cannot "
                "be verified)"
            )
        out.append(fixed)
    cleaned = " ".join(out)
    # Never hand back an empty string: if a correction gutted the text,
    # keep the original and say so.
    if not cleaned.strip():
        return text, ["sanity pass could not repair text safely; left unchanged"]
    return cleaned, corrections


def sanitize_points(points: list[str]) -> tuple[list[str], list[str]]:
    """Sanitize a cheat-sheet point list. Returns (points, corrections)."""
    cleaned: list[str] = []
    corrections: list[str] = []
    for idx, point in enumerate(points, 1):
        fixed, notes = sanitize_text(point)
        cleaned.append(fixed)
        corrections.extend(f"point {idx}: {n}" for n in notes)
    return cleaned, corrections


def sanitize_quiz(
    questions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Sanitize quiz items (question + answer each). Returns (items, corrections)."""
    cleaned: list[dict[str, Any]] = []
    corrections: list[str] = []
    for idx, item in enumerate(questions, 1):
        new_item = dict(item)
        for field in ("question", "answer"):
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                fixed, notes = sanitize_text(value)
                new_item[field] = fixed
                corrections.extend(f"Q{idx} {field}: {n}" for n in notes)
        cleaned.append(new_item)
    return cleaned, corrections
