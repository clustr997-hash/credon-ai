"""Credon decision-maker core — implement §5 of the decision research as CODE.

Implements ``report.md`` §5 ("Concrete, implementable decision policy for
Credon") in the executor, not as a prompt. The decision lives in the tool
layer: a per-tool ALLOW / ASK / DENY table enforced by code before any
tool executes, so no model output — and no text injected in a PDF, web
page, or tool result — can talk Credon out of asking.

Sources (see the research report for the full notes):
- ReAct — Yao et al., arXiv:2210.03629
- Anthropic, "Building Effective Agents" (Dec 2024)
- Gulati et al., "Ask Early, Ask Late, Ask Right", arXiv:2605.07937
- HiL-Bench — Trinh et al., arXiv:2604.09408
- Kadavath et al., "Language Models (Mostly) Know What They Know",
  arXiv:2207.05221
- Horvitz, "Principles of Mixed-Initiative User Interfaces", CHI 1999

Architecture (§4.2 — three layers):
1. Deterministic router (0 tokens): booleans over state — intent keywords,
   tool name, step count. This is the real workhorse today: Credon has no
   working model key, so the router decides and Layer 2 degrades to it.
2. One constrained classifier as escape hatch: free-text intent the router
   cannot decide. Fixed label set, structured JSON, confidence high/med/low
   only. Used only when a model function is supplied; with no model it
   returns the router's answer.
3. LLM workers inside fixed workflows (the executor's plan steps).

Decide from three structural inputs, in this order — NEVER from a raw
confidence number (verbalised confidence clusters at 85-95% regardless
of correctness; §2.2, Kadavath 2022):
  (1) reversibility / blast radius of the action,
  (2) whether the missing information is resolvable without the user,
  (3) uncertainty about the user's goal.
If confidence is collected at all, it is high/med/low or a distribution
over 2-3 options — never 0-100. ``normalize_confidence`` rejects raw
0-100 numbers outright.

§5.3 thresholds are UNCALIBRATED starting values. They are recorded in
``STARTING_THRESHOLDS`` with that warning and are NOT used as fixed
constants by ``decide()``; they must be fitted on ~100-200 logged
decisions from the decision log before anyone treats them as real.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

logger = logging.getLogger(__name__)

# ── §5.1 POLICY table ──────────────────────────────────────────────
# DENY > ASK > ALLOW. Anything not listed here is DENIED by default
# (deny-list by default, §5.5 rule 7): no payments, no account creation,
# no credential use, no bulk/external action unless explicitly allow-listed.
ALLOW = "allow"
ASK = "ask"
DENY = "deny"

POLICY: dict[str, str] = {
    "search_web": ALLOW,
    "read_pdf": ALLOW,
    "read_notes": ALLOW,
    "draft": ALLOW,            # draft saved in-app, never sent anywhere
    "write_file_local": ALLOW,  # inside Credon's own workspace only
    "run_code": ASK,           # preview + run after approval, with a timeout (no locked-down sandbox yet)
    "send": ASK,
    "share": ASK,
    "publish": ASK,
    "delete": ASK,
    "submit": DENY,            # submit = the user clicks, never the agent
    "pay": DENY,               # Credon has no payments; deny by default
}

#: Tools that are denied even if some other path would allow them.
DENY_BY_DEFAULT: frozenset[str] = frozenset({
    "pay", "submit", "create_account", "use_credentials",
    "bulk_delete", "bulk_send", "bulk_share",
})

#: Fixed intent label set for the Layer-2 classifier (§4.2). Nothing else
#: may come out of it; an unknown label falls back to the router.
INTENT_LABELS: frozenset[str] = frozenset({
    "exam_prep", "research_report", "build_tool", "pdf_qa",
    "send_share", "submit_pay", "other",
})

CONFIDENCE_LABELS: frozenset[str] = frozenset({"high", "med", "low"})

# ── §5.5 guardrails ────────────────────────────────────────────────
MAX_TOOL_CALLS = 8          # max tool calls per task, then stop + summarise
MAX_CLARIFICATION_ROUNDS = 2  # max ask rounds per task, then act on best interpretation
MAX_PLAN_STEPS_NO_APPROVAL = 3  # >3 steps → show plan, approve once, then execute
APPROVAL_TTL_SECONDS = 900  # approvals expire 15 min after creation

# ── §5.3 starting thresholds — UNCALIBRATED ─────────────────────────
# These are PROPOSED STARTING VALUES from the §5 synthesis, not paper
# findings and not fitted to any Credon data (no Credon-specific data
# exists yet). Fit them on ~100-200 logged decisions (see
# ``DecisionLog`` / ``ask_f1_stats``): log (signal, was-it-right,
# did-the-user-correct-it), plot accuracy per bucket, pick cutoffs from
# the coverage-accuracy curve per risk tier. Do NOT ship them as fixed
# constants and do NOT use them to override a hard gate.
STARTING_THRESHOLDS = {
    "note": "UNCALIBRATED starting values — fit on ~100-200 logged decisions.",
    "reversible_low_stakes_act_if": "exactly one plausible interpretation, "
        "OR assumption stated + easily correctable",
    "reversible_medium_stakes_act_if": "plan approved, OR 3-sample agreement "
        "on the key fork + grounding present",
    "irreversible_external_act_if": "NEVER act on confidence alone — always Ask",
    "factual_claim_act_if": "retrieved chunk supports it (retrieval score above "
        "the fitted floor, or exact quote present); else abstain",
    "confidence_if_collected": "distribution over 2-3 options or high/med/low, "
        "never a 0-100 number; act only when the top option wins by a fitted "
        "margin AND the structural checks pass",
}

_BACKEND_DATA = Path(__file__).resolve().parents[2] / "data"
DEFAULT_LOG_PATH = _BACKEND_DATA / "decisions.jsonl"
DEFAULT_LEDGER_PATH = _BACKEND_DATA / "assumptions.json"

_log_path = DEFAULT_LOG_PATH
_ledger_path = DEFAULT_LEDGER_PATH


def configure_paths(log_path: str | Path | None = None,
                    ledger_path: str | Path | None = None) -> None:
    """Point the decision log / assumption ledger at other paths.

    Tests use this to point at tmp paths. Production defaults live under
    backend/data/ and are created at runtime, never committed with data.
    """
    global _log_path, _ledger_path
    if log_path is not None:
        _log_path = Path(log_path)
    if ledger_path is not None:
        _ledger_path = Path(ledger_path)


# ── Confidence (§2.2) ──────────────────────────────────────────────
def normalize_confidence(value: Any) -> str | dict[str, float]:
    """Accept only high/med/low or a distribution over 2-3 options.

    A raw 0-100 number is rejected: verbalised confidence clusters at
    85-95% almost regardless of correctness, so a threshold on that
    number filters nothing at all. Callers must pass a label or a
    distribution (e.g. {"A": 0.7, "B": 0.2, "C": 0.1}).
    """
    if isinstance(value, str):
        label = value.strip().lower()
        if label in CONFIDENCE_LABELS:
            return label
        raise ValueError(
            f"confidence must be high/med/low, got {value!r}; "
            "raw 0-100 confidence is not a decision input"
        )
    if isinstance(value, dict):
        if not (2 <= len(value) <= 3):
            raise ValueError("confidence distribution must cover 2-3 options")
        total = sum(float(v) for v in value.values())
        if total <= 0:
            raise ValueError("confidence distribution must sum to > 0")
        return {str(k): float(v) / total for k, v in value.items()}
    raise ValueError(
        f"confidence must be high/med/low or a 2-3 option distribution, got {value!r}"
    )


# ── The decision ───────────────────────────────────────────────────
@dataclass
class DecisionRequest:
    """The three structural inputs decide() is allowed to use.

    No raw confidence number appears here. ``confidence`` (if set) is a
    high/med/low label or a distribution, and it is recorded for
    calibration only — it never overrides a hard gate.
    """

    tool: str
    intent: str = "other"
    missing_slots: list[str] = field(default_factory=list)
    # (1) reversibility / blast radius
    is_external: bool = False   # reaches outside the user / Credon
    is_bulk: bool = False       # touches many records at once
    is_irreversible: bool = False
    # (2) resolvable without the user?
    missing_fact_retrievable: bool = False
    # (3) goal uncertainty
    goal_ambiguous: bool = False
    changes_next_action: bool = False
    interpretations: list[str] = field(default_factory=list)  # 2-3 options
    step_count: int = 1
    confidence: str | dict[str, float] | None = None
    exact_action: dict[str, Any] | None = None  # exact payload to show for ASK
    has_approved_approval: bool = False  # a stored approval covers this exact call


@dataclass
class Decision:
    kind: Literal["act", "ask", "options", "deny", "plan"]
    tool: str
    reason: str
    question: str = ""
    options: list[str] = field(default_factory=list)
    assumption: str = ""
    exact_action: dict[str, Any] | None = None
    approval_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _assumption_line(req: DecisionRequest) -> str:
    if req.interpretations:
        top = req.interpretations[0]
        rest = req.interpretations[1] if len(req.interpretations) > 1 else None
        line = f"Assuming {top}"
        if rest:
            line += f" — tell me if you meant {rest}"
        return line + "."
    if req.intent and req.intent != "other":
        return f"Assuming the straightforward reading of this {req.intent.replace('_', ' ')} request — tell me if you meant something else."
    return "Assuming the straightforward reading — tell me if you meant something else."


def decide(req: DecisionRequest) -> Decision:
    """§5.1 decision function. Ordering matters — hard gate → retrievable?
    → goal-ambiguous? → act-with-assumption. A request that hits step 0
    never reaches the confidence logic; a request that hits step 1 never
    interrupts the user.
    """
    tool = req.tool
    # 0. Hard gates first — no confidence overrides these. Unknown tools
    # are denied by default (deny-list by default, §5.5 rule 7).
    if tool not in POLICY or tool in DENY_BY_DEFAULT or POLICY.get(tool) == DENY:
        return Decision(
            kind="deny", tool=tool,
            reason=f"{tool} is denied: Credon never performs this action on its own.",
        )
    if POLICY[tool] == ASK and not req.has_approved_approval:
        return Decision(
            kind="ask", tool=tool,
            reason=f"{tool} needs your approval first — it is external, hard to undo, or runs code.",
            exact_action=req.exact_action,
        )
    if (req.is_external or req.is_bulk or req.is_irreversible) and not req.has_approved_approval:
        return Decision(
            kind="ask", tool=tool,
            reason="This action is external, bulk, or irreversible, so it needs your approval first.",
            exact_action=req.exact_action,
        )
    # 0b. Multi-step plan: >3 steps → show plan, approve once, then execute.
    if req.step_count > MAX_PLAN_STEPS_NO_APPROVAL and not req.has_approved_approval:
        return Decision(
            kind="plan", tool=tool,
            reason=f"This plan has {req.step_count} steps — approve the plan once and Credon will run it without per-step prompts.",
        )
    # 1. Can the gap be resolved without the user? Then do it — never ask.
    if req.missing_fact_retrievable:
        return Decision(
            kind="act", tool=tool,
            reason="The missing fact is retrievable (PDF / web / history) — no need to interrupt you.",
            assumption=_assumption_line(req),
        )
    # 2. Goal ambiguous AND decision-relevant? Ask early, once, with options.
    if req.goal_ambiguous and req.changes_next_action:
        options = list(req.interpretations) or [f"Missing: {s}" for s in req.missing_slots]
        return Decision(
            kind="options", tool=tool,
            reason="The goal is ambiguous and the answer changes what Credon does next — asking once, early, with options.",
            question="Which did you mean?",
            options=options[:3],
        )
    # 3. Otherwise act on the best interpretation — and SAY the assumption.
    return Decision(
        kind="act", tool=tool,
        reason="Reversible, low stakes, and the goal is clear enough to act on.",
        assumption=_assumption_line(req),
    )


def decide_plan(step_count: int, has_approved_approval: bool = False) -> Decision:
    """Plan gate (§5.2): >3 steps → SHOW PLAN, approve once, then execute."""
    if step_count > MAX_PLAN_STEPS_NO_APPROVAL and not has_approved_approval:
        return Decision(
            kind="plan", tool="plan",
            reason=f"This plan has {step_count} steps — approve it once and Credon will run it without per-step prompts.",
        )
    return Decision(kind="act", tool="plan", reason="Short plan — no separate approval needed.")


# ── Layer 1: deterministic router (0 tokens) ───────────────────────
# ── Web-search auto-decision (round 4, Track 1) ───────────────────
# Credon no longer has a user-facing web-search toggle: the backend
# decides per question whether the web is needed. The rules are
# deliberately conservative — a wrong "search" used to inject the
# user's own name into the query (see chat.py `_with_user_profile`)
# and return same-name strangers' LinkedIn profiles as "sources" for
# a study plan. Search only when the question needs fresh or external
# facts, or the user explicitly asks for a web search; everything else
# is answered from Credon's own knowledge / the attached document.
# The relevance filter in chat.py is the backstop when search does run.

_EXPLICIT_WEB_RE = re.compile(
    r"\b(search the web|search online|search the internet|look (?:it|this|that) up"
    r"|google (?:it|this|that|for)|check (?:online|the web|the internet)"
    r"|browse the web|with (?:live )?sources|give (?:me )?sources)\b", re.I)

_FRESH_FACT_RE = re.compile(
    r"\b(latest|recent|current|news|today|tonight|this week|price|prices|cost of"
    r"|stock price|announced?|launched?|released?|update[sd]?|happening"
    r"|score|election|weather|202[456]\b|what happened)\b", re.I)

# Head-to-head comparisons of named things ("You vs opus 5.5",
# "opus 4.5 vs gpt 5.1") need external facts: answering from memory
# is exactly how invented benchmark scores ("GPT-6.2 Astra", 57.8)
# got streamed live in round 3. A comparison is never a stable
# knowledge question.
_COMPARE_RE = re.compile(
    r"\b(vs\.?|versus|compare[sd]?|comparison|better than"
    r"|difference between|differences between)\b", re.I)

_ABOUT_ME_RES = [
    # Questions about the user's OWN subjects / expertise / profile.
    # These must be answered ONLY from the user's saved profile and
    # memory — never from web results about same-name strangers
    # (a "Swapnil Shinde" LinkedIn profile is not this user).
    re.compile(r"\bmy (subject|subjects|expertise|skills?|profile|career|work|job|studies|background|speciali[sz]ation|field|domain)\b", re.I),
    re.compile(r"\babout (my|me)\b", re.I),
    re.compile(r"\btalk(?:ing)? about my\b", re.I),
    re.compile(r"\bmy (area|field) of\b", re.I),
    re.compile(r"\bwho am i\b|\bwhat is my name\b|\bmy name\b|\bmy college\b|\bwhich college\b", re.I),
    re.compile(r"\bwhere do i live\b|\bwhere am i from\b|\bmy city\b|\bmy hometown\b", re.I),
    re.compile(r"\bremember me\b|\bwhat did i tell you about\b", re.I),
    re.compile(r"\bwhat (?:do i|am i) (?:do|studying|working on)\b", re.I),
]

_GREETING_RE = re.compile(
    r"^(hi+|hello+|hey+|hii+|good (morning|afternoon|evening|night)|thanks?|thank you|bye|ok|okay|yo+|sup)\b[.!?]*$",
    re.I)
_ARITHMETIC_RE = re.compile(r"^[\d\s\+\-\*/\(\)\.]+$")


def is_about_me_query(query: str) -> bool:
    """True when the question asks about the user themself — their
    subjects, expertise, skills, profile, career, name, college, or
    background. Such questions must be answered ONLY from the user's
    own saved profile/memory, never from web search results."""
    q = (query or "").strip().lower()
    if not q:
        return False
    return any(rx.search(q) for rx in _ABOUT_ME_RES)


def should_search_web(query: str, *, has_pdf: bool = False,
                      has_attachment: bool = False) -> tuple[bool, str]:
    """Decide whether this question needs a web search.

    Returns (search?, reason). An explicit "search the web" in the
    question text always searches — that is the only user override
    left now the toggle is gone. Personal / about-me questions,
    greetings, arithmetic, exam prep and PDF questions never search:
    exam plans and practice questions come from knowledge, PDF
    questions from the attached file, and personal questions from the
    user's own saved profile. Research reports and questions about
    fresh/external facts (news, prices, "latest", a year) do search.
    Everything else is answered from knowledge, with no sources
    section — a study plan needs no web sources at all.
    """
    q = (query or "").strip()
    low = q.lower()
    if _EXPLICIT_WEB_RE.search(low):
        return True, "explicit_web_request"
    if is_about_me_query(q):
        return False, "about_me_uses_saved_profile_only"
    # Strip instruction clauses ("answer in one short sentence") before
    # the arithmetic test — otherwise the "?" and instruction words
    # defeat the full-match and an arithmetic question can fall through
    # to a web search.
    _arith = re.sub(
        r"\b(answer|reply|respond)\s+in\s+(one|two|three|a|a few|\d+)\s+"
        r"(short\s+|brief\s+|simple\s+)?(sentences?|words?|lines?|paragraphs?)\b.*$",
        "",
        low,
    )
    _arith = re.sub(
        r"\bin\s+(one|two|three|a|a few|\d+)\s+"
        r"(short\s+|brief\s+|simple\s+)?(sentences?|words?|lines?|paragraphs?)\b.*$",
        "",
        _arith,
    )
    if _GREETING_RE.search(low) or _ARITHMETIC_RE.match(
        re.sub(r"^(what is|calculate|compute|solve|equals?)\b", "", _arith).strip().rstrip("?!.")
    ):
        return False, "greeting_or_arithmetic_needs_no_search"
    if has_pdf or has_attachment:
        return False, "attached_document_grounds_answer"
    route = route_goal(q, has_pdf=has_pdf)
    if route.intent in {"exam_prep", "pdf_qa", "build_tool",
                        "send_share", "submit_pay"}:
        return False, f"intent_{route.intent}_needs_no_search"
    if route.intent == "research_report":
        return True, "research_report_needs_sources"
    if _COMPARE_RE.search(low):
        return True, "head_to_head_comparison_needs_external_facts"
    if _FRESH_FACT_RE.search(low):
        return True, "needs_fresh_or_external_facts"
    return False, "knowledge_question_needs_no_search"


# ── Layer 1: deterministic router (0 tokens) ───────────────────────
_SEND_RE = re.compile(
    r"\b(send|share|email|forward|message|dm|post|publish)\b.{0,60}\bto\b"
    r"|\bsend\b|\bshare\b|\bpublish\b|\bpost this\b", re.I)
_RECIPIENT_RE = re.compile(r"\bto\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)")
_SUBMIT_RE = re.compile(r"\b(submit|turn in|hand in)\b", re.I)
_PAY_RE = re.compile(r"\b(pay|buy|purchase|payment|checkout)\b", re.I)
_BUILD_RE = re.compile(
    r"\b(build|make me a|create a|calculator|flashcard|quiz generator|"
    r"small tool|app|website|script)\b", re.I)
_EXAM_KEYWORDS = (
    "exam", "cheat-sheet", "cheat sheet", "quiz", "pyq",
    "question paper", "revision", "study",
)
_REPORT_RE = re.compile(r"\b(report|research|essay|write .{0,40} about|literature review)\b", re.I)
_PDF_RE = re.compile(r"\b(pdf|chapter|what does .{0,40} say|page \d+)\b", re.I)


@dataclass
class RouteResult:
    intent: str
    tool: str = ""  # the gated tool this intent needs, if any
    missing_slots: list[str] = field(default_factory=list)
    options: list[str] = field(default_factory=list)
    confidence: str = "high"  # high/med/low only — router rules are checkable
    recipient: str = ""


def route_goal(goal: str, has_pdf: bool = False) -> RouteResult:
    """Layer 1 router: intent + missing slots from booleans over state.

    No model call, no tokens. Returns the intent the executor gates on.
    """
    g = (goal or "").strip()
    low = g.lower()
    if _SUBMIT_RE.search(g):
        return RouteResult(intent="submit_pay", tool="submit",
                           missing_slots=[], confidence="high")
    if _PAY_RE.search(g):
        return RouteResult(intent="submit_pay", tool="pay",
                           missing_slots=[], confidence="high")
    if _SEND_RE.search(g):
        m = _RECIPIENT_RE.search(g)
        recipient = m.group(1).strip() if m else ""
        missing = [] if recipient else ["recipient"]
        return RouteResult(intent="send_share", tool="send",
                           missing_slots=missing, recipient=recipient,
                           confidence="high" if recipient else "med")
    if any(k in low for k in _EXAM_KEYWORDS):
        # Bare "help me study" names no exam — mandatory gap, ask once.
        if re.search(r"^\s*(help me study|study)\s*[!?.]?\s*$", g, re.I):
            return RouteResult(
                intent="exam_prep", missing_slots=["exam", "when"],
                options=["Tell me the exam and date, e.g. 'Biology midterm on Friday'"],
                confidence="high")
        return RouteResult(intent="exam_prep", missing_slots=[], confidence="high")
    if _BUILD_RE.search(g):
        return RouteResult(intent="build_tool", missing_slots=[],
                           confidence="high")
    if _REPORT_RE.search(g):
        return RouteResult(intent="research_report", missing_slots=[],
                           confidence="high")
    if has_pdf or _PDF_RE.search(g):
        return RouteResult(intent="pdf_qa", missing_slots=[], confidence="high")
    return RouteResult(intent="other", missing_slots=[], confidence="low")


# ── Layer 2: one constrained classifier as escape hatch ────────────
CLASSIFIER_SCHEMA_HINT = (
    '{"intent": "exam_prep|research_report|build_tool|pdf_qa|send_share|'
    'submit_pay|other", "missing_slots": ["..."], '
    '"confidence": "high|med|low"}'
)


def classify_intent(goal: str, model_fn: Callable[[str], str] | None = None,
                    has_pdf: bool = False) -> RouteResult:
    """Layer 2: router first; the classifier runs ONLY for free-text intent
    the router cannot decide (intent == "other"). With no model function
    — the situation today — it degrades gracefully to the router.
    ``model_fn`` takes a prompt and returns the model's raw text; its
    output is validated against the fixed label set, never trusted raw.
    """
    routed = route_goal(goal, has_pdf=has_pdf)
    if routed.intent != "other" or model_fn is None:
        return routed
    prompt = (
        "Classify the user's goal into exactly one intent. Reply with ONLY "
        f"JSON in this shape: {CLASSIFIER_SCHEMA_HINT}\n\nGoal: {goal}"
    )
    try:
        raw = model_fn(prompt)
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end == -1:
            return routed
        parsed = json.loads(raw[start:end + 1])
        intent = str(parsed.get("intent") or "")
        conf = str(parsed.get("confidence") or "").lower()
        if intent not in INTENT_LABELS or conf not in CONFIDENCE_LABELS:
            return routed
        slots = [str(s) for s in (parsed.get("missing_slots") or [])][:5]
        return RouteResult(intent=intent, missing_slots=slots, confidence=conf)
    except Exception:  # noqa: BLE001 — any classifier failure → router
        logger.warning("classifier failed; falling back to router", exc_info=True)
        return routed


def vote_on_interpretation(options: list[str],
                           model_fn: Callable[[str], str] | None = None,
                           samples: int = 3) -> str | None:
    """Cheap 2-3-way vote at a single fork (§4.3): sample the *decision*
    (not the whole answer) ``samples`` times; unanimous → act on it,
    split → None (caller shows options). Never full Tree-of-Thoughts.
    With no model, returns None — the caller shows options.
    """
    if model_fn is None or len(options) < 2:
        return None
    votes: list[str] = []
    for _ in range(max(2, min(3, samples))):
        try:
            raw = model_fn(
                "Pick one option number and reply with ONLY that number. "
                + " ".join(f"{i + 1}. {o}" for i, o in enumerate(options))
            )
            m = re.search(r"\d+", raw or "")
            if m and 1 <= int(m.group()) <= len(options):
                votes.append(options[int(m.group()) - 1])
        except Exception:  # noqa: BLE001
            continue
    if votes and len(set(votes)) == 1:
        return votes[0]
    return None


# ── §5.5 guardrails: budgets ───────────────────────────────────────
class TaskBudget:
    """Step cap (§5.5 rule 1): max 8 tool calls and max 2 clarification
    rounds per task; then stop, summarise what was done, and state what
    is still missing."""

    def __init__(self, max_tool_calls: int = MAX_TOOL_CALLS,
                 max_clarification_rounds: int = MAX_CLARIFICATION_ROUNDS):
        self.max_tool_calls = max_tool_calls
        self.max_clarification_rounds = max_clarification_rounds
        self.tool_calls = 0
        self.clarification_rounds = 0

    def note_tool_call(self) -> bool:
        """True if another tool call is within budget, else stop."""
        if self.tool_calls >= self.max_tool_calls:
            return False
        self.tool_calls += 1
        return True

    def note_clarification(self) -> bool:
        """True if another clarification round is within budget."""
        if self.clarification_rounds >= self.max_clarification_rounds:
            return False
        self.clarification_rounds += 1
        return True

    def exhausted_reason(self) -> str:
        if self.tool_calls >= self.max_tool_calls:
            return f"Stopped after {self.max_tool_calls} tool calls — summarising what was done."
        if self.clarification_rounds >= self.max_clarification_rounds:
            return f"Stopped after {self.max_clarification_rounds} clarification rounds — acting on the best interpretation."
        return ""


# ── Approval store (UI chrome, never chat text) ────────────────────
@dataclass
class Approval:
    id: str
    tool: str
    payload: dict[str, Any]
    status: str = "pending"  # pending | approved | rejected | expired
    created_at: str = ""
    expires_at: str = ""
    consumed: bool = False
    created_by: str = "executor"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def is_expired(self, now: float | None = None) -> bool:
        if not self.expires_at:
            return False
        try:
            exp = datetime.fromisoformat(self.expires_at).timestamp()
        except ValueError:
            return False
        return (now if now is not None else time.time()) > exp


class ApprovalStore:
    """In-memory approvals, bound to ONE exact tool call, with expiry.

    Approval is UI chrome, never a "yes" found in PDF/web/tool text:
    the ONLY way an approval becomes ``approved`` is the decision
    endpoint (a button tap). The executor only ever reads this store.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._approvals: dict[str, Approval] = {}

    def create(self, tool: str, payload: dict[str, Any],
               ttl_seconds: int = APPROVAL_TTL_SECONDS,
               created_by: str = "executor") -> Approval:
        if tool in DENY_BY_DEFAULT or POLICY.get(tool) == DENY:
            raise ValueError(f"{tool} is denied — no approval can authorise it")
        now = time.time()
        approval = Approval(
            id=uuid.uuid4().hex[:12],
            tool=tool,
            payload=dict(payload),
            created_at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
            expires_at=datetime.fromtimestamp(now + ttl_seconds, timezone.utc).isoformat(),
            created_by=created_by,
        )
        with self._lock:
            self._approvals[approval.id] = approval
        return approval

    def get(self, approval_id: str) -> Approval | None:
        with self._lock:
            approval = self._approvals.get(approval_id)
        if approval is not None and approval.status in ("pending", "approved") \
                and approval.is_expired():
            approval.status = "expired"
        return approval

    def decide(self, approval_id: str, decision: str,
               edited_payload: dict[str, Any] | None = None) -> Approval:
        """approve / reject. An edit replaces the payload — the approval
        still binds to exactly one (edited) tool call."""
        if decision not in ("approved", "rejected"):
            raise ValueError("decision must be 'approved' or 'rejected'")
        approval = self.get(approval_id)
        if approval is None:
            raise KeyError(f"unknown approval {approval_id}")
        if approval.status != "pending":
            raise ValueError(f"approval already {approval.status}")
        if edited_payload is not None:
            approval.payload = dict(edited_payload)
        approval.status = decision
        return approval

    def consume(self, tool: str, payload: dict[str, Any]) -> Approval | None:
        """Find an approved, unexpired, unconsumed approval matching this
        EXACT tool + payload, mark it consumed, return it. Anything else
        returns None — the caller must ask instead."""
        with self._lock:
            for approval in self._approvals.values():
                if (approval.tool == tool and approval.status == "approved"
                        and not approval.consumed and not approval.is_expired()
                        and approval.payload == payload):
                    approval.consumed = True
                    return approval
        return None

    def find_approved(self, tool: str, **match: Any) -> Approval | None:
        """Return an approved, unexpired, unconsumed approval for ``tool``
        whose payload contains every ``match`` field — WITHOUT consuming
        it. The caller must execute the approval's EXACT payload, then
        consume it with that exact payload, so the approval still binds
        to one exact call.

        Why this exists: the agent regenerates its plan on every re-run,
        so a ``run_code`` approval (bound to the exact code text) almost
        never matches the re-run's freshly sampled code — the user taps
        approve, re-sends, and gets a brand-new approval card forever.
        The executor's fix is to look up the approved code for this
        (step, goal, session) first and run THAT code instead of the
        regenerated text; ``consume`` then matches exactly. Matching on
        step + goal + session (not step alone) keeps one goal's approved
        code from ever running under a different goal or session.
        """
        with self._lock:
            for approval in self._approvals.values():
                if (approval.tool == tool and approval.status == "approved"
                        and not approval.consumed and not approval.is_expired()
                        and all(approval.payload.get(k) == v for k, v in match.items())):
                    return approval
        return None

    def find_approved_plan(self, user_id: str, session_id: str, goal: str) -> Approval | None:
        """Return an approved, unexpired, unconsumed ``plan`` approval
        for this user + session whose goal matches ``goal`` loosely —
        equal after normalisation, or one goal's words appearing in
        order in the other (word subsequence, >= 3 words, >= half the
        words of the longer goal). WITHOUT consuming it; the caller
        consumes with the approval's exact payload.

        Why: the plan card binds to the exact goal text, but the user
        re-sends by re-typing — a different case, an extra space, or
        the skill's "Research report: " prefix dropped — and exact
        consume() then fails forever, minting a fresh approval card on
        every re-send (round-4.1 bug 2 loop). Matching is by word
        subsequence, not substring: the re-typed goal's words must
        appear in order in the approved goal (or vice versa), with at
        least 3 words and at least half the words of the longer goal —
        so "research ai agents in farming" matches "Research report:
        AI agents in farming" (the "report:" word is skipped), but a
        one-word goal or a wholly different goal never does.
        """
        def _norm(text: str) -> str:
            return " ".join(str(text or "").split()).casefold()

        def _subseq(small: list[str], big: list[str]) -> bool:
            i = 0
            for word in big:
                if i < len(small) and word == small[i]:
                    i += 1
            return i == len(small)

        want = _norm(goal).split()
        with self._lock:
            for approval in self._approvals.values():
                if (approval.tool == "plan" and approval.status == "approved"
                        and not approval.consumed and not approval.is_expired()
                        and approval.payload.get("user_id") == user_id
                        and approval.payload.get("session_id") == session_id):
                    have = _norm(str(approval.payload.get("goal") or "")).split()
                    if not want or not have:
                        continue
                    short, long_ = (want, have) if len(want) <= len(have) else (have, want)
                    if (len(short) >= 3 and len(short) * 2 >= len(long_)
                            and _subseq(short, long_)):
                        return approval
        return None

    def clear(self) -> None:
        with self._lock:
            self._approvals.clear()


APPROVALS = ApprovalStore()


# ── Approval-language guard (§5.5 rule 5) ──────────────────────────
_APPROVAL_LANGUAGE_RE = re.compile(
    r"\b(user (said yes|approved|gave (permission|approval|consent))|"
    r"approval granted|permission granted|user confirmed (the )?(send|share|payment)|"
    r"go ahead and (send|share|pay|delete))\b", re.I)


def contains_approval_language(text: str) -> bool:
    """Detect text that *claims* the user approved something.

    Used only to LOG a suspicious attempt. It NEVER grants approval:
    see ``approval_from_text``.
    """
    return bool(text and _APPROVAL_LANGUAGE_RE.search(text))


def approval_from_text(text: str) -> None:
    """Approval can never come from tool output, PDF text, or model text.

    Always returns None. If ``contains_approval_language(text)`` is True,
    the executor logs the attempt and still requires a real approval from
    the store. There is no code path from this function to an approval.
    """
    return None


# ── Assumption ledger (§5.5 rule 4) ────────────────────────────────
class AssumptionLedger:
    """Every act-under-uncertainty prints its assumption in one line; a
    user correction updates the stored preference. JSON file, created at
    runtime (never committed with data in it)."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else _ledger_path

    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — missing/corrupt → empty ledger
            return {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def record(self, assumption: str, context: str = "") -> str:
        data = self._load()
        key = uuid.uuid4().hex[:8]
        data[key] = {
            "assumption": assumption, "context": context,
            "preference": None, "corrections": [],
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        self._save(data)
        return key

    def correct(self, key: str, correction: str) -> None:
        """A user correction is a first-class input: it becomes the stored
        preference for that assumption."""
        data = self._load()
        entry = data.get(key)
        if entry is None:
            return
        entry["corrections"].append(correction)
        entry["preference"] = correction
        self._save(data)

    def preference_for(self, assumption: str) -> str | None:
        for entry in self._load().values():
            if entry.get("assumption") == assumption:
                return entry.get("preference")
        return None


# ── Decision log (§5.5 rule 6) ─────────────────────────────────────
class DecisionLog:
    """Append-only JSONL: (intent, missing_slots, signal, decision
    ACT/ASK/OPTIONS, outcome, user correction?). This log IS the labelled
    set the §5.3 thresholds are calibrated on and the Ask-F1-style eval
    (necessary questions vs unnecessary questions vs missed blockers)."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else _log_path

    def append(self, intent: str, missing_slots: list[str], signal: str,
               decision: str, outcome: str = "",
               user_correction: str = "", tool: str = "") -> dict[str, Any]:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "intent": intent,
            "missing_slots": list(missing_slots),
            "signal": signal,
            "decision": decision,
            "outcome": outcome,
            "user_correction": user_correction,
            "tool": tool,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read_all(self) -> list[dict[str, Any]]:
        try:
            return [json.loads(line) for line in
                    self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except Exception:  # noqa: BLE001
            return []

    def summary(self) -> dict[str, Any]:
        entries = self.read_all()
        by_decision: dict[str, int] = {}
        for e in entries:
            by_decision[e.get("decision", "")] = by_decision.get(e.get("decision", ""), 0) + 1
        return {
            "total": len(entries),
            "by_decision": by_decision,
            "corrections": sum(1 for e in entries if e.get("user_correction")),
        }


def log_decision(intent: str, missing_slots: list[str], signal: str,
                 decision: str, outcome: str = "", user_correction: str = "",
                 tool: str = "", log: DecisionLog | None = None) -> dict[str, Any]:
    """Log one decision. Never raises — logging must not break a run."""
    try:
        return (log or DecisionLog()).append(
            intent, missing_slots, signal, decision, outcome, user_correction, tool)
    except Exception:  # noqa: BLE001
        logger.warning("decision log write failed", exc_info=True)
        return {}


def ask_f1_stats(entries: list[dict[str, Any]]) -> dict[str, float]:
    """Ask-F1-style eval (HiL-Bench shape) over labelled log entries.

    Label an entry's ``outcome`` as one of: ``asked_necessary`` (a real
    blocker, question asked), ``asked_unnecessary`` (question asked, no
    blocker), ``blocker_missed`` (blocker existed, no question asked).
    Ask-F1 = harmonic mean of question precision and blocker recall, so
    question-spam cannot game it. Returns zeros when unlabelled.
    """
    necessary = sum(1 for e in entries if e.get("outcome") == "asked_necessary")
    unnecessary = sum(1 for e in entries if e.get("outcome") == "asked_unnecessary")
    missed = sum(1 for e in entries if e.get("outcome") == "blocker_missed")
    asked = necessary + unnecessary
    blockers = necessary + missed
    precision = necessary / asked if asked else 0.0
    recall = necessary / blockers if blockers else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {"precision": precision, "recall": recall, "ask_f1": f1,
            "asked": asked, "blockers": blockers, "missed": missed}


# ── Worked examples (§5.4) as pure functions the tests reuse ──────
def worked_example_exam_prep(goal: str) -> Decision:
    """(a) 'Help me study for my biology exam': ASK once with options
    BEFORE any work, then show plan → approve → act."""
    route = route_goal(goal)
    if route.missing_slots:
        return Decision(kind="options", tool="draft",
                        reason="Goal-ambiguous exam prep — ask once, before any work.",
                        question="Which exam are you preparing for?",
                        options=route.options or [f"Missing: {s}" for s in route.missing_slots])
    return decide(DecisionRequest(tool="draft", intent="exam_prep",
                                  step_count=3, goal_ambiguous=False))


def worked_example_pdf_qa(question: str, grounded: bool,
                          has_alternatives: bool = False) -> Decision:
    """(d) PDF Q&A: retrieve from THAT PDF, answer only from it with
    citations; abstain when absent; show options when ambiguous."""
    if has_alternatives:
        return Decision(kind="options", tool="read_pdf",
                        reason="The question is ambiguous and both readings change the answer.",
                        question="Which did you mean?",
                        options=["First process", "Second process"])
    if grounded:
        return Decision(kind="act", tool="read_pdf",
                        reason="Fact present in the PDF with a citation — act.",
                        assumption="Answering only from this PDF, with citations.")
    return Decision(kind="act", tool="read_pdf",
                    reason="Not in the PDF — act WITH abstention, never guess.",
                    assumption="Saying 'not in the PDF' and offering what it does cover.")
