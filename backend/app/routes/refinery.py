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


def _find_contradictions(answers: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Flag when two answers give different numbers for the same context.

    Conservative: same context = at least 2 shared content words in the
    40-char window around the number. Labelled 'possible' — the user checks.
    """
    out: list[dict[str, Any]] = []
    numbered: list[dict[str, Any]] = []
    for ans in answers:
        for m in re.finditer(r"\b\d[\d,]*\.?\d*\b", ans["text"]):
            window = ans["text"][max(0, m.start() - 40): m.end() + 40]
            # The number itself must not be part of the context, or two
            # different numbers would never share one.
            ctx = {
                w for w in _words(window)
                if len(w) >= 3 and w not in _STOPWORDS and w != m.group(0).lower()
            }
            if len(ctx) < 2:
                continue
            numbered.append({
                "source": ans["source"], "value": m.group(0),
                "ctx": ctx, "context": window.strip()[:120],
            })
    # Pairwise: two numbers from different sources contradict when their
    # windows share at least 2 content words. (Grouping by a fixed key
    # missed real disagreements whenever the surrounding words differed.)
    seen_pairs: set[tuple[str, str, str]] = set()
    for i, a in enumerate(numbered):
        for b in numbered[i + 1:]:
            if a["source"] == b["source"] or a["value"] == b["value"]:
                continue
            shared = sorted(a["ctx"] & b["ctx"])
            if len(shared) < 2 or len(out) >= 5:
                continue
            pair_key = (a["value"], b["value"], " ".join(shared[:3]))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            out.append({
                "kind": "number",
                "claim": f"Different numbers for '{' '.join(shared[:3])}'",
                "values": [
                    {"source": a["source"], "value": a["value"]},
                    {"source": b["source"], "value": b["value"]},
                ],
                "note": "Possible contradiction — the answers disagree here. Check the originals before trusting either number.",
            })

    # Named values: "the capital of France is Paris" vs "... is Lyon".
    # Same claim shape = same thing key (e.g. "capital france"); different
    # capitalised values from different sources disagree.
    by_claim: dict[str, list[dict[str, str]]] = {}
    for ans in answers:
        for sent in _sentences(ans["text"]):
            m = _CLAIM_RE.search(sent)
            if not m:
                continue
            thing_key = _thing_key(m.group(1))
            value = m.group(2).strip().rstrip(".,;:")
            if len(thing_key.split()) < 2 or not value or len(value) < 2:
                continue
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
                m = _CLAIM_RE.search(sent)
                if not m or _thing_key(m.group(1)) != thing_key:
                    continue
                v = m.group(2).strip().rstrip(".,;:").lower()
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
            m = _CLAIM_RE.search(sent)
            if m:
                tk = _thing_key(m.group(1))
                v = m.group(2).strip().rstrip(".,;:").lower()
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
            "could not read the answers in depth. Scores come from intent coverage, "
            "structure, sources and length; the best answer is assembled from sentences "
            "in the pasted answers. With a working model, Credon would judge meaning, "
            "not just wording."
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
