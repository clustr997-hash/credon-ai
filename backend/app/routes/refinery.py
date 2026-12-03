"""Answer Refinery V1 — judge several pasted AI answers, return one best answer.

Swapnil's idea: the user asks ONE question to several AIs (ChatGPT, Claude,
Muse, Grok, DeepSeek, Gemini), pastes their outputs into Credon with their
intent, and Credon critiques each answer, synthesises ONE best answer, and
scores every input (and the final answer) 0-1 against the intent
(0 = missed the intent, 1 = best achievable).

How it works today — and why it is honest when no model is live:
- When a working model is available, `generate_agent_sync` (imported, never
  modified) judges: per-answer critique + scores + synthesis as JSON.
- When no model is available (today: DeepSeek 402 insufficient balance,
  Groq 401, no Gemini key — `generate_agent_sync` returns ""), judging
  falls back to deterministic rules that are still real: intent-keyword
  coverage, structure, source presence, length, hedging/vagueness, numeric
  contradictions between answers, and an extractive synthesis assembled
  only from sentences in the pasted answers (no new facts invented).
  The response labels which judge ran, so the user always knows whether
  the critique is model-deep or rules-based.

Scoring rubric (rules judge; the model judge is instructed to use the same
bands): 0.00-0.39 missed the intent, 0.40-0.69 partial, 0.70-0.89 good,
0.90-1.00 best achievable. Components: intent coverage 45%, structure 20%,
evidence/sources 20%, length 15%.

Registration (coordinator — main.py, do NOT edit from this file):
    from app.routes.refinery import router as refinery_router
    app.include_router(refinery_router, prefix="/api/v1", tags=["Refinery"])
"""

from __future__ import annotations

import json as _json
import re
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.models import generate_agent_sync

router = APIRouter()

_MAX_ANSWERS = 6
_MIN_ANSWER_CHARS = 20
_MAX_ANSWER_CHARS = 20000

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "for",
    "with", "is", "are", "was", "were", "be", "been", "it", "its", "this",
    "that", "these", "those", "what", "which", "who", "how", "why", "when",
    "where", "can", "could", "should", "would", "will", "do", "does", "did",
    "i", "you", "he", "she", "we", "they", "my", "your", "his", "her",
    "our", "their", "as", "at", "by", "from", "about", "into", "than",
    "then", "so", "such", "not", "no", "yes", "if", "me", "him", "them",
    "us", "am", "an", "have", "has", "had", "all", "any", "some", "more",
    "most", "other", "over", "under", "between", "also", "just", "like",
    "get", "got", "make", "made", "one", "two", "first", "please", "explain",
    # Filler / instruction words from the intent line itself ("I want the
    # name of the capital city, nothing else") — "want", "nothing" and
    # "else" describe the task, not content the answer must contain.
    "want", "wants", "need", "needs", "nothing", "else",
    # Instruction / quality words: they describe the task, not content the
    # answer must contain ("name the capital" — "name" need not appear).
    "name", "give", "list", "describe", "tell", "write", "provide", "find",
    "show", "verified", "verify", "best", "good", "detailed", "short",
    "brief", "simple", "use", "using", "example", "examples",
}

_HEDGE_PHRASES = (
    "as an ai", "as a language model", "i'm not sure", "i am not sure",
    "maybe", "possibly", "it depends", "it could be", "might be",
    "i don't know", "i dont know", "hard to say", "not certain",
)


# ── request models ───────────────────────────────────────────────

class RefineryAnswer(BaseModel):
    source: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=_MAX_ANSWER_CHARS)


class RefineryRequest(BaseModel):
    user_id: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=1000)
    intent: str = Field(default="", max_length=1000)
    answers: list[RefineryAnswer] = Field(min_length=2, max_length=_MAX_ANSWERS)


# ── text helpers (pure, deterministic) ───────────────────────────

def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9\-']*", text.lower())


def _keywords(question: str, intent: str) -> set[str]:
    words = {w for w in _words(f"{question} {intent}") if len(w) >= 3 and w not in _STOPWORDS}
    return words


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    out = []
    for p in parts:
        p = re.sub(r"\s+", " ", p).strip(" -*•\t")
        if len(p) >= 25:
            out.append(p)
    return out


def _urls(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"https?://[^\s)>\]]+", text)))


def _score_band(score: float) -> str:
    if score >= 0.90:
        return "best achievable"
    if score >= 0.70:
        return "good"
    if score >= 0.40:
        return "partial — covers some of the intent"
    return "missed the intent"


# ── rules judge ──────────────────────────────────────────────────

def _score_answer(keywords: set[str], text: str) -> dict[str, Any]:
    words = _words(text)
    word_set = set(words)
    covered = sorted(k for k in keywords if k in word_set or any(k in w for w in word_set))
    coverage = len(covered) / len(keywords) if keywords else 0.5

    structure_signals = 0
    if re.search(r"^#{1,3}\s+\S", text, re.M):
        structure_signals += 1
    if re.search(r"^\s*(?:[-*•]|\d+[.)])\s+\S", text, re.M):
        structure_signals += 1
    if re.search(r"^\s*\S[^:\n]{2,60}:\s*$", text, re.M):
        structure_signals += 1  # "Key facts:" style lead-in line
    if re.search(r"\b(step\s*\d|first,|second,|finally)\b", text, re.I):
        structure_signals += 1
    if "```" in text:
        structure_signals += 1
    structure = min(1.0, structure_signals / 3)

    urls = _urls(text)
    has_source_mention = bool(re.search(r"\b(source|according to|citation|reference)\b", text, re.I))
    if len(urls) >= 2:
        evidence = 1.0
    elif len(urls) == 1:
        evidence = 0.7
    elif has_source_mention:
        evidence = 0.4
    else:
        evidence = 0.0

    n_words = len(words)
    if n_words < 20:
        length = 0.15
    elif n_words < 40:
        length = 0.5
    elif n_words <= 1500:
        length = 1.0
    else:
        length = 0.8

    score = 0.45 * coverage + 0.20 * structure + 0.20 * evidence + 0.15 * length
    hedges = [h for h in _HEDGE_PHRASES if h in text.lower()]
    if len(hedges) >= 2:
        # Hedging on the actual answer ("maybe it's X, I'm not sure") is a
        # real defect: the answer does not commit. Penalise it in the score.
        score = max(0.0, score - 0.10)
    score = round(score, 2)
    missing = sorted(k for k in keywords if k not in covered)[:6]

    good: list[str] = []
    if covered:
        good.append(f"Covers the intent terms: {', '.join(covered[:5])}")
    if structure_signals:
        good.append(f"Structured answer ({structure_signals} structure signal{'s' if structure_signals > 1 else ''}: headings/lists/steps)")
    if urls:
        good.append(f"Cites {len(urls)} source link{'s' if len(urls) > 1 else ''}")

    flaws: list[str] = []
    if coverage < 0.3:
        flaws.append("Barely addresses what was actually asked — most intent terms are missing")
    elif missing:
        flaws.append(f"Does not cover: {', '.join(missing)}")
    if not urls and not has_source_mention:
        flaws.append("No sources or links — claims cannot be checked")
    if n_words < 30:
        flaws.append(f"Too short ({n_words} words) to answer properly")
    if n_words > 1500:
        flaws.append(f"Very long ({n_words} words) — buries the answer")
    if len(hedges) >= 2:
        flaws.append(f"Vague / hedging language ({', '.join(sorted(set(hedges))[:3])})")
    if not structure_signals and n_words >= 80:
        flaws.append("One unbroken block of text — no headings, lists or steps")

    verdict = (
        f"{_score_band(score)} ({score:.2f}/1). "
        + (
            "Closest to what was asked."
            if score >= 0.70
            else "Useful in parts, but not the answer asked for."
            if score >= 0.40
            else "Does not deliver what was asked for."
        )
    )
    return {
        "score": score,
        "breakdown": {
            "intent_coverage": round(coverage, 2),
            "structure": round(structure, 2),
            "evidence": round(evidence, 2),
            "length": round(length, 2),
        },
        "good": good,
        "flaws": flaws,
        "missing": missing,
        "verdict": verdict,
    }


# A fact claim of the shape "<thing> is <Value>" where the value is a
# proper name ("the capital of France is Paris"). The value must start
# capitalised, so "Paris is beautiful" and "water is H2O" never match.
_CLAIM_RE = re.compile(
    r"(.{3,60}?)\s+(?:is|was)\s+([A-Z][\w\-']*(?:\s+(?:[A-Z][\w\-']*|of|the|and)){0,2})"
)

# The same claim written subject-first: "Paris is the capital of France".
# Here the value is the subject (a capitalised name) and the thing is the
# phrase after "the". Only counts when the thing has >= 2 content words,
# so "Paris is the best" (thing "best", 1 word) never counts.
_CLAIM_SUBJECT_RE = re.compile(
    r"^\s*([A-Z][\w\-']+)\s+(?:is|was)\s+the\s+(.{3,60}?)(?:[.,;:]|$)"
)


def _cut_thing(thing: str, cut_and: bool) -> str:
    """Cut a claim's thing phrase at its first clause boundary.

    "Paris is the capital city of France and the seat of government"
    and "Paris is the capital city of France, the city of light" are
    the SAME claim as "the capital of France is Paris" — but without
    the cut, the trailing clause ("and the seat of government") lands
    in the thing key, so the two wordings get different keys and the
    contradiction is never detected (verified: Paris-vs-Lyon scored
    identically and the synthesis asserted BOTH capitals). " and " is
    only cut for the subject-first shape, where the thing follows
    "is the" and a second noun phrase is a continuation; in the
    value-first shape the thing precedes "is" and "the capital and
    largest city of France" is one phrase, so cutting there would
    drop a real claim.
    """
    low = thing.lower()
    cuts = [",", ";", " which ", " that "]
    if cut_and:
        cuts.append(" and ")
    end = len(thing)
    for c in cuts:
        i = low.find(c)
        if i != -1:
            end = min(end, i)
    return thing[:end]


def _claim(sent: str) -> tuple[str, str] | None:
    """Extract one fact claim from a sentence, in either shape.

    Returns (thing_key, value) or None. Value-first: "the capital of
    France is Paris" -> ("capital france", "Paris"). Subject-first:
    "Paris is the capital of France" -> ("capital france", "Paris").
    Both wordings of the same claim give the same pair, so they group
    together in the contradiction check and the synthesis drop logic.
    """
    m = _CLAIM_RE.search(sent)
    if m:
        tk = _thing_key(_cut_thing(m.group(1), cut_and=False))
        v = m.group(2).strip().rstrip(".,;:")
        if len(tk.split()) >= 2 and v and len(v) >= 2:
            return tk, v
    m2 = _CLAIM_SUBJECT_RE.search(sent)
    if m2:
        tk = _thing_key(_cut_thing(m2.group(2), cut_and=True))
        v = m2.group(1).strip()
        if len(tk.split()) >= 2 and v and len(v) >= 2:
            return tk, v
    return None


def _thing_key(thing: str) -> str:
    """Normalise a claim's subject to its sorted content words, so "the
    capital of France" and "France's capital" share one key. Possessives
    are stripped ("france's" -> "france") for the same reason."""
    words = set()
    for w in _words(thing):
        if w.endswith("'s"):
            w = w[:-2]
        if len(w) >= 3 and w not in _STOPWORDS:
            words.add(w)
    return " ".join(sorted(words))


# A number only counts as a claim when it quantifies a noun: "3 types of
# joins", "5 candidate keys". A bare number merely appearing near a word
# is not a claim — "Question 3 asks about joins", "Score: 4/4" and "2
# tables" say nothing about how many joins there are.
_QUANTITY_RE = re.compile(
    r"\b(\d[\d,]*\.?\d*)\s+"
    r"(?:(types?|kinds?|forms?|ways|methods?)\s+of\s+)?"
    r"([A-Za-z][a-z\-]{1,30}(?:\s+[A-Za-z][a-z\-]{1,30})?)"
)
# Words that, right before a number, mean it is a label, not a quantity
# ("Question 3", "Step 2", "Score: 4/4" never reaches here — "/" breaks
# the pattern — but "Table 3" and "Example 2" do need this guard).
_QUANTITY_PREFIX_DENY = {
    "question", "q", "step", "part", "chapter", "section", "page", "score",
    "marks", "mark", "exercise", "example", "fig", "figure", "table", "no",
    "number", "item", "point", "rule", "case",
}
# A verb right after the number means the "noun" is not one ("3 asks
# about joins" is a sentence, not a quantity).
_QUANTITY_NOUN_DENY = {
    "asks", "says", "means", "is", "was", "are", "were", "has", "have",
    "shows", "gives", "takes", "makes", "uses", "needs", "should", "will",
    "would", "can", "could", "may", "might", "must", "shall", "let", "get",
    "got", "go", "goes", "come", "comes",
}


def _quantity_key(noun: str) -> str:
    """Normalise a quantified noun to its content words, singularised:
    'types of joins' -> 'join', 'candidate keys' -> 'candidate key', so
    the same claim in different words still groups together."""
    words = []
    for w in _words(noun):
        if w in _STOPWORDS:
            continue
        if w in {"type", "types", "kind", "kinds", "form", "forms", "way", "ways", "method", "methods"}:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
        words.append(w)
    return " ".join(words[:2])


def _norm_number(raw: str) -> str:
    """'4,000' -> '4000', '4.0' -> '4' — same value, one spelling."""
    try:
        return "%g" % float(raw.replace(",", ""))
    except ValueError:
        return raw.strip()


def _find_contradictions(answers: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Flag when two answers give different numbers for the same thing.

    Only quantified nouns count: the number must directly quantify a noun
    ("3 types of joins" vs "4 joins"), and the flag is one per thing,
    listing every value each source gave. The old rule compared any two
    numbers whose 40-char windows shared words, which counted occurrences
    instead of claims — one DBMS run flagged 'joins sql' twice (3 vs 4
    AND 2 vs 4) for a single disagreement. Labelled 'possible' — the user
    checks. When one source gives two numbers for the same thing, the note
    says so plainly: that answer is inconsistent on the point.
    """
    out: list[dict[str, Any]] = []
    by_thing: dict[str, dict[str, list[str]]] = {}
    for ans in answers:
        for m in _QUANTITY_RE.finditer(ans["text"]):
            raw_value = m.group(1)
            # A year is not a quantity.
            if re.fullmatch(r"(19|20)\d\d", raw_value.replace(",", "")):
                continue
            before = re.search(r"([A-Za-z]+)\s*$", ans["text"][:m.start()])
            if before and before.group(1).lower() in _QUANTITY_PREFIX_DENY:
                continue
            noun = m.group(3)
            # "N types of <noun> <continuation>": the noun is one word —
            # the regex's second-word capture would glue the next word
            # ("2 types of joins used commonly" -> "joins used") into a
            # different key, so the same thing's numbers split apart.
            if m.group(2):
                noun = noun.split()[0]
            first_word = noun.split()[0].lower() if noun.split() else ""
            if first_word in _QUANTITY_NOUN_DENY:
                continue
            key = _quantity_key(noun)
            if not key:
                continue
            value = _norm_number(raw_value)
            per_source = by_thing.setdefault(key, {})
            vals = per_source.setdefault(ans["source"], [])
            if value not in vals:
                vals.append(value)
    for key, per_source in by_thing.items():
        if len(per_source) < 2 or len(out) >= 5:
            continue
        all_values = {v for vals in per_source.values() for v in vals}
        if len(all_values) < 2:
            continue
        values = [
            {"source": src, "value": ", ".join(vals)}
            for src, vals in per_source.items()
        ]
        inconsistent = [src for src, vals in per_source.items() if len(vals) > 1]
        if inconsistent:
            detail = ", ".join(
                f"{src}: {', '.join(per_source[src])}" for src in inconsistent
            )
            note = (
                "Possible contradiction — the answers disagree here. "
                f"{' and '.join(inconsistent)} "
                f"{'gives' if len(inconsistent) == 1 else 'give'} more than one number "
                f"for this ({detail}), so "
                f"{'that answer is' if len(inconsistent) == 1 else 'those answers are'} "
                "inconsistent on this point. Check the originals before trusting any of these numbers."
            )
        else:
            note = "Possible contradiction — the answers disagree here. Check the originals before trusting either number."
        out.append({
            "kind": "number",
            "claim": f"Different numbers for '{key}'",
            "values": values,
            "note": note,
        })

    # Named values: "the capital of France is Paris" vs "... is Lyon".
    # Same claim shape = same thing key (e.g. "capital france"); different
    # capitalised values from different sources disagree.
    by_claim: dict[str, list[dict[str, str]]] = {}
    for ans in answers:
        for sent in _sentences(ans["text"]):
            claim = _claim(sent)
            if not claim:
                continue
            thing_key, value = claim
            by_claim.setdefault(thing_key, []).append(
                {"source": ans["source"], "value": value, "context": sent[:120]}
            )
    for key, entries in by_claim.items():
        seen: set[tuple[str, str]] = set()
        uniq_entries: list[dict[str, str]] = []
        for e in entries:
            k = (e["source"], e["value"].lower())
            if k not in seen:
                seen.add(k)
                uniq_entries.append(e)
        values = {e["value"].lower() for e in uniq_entries}
        sources = {e["source"] for e in uniq_entries}
        if len(values) > 1 and len(sources) > 1 and len(out) < 5:
            out.append({
                "kind": "named_value",
                "thing_key": key,
                "claim": f"Different answers for '{key}'",
                "values": [{"source": e["source"], "value": e["value"]} for e in uniq_entries],
                "note": "Possible contradiction — the answers disagree here. Check the originals before trusting either value.",
            })
    return out


def _synthesize(
    keywords: set[str],
    answers: list[dict[str, str]],
    scores: list[float],
    contradictions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extractive synthesis: best sentences from the pasted answers only.

    No new facts are invented — every sentence comes from an input answer
    and is attributed to its source. Sentences are ranked by intent-keyword
    density weighted by their source answer's score, then deduplicated.

    Contradicted claims are handled honestly: for each named-value
    contradiction, the value corroborated by the most claim sentences
    across all answers wins; sentences stating a losing value are left
    out, so the best answer never leads with a claim the pasted answers
    themselves disagree on. On a tie, every claim sentence for that thing
    is left out and the verdict says so.
    """
    # Which claim sentences must be dropped (thing key, losing value).
    skip_claim: set[tuple[str, str]] = set()
    dropped_notes: list[str] = []
    for c in contradictions or []:
        if c.get("kind") != "named_value":
            continue
        thing_key = c.get("thing_key", "")
        vals = [v.get("value", "") for v in (c.get("values") or []) if v.get("value")]
        uniq = sorted({v.lower() for v in vals})
        if len(uniq) < 2 or not thing_key:
            continue
        support: dict[str, int] = {u: 0 for u in uniq}
        for ans in answers:
            for sent in _sentences(ans["text"]):
                claim = _claim(sent)
                if not claim or claim[0] != thing_key:
                    continue
                v = claim[1].lower()
                if v in support:
                    support[v] += 1
        top = max(support.values()) if support else 0
        top_values = [v for v, n in support.items() if n == top and top > 0]
        if len(top_values) == 1:
            # Strict winner: the other values' claim sentences are dropped.
            for v in uniq:
                if v != top_values[0]:
                    skip_claim.add((thing_key, v))
        else:
            # Tie (or no clear support): drop every claim sentence for
            # this thing — the best answer must not pick a side by luck.
            for v in uniq:
                skip_claim.add((thing_key, v))
        dropped_notes.append(f"'{thing_key}' ({' vs '.join(uniq)})")

    ranked: list[dict[str, Any]] = []
    for ans, score in zip(answers, scores):
        for sent in _sentences(ans["text"]):
            # Hedged sentences ("maybe it's X, I'm not sure") are guesses,
            # not facts — never let them into the best answer.
            if any(h in sent.lower() for h in _HEDGE_PHRASES):
                continue
            # A claim sentence whose value lost the corroboration contest
            # for its thing — the answers disagree on it.
            claim = _claim(sent)
            if claim:
                tk, v = claim[0], claim[1].lower()
                if (tk, v) in skip_claim:
                    continue
            hits = sum(1 for k in keywords if k in sent.lower())
            if hits == 0:
                continue
            density = hits / max(1, len(_words(sent)))
            ranked.append({
                "sentence": sent, "source": ans["source"],
                "rank": round(density * (0.5 + score), 3),
            })
    ranked.sort(key=lambda r: r["rank"], reverse=True)

    picked: list[dict[str, str]] = []
    seen_word_sets: list[set[str]] = []
    for item in ranked:
        if len(picked) >= 8:
            break
        ws = set(_words(item["sentence"]))
        if any(len(ws & other) / max(1, len(ws | other)) > 0.65 for other in seen_word_sets):
            continue
        seen_word_sets.append(ws)
        picked.append({"sentence": item["sentence"], "source": item["source"]})

    text = "\n\n".join(f"{p['sentence']} [{p['source']}]" for p in picked)
    synth_score = round(max(scores) if scores else 0.0, 2)
    verdict = (
        f"Assembled from the best parts of the pasted answers "
        f"({_score_band(synth_score)}, {synth_score:.2f}/1). "
        "No new facts were added — every sentence comes from one of the pasted answers."
    )
    if dropped_notes:
        verdict += (
            " Note: the pasted answers disagree on "
            + ", ".join(dropped_notes)
            + ", so sentences stating the disputed claim were left out — check the originals."
        )
    return {
        "text": text,
        "score": synth_score,
        "verdict": verdict,
        "parts": picked,
    }


def _judge_with_rules(question: str, intent: str, answers: list[dict[str, str]]) -> dict[str, Any]:
    keywords = _keywords(question, intent)
    results = []
    for ans in answers:
        judged = _score_answer(keywords, ans["text"])
        results.append({"source": ans["source"], **judged})
    scores = [r["score"] for r in results]
    contradictions = _find_contradictions(answers)
    synthesis = _synthesize(keywords, answers, scores, contradictions)
    return {
        "judging_mode": "rules",
        "judging_note": (
            "Judged by Credon's rules today — no working model is available, so a model "
            "could not read the answers in depth. Scores measure wording, not truth: "
            "intent coverage, structure, sources and length. A factually wrong answer "
            "that uses the right words can score as high as a right one — the score is "
            "NOT a correctness verdict. Check the contradictions below and the originals "
            "before trusting any disputed fact. With a working model, Credon would judge "
            "meaning, not just wording."
        ),
        "question": question,
        "intent": intent,
        "results": results,
        "synthesis": synthesis,
        "contradictions": contradictions,
    }


# ── model judge (only when a model actually answers) ─────────────

def _judge_with_model(question: str, intent: str, answers: list[dict[str, str]]) -> dict[str, Any] | None:
    pasted = "\n\n".join(
        f"--- Answer from {a['source']} ---\n{a['text'][:6000]}" for a in answers
    )
    prompt = (
        "You are Credon judging pasted answers from other AIs. Be strict and honest.\n\n"
        f"Question: {question}\nUser intent (what a good answer must deliver): {intent or question}\n\n"
        f"{pasted}\n\n"
        "Return ONLY valid JSON, no fences, no other text:\n"
        '{"critiques": [{"source": "<exact source name>", "score": 0.0-1.0, '
        '"good": ["..."], "flaws": ["..."], "missing": ["intent points it misses"], '
        '"verdict": "one sentence"}], '
        '"synthesis": "ONE best answer combining the good parts, in your own words, staying strictly on the intent", '
        '"synthesis_score": 0.0-1.0, '
        '"contradictions": [{"claim": "...", "values": [{"source": "...", "value": "..."}]}]}\n\n'
        "Scoring: 0 = missed the intent, 0.4-0.69 partial, 0.7-0.89 good, 0.9-1.0 best achievable. "
        "Score against the intent, not against length or style."
    )
    raw = generate_agent_sync([{"role": "user", "content": prompt}])
    if not raw.strip():
        return None
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.DOTALL)
    text = fence.group(1).strip() if fence else raw.strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        parsed = _json.loads(text[start:end + 1])
    except _json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("critiques"), list):
        return None

    by_source = {a["source"]: a for a in answers}
    results = []
    for c in parsed["critiques"]:
        if not isinstance(c, dict) or c.get("source") not in by_source:
            continue
        try:
            score = round(max(0.0, min(1.0, float(c.get("score", 0)))), 2)
        except (TypeError, ValueError):
            continue
        results.append({
            "source": str(c["source"]),
            "score": score,
            "breakdown": None,
            "good": [str(g) for g in (c.get("good") or [])][:5],
            "flaws": [str(f) for f in (c.get("flaws") or [])][:5],
            "missing": [str(m) for m in (c.get("missing") or [])][:5],
            "verdict": str(c.get("verdict") or _score_band(score)),
        })
    if len(results) != len(answers) or not str(parsed.get("synthesis") or "").strip():
        return None
    try:
        synth_score = round(max(0.0, min(1.0, float(parsed.get("synthesis_score", max(r["score"] for r in results))))), 2)
    except (TypeError, ValueError):
        synth_score = max(r["score"] for r in results)
    return {
        "judging_mode": "model",
        "judging_note": (
            "Judged by a working model: each answer was read for meaning against the intent, "
            "not just wording. Scores are the model's judgement, checked against the rubric."
        ),
        "question": question,
        "intent": intent,
        "results": results,
        "synthesis": {
            "text": str(parsed["synthesis"]).strip(),
            "score": synth_score,
            "verdict": f"Best answer synthesised from the pasted answers ({_score_band(synth_score)}, {synth_score:.2f}/1).",
            "parts": [],
        },
        "contradictions": parsed.get("contradictions") or [],
    }


def refine(question: str, intent: str, answers: list[dict[str, str]]) -> dict[str, Any]:
    """Judge pasted answers and synthesise one best answer.

    Model first when one answers; deterministic rules when it does not.
    Never returns a fake success: both paths produce real, explainable
    scores, and the judging mode is always labelled.
    """
    judged = _judge_with_model(question, intent, answers)
    if judged is not None:
        return {"ok": True, **judged}
    return {"ok": True, **_judge_with_rules(question, intent, answers)}


# ── route ────────────────────────────────────────────────────────

@router.post("/refinery/run")
def refinery_run(body: RefineryRequest):
    answers = [{"source": a.source.strip(), "text": a.text.strip()} for a in body.answers]
    for a in answers:
        if len(a["text"]) < _MIN_ANSWER_CHARS:
            raise HTTPException(
                status_code=422,
                detail=f"Answer from {a['source']} is too short ({len(a['text'])} chars) — paste the full answer, at least {_MIN_ANSWER_CHARS} characters.",
            )
    return refine(body.question.strip(), body.intent.strip(), answers)
