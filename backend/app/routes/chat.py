from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from typing import Any, Iterator, Literal, cast
import re
import json as _json
import logging
from collections import OrderedDict
from threading import Lock
from urllib.parse import urlparse
from app.models.schemas import (
    ChatMessage,
    ChatRequest,
    ChatResponse,
    ChatSessionSummary,
    ChatTranscriptResponse,
    ImageResult,
    Source,
    TranscriptFile,
    FeedbackRequest,
    NotificationTokenRequest,
    NotificationTestRequest,
)
from app.services.chat_store import delete_session, get_transcript, list_sessions, rename_session, save_message
from app.services.memory_answer import (
    memory_based_answer,
    personal_query_fallback,
    profile_update_acknowledgement,
    is_personal_query,
)
from app.services.generation_v2 import (
    generate_grounded_answer,
    generate_answer_stream,
    think_about_sources,
    think_about_sources_stream,
    generate_followup_from_context,
)
from app.services.pipeline import generate_pipeline_stream
from app.services.models import list_available_models
from app.services.retrieval_v2 import retrieve_sources, search_images
from app.services.decision_policy import is_about_me_query, should_search_web
from app.services.credon_brain import (
    answer_self_question,
    credon_answer,
    credon_think,
    learn_from_conversation,
    register_feedback,
    _source_display_title,
    _try_math,
)
from app.services.knowledge_store import retrieve_knowledge_context
from app.services.answer_validator import (
    validate_answer,
    extract_suggestions,
    trim_answer_suggestions,
    sanitize_unverified_model_claims,
    finalize_truncated_answer,
    humanize_answer,
    strip_empty_sections,
    strip_filler,
)
from app.services.push_store import save_user_push_token
from app.services.push_notify import send_test_push
from app.services.free_agents import manager_plan, news_answer, weather_answer
from app.utils.language import detect_language
from app.skills.registry import MATCH_THRESHOLD, match_skill
from app.skills.csv_summary import looks_like_csv, render_csv_summary, summarize_csv
from time import perf_counter, time

router = APIRouter()
logger = logging.getLogger(__name__)

_FAST_CACHE_TTL_SEC = 180.0
_FAST_CACHE_MAX = 200
_FAST_RESPONSE_CACHE: "OrderedDict[str, tuple[float, dict[str, Any]]]" = OrderedDict()
_FAST_CACHE_LOCK = Lock()


def _normalize_query_key(query: str) -> str:
    return re.sub(r"\s+", " ", query.strip().lower())[:500]


def _meta_str(metadata: dict[str, Any], key: str) -> str | None:
    """Read a string value from the request metadata dict, ignoring blanks."""
    value = metadata.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _user_profile_context(metadata: dict[str, Any]) -> str:
    """Build a compact editable-memory block from frontend profile settings."""
    raw = metadata.get("user_profile")
    if not isinstance(raw, dict):
        return ""
    labels = {
        "name": "Name",
        "role": "Role/goal",
        "subjects": "Subjects/topics",
        "language": "Preferred language",
        "style": "Preferred answer style",
        "notes": "Extra preferences",
    }
    lines: list[str] = []
    for key, label in labels.items():
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            lines.append(f"{label}: {value.strip()[:240]}")
    if not lines:
        return ""
    return "[USER_PROFILE]\n" + "\n".join(lines) + "\n[/USER_PROFILE]"


def _with_user_profile(query: str, metadata: dict[str, Any]) -> str:
    profile = _user_profile_context(metadata)
    if not profile:
        return query
    return f"{profile}\n\nUser request: {query}"


_PROFILE_BLOCK_RE = re.compile(
    r"\[USER_PROFILE\].*?\[/USER_PROFILE\]", re.IGNORECASE | re.DOTALL
)


def _strip_user_profile_block(query: str) -> str:
    """Remove a [USER_PROFILE]...[/USER_PROFILE] block from a query.

    Local copy of the same helper in retrieval_v2 (which also strips
    the block as defence-in-depth): this module must not import new
    names from retrieval_v2, because the backend test suite stubs
    that module with only retrieve_sources/search_images, and an
    extra import breaks collection of every test file that imports
    this router.
    """
    cleaned = _PROFILE_BLOCK_RE.sub(" ", query or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _profile_name_terms(metadata: dict[str, Any]) -> frozenset[str]:
    """Words of the user's own name, from the saved profile.

    These words must NEVER count as relevance between a question and a
    source: a LinkedIn profile of a same-name stranger shares exactly
    the name and nothing else, and without this exclusion it scores
    as "relevant" and gets shown — and worse, woven into "your
    expertise" (round-4 PDF, Q1–Q3).
    """
    raw = metadata.get("user_profile")
    name = raw.get("name") if isinstance(raw, dict) else None
    if not isinstance(name, str):
        return frozenset()
    return frozenset(
        w.lower() for w in re.findall(r"[A-Za-z]{2,}", name)
    )


def _is_profile_like_source(source: dict[str, Any]) -> bool:
    """True for social-profile pages (LinkedIn / Instagram / GitHub /
    Facebook / Blogger profiles). These are not sources for a question
    unless the question explicitly asks about that platform or person."""
    url = str(source.get("url") or "").lower()
    host = urlparse(url).hostname or ""
    return any(
        host == d or host.endswith("." + d)
        for d in (
            "linkedin.com", "instagram.com", "facebook.com",
            "github.com", "x.com", "twitter.com", "blogger.com",
        )
    )


def _about_me_answer(
    query: str,
    metadata: dict[str, Any],
    target_language: str,
) -> str:
    """Answer an about-me question ONLY from the user's own saved
    profile — never from web results about same-name strangers.

    If no subjects/role are saved, say so honestly and ask for them
    instead of inventing expertise from a stranger's LinkedIn page
    (round-4 PDF, Q2: Deloitte / PitchBook / Java attributed to him).
    """
    raw = metadata.get("user_profile")
    profile = raw if isinstance(raw, dict) else {}
    subjects = str(profile.get("subjects") or "").strip()
    role = str(profile.get("role") or "").strip()
    name = str(profile.get("name") or "").strip()
    if target_language == "hinglish":
        if subjects:
            return (
                f"Aapke saved subjects hain: {subjects}. "
                + (f"Aapka role/goal: {role}. " if role else "")
                + "Batao kis subject par baat karni hai — main usi par focus karunga."
            )
        if role:
            return (
                f"Aapka saved role/goal hai: {role}. "
                "Aapke subjects abhi save nahi hain — bata do, phir main unhi par baat karunga."
            )
        return (
            "Aapke subjects abhi save nahi hain, isliye main guess nahi karunga. "
            "Apne subjects bata do (ya Profile → Personal memory me save karo) "
            "aur main unhi par baat karunga."
        )
    if subjects:
        return (
            f"Your saved subjects are: {subjects}. "
            + (f"Your role/goal: {role}. " if role else "")
            + "Tell me which subject you want to dig into and I'll focus on that."
        )
    if role:
        return (
            f"Your saved role/goal is: {role}. "
            "Your subjects aren't saved yet — tell me them and I'll talk about those."
        )
    return (
        "Your subjects aren't saved yet, so I won't guess them. "
        "Tell me your subjects (or save them in Profile → Personal memory) "
        "and I'll talk about those."
    )


def _response_cache_key(
    *,
    user_id: str,
    query: str,
    language: Literal["en", "hinglish"],
    use_web: bool,
    deep_think: bool,
    code_mode: bool,
    detail_pref: str,
    news_top_n: int,
    product_mode: str | None = None,
    answer_style: str | None = None,
) -> str:
    return "|".join(
        [
            user_id,
            language,
            _normalize_query_key(query),
            "web1" if use_web else "web0",
            "deep1" if deep_think else "deep0",
            "code1" if code_mode else "code0",
            f"detail:{detail_pref}",
            f"news:{news_top_n}",
            f"mode:{product_mode or '-'}",
            f"style:{answer_style or '-'}",
        ]
    )


def _response_cache_get(key: str) -> dict[str, Any] | None:
    now = time()
    with _FAST_CACHE_LOCK:
        value = _FAST_RESPONSE_CACHE.get(key)
        if not value:
            return None
        ts, payload = value
        if (now - ts) > _FAST_CACHE_TTL_SEC:
            _FAST_RESPONSE_CACHE.pop(key, None)
            return None
        _FAST_RESPONSE_CACHE.move_to_end(key)
        return dict(payload)


def _response_cache_set(key: str, payload: dict[str, Any]) -> None:
    with _FAST_CACHE_LOCK:
        _FAST_RESPONSE_CACHE[key] = (time(), dict(payload))
        _FAST_RESPONSE_CACHE.move_to_end(key)
        while len(_FAST_RESPONSE_CACHE) > _FAST_CACHE_MAX:
            _FAST_RESPONSE_CACHE.popitem(last=False)


PUBLIC_CREDON_MODELS: list[dict[str, str | bool]] = [
    {
        "id": "credon",
        "label": "Credon",
        "provider": "credon",
        "description": "One model — real answers, checked against live sources",
        "default": True,
        "available": True,
    },
]


def _public_model() -> list[dict[str, str | bool]]:
    return [dict(model) for model in PUBLIC_CREDON_MODELS]


def _is_filler(query: str) -> bool:
    """Bare filler words ("So", "Hmm", "Well") — an acknowledgement, never
    a web search. Only the whole message counts: "so how do I…" is a real
    question and must not match."""
    q = query.strip().lower()
    filler_patterns = [
        r"^so+[.!?]*$",
        r"^hmm+[.!?]*$",
        r"^hm+[.!?]*$",
        r"^well[.!?]*$",
        r"^uh+[.!?]*$",
        r"^um+[.!?]*$",
        r"^acha[.!?]*$",
        r"^accha[.!?]*$",
        r"^achha[.!?]*$",
        r"^arre[.!?]*$",
        r"^oh+[.!?]*$",
    ]
    return any(re.search(p, q) for p in filler_patterns)


def _is_greeting(query: str) -> bool:
    """Detect greetings/small-talk that should NEVER trigger web search."""
    q = query.strip().lower()
    if _is_filler(q):
        return True
    if any(k in q for k in ["about you", "who are you", "what can you do", "tell me about you", "founder"]):
        return False
    greeting_patterns = [
        r"^hi+$", r"^hello+$", r"^hey+$", r"^hii+$", r"^hola$",
        r"^good (morning|afternoon|evening|night)",
        r"^thanks?$", r"^thank you", r"^bye$", r"^ok$", r"^okay$",
        r"^yo+$", r"^sup$", r"^what'?s? up",
    ]
    return any(re.search(p, q) for p in greeting_patterns)


def _is_honest_fallback(answer: str) -> bool:
    """True when the answer is an honest "I couldn't verify this" fallback.

    Such answers must never be reported with high confidence, and must
    never be saved as learned knowledge.
    """
    low = answer.lower()
    return any(
        marker in low
        for marker in (
            "wasn't able to find",
            "couldn't verify",
            "couldn't find sources",
            "the model wasn't available",
            "no model is available",
            "can't write that right now",
            "put together from",
            "reliable context for this exact request is still limited",
        )
    )


def _is_intro_query(query: str) -> bool:
    q = query.strip().lower()
    patterns = [
        r"^what can you do\??$",
        r"^who are you\??$",
        r"^what is this\??$",
        r"^what are you\??$",
        r"^tell me about you\??$",
        r"^about you\??$",
        r"^i am talking about you\??$",
        r"^what is credon\??$",
        r"^introduce yourself\??$",
        r"^what can credon do\??$",
    ]
    return any(re.search(p, q) for p in patterns)

def _is_founder_query(query: str) -> bool:
    q = query.strip().lower()
    return any(
        phrase in q
        for phrase in [
            "who is founder",
            "who founded credon",
            "founder of credon",
            "credon founder",
            "who made credon",
            "who created credon",
        ]
    )


def _greeting_response(query: str, language: Literal["en", "hinglish"]) -> str | None:
    if _is_filler(query):
        # Bare filler ("So", "Hmm") — a short acknowledgement, never a
        # search and never a full greeting. The user is mid-thought.
        if language == "hinglish":
            return "Haan, sun raha hoon — aage batao."
        return "Got it — go on, I'm listening."

    if _is_founder_query(query):
        if language == "hinglish":
            return "Credon AI ke founder **Swapnil Shinde** hain — 19-year-old CSE student."
        return "Credon AI was founded by **Swapnil Shinde**, a 19-year-old CSE student."

    if _is_greeting(query):
        if language == "hinglish":
            return "Hey! 👋 Main Credon AI hoon. Aap kya explore karna chahte ho aaj?"
        return "Hey! 👋 I’m Credon AI. What would you like to explore today?"

    if _is_intro_query(query):
        if language == "hinglish":
            return (
                "Main Credon AI hoon — main internal plan/debug text user ko dikhaye bina natural answer deta hoon. "
                "Main live free-data agents use kar sakta hoon: weather, news/headlines, time/date, image cards, web research, coding, math, PDFs, aur uploaded knowledge. "
                "Try karo: `Pune ka weather`, `latest AI news`, `national aur international news`, `is PDF ko explain karo`, ya `mera code debug karo`."
            )
        return (
            "I’m Credon AI — I can answer naturally without showing internal plan/debug text. "
            "I can use live free-data agents for weather, news/headlines, time/date, image cards, web research, coding, math, PDFs, and uploaded knowledge. "
            "For example, ask `weather in Pune`, `latest AI news`, `show national and international news`, `explain this PDF`, or `debug my code`."
        )

    return None


def _is_realtime_query(query: str) -> bool:
    """Detect queries about current time, date, day, or live info."""
    q = query.strip().lower()
    realtime_patterns = [
        r"\bwhat\s+(is\s+)?(the\s+)?(current\s+)?time\b",
        r"\bwhat\s+time\s+is\s+it\b",
        r"\bwhat\s+(is\s+)?today\b",
        r"\bwhat\s+(day|date)\s+(is\s+)?(it\s+)?today\b",
        r"\bwhat\s+is\s+(the\s+)?(current\s+)?date\b",
        r"\bwhich\s+day\s+is\s+(it\s+)?today\b",
        r"\b(tell|give)\s+me\s+(the\s+)?(time|date|day)\b",
        r"\bcurrent\s+(time|date|day)\b",
        r"\btoday'?s?\s+(date|day)\b",
        r"\btime\s+(now|right\s+now)\b",
        r"\bdate\s+today\b",
        r"\bwhat\s+is\s+time\s+now\b",
        r"\bwhat\s+day\s+of\s+the\s+week\b",
        r"\bdin\s+kya\s+hai\b",
        r"\bkya\s+(time|samay|din|date)\b",
        r"\baaj\s+(kya|kaun)\s+(din|date|day)\b",
        r"\babhi\s+(kya\s+)?(time|samay)\b",
    ]
    return any(re.search(p, q) for p in realtime_patterns)


def _realtime_response(query: str, language: str) -> str:
    """Generate real-time response for time/date/day queries using system clock."""
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td

    q = query.lower()
    _location_tz: dict[str, tuple[str, str]] = {
        "india": ("Asia/Kolkata", "India (IST, UTC+5:30)"),
        "pune": ("Asia/Kolkata", "Pune, India (IST)"),
        "mumbai": ("Asia/Kolkata", "Mumbai, India (IST)"),
        "delhi": ("Asia/Kolkata", "Delhi, India (IST)"),
        "kolkata": ("Asia/Kolkata", "Kolkata, India (IST)"),
        "chennai": ("Asia/Kolkata", "Chennai, India (IST)"),
        "bangalore": ("Asia/Kolkata", "Bangalore, India (IST)"),
        "hyderabad": ("Asia/Kolkata", "Hyderabad, India (IST)"),
        "new york": ("America/New_York", "New York (EST/EDT)"),
        "london": ("Europe/London", "London (GMT/BST)"),
        "tokyo": ("Asia/Tokyo", "Tokyo (JST, UTC+9)"),
        "sydney": ("Australia/Sydney", "Sydney (AEST/AEDT)"),
        "dubai": ("Asia/Dubai", "Dubai (GST, UTC+4)"),
        "singapore": ("Asia/Singapore", "Singapore (SGT, UTC+8)"),
        "los angeles": ("America/Los_Angeles", "Los Angeles (PST/PDT)"),
        "pakistan": ("Asia/Karachi", "Pakistan (PKT, UTC+5)"),
        "nepal": ("Asia/Kathmandu", "Nepal (NPT, UTC+5:45)"),
        "bangladesh": ("Asia/Dhaka", "Bangladesh (BST, UTC+6)"),
    }

    tz_key = "Asia/Kolkata"
    location_label = "India (IST, UTC+5:30)"
    for loc, (tz_name, label) in _location_tz.items():
        if loc in q:
            tz_key = tz_name
            location_label = label
            break

    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo(tz_key)
    except Exception:
        tz = _tz(_td(hours=5, minutes=30))

    now = _dt.now(_tz.utc).astimezone(tz)
    time_str = now.strftime("%I:%M %p")
    date_str = now.strftime("%B %d, %Y")
    day_str = now.strftime("%A")

    if language == "hinglish":
        return (
            f"**Abhi ka time aur date ({location_label}):**\n\n"
            f"- \u23f0 **Time:** {time_str}\n"
            f"- \U0001f4c5 **Date:** {date_str}\n"
            f"- \U0001f4c6 **Day:** {day_str}\n\n"
            f"Kisi aur city ka time chahiye? Bas poochho! "
            f"Jaise: \"Tokyo ka time kya hai?\""
        )

    return (
        f"**Current Time & Date ({location_label}):**\n\n"
        f"- \u23f0 **Time:** {time_str}\n"
        f"- \U0001f4c5 **Date:** {date_str}\n"
        f"- \U0001f4c6 **Day:** {day_str}\n\n"
        f"Need the time for a different location? Just ask! "
        f"For example: \"What is the time in Tokyo?\""
    )


def _is_simple_query(query: str) -> bool:
    q = query.strip().lower()
    if _is_greeting(q):
        return True
    memory_patterns = [
        r"who am i", r"what is my name", r"my name is",
        r"remember my", r"you know me",
    ]
    if any(re.search(p, q) for p in memory_patterns):
        return True
    if len(q.split()) <= 4:
        return True
    return False


def _is_profile_recall_query(query: str) -> bool:
    q = query.strip().lower()
    patterns = [
        r"who am i", r"what is my name", r"my name is",
        r"remember my", r"you know me", r"what did i tell you about",
    ]
    return any(re.search(p, q) for p in patterns)


def _is_arithmetic_query(query: str) -> bool:
    q = query.strip().lower()
    # Strip a trailing instruction clause first ("answer in one short
    # sentence", "in two sentences"): the instruction words are not
    # part of the sum, but the old fullmatch on the whole string failed
    # on them — and on the trailing "?" itself, which the \b-anchored
    # strip never removed — so even a bare "What is 5 + 3?" never
    # counted as arithmetic and the deterministic Brain route never
    # fired for it. Routing intent is computed on the user's question,
    # so this must work on the question as asked.
    q = re.sub(
        r"\b(answer|reply|respond)\s+in\s+(one|two|three|a|a few|\d+)\s+"
        r"(short\s+|brief\s+|simple\s+)?(sentences?|words?|lines?|paragraphs?)\b.*$",
        "",
        q,
    )
    q = re.sub(
        r"\bin\s+(one|two|three|a|a few|\d+)\s+"
        r"(short\s+|brief\s+|simple\s+)?(sentences?|words?|lines?|paragraphs?)\b.*$",
        "",
        q,
    )
    if re.search(r"\b(what is|calculate|compute|solve)\b", q):
        q = re.sub(r"\b(what is|calculate|compute|solve|equals|=)\b", " ", q)
    q = q.strip().rstrip("?!.").strip()
    return bool(re.fullmatch(r"[\d\s\+\-\*/\(\)\.]+", q.strip())) and any(
        op in q for op in "+-*/"
    )


def _rescue_math_answer(query: str, thinking: str = "") -> str | None:
    """Deterministic math rescue for a failed model answer: when the
    question is arithmetic, compute it directly — from the question
    first, else from the Think trace, which may already show the
    worked result ("5 + 3 = 8."). Returns None when nothing computable
    is there, so the caller keeps its honest fallback. The rescue never
    invents: _try_math only answers when it finds a real expression."""
    for text in (query, thinking):
        if not text:
            continue
        answer = _try_math(text)
        if answer:
            return answer
    return None


def _is_degenerate_answer(text: str) -> bool:
    """True only when the answer has no usable content at all: empty,
    or punctuation with no letter or digit (a stray "." left by a
    truncated stream). A short real answer ("4.", "2 + 2 = 4.", "Yes.")
    is NOT degenerate — the old `len < 20` rule treated it as one and
    replaced every short model answer with "couldn't verify"."""
    if not text or not text.strip():
        return True
    return not re.search(r"[A-Za-z0-9]", text)


def _model_failure_note() -> str:
    """Name the model providers that were (or could have been) tried,
    from the keys configured on this deployment. The retry chain in
    models._fallback_chain is DeepSeek → Groq → Gemini, keyed providers
    only, so the names below are exactly the lanes the call walked.
    Key presence is not liveness — a key can be present with an
    exhausted balance (DeepSeek 402 on the live site) — so the note
    says the chain was tried, never that a provider is healthy. With
    no key at all, no model could even be attempted."""
    import os

    configured: list[str] = []
    if os.getenv("DEEPSEEK_API_KEY", "").strip():
        configured.append("DeepSeek")
    if os.getenv("GROQ_API_KEY", "").strip():
        configured.append("Groq")
    if os.getenv("GEMINI_API_KEY", "").strip():
        configured.append("Gemini")
    if not configured:
        return "No model key is configured on this deployment, so no model could be attempted."
    # Round 4.2: when a model call actually failed, name the provider
    # and the real error (recorded by app.services.models) instead of
    # only saying the chain was tried — a starved or rate-limited Groq
    # call is a different failure from a dead key, and the user can
    # only act on the real one. Falls back to the generic line when
    # nothing was recorded (e.g. the model path was never reached).
    try:
        from app.services.models import format_model_error as _format_model_error

        _recorded = _format_model_error()
    except Exception:
        _recorded = ""
    if _recorded:
        return (
            f"I asked the model ({', '.join(configured)}) and none of them "
            f"returned a usable answer. Last failure: {_recorded}."
        )
    return (
        f"I asked the model ({', '.join(configured)}) and none of them "
        "returned a usable answer."
    )


def _query_complexity_features(query: str) -> dict[str, float]:
    words = query.split()
    word_count = len(words)
    length_score = min(word_count / 25.0, 1.0)
    entities = re.findall(r"\b([A-Z][a-z]+|\d{4}|\d+%?)\b", query)
    entity_score = min(len(entities) / 6.0, 1.0)
    intent_markers = len(re.findall(r"\b(compare|analy[sz]e|why|how|explain|trade-?off|strategy)\b", query.lower()))
    intent_score = min(intent_markers / 3.0, 1.0)
    complexity = min(1.0, (length_score * 0.45) + (entity_score * 0.25) + (intent_score * 0.30))
    return {
        "word_count": float(word_count),
        "length_score": length_score,
        "entity_score": entity_score,
        "intent_score": intent_score,
        "complexity": complexity,
    }


def _retrieval_evidence_quality(sources: list[dict[str, str]]) -> dict[str, float]:
    source_count = len(sources)
    source_score = min(source_count / 4.0, 1.0)
    snippet_lengths = [len((s.get("snippet") or s.get("content") or "").strip()) for s in sources]
    snippet_quality = min((sum(min(length, 240) for length in snippet_lengths) / (max(len(snippet_lengths), 1) * 240.0)), 1.0)
    evidence_score = (source_score * 0.6) + (snippet_quality * 0.4)
    return {
        "source_count": float(source_count),
        "source_score": source_score,
        "snippet_quality": snippet_quality,
        "evidence_score": evidence_score,
    }


def _routing_intent(query: str) -> str:
    if _is_greeting(query):
        return "greeting"
    if _is_arithmetic_query(query):
        return "arithmetic"
    if _is_profile_recall_query(query):
        return "profile_recall"
    return "general"


def _is_math_query(query: str) -> bool:
    """Detect math/calculation queries for smart model routing."""
    q = query.lower()
    math_indicators = [
        r"\d+\s*[+\-*/^]\s*\d+", r"solve", r"calculate", r"integral",
        r"derivative", r"equation", r"\bmath\b", r"factor", r"simplify",
        r"\bsum\b", r"product", r"limit", r"sqrt", r"root",
        r"trigonometr", r"logarithm", r"\blog\b", r"\bsin\b", r"\bcos\b",
        r"\bprobability\b", r"\bpercent\b", r"\bratio\b", r"\bfraction\b",
        r"area", r"volume", r"perimeter", r"circumference",
        r"algebra", r"geometry", r"calculus", r"matrix", r"vector",
    ]
    return any(re.search(p, q) for p in math_indicators)


def _is_programming_query(query: str) -> bool:
    q = query.lower()
    patterns = [
        r"\b(code|program|script|function|class|algorithm|debug|bug|refactor)\b",
        r"\b(python|javascript|typescript|java|c\+\+|c#|go|rust|php|ruby|swift|kotlin|sql|html|css)\b",
        r"\b(api|endpoint|json|regex|database|query|docker|kubernetes|fastapi|next\.js|react|node)\b",
        r"```",
    ]
    return any(re.search(pattern, q) for pattern in patterns)


def _detect_requested_code_language(query: str) -> str | None:
    q = query.lower()
    language_patterns: list[tuple[str, list[str]]] = [
        ("c++", [r"\bc\+\+\b", r"\bcpp\b"]),
        ("c", [r"\bc language\b", r"\bc code\b", r"\bin c\b", r"\bc\b"]),
        ("python", [r"\bpython\b", r"\bpy\b"]),
        ("javascript", [r"\bjavascript\b", r"\bjs\b"]),
        ("typescript", [r"\btypescript\b", r"\bts\b"]),
        ("java", [r"\bjava\b"]),
        ("go", [r"\bgolang\b", r"\bgo\b"]),
        ("rust", [r"\brust\b"]),
        ("php", [r"\bphp\b"]),
        ("sql", [r"\bsql\b"]),
    ]
    for language, patterns in language_patterns:
        for pattern in patterns:
            if re.search(pattern, q):
                return language
    return None


def _code_enhanced_query(query: str, code_mode_requested: bool) -> tuple[str, bool]:
    # Respect explicit UI toggle only. If code mode is OFF, do not force code-style output.
    code_mode_active = code_mode_requested
    if not code_mode_active:
        return query, False
    requested_language = _detect_requested_code_language(query)
    language_rule = (
        f"Use ONLY {requested_language} for code examples unless the user explicitly asks for another language. "
        if requested_language
        else "If user asks for a specific language, use only that language and avoid switching to other languages. "
    )
    code_instruction = (
        "You are in CODE MODE. Return practical, runnable code. "
        "Use proper fenced code blocks with language tags. "
        "Keep explanation concise and include steps to run/test. "
        "If there are multiple approaches, pick one best default first. "
        f"{language_rule}"
        "If user shares broken code, first explain the issue, then provide corrected code. "
        "If user asks in Hinglish or asks for Hinglish, explain in Hinglish while keeping code syntax standard."
    )
    return f"{query}\n\n[{code_instruction}]", True


def _web_result_budget(query: str, *, deep_think: bool = True, master_mode: bool = False) -> int:
    q = query.lower().strip()
    explicit_top_n = _extract_top_n_request(q)
    if explicit_top_n is not None:
        return max(6, min(30 if master_mode else 40, explicit_top_n))

    if _is_news_query(q):
        return 8 if deep_think else 6

    if _is_simple_query(q):
        return 4 if deep_think else 3

    words = len(q.split())
    if words >= 30:
        base = 12
    elif words >= 18:
        base = 10
    else:
        base = 8

    if master_mode:
        base = min(base, 8)

    if not deep_think:
        return max(4, min(base, 7))
    return base


def _should_try_brain_first(query: str) -> bool:
    return _routing_intent(query) in {"greeting", "arithmetic", "profile_recall"}


def _routing_score(
    query: str,
    sources: list[dict[str, str]],
    has_model: bool,
    use_web: bool,
) -> tuple[float, str, dict[str, object]]:
    intent = _routing_intent(query)
    complexity = _query_complexity_features(query)
    evidence = _retrieval_evidence_quality(sources)
    latency_budget_score = 1.0 if len(query.split()) <= 8 else 0.7 if len(query.split()) <= 20 else 0.4
    model_score = 1.0 if has_model else 0.35
    deterministic_boost = 1.0 if intent in {"greeting", "arithmetic", "profile_recall"} else 0.0
    score = (
        (deterministic_boost * 0.42)
        + ((1.0 - complexity["complexity"]) * 0.28)
        + (evidence["evidence_score"] * 0.16)
        + (latency_budget_score * 0.08)
        + ((1.0 - model_score) * 0.06)
    )
    if use_web and intent == "general":
        score -= 0.08
    score = max(0.0, min(score, 1.0))
    reason = "deterministic_intent_confident" if score >= 0.78 and deterministic_boost else "model_generation_required"
    diagnostics: dict[str, object] = {
        "intent": intent,
        "complexity": complexity,
        "evidence": evidence,
        "model_available": has_model,
        "latency_budget_score": latency_budget_score,
        "score": round(score, 4),
        "reason": reason,
    }
    return score, reason, diagnostics


def _log_routing(route: str, reason: str, score: float, diagnostics: dict[str, object]) -> None:
    logger.info(
        "routing_decision route=%s reason=%s score=%.4f diagnostics=%s",
        route,
        reason,
        score,
        diagnostics,
    )


def _has_available_model() -> bool:
    try:
        models = list_available_models()
        return any(bool(m.get("available")) for m in models)
    except Exception:
        return False


def _choose_internal_model(query: str, use_web: bool) -> str:
    """There is exactly one model: Credon (DeepSeek-backed)."""
    return "credon"


def _is_visual_query_local(query: str) -> bool:
    q = query.lower()
    explicit_visual = any(
        marker in q
        for marker in [
            "image",
            "picture",
            "photo",
            "logo",
            "diagram",
            "show me",
            "screenshot",
        ]
    )
    educational_visual = bool(re.search(r"\b(explain|what is|overview|compare|history of|types of)\b", q)) and len(q.split()) >= 3
    return explicit_visual or educational_visual



_IMAGE_NOUN = r"(?:image|images|photo|photos|picture|pictures|pic|pics|wallpaper|wallpapers|logo|logos|poster|posters)"


def _is_direct_image_request(query: str) -> bool:
    q = query.lower().strip()
    # "analyze this image / what's in the photo" refers to an attached file (vision),
    # not an image *search* — leave those to the normal vision/answer path.
    if re.search(rf"\b(this|that|the|my|uploaded|attached|above)\s+{_IMAGE_NOUN}\b", q):
        return False
    # Explicit request verb + an image noun anywhere: "give me an Ironman image", "send a cat pic".
    if re.search(rf"\b(show|find|get|display|search|give|send|share|fetch|want|need|generate|create|make|draw)\b.*\b{_IMAGE_NOUN}\b", q):
        return True
    # "image of/for X", "photo on X".
    if re.search(rf"\b{_IMAGE_NOUN}\s+(of|for|on)\b", q):
        return True
    # Short noun-phrase requests ending in an image word: "ironman image", "cute cat pics".
    if re.search(rf"\b{_IMAGE_NOUN}\s*$", q) and len(q.split()) <= 8:
        return True
    return False

def _image_search_query(query: str) -> str:
    q = re.sub(
        r"\b(please|show|find|get|display|search|give|send|share|fetch|want|need|generate|create|make|draw|me|a|an|some|the|of|for|on|images?|photos?|pictures?|pics?|wallpapers?|logos?|posters?)\b",
        " ",
        query,
        flags=re.IGNORECASE,
    )
    q = re.sub(r"\s+", " ", q).strip(" ?.,:-")
    return q or query.strip()

def _image_answer(query: str, count: int, language: str) -> str:
    subject = _image_search_query(query)
    if count > 0:
        return (
            f"Here are source-linked reference image cards for **{subject}**. Open each card/source URL to verify image rights before reuse; results from license-friendly sources are preferred when available, but rights are not guaranteed."
            if language == "en"
            else f"**{subject}** ke source-linked reference image cards yahan hain. Reuse se pehle har card/source URL open karke image rights verify karo; license-friendly sources prefer kiye gaye hain, par rights guarantee nahi hain."
        )
    return (
        f"I could not fetch image cards for **{subject}** right now. Try again, or ask me to create a prompt for generating one."
        if language == "en"
        else f"Abhi **{subject}** ke image cards fetch nahi ho paaye. Dobara try karo, ya main image generation prompt bana sakta hoon."
    )


def _image_response_metadata() -> dict[str, Any]:
    return {
        "image_cards": {
            "type": "source_linked_reference_images",
            "rights_notice": "Open each source URL to verify license and reuse rights before downloading, saving, or publishing.",
            "license_safe_sources_preferred": ["Wikimedia Commons", "Unsplash", "Pexels", "Pixabay"],
        }
    }

def _clean_answer(text: str) -> str:
    """Remove internal planner/debug text before an answer is shown or saved."""
    out = re.sub(r"\[Response style instructions:[^\]]*\]", "", text, flags=re.DOTALL)
    out = re.sub(r"(?is)<plan\b[^>]*>.*?</plan>", "", out)
    out = re.sub(r"(?is)</?plan\b[^>]*>", "", out)
    out = re.sub(r"(?im)^\s*(Intent verified|Missing Information|Did I answer the user's actual question|Did I ignore important context|Am I repeating myself|Can this answer be shorter|Is a table better|Should I ask a follow-up question)\s*:?[^\n]*\n?", "", out)
    # Citation markers only: "[1]" after a space or punctuation, or at
    # a line start. The old blanket `\[(\d+)\]` also ate code ("a[0]"
    # became "a", "arr[1][2]" became "arr") and years ("[2024]").
    # An index is attached to an identifier or a "]", a year has 4
    # digits, and a real citation index is 1–2 digits — all three
    # stay intact now.
    out = re.sub(r"(?<![\w\]\)])\[(\d{1,2})\]", "", out)
    # Headings with nothing under them (a trailing "## Key points",
    # or one heading straight after another) render as bare labels.
    out = strip_empty_sections(out)
    # Vacuous openers/closers ("As an AI language model…", "I hope this
    # helps!") — the stream path never ran the filler gate (round-4
    # Track 2), so strip them here before the answer is shown/saved.
    out = strip_filler(out)
    # Stock AI phrasing ("It's not just X, it's Y", "delve into",
    # "Let that sink in") — the humanizer rewrite, a no-op on clean
    # text; code, tables, maths, citations and quotes pass through.
    out = humanize_answer(out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def _tag_sources(sources: list[dict[str, Any]], source_type: Literal["knowledge", "web"]) -> list[dict[str, Any]]:
    return [{**item, "source_type": item.get("source_type") or source_type} for item in sources]


def _source_type_for(item: dict[str, Any]) -> Literal["knowledge", "web"]:
    source_type = item.get("source_type")
    if source_type in {"knowledge", "web"}:
        return cast(Literal["knowledge", "web"], source_type)
    url = str(item.get("url", ""))
    return "knowledge" if url.startswith("credon://knowledge/") else "web"


def _source_payload(sources: list[dict[str, Any]]) -> list[dict[str, str]]:
    # Titles are normalised through _source_display_title: a source with
    # a missing/bare ("Source") title renders its domain instead, never
    # the literal word "Source" in the Sources panel.
    return [
        {"title": _source_display_title(item), "url": str(item.get("url", "")), "source_type": _source_type_for(item)}
        for item in sources
    ]


def _source_models(sources: list[dict[str, Any]]) -> list[Source]:
    return [
        Source(title=_source_display_title(item), url=str(item.get("url", "")), source_type=_source_type_for(item))
        for item in sources
    ]


def _merge_sources(primary: list[dict[str, Any]], secondary: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for item in _tag_sources(primary, "knowledge") + _tag_sources(secondary, "web"):
        url = str(item.get("url", ""))
        key = url or str(item.get("title", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


def _query_source_overlap_score(
    query: str,
    source: dict[str, str],
    excluded_terms: frozenset[str] | None = None,
) -> float:
    def _domain_score(url: str) -> float:
        u = (url or "").lower()
        if u.startswith("credon://knowledge/"):
            return 0.95
        if any(token in u for token in ["wikipedia.org", ".edu", ".gov", ".ac."]):
            return 0.9
        if any(token in u for token in ["arxiv.org", "nature.com", "sciencedirect.com", "ieee.org"]):
            return 0.88
        if any(token in u for token in ["medium.com", "quora.com", "reddit.com"]):
            return 0.62
        if u.startswith("http://") or u.startswith("https://"):
            return 0.74
        return 0.5

    # The user's own name words never count as overlap: without this,
    # a same-name stranger's LinkedIn profile "matches" any question
    # asked by a user called Swapnil Shinde (round-4 PDF, Q1–Q3).
    excluded = excluded_terms or frozenset()
    query_words = {
        w for w in re.findall(r"\w{4,}", query.lower()) if w not in excluded
    }
    combined = f"{source.get('title', '')} {source.get('snippet', '')}"
    source_words = set(re.findall(r"\w{4,}", combined.lower()))
    if not query_words or not source_words:
        return 0.0

    overlap = len(query_words & source_words) / max(len(query_words), 1)
    # Zero shared words with the question means zero relevance — no
    # amount of snippet length or domain trust rescues it. The old
    # scorer gave any https URL 0.74 domain points, so a profile page
    # sharing nothing with the question still scored ~0.35 and passed.
    if overlap == 0:
        return 0.0
    snippet = source.get("snippet", "")
    title = source.get("title", "")
    url = source.get("url", "")

    snippet_quality = min(len(snippet) / 320.0, 1.0)
    title_quality = min(len(title) / 80.0, 1.0)
    domain_quality = _domain_score(url)
    # Penalize snippets dominated by symbols/noise.
    noise_chars = len(re.findall(r"[^a-zA-Z0-9\s\.,:\-\(\)\[\]/]", snippet))
    noise_ratio = noise_chars / max(len(snippet), 1)
    noise_penalty = min(noise_ratio * 0.3, 0.2)

    base = (
        (overlap * 0.5)
        + (snippet_quality * 0.2)
        + (title_quality * 0.1)
        + (domain_quality * 0.2)
    )
    return max(0.0, min(1.0, base - noise_penalty))


def _evaluate_sources(
    query: str,
    sources: list[dict[str, str]],
    keep: int = 8,
    excluded_terms: frozenset[str] | None = None,
) -> tuple[list[dict[str, str]], dict[str, float | int]]:
    """Keep only sources that actually relate to the question.

    Drops, in order: social-profile pages (unless the question is
    explicitly about that platform/person), and anything sharing no
    meaningful word with the question (the user's name never counts).
    Returns [] when nothing survives — there is no fallback to "the
    least-bad sources anyway": a study plan with zero relevant sources
    shows NO sources section at all, instead of seven strangers'
    LinkedIn profiles (round-4 PDF, Q1/Q3).
    """
    if not sources:
        return [], {
            "input_sources": 0,
            "selected_sources": 0,
            "avg_score": 0.0,
            "min_selected_score": 0.0,
            "dropped_low_quality": 0,
        }

    query_low = query.lower()
    platform_asked = any(
        token in query_low
        for token in ("linkedin", "github", "instagram", "facebook", "twitter")
    )
    candidates = [
        s for s in sources
        if platform_asked or not _is_profile_like_source(cast(dict[str, Any], s))
    ]
    dropped_profiles = len(sources) - len(candidates)
    if not candidates:
        return [], {
            "input_sources": len(sources),
            "selected_sources": 0,
            "avg_score": 0.0,
            "min_selected_score": 0.0,
            "dropped_low_quality": len(sources),
            "dropped_profile_sources": dropped_profiles,
        }

    scored: list[tuple[float, dict[str, str]]] = []
    for source in candidates:
        score = _query_source_overlap_score(query, source, excluded_terms)
        scored.append((score, source))

    scored.sort(key=lambda item: item[0], reverse=True)
    quality_threshold = 0.12 if len(scored) >= 4 else 0.08
    selected = [item[1] for item in scored[:keep] if item[0] >= quality_threshold]

    top_scores = [item[0] for item in scored[: min(keep, len(scored))]]
    avg_score = sum(top_scores) / max(len(top_scores), 1)
    min_selected_score = min([item[0] for item in scored[: len(selected)]]) if selected else 0.0
    dropped_low_quality = sum(1 for item in scored[:keep] if item[0] < quality_threshold)

    diagnostics: dict[str, float | int] = {
        "input_sources": len(sources),
        "selected_sources": len(selected),
        "avg_score": round(avg_score, 4),
        "min_selected_score": round(float(min_selected_score), 4),
        "dropped_low_quality": dropped_low_quality,
        "dropped_profile_sources": dropped_profiles,
    }
    return selected, diagnostics


_ANSWER_FILTER_STOPWORDS = frozenset(
    """about above after again against all also among and any are because been before being below between
    both but can could did does doing down during each few for from further had has have having here how
    into more most other over same should some such than that their them then there these they this those
    through under until upon very was were what when where which while with within without would your you
    answer question exam please give given make made take show shows step steps first second next last
    part key main important example examples list following below above""".split()
)


def _meaningful_stems(text: str, excluded_terms: frozenset[str] | None = None) -> set[str]:
    """Stemmed content words (len >= 4) of a text, minus stopwords and
    the user's name words. Used to check a source against the answer."""
    excluded = excluded_terms or frozenset()
    stems: set[str] = set()
    for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(word) < 4 or word in _ANSWER_FILTER_STOPWORDS or word in excluded:
            continue
        stem = word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word
        stems.add(stem)
    return stems


def _filter_sources_by_answer(
    answer: str,
    sources: list[dict[str, Any]],
    query: str,
    excluded_terms: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep only sources that actually support a claim in the answer.

    A source survives when its title/snippet shares at least two
    meaningful terms with the final answer (one, when the answer is
    short). The attached document always survives — it is the source
    the user sent, not a search result. Everything else that shares
    nothing with what Credon actually said is dropped: the Q4 export
    listed a facial-feminization-surgery video, an IP patent PDF, a
    GitHub gist and a Purdue dissertation list under practice
    questions about Sustainable Happiness — none of them supports a
    single claim in that answer.
    """
    if not sources:
        return []
    answer_terms = _meaningful_stems(answer, excluded_terms)
    question_terms = _meaningful_stems(query, excluded_terms)
    short_answer = len(answer.split()) < 40
    kept: list[dict[str, Any]] = []
    for source in sources:
        if str(source.get("url") or "") == "" and str(source.get("title") or "") == "Attached document":
            kept.append(source)
            continue
        source_terms = _meaningful_stems(
            f"{source.get('title', '')} {source.get('snippet', '')}",
            excluded_terms,
        )
        shared_with_answer = source_terms & answer_terms
        # A source about the question's subject that the answer also
        # uses is supporting it; a source sharing only question words
        # the answer never used is decoration.
        shared_subject = shared_with_answer & question_terms
        if len(shared_with_answer) >= 2 and (shared_subject or len(shared_with_answer) >= 3):
            kept.append(source)
        elif short_answer and len(shared_with_answer) >= 1 and shared_subject:
            kept.append(source)
    return kept


def _extract_reply_context(query: str, reply_to: str | None) -> tuple[str, str, bool]:
    cleaned = query.strip()
    context = (reply_to or "").strip()
    has_attachment_marker = "[user attached" in cleaned.lower()
    cleaned = re.sub(r"\n?\[User attached[^\]]*\]", "", cleaned, flags=re.IGNORECASE).strip()
    marker = "[replying to previous answer]:"
    lower = cleaned.lower()
    idx = lower.find(marker)
    if idx >= 0:
        head = cleaned[:idx].strip()
        tail = cleaned[idx + len(marker):].strip()
        cleaned = head
        if not context and tail:
            context = tail
    return cleaned, context, has_attachment_marker


def _is_contextual_followup(query: str) -> bool:
    q = query.lower().strip()
    patterns = [
        r"^can you explain this",
        r"^explain this",
        r"^simplify",
        r"^make it simple",
        r"^in simpler terms",
        r"^summarize this",
        r"^tl;dr",
        r"^tell me more",
        r"^more details",
        r"^go deeper",
        r"^continue",
        r"^go on",
    ]
    return any(re.search(p, q) for p in patterns)


def _is_ambiguous_short_followup(query: str) -> bool:
    q = query.lower().strip()
    if len(q.split()) > 5:
        return False
    if q.startswith("for "):
        return True
    return q in {"explain", "simplify", "why", "how", "details", "more", "elaborate", "tell me more", "go deeper", "go on"}


def _is_reference_followup(query: str) -> bool:
    """Detect short deictic follow-ups that usually refer to previous context."""
    q = query.strip().lower()
    if not q:
        return False
    patterns = [
        r"\b(this|that|it|these|those|above|previous|earlier)\b",
        r"\b(explain|summarize|simplify|short|brief|details)\s+(this|that|it)\b",
        r"\babout\s+(this|that|it)\b",
        r"\b(in|from)\s+(this|that)\s+(pdf|file|image|doc|document)\b",
    ]
    if any(re.search(p, q) for p in patterns):
        return True
    return len(q.split()) <= 7 and q in {
        "explain this",
        "summarize this",
        "what about this",
        "what about that",
        "from this pdf",
        "from this image",
    }


def _is_news_query(query: str) -> bool:
    q = query.lower()
    return bool(re.search(r"\b(news|headlines|breaking|current events|latest updates)\b", q))


def _extract_top_n_request(query: str) -> int | None:
    q = query.lower()
    match = re.search(r"\btop\s+(\d{1,2})\b", q)
    if match:
        return max(3, min(50, int(match.group(1))))
    match = re.search(r"\b(\d{1,2})\s+(news|headlines|updates)\b", q)
    if match:
        return max(3, min(50, int(match.group(1))))
    return None


def _is_variation_request(query: str) -> bool:
    q = query.lower()
    patterns = [
        r"\bdifferent answer\b",
        r"\banswer differently\b",
        r"\banother way\b",
        r"\banother perspective\b",
        r"\bdifferent approach\b",
        r"\bdon't repeat\b",
    ]
    return any(re.search(p, q) for p in patterns)


def _safe_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except Exception:
            return default
    return default


def _detail_preference(query: str, transcript: list[dict[str, Any]]) -> Literal["short", "detailed", "default"]:
    q = query.lower()
    short_markers = [
        "short", "brief", "in short", "tldr", "tl;dr", "one line", "2 lines", "summary",
    ]
    detailed_markers = [
        "in detail", "detailed", "deep", "step by step", "elaborate", "full explain", "long answer",
    ]
    if any(marker in q for marker in short_markers):
        return "short"
    if any(marker in q for marker in detailed_markers):
        return "detailed"

    for item in reversed(transcript[-10:]):
        if str(item.get("role", "")).lower() != "user":
            continue
        text = str(item.get("text", "")).lower()
        if any(marker in text for marker in short_markers):
            return "short"
        if any(marker in text for marker in detailed_markers):
            return "detailed"
    return "default"


def _shape_query_for_user_intent(
    query_for_model: str,
    original_query: str,
    transcript: list[dict[str, Any]],
) -> tuple[str, dict[str, object]]:
    detail_pref = _detail_preference(original_query, transcript)
    explicit_top_n = _extract_top_n_request(original_query)
    news_top_n = explicit_top_n if explicit_top_n is not None else (10 if _is_news_query(original_query) else 0)

    hints: list[str] = []
    if detail_pref == "short":
        hints.append("Keep the response concise: 3-5 bullets or one short paragraph.")
    elif detail_pref == "detailed":
        hints.append("Give a detailed, structured response with key highlights and practical points.")

    if news_top_n > 0:
        hints.append(
            f"For this news query, provide Top {news_top_n} updates for today with numbered points, why each matters, and a short source note."
        )

    if _is_math_query(original_query):
        hints.append("For math/problem solving, show step-by-step solution and final answer clearly.")
    if _is_variation_request(original_query):
        hints.append("Provide a meaningfully different angle/approach than earlier responses and avoid repeating the same wording.")

    if not hints:
        return query_for_model, {"detail_preference": detail_pref}

    # The hints are returned in meta for the caller to pass into the
    # SYSTEM message of the model call. They are deliberately NOT
    # appended to the query: fallback answers echo the query back as a
    # heading, so a "[Response style instructions: ...]" block in the
    # query leaked verbatim into user-visible answers.
    meta: dict[str, object] = {
        "detail_preference": detail_pref,
        "style_hints": " ".join(hints),
    }
    if news_top_n > 0:
        meta["news_top_n"] = news_top_n
    return query_for_model, meta


def _is_pdf_reference_query(query: str) -> bool:
    q = query.strip().lower()
    patterns = [
        r"\b(this|that|my|the)\s+pdf\b",
        r"\b(pdf|document|file)\s*(uploaded|upload|above|shared)\b",
        r"\btell\s+me\s+about\s+this\s+pdf\b",
        r"\bsummarize\s+(this|the)\s+pdf\b",
        # British spelling + "document/file", the form users actually
        # type ("Summarise the attached document…"): without these the
        # query falls through to web search for summarizer tools.
        r"\bsummar(is|iz)e\s+(this|the|that|my|attached)\s+(pdf|document|file)\b",
        r"\b(attached|uploaded)\s+(pdf|document|file)\b",
    ]
    return any(re.search(pattern, q) for pattern in patterns)


# ── skills-as-packages hook ───────────────────────────────────────
# Progressive disclosure (agentskills.io shape): on each incoming message,
# match_skill() checks the message against the SKILL.md packages. On a
# confident match ONLY (>= MATCH_THRESHOLD, clear margin over the
# runner-up) the response is annotated with metadata.suggested_skill so
# the UI can offer that skill's entry point. It NEVER changes routing: a
# plain question matches nothing and flows exactly as before. A registry
# failure is swallowed — a broken SKILL.md must not break chat.

def _skill_hint(query: str) -> dict[str, Any] | None:
    """metadata.suggested_skill for a confident skill-intent match, else None."""
    try:
        match = match_skill(query)
    except Exception:
        logger.exception("skill match failed; continuing without a hint")
        return None
    if not match or match.confidence < MATCH_THRESHOLD:
        return None
    skill = match.skill
    return {
        "skill": skill.name,
        "confidence": round(match.confidence, 2),
        "route": skill.route,
        "mode": skill.mode,
        "matched_phrase": match.matched_phrase,
    }


def _csv_summary_reply(doc: str, target_language: str) -> str:
    """Real CSV stats for an attached CSV file, or "" when the text is not
    a parseable table (the caller then falls through to the normal
    document path — never a fake summary)."""
    summary = summarize_csv(doc)
    if not summary.get("ok"):
        return ""
    return render_csv_summary(summary, language=target_language)


# ── attached-document handling ──────────────────────────────────
# The frontend has sent the attached file's extracted text as
# document_context for months — and the backend never read it, so an
# attached PDF was silently ignored ("Answers" went to web search and
# came back about answers.com). These helpers close that gap: the
# document is a first-class source, and a bare instruction aimed at the
# file ("Answers", "Solve them") is answered FROM the file, never by
# searching the web for the instruction word.

_DOCUMENT_TASK_PATTERNS = [
    r"^answers?$",
    r"^answer( them| all| the questions| all questions)?[.!?]*$",
    r"^answer all( the)? questions?[.!?]*$",
    r"^give( me)?( the)? answers?[.!?]*$",
    r"^solve( them| all| all questions)?[.!?]*$",
    r"^do it[.!?]*$",
    r"^answer the questions in (this|the) (document|pdf|file)[.!?]*$",
]


def _is_document_task(query: str) -> bool:
    """A bare instruction aimed at the attached file — the file IS the
    question. Such queries must never go to web search for the
    instruction word itself."""
    q = query.strip().lower()
    return any(re.search(p, q) for p in _DOCUMENT_TASK_PATTERNS)


def _document_context_from_payload(payload: ChatRequest) -> str:
    """The attached file's extracted text. The frontend sends it top-level
    now; older clients send it inside metadata — read both."""
    doc = (getattr(payload, "document_context", "") or "").strip()
    if not doc:
        doc = _meta_str(payload.metadata, "document_context") or ""
    return doc.strip()


def _recent_attached_document(user_id: str) -> str:
    """The user's attached document, recovered from the knowledge
    store, for a follow-up asked AFTER the attach message.

    The frontend clears attachments after every send, so a second
    message ("tell me about it") carries no document_context — the
    backend only still has the file because the attach message also
    ingested it (routes/ingest.py stores the extracted text). Only
    when the user has exactly ONE stored document is it unambiguous
    which file "it" is; with several, guessing would answer from the
    wrong file, so return "" and let the normal follow-up path answer
    from the previous turn instead. Read-only: knowledge_store.py
    itself is not touched.
    """
    try:
        from app.services.knowledge_store import list_user_documents

        docs = list_user_documents(user_id)
    except Exception:
        return ""
    if len(docs) != 1:
        return ""
    text = str((docs[0] or {}).get("text") or "").strip()
    if not text:
        return ""
    title = str((docs[0] or {}).get("title") or "document").strip()
    return f"Document: {title}\n{text[:12000]}"


def _document_source(doc: str) -> dict[str, Any]:
    """The attached file as a first-class source, listed first so
    synthesis grounds on it before web results."""
    return {
        "title": "Attached document",
        "url": "",
        "snippet": doc,
        "source_type": "knowledge",
    }


def _document_unreadable_note(doc: str) -> dict[str, str] | None:
    """When the document context is ONLY the 'no readable text' note the
    frontend adds for scanned/image files, return its kind + filename so
    the reply can say so plainly instead of searching the web."""
    if "Document:" in doc:
        return None
    m = re.search(
        r"The user attached (.+?) \((image|pdf)\), but no readable text could be extracted",
        doc,
    )
    if not m:
        return None
    return {"name": m.group(1).strip(), "kind": m.group(2)}


def _mentions_attached_file(query: str) -> bool:
    q = query.strip().lower()
    return bool(
        re.search(
            r"\b(attached|upload(ed)?|this|the)\b.{0,20}\b(file|pdf|document|image|picture|photo)\b"
            r"|\b(describe|what is in|what's in)\b.{0,20}\b(file|image|picture|photo)\b",
            q,
        )
    )


def _unreadable_document_reply(note: dict[str, str], target_language: str) -> str:
    name = note["name"]
    if note["kind"] == "image":
        # The note only exists when the upload path already tried to
        # read the image (Groq vision first, OCR as a complement) and
        # got nothing back — so say what was tried and what to do next
        # instead of the old "vision didn't return a description",
        # which hid whether anything had even been attempted.
        if target_language == "hinglish":
            return (
                f"Main aapki image **{name}** yahan dekh sakta hoon, lekin usmein likha text abhi padh nahi paaya — "
                "image ko padhne ki koshish ki gayi, par koi readable text nahi mila. "
                "Saaf, achhi roshni wali photo dobara upload karke dekho, ya batao image mein kya likha hai / kya jaanna hai."
            )
        return (
            f"I can see your image **{name}** here, but I couldn't read the text in it just now — "
            "it was sent to be read and no readable text came back. "
            "Try re-uploading a clearer, well-lit photo of the page, or tell me what's written in it / what you want to know about it."
        )
    if target_language == "hinglish":
        return (
            f"**{name}** attach hui hai, lekin usmein se koi readable text nahi mila — "
            "yeh shayad scanned ya image-based PDF hai. Ise padhne ke liye scanned files ke liye "
            "text extraction (OCR) chahiye. Tab tak text-based PDF upload karo to main uske questions ke answers de sakta hoon."
        )
    return (
        f"**{name}** is attached, but I couldn't read any text from it — "
        "it's probably a scanned or image-based PDF. Reading it needs text extraction (OCR) for scanned files. "
        "Until that is switched on, upload a text-based PDF and I'll answer its questions right away."
    )


# ── attached-document summary ─────────────────────────────────────
# "Summarise the attached document and list its key points" is a pure
# document question, but it matched NEITHER the bare-instruction branch
# (_is_document_task: "Answers", "Solve them") NOR the PDF-reference
# gate (_is_pdf_reference_query: American "summarize … pdf" only), so
# the general path searched the verbatim query on the web and returned
# AI-summarizer tool pages (paraphraser.io, scribbr) as sources 2-3+.
# Worse, the model prompt truncates every source snippet to 600 chars
# (generation_v2._build_messages), so of the up-to-12000 chars the
# frontend sends, the model saw only the document's first 600 — the web
# snippets supplied 5x more text than the document itself. This branch
# answers a summary request FROM the document only: no web search, no
# model call, full text used. Deterministic extractive summary on
# purpose — it works when no model key is live, and it cannot dilute
# the document with web results.

_DOCUMENT_SUMMARY_PATTERNS = [
    # "summarise/summarize the attached document", "summarize this pdf"
    r"\bsummar(is|iz)(e|ing|ation)?\b.{0,40}\b(attached|this|the|my|uploaded)\b.{0,20}\b(document|pdf|file|paper|notes?)\b",
    # "summarise this", "summarize it" (refers to the attached file)
    r"\bsummar(is|iz)(e|ing)?\b.{0,25}\b(this|that|it)\b",
    # "key points / main points / overview of the attached document"
    r"\b(summary|key points|main points|takeaways|overview)\b.{0,40}\b(attached|this|the|my|uploaded)\b.{0,20}\b(document|pdf|file|paper|notes?)\b",
    # "what is in / describe / explain the attached document"
    r"\b(what('s| is) in|describe|explain|tell me about)\b.{0,30}\b(attached|this|the|my|uploaded)\b.{0,20}\b(document|pdf|file|paper)\b",
    # "tell me about it", "what is it about?", "describe it", "what
    # does it say" — the user just attached the file, so "it/this/
    # that" can only be the file. The caller only runs this when a
    # document IS attached, so these can never fire on a bare question
    # with no file. Without them the most natural phrasing for "tell
    # me about the file I just attached" missed every document branch
    # and fell through to the model/web path (live 3 Dec 2026:
    # quiz.pdf + "tell me about it" came back as a random web
    # snippet about IDIS, and on the phone as a same-name stranger).
    r"\b(tell me about|what('s| is) (it|this|that) about|what does (it|this|that) say|what('s| is) in (it|this|that))\b",
    r"\b(describe|explain|discuss|summar(is|iz)e)\b.{0,20}\b(it|this|that)\b",
]


def _is_document_summary_request(query: str) -> bool:
    """True when the question is ABOUT the attached file itself — a
    summary / key-points / describe ask — rather than a question that
    merely uses the file as context. The caller only runs this branch
    when a document is actually attached, so a bare "summarise this"
    can only refer to the file."""
    q = query.strip().lower()
    return any(re.search(p, q) for p in _DOCUMENT_SUMMARY_PATTERNS)


# "Make a PDF" — a real document file, never a URL in text. Plain chat
# used to have no handler for this: the model improvised (a DIY fpdf
# script, or prose about the PDF format) and no file was ever
# delivered. The handler in chat_stream() detects the intent and
# generates a structured document PDF into the agent workspace.
_MAKE_PDF_RE = re.compile(
    r"\b(make|create|generate|give me|build|download|prepare|write)\b.{0,60}\b(pdf|cheat[- ]?sheet|quiz)\b",
    re.I,
)


def _is_make_pdf_request(query: str) -> bool:
    """True when the user asks Credon to produce a PDF document.

    "Export this chat as PDF" is excluded — that is the transcript
    export, already served by the downloads modal.
    """
    q = query.strip().lower()
    if "export" in q and ("chat" in q or "conversation" in q):
        return False
    return bool(_MAKE_PDF_RE.search(q))


def _pdf_request_topic(query: str) -> str:
    """The document topic of a "make a PDF" request, with the action
    and format words stripped: "Make a PDF cheat-sheet on
    Photosynthesis" -> "Photosynthesis". Empty when no topic was
    given ("make pdf"), so the caller can ask for one instead of
    generating garbage."""
    q = query.strip()
    q = re.sub(r"(?i)^\s*(please\s+)?(make|create|generate|give\s+me|build|download|prepare|write)\s+", "", q)
    # The topic starts at the first "on / of / about" — everything
    # before it is the request format ("a PDF cheat-sheet"), everything
    # after it is the TOPIC, even when it names a format: in "Make a
    # cheat-sheet on how to create a cheat-sheet quickly" the second
    # "cheat-sheet" is the subject, and the old global strip removed
    # it, leaving "how to create quickly" — which is why that sheet
    # drifted to creating websites and Minecraft builds. "for" only
    # introduces the topic when no on/of/about is present ("make a
    # pdf for HVAC"), because "for me" precedes "on" in requests like
    # "a quiz for me on Thermodynamics".
    m = re.search(r"(?i)\b(on|of|about)\b\s+", q)
    if m:
        q = q[m.end():]
    else:
        m = re.search(r"(?i)\bfor\b\s+", q)
        if m:
            q = q[m.end():]
        else:
            # No preposition: the topic follows the format words
            # directly ("Make a cheat-sheet Photosynthesis").
            q = re.sub(r"(?i)^\s*(a|an|the)\s+(pdf|cheat[- ]?sheet|quiz|notes?)\b", "", q)
            q = re.sub(r"(?i)^\s*(pdf|cheat[- ]?sheet|quiz|notes?)\b", "", q)
    q = re.sub(r"(?i)\s+(for me|please)\s*$", "", q)
    q = re.sub(r"\s+", " ", q)
    q = re.sub(r"[?.!]+$", "", q).strip(" \t-–—:")
    q = q.strip()[:80]
    # A dangling reference ("make a pdf of that") is not a topic — the
    # caller asks for one instead of generating garbage.
    if q.lower() in {"that", "this", "it", "them", "those", "these", "one", "me"}:
        return ""
    return q


_SUMMARY_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "for",
    "with", "by", "at", "from", "as", "is", "are", "was", "were", "be",
    "been", "being", "it", "its", "this", "that", "these", "those",
    "which", "what", "when", "where", "who", "whom", "how", "why",
    "can", "could", "will", "would", "should", "may", "might", "must",
    "have", "has", "had", "do", "does", "did", "not", "no", "yes",
    "if", "then", "than", "so", "such", "into", "over", "under",
    "between", "through", "during", "before", "after", "about",
    "also", "more", "most", "other", "some", "any", "all", "each",
    "one", "two", "per", "via", "using", "used", "use",
}


_PAGE_MARK_RE = re.compile(r"^\[Page\s+(\d+)\s*(?:image:\s*([^\]]+))?\]\s*(.*)$")
_HEADING_NUMBER_RE = re.compile(r"^\d+[\.)]\s+\S")
_HEADING_WORD_RE = re.compile(r"^(chapter|section|part)\s+\d+", re.IGNORECASE)


_KNOWN_SECTION_WORDS = {
    "introduction", "background", "methods", "methodology", "results",
    "discussion", "conclusion", "summary", "overview", "references",
    "appendix", "abstract", "objective", "objectives", "procedure",
    "observations", "analysis", "findings", "recommendations",
}


def _looks_like_heading(line: str) -> bool:
    """A section heading, not a sentence: short, no sentence-ending
    punctuation, numbered ("1. Introduction"), a Chapter/Section
    label, ALL CAPS, or Title Case. Extracted PDF text loses font
    size/weight, so this is heuristic — a false heading only mislabels
    a citation, never content."""
    s = line.strip()
    if not s or len(s) > 80 or len(s) < 3:
        return False
    if s[-1] in ".?!":
        return False
    # An answer line is never a heading: in a Q&A document every
    # "Ans: Gratitude" line is Title Case with no ending punctuation,
    # so the heuristic below promoted each one to a section — the
    # summary's "What's in this document" list then read "CREDON AI,
    # Ans: Gratitude, Ans: Kindness, ..." instead of the document's
    # real structure (live quiz.pdf, 3 Dec 2026).
    if re.match(r"(?i)ans(wer)?\s*:", s):
        return False
    if s.lower().rstrip(":") in _KNOWN_SECTION_WORDS:
        return True
    if _HEADING_NUMBER_RE.match(s) or _HEADING_WORD_RE.match(s):
        return True
    words = s.split()
    if len(words) > 8:
        return False
    if s.isupper() and len(words) >= 2:
        return True
    capped = sum(1 for w in words if w[:1].isupper())
    return capped >= max(2, (len(words) * 3 + 3) // 4)


def _split_line_sentences(line: str, min_len: int = 40, max_len: int = 500) -> list[str]:
    """Split one extracted-text line into clean sentences. Long
    unpunctuated lines (tables, lists) are hard-split near max_len so
    a document with no sentence punctuation still yields usable
    fragments instead of one giant dropped chunk."""
    out: list[str] = []
    for part in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])", line):
        part = re.sub(r"\s+", " ", part).strip()
        while len(part) > max_len:
            cut = part.rfind(" ", 0, max_len)
            cut = cut if cut > min_len else max_len
            out.append(part[:cut].strip())
            part = part[cut:].strip()
        if len(part) >= min_len:
            out.append(part)
    return out


def _parse_document(doc: str, min_len: int = 40, max_len: int = 500) -> dict[str, Any]:
    """Split extracted document text into citable parts — the text
    reader of the multi-tool summary.

    The frontend's pdf.js extraction marks pages as "[Page N]" at the
    start of each page's text, and the ingest vision path marks
    described images as "[Page N image: name]" followed by the
    description — both markers survive into document_context, so every
    sentence keeps its page and its section (from detected headings).
    A "The user shared this page…" tail is link context, not the
    document, and is skipped. Returns {"filename", "sentences",
    "headings", "images"} where each sentence is {"text", "page",
    "section", "is_image"} and each heading is {"name", "page"}.
    """
    parsed: dict[str, Any] = {"filename": "", "sentences": [], "headings": [], "images": []}
    text = (doc or "").strip()
    if not text:
        return parsed
    # A "[Page N]" marker belongs at a line start (that is how the
    # frontend emits it); force it there so a mid-line marker still
    # starts a new page instead of being swallowed into a sentence.
    text = re.sub(r"(?<!\n)\[Page\s+(\d+)", r"\n[Page \1", text)
    page: int | None = None
    section: str | None = None
    image: dict[str, Any] | None = None  # current "[Page N image: name]" block
    seen: set[str] = set()
    first_line = True

    def _add(line: str, is_image: bool, sect: str | None) -> None:
        for s in _split_line_sentences(line, min_len, max_len):
            # Skip fragments dominated by digits/symbols (page numbers,
            # table debris) — they never carry a key point.
            if len(re.findall(r"[^a-zA-Z0-9\s\.,:\-\(\)\[\]/%]", s)) > len(s) * 0.2:
                continue
            key = s.lower()
            if key in seen:
                continue
            seen.add(key)
            parsed["sentences"].append(
                {"text": s, "page": page, "section": sect, "is_image": is_image}
            )

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if first_line and line.startswith("Document:") and len(line) < 200:
            parsed["filename"] = line[len("Document:"):].strip()
            first_line = False
            continue
        first_line = False
        if line.startswith("[Document truncated"):
            continue
        if line.startswith("The user shared this page ("):
            # Link context appended after the document — not the file.
            break
        m = _PAGE_MARK_RE.match(line)
        if m:
            page = int(m.group(1))
            image = None
            if m.group(2):
                image = {"page": page, "name": m.group(2).strip(), "description": ""}
                parsed["images"].append(image)
            line = (m.group(3) or "").strip()
            if not line:
                continue
        if image is not None:
            image["description"] = (image["description"] + " " + line).strip()
            _add(line, True, f"Image: {image['name']}")
            continue
        line = re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", line)
        if _looks_like_heading(line):
            section = line.strip().rstrip(":")
            parsed["headings"].append({"name": section, "page": page})
            continue
        _add(line, False, section)
    return parsed


def _document_sentences(doc: str, min_len: int = 40, max_len: int = 500) -> list[str]:
    """Plain sentence texts of the document (no metadata). Kept for
    callers that only need the text; _summarise_document uses
    _parse_document for citable parts."""
    return [s["text"] for s in _parse_document(doc, min_len, max_len)["sentences"]]


def _sentence_citation(s: dict[str, Any]) -> str:
    """A citation into the document itself — its own page and section,
    never a web URL. "" when neither is known."""
    bits: list[str] = []
    if s.get("page") is not None:
        bits.append(f"p. {s['page']}")
    if s.get("section"):
        bits.append(f"§ {s['section']}")
    return f"({', '.join(bits)})" if bits else ""


def _cite_text(text: str, s: dict[str, Any]) -> str:
    cit = _sentence_citation(s)
    if not cit:
        return text
    if text.endswith("."):
        return text[:-1] + f" {cit}."
    return f"{text} {cit}"


def _document_summary_intent(query: str) -> str:
    """What the user actually asked for — the chat intent of the
    multi-tool summary. "summary" (default), "key_points" (only
    asked for the points), or "describe" (what is in this file)."""
    q = (query or "").strip().lower()
    has_summary_verb = bool(re.search(r"\bsummar(is|iz)(e|ing|ation)?\b|\boverview\b", q))
    has_key_points = bool(re.search(r"\b(key|main|important)\s+points?\b|\btakeaways?\b", q))
    has_describe = bool(re.search(r"\bwhat('s| is) in\b|\bdescribe\b|\bexplain\b|\btell me about\b", q))
    if has_summary_verb or (not has_key_points and not has_describe):
        return "summary"
    if has_key_points:
        return "key_points"
    return "describe"


def _summarise_document(doc: str, target_language: str, query: str = "") -> str:
    """Multi-tool summary of the attached document's own text — no web
    search, no model call, full text used (not the first 600 chars the
    model prompt would see):

    - text reader: _parse_document splits the extracted text into
      sentences, keeping each sentence's page ([Page N] markers from
      the frontend) and section (detected headings);
    - image reader: "[Page N image: name]" blocks (ingest vision
      descriptions) are parsed as image entries and their description
      sentences join the pool, cited as image content;
    - relations/patterns: repeated concepts (term frequency), the
      document's structure (headings in order), and how sections
      connect (terms each section picks up from the previous one);
    - chat intent: _document_summary_intent shapes which part leads.

    Every summary sentence and key point carries a citation into the
    document itself (p. N, § Section) — never a web URL. Returns ""
    only when the document has no usable text at all."""
    parsed = _parse_document(doc)
    sentences = parsed["sentences"]
    if not sentences:
        # No sentence-shaped text (short fragments, lists, tables):
        # fall back to raw chunks so the answer still comes from the
        # document instead of falling through to web search.
        flat = re.sub(r"\s+", " ", (doc or "").strip())
        if not flat:
            return ""
        chunks = [flat[i:i + 500].strip() for i in range(0, min(len(flat), 2000), 500)]
        sentences = [
            {"text": c, "page": None, "section": None, "is_image": False}
            for c in chunks if len(c) >= 10
        ]
        if not sentences:
            return ""
    filename = parsed["filename"]
    name_bit = f" **{filename}**" if filename else " your attached document"
    if len(sentences) == 1:
        single = sentences[0]
        intro = (
            f"Here is what{name_bit} says:\n\n"
            if target_language != "hinglish"
            else f"Aapke attached document{name_bit} mein yeh likha hai:\n\n"
        )
        return f"{intro}{_cite_text(single['text'], single)}"

    # Term frequency over content words — the relations layer.
    freq: dict[str, int] = {}
    first_seen: dict[str, int] = {}
    for idx, s in enumerate(sentences):
        for w in re.findall(r"[a-z]{4,}", s["text"].lower()):
            if w not in _SUMMARY_STOPWORDS:
                freq[w] = freq.get(w, 0) + 1
                first_seen.setdefault(w, idx)
    top_terms = sorted(freq, key=lambda w: (-freq[w], first_seen[w]))[:8]

    def _score(s: dict[str, Any], idx: int) -> float:
        words = [w for w in re.findall(r"[a-z]{4,}", s["text"].lower()) if w not in _SUMMARY_STOPWORDS]
        if not words:
            return 0.0
        score = sum(freq.get(w, 0) for w in words) / (len(words) ** 0.5)
        if idx < 3:
            score *= 1.15  # the lead usually states the topic
        return score

    scored = sorted(
        ((_score(s, idx), idx, s) for idx, s in enumerate(sentences)),
        key=lambda t: -t[0],
    )
    if not scored or scored[0][0] <= 0:
        scored = [(1.0, idx, s) for idx, s in enumerate(sentences)]
    ranked = scored
    summary_idx = {idx for _, idx, _ in ranked[:3]}
    summary = [s for idx, s in enumerate(sentences) if idx in summary_idx]
    key_points = [s for _, idx, s in ranked[3:9] if idx not in summary_idx]
    key_points.sort(key=lambda s: sentences.index(s))

    # A question paper / quiz is Q&A-shaped: its real structure is
    # the question list, not the headings the heuristic finds. List
    # the questions (with their answers when the document gives them)
    # first, and skip the heading list below — for a quiz it only
    # repeats the same lines as fake sections.
    question_lines: list[str] = []
    for _q in _extract_document_questions(doc):
        _q_text = str(_q.get("text") or "").strip()
        _ans_m = re.search(r"\s+Ans:\s*(.+)$", _q_text)
        if _ans_m:
            question_lines.append(
                f"{_q['label']} {_q_text[: _ans_m.start()].strip()} — Ans: {_ans_m.group(1).strip()}{_q.get('marks') or ''}"
            )
        elif _q_text:
            question_lines.append(f"{_q['label']} {_q_text}{_q.get('marks') or ''}")
    has_questions = len(question_lines) >= 4

    # Structure: headings in document order, with pages when known.
    structure = ""
    if parsed["headings"]:
        items = []
        for h in parsed["headings"]:
            items.append(f"{h['name']}" + (f" (p. {h['page']})" if h.get("page") is not None else ""))
        structure = "\n".join(f"{i + 1}. {item}" for i, item in enumerate(items))

    # Key concepts: the most repeated content terms.
    concepts = ", ".join(top_terms) if top_terms else ""

    # How the sections connect: terms each section picks up from the
    # previous section with sentences — derived, never invented.
    connections: list[str] = []
    sections_in_order: list[str] = []
    for s in sentences:
        sect = s.get("section")
        if sect and sect not in sections_in_order and not s.get("is_image"):
            sections_in_order.append(sect)
    for prev, cur in zip(sections_in_order, sections_in_order[1:]):
        prev_terms = {
            w for s in sentences if s.get("section") == prev
            for w in re.findall(r"[a-z]{4,}", s["text"].lower())
            if w in set(top_terms)
        }
        cur_terms = {
            w for s in sentences if s.get("section") == cur
            for w in re.findall(r"[a-z]{4,}", s["text"].lower())
            if w in set(top_terms)
        }
        shared = sorted(prev_terms & cur_terms)[:4]
        if shared:
            connections.append(f"§ {cur} picks up {', '.join(shared)} from § {prev}")
    connections_text = "; ".join(connections)

    # Images in the document (vision descriptions, when supplied).
    images_text = ""
    if parsed["images"]:
        bits = []
        for img in parsed["images"]:
            desc = (img.get("description") or "").strip()
            first = desc.split(".")[0].strip()
            bits.append(
                f"- p. {img['page']}, {img['name']}: {first}." if first else f"- p. {img['page']}, {img['name']}"
            )
        images_text = "\n".join(bits)

    intent = _document_summary_intent(query)
    if target_language == "hinglish":
        intro = f"Aapke attached document{name_bit} ka summary:"
        summary_body = " ".join(_cite_text(s["text"], s) for s in summary)
        points_body = "\n".join(f"- {_cite_text(s['text'], s)}" for s in key_points)
        parts: list[tuple[str, str]] = [
            ("**Summary**", summary_body),
            ("**Key points**", points_body),
        ]
    else:
        intro = f"Here is a summary of{name_bit}:"
        summary_body = " ".join(_cite_text(s["text"], s) for s in summary)
        points_body = "\n".join(f"- {_cite_text(s['text'], s)}" for s in key_points)
        parts = [
            ("**Summary**", summary_body),
            ("**Key points**", points_body),
        ]
    # Empty bodies are dropped at the join below.
    if intent == "key_points":
        parts = list(reversed(parts))
    if has_questions:
        parts.insert(
            0,
            ("**Questions in this document**", "\n".join(f"- {line}" for line in question_lines)),
        )
    if structure and not has_questions:
        if intent == "describe":
            parts.insert(0, ("**What's in this document**", structure))
        else:
            parts.append(("**Structure**", structure))
    if concepts:
        parts.append(("**Key concepts**", concepts))
    if connections_text:
        parts.append(("**How the sections connect**", connections_text))
    if images_text:
        parts.append(("**Images in the document**", images_text))
    lines = [intro] + [f"{head}\n{body}" for head, body in parts if body.strip()]
    return "\n\n".join(lines)


def _extract_document_questions(doc: str) -> list[dict[str, str]]:
    """Pull the question list out of a question paper (PYQ). Matches
    Q-labels like Q1(a)/Q2(b) up to the '(N marks)' marker, and falls back
    to standalone 'What/Why/Explain…' questions. Returns at most 10."""
    text = re.sub(r"\s+", " ", doc)
    questions: list[dict[str, str]] = []
    label_re = re.compile(r"Q\s*\d+\s*\([a-zA-Z]\)|Q\s*\d+\s*[-–:.]")
    marks = list(label_re.finditer(text))
    for idx, m in enumerate(marks[:10]):
        start = m.start()
        end = marks[idx + 1].start() if idx + 1 < len(marks) else len(text)
        chunk = text[start:end].strip()
        mark_m = re.search(r"\(\s*(\d+)\s*marks?\s*\)", chunk)
        marks_text = f" ({mark_m.group(1)} marks)" if mark_m else ""
        # Drop a trailing exam header ("Summer 2022 — DBMS (BTAIC402),")
        # that belongs to the next question's line.
        chunk = re.sub(r"\s*(Summer|Winter)\s+\d{4}\s*[—–-].*?,\s*$", "", chunk)
        # Drop a trailing generator footer ("Generated by Credon AI |
        # Page 1/1"): the last question's chunk runs to the end of the
        # text, so the footer would otherwise ride along as part of
        # its answer (quiz.pdf Q10, 3 Dec 2026).
        chunk = re.sub(r"\s*Generated by\b.*?\|\s*Page\s*\d+\s*/\s*\d+\s*$", "", chunk)
        chunk = re.sub(r"\(\s*\d+\s*marks?\s*\)\s*$", "", chunk).strip()
        label = m.group(0).strip()
        body = chunk[len(label):].strip(" :–—-")
        if len(body) < 8:
            continue
        questions.append({"label": label, "text": body, "marks": marks_text})
    if questions:
        return questions
    # Fallback: standalone questions.
    for sent in re.split(r"(?<=[.?])\s+", text):
        s = sent.strip()
        if len(s) < 15 or len(questions) >= 8:
            continue
        if re.match(r"(?i)(what|why|how|explain|illustrate|discuss|compare|define|describe|state|list|distinguish)\b", s):
            questions.append({"label": f"Q{len(questions) + 1}", "text": s, "marks": ""})
    return questions


def _clean_document_question(qtext: str) -> str:
    """Strip exam metadata from a PYQ question before it is searched
    with or synthesised from: the 'Q1(a)' label, '(6 marks)', 'Summer
    2022'. Those tokens pollute the search query and the term overlap —
    live, they skewed retrieval toward PYQ/file-system pages instead of
    DBMS definitions, so Q1(a) came back unanswered while Q1(b) worked.
    Display keeps the original text; only retrieval/synthesis use this."""
    q = qtext.strip()
    q = re.sub(r"^Q\s*\d+\s*\([a-zA-Z]\)\s*", "", q)
    q = re.sub(r"^Q\s*\d+\s*[-–:.]\s*", "", q)
    q = re.sub(r"\(\s*\d+\s*marks?\s*\)", "", q)
    q = re.sub(r"\b(Summer|Winter)\s+\d{4}\b", "", q)
    return re.sub(r"\s+", " ", q).strip()


def _answer_document_task(doc: str, query: str, target_language: str) -> tuple[str, list[dict[str, Any]]]:
    """Answer the questions inside the attached document. The document
    supplies the QUESTIONS; web retrieval supplies the answers (the model
    path does the full job when a model key exists — this is the honest
    no-model version). Returns (markdown answer, web sources used).

    Retrieval is two-phase: one shared pool from the FIRST question asked
    naturally (a same-subject paper is covered by one pool), then a
    per-question retrieval for anything the pool could not answer.
    The raw document head is NEVER the search query — "Q1(a)... (6 marks)
    Summer 2022" returns nothing useful from a search engine, and a bare
    keyword dump ("DBMS") fails the same way. Natural questions retrieve.
    """
    from app.services.credon_brain import _answer_from_sources_improved

    questions = _extract_document_questions(doc)
    if not questions:
        return "", []
    first = questions[0]
    # Pool query: the first question's FIRST clause only ("What is DBMS?").
    # The full multi-part question ("What is DBMS? Explain the need...
    # Write any three applications...") gets re-shaped inside retrieval
    # into a keyword dump and returns junk; a short natural question
    # retrieves clean definition pages.
    _first_clean = _clean_document_question(f"{first['label']} {first['text']}")
    _first_clause = _first_clean.split("?")[0].strip()
    pool_query = (_first_clause + "?") if _first_clause else _first_clean
    pool = _tag_sources(retrieve_sources(pool_query, max_results=8), "web")
    all_web: list[dict[str, Any]] = list(pool)
    answered: list[str] = []
    unanswered: list[str] = []
    for q in questions[:8]:
        qtext = f"{q['label']} {q['text']}"
        clean_q = _clean_document_question(qtext)
        try:
            ans = _answer_from_sources_improved(clean_q, pool, target_language, context_text=doc[:1500])
        except Exception:
            ans = ""
        if not ans or _is_honest_fallback(ans):
            # This question needs its own sources — retrieve on the
            # question itself, asked naturally, and retry once. The retry
            # uses the question's FIRST clause only ("What is DBMS?"):
            # for the first question the pool query IS the full question,
            # so retrying the full text would be a wasted duplicate call.
            first_clause = clean_q.split("?")[0].strip()
            retry_q = (first_clause + "?") if first_clause else clean_q
            if retry_q != pool_query:
                try:
                    own = _tag_sources(retrieve_sources(retry_q, max_results=6), "web")
                except Exception:
                    own = []
                if own:
                    all_web.extend(own)
                    try:
                        ans = _answer_from_sources_improved(clean_q, own, target_language, context_text=doc[:1500])
                    except Exception:
                        ans = ""
        if not ans or _is_honest_fallback(ans):
            unanswered.append(f"{q['label']} — {q['text'][:100]}")
            continue
        answered.append(f"**{q['label']} — {q['text']}{q['marks']}**\n{ans}")
    if not answered and not unanswered:
        return "", all_web
    lines = ["Here are the answers to the questions in your document:\n"]
    lines.extend(answered)
    if unanswered:
        lines.append(
            "\nI couldn't verify an answer for these from the sources I found — ask me about one on its own and I'll dig deeper:\n"
            + "\n".join(f"- {u}" for u in unanswered)
        )
    return "\n\n".join(lines), all_web


def _latest_non_user_context(transcript: list[dict[str, Any]], current_query: str) -> str:
    """Get latest useful context from transcript excluding current user echo."""
    normalized_current = current_query.strip().lower()
    for item in reversed(transcript):
        role = str(item.get("role", "")).lower()
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        if role == "assistant":
            return text
        if role == "user" and text.lower() != normalized_current:
            return text
    return ""


def _contextual_query(query: str, transcript: list[dict[str, Any]]) -> str:
    """Augment ambiguous follow-ups with nearby transcript context for retrieval/generation."""
    if not (
        _is_reference_followup(query)
        or _is_ambiguous_short_followup(query)
        or _is_contextual_followup(query)
    ):
        return query
    context = _latest_non_user_context(transcript, query)
    if not context:
        return query
    # Preserve newlines (code in follow-ups keeps its formatting) and
    # truncate by whole lines instead of flattening to one line.
    compact_lines: list[str] = []
    total = 0
    for line in context.strip().split("\n"):
        if compact_lines and total + len(line) + 1 > 700:
            break
        compact_lines.append(line)
        total += len(line) + 1
    compact = "\n".join(compact_lines)
    return f"{query}\n\nContext from previous chat: {compact}"


def _is_numbered_followup(query: str) -> tuple[bool, int]:
    """Detect numbered follow-up selection like '1', '2', 'first', 'second', 'yes'."""
    q = query.strip().lower()
    # Direct number
    if q in {"1", "2", "3"}:
        return True, int(q)
    # Words
    word_map = {"first": 1, "second": 2, "third": 3, "one": 1, "two": 2, "three": 3}
    if q in word_map:
        return True, word_map[q]
    # "yes" means first suggestion
    if q in {"yes", "yeah", "yep", "sure", "ok", "okay", "go ahead"}:
        return True, 1
    # "option 1", "number 2", etc.
    m = re.match(r"(?:option|number|#)\s*(\d)", q)
    if m:
        return True, int(m.group(1))
    return False, 0


def _resolve_numbered_followup(
    number: int, transcript: list[dict[str, Any]]
) -> str | None:
    """Extract the Nth suggestion from the last assistant message.
    Checks stored metadata suggestions first, then falls back to text extraction."""
    for item in reversed(transcript):
        if item.get("role") == "assistant":
            # Check stored suggestions in metadata first
            meta = item.get("metadata")
            if isinstance(meta, dict):
                stored = meta.get("suggestions")  # type: ignore[union-attr]
                if isinstance(stored, list) and 1 <= number <= len(stored):  # type: ignore[arg-type]
                    return str(stored[number - 1])  # type: ignore[arg-type]
            # Fallback: extract from text
            text: str = item.get("text", "")
            suggestions = extract_suggestions(text)
            if 1 <= number <= len(suggestions):
                return suggestions[number - 1]
            break
    return None


def _apply_cross_check(
    query: str,
    answer: str,
    sources: list[dict[str, str]],
    thinking: str,
    model_used: str,
    confidence: str,
) -> tuple[str, str]:
    """Cross-check the answer and adjust confidence.
    Returns (adjusted_answer, adjusted_confidence)."""
    report = validate_answer(query, answer, sources, thinking, model_used)
    # If cross-check says low but we had many sources, trust the sources
    if report["confidence"] == "low" and len(sources) >= 3:
        return answer, "medium"
    if not report["valid"]:
        return answer, "low"
    return answer, report["confidence"] if report["confidence"] != confidence else confidence


def _maybe_prefer_brain_answer(
    query: str,
    model_answer: str,
    sources: list[dict[str, str]],
    target_language: str,
    thinking: str,
    model_used: str,
) -> tuple[str, str]:
    """The real model's answer always wins.

    The old behaviour let a fuzzy-matched canned Brain answer replace
    the model's answer when the Brain scored higher — that is how
    confident, off-topic answers reached users. Kept as a function so
    call sites do not change.
    """
    return model_answer, "model"


def _latest_assistant_context(transcript: list[dict[str, str]]) -> str:
    for item in reversed(transcript):
        if item.get("role") == "assistant":
            text = item.get("text", "").strip()
            if text:
                return text
    return ""


# ── Models endpoint ──────────────────────────────────────────────

@router.get("/models")
def get_models() -> dict[str, object]:
    """Return the public Credon model family.
    All provider routing and orchestration happens internally."""
    # The endpoint reflects the single-model registry in models.py.
    models = list_available_models()
    default_model = next((model for model in models if model.get("default") is True), models[0])
    return {
        "models": models,
        "default": default_model["id"],
    }


# ── Non-streaming chat ──────────────────────────────────────────

@router.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest) -> ChatResponse:
    start = perf_counter()
    cleaned_query, reply_context, has_attachment_marker = _extract_reply_context(payload.query, payload.reply_to)
    # Skills hook: computed once per message; annotates the response on a
    # confident match only and never changes routing (see _skill_hint).
    skill_hint = _skill_hint(cleaned_query)
    target_language = cast(
        Literal["en", "hinglish"],
        payload.language if payload.language != "auto" else detect_language(cleaned_query),
    )
    product_mode = _meta_str(payload.metadata, "product_mode")
    answer_style = _meta_str(payload.metadata, "answer_style")

    save_message(payload.user_id, payload.session_id, "user", cleaned_query)
    transcript = get_transcript(payload.user_id, payload.session_id)
    working_query = _contextual_query(cleaned_query, transcript)
    working_query, code_mode_active = _code_enhanced_query(working_query, payload.code_mode)
    working_query, intent_meta = _shape_query_for_user_intent(working_query, cleaned_query, transcript)
    # Style hints (concise/detailed/news/math/…) go into the model call's
    # SYSTEM message only — never into the user-visible query text.
    style_hints = str(intent_meta.get("style_hints", "") or "")
    working_query = _with_user_profile(working_query, payload.metadata)
    # ORDER 1 — no user-facing web-search toggle anymore: the backend
    # decides per question (decision_policy.should_search_web). The
    # request's use_web is IGNORED — a stale client sending use_web
    # must not be able to force a name search. The decision is made
    # once, up front, so the cache key and every branch below agree.
    auto_use_web, _auto_search_reason = should_search_web(
        cleaned_query,
        has_pdf=bool(_document_context_from_payload(payload)),
        has_attachment=has_attachment_marker,
    )
    # ORDER 2a — retrieval NEVER sees the [USER_PROFILE] block: the
    # name in it turned every question into a search for the user's
    # name (round-4 PDF: seven same-name LinkedIn/Instagram/GitHub
    # profiles as "sources" for a study plan). The model still gets
    # the profile in working_query; retrieval gets the question only.
    # retrieve_sources strips the block again as defence-in-depth.
    retrieval_query = _strip_user_profile_block(working_query)
    # The user's name words never count as source relevance (2b).
    name_terms = _profile_name_terms(payload.metadata)
    cache_key = _response_cache_key(
        user_id=payload.user_id,
        query=cleaned_query,
        language=target_language,
        use_web=auto_use_web,
        deep_think=payload.deep_think,
        code_mode=code_mode_active,
        detail_pref=str(intent_meta.get("detail_preference", "default")),
        news_top_n=_safe_int(intent_meta.get("news_top_n", 0), 0),
        product_mode=product_mode,
        answer_style=answer_style,
    )

    agent_plan = manager_plan(cleaned_query, use_web=auto_use_web, deep_think=payload.deep_think, code_mode=payload.code_mode)

    followup_mode = (
        _is_contextual_followup(cleaned_query)
        or _is_ambiguous_short_followup(cleaned_query)
        or _is_reference_followup(cleaned_query)
    )
    if followup_mode and not reply_context:
        reply_context = _latest_assistant_context(transcript)

    # Never serve a cached answer when a file is attached with this
    # message: the cache is keyed on the query, so a cached "Answers"
    # from before the file was attached would ignore the document.
    # The same holds for a bare document ask with NO file in this
    # request ("Answers", "tell me about it" as a follow-up): the
    # answer depends on the document recovered below, which is not in
    # the cache key either.
    if (
        not followup_mode
        and not reply_context
        and not has_attachment_marker
        and not _document_context_from_payload(payload)
        and not _is_document_summary_request(cleaned_query)
        and not _is_document_task(cleaned_query)
    ):
        cached = _response_cache_get(cache_key)
        if cached:
            cached_answer = str(cached.get("answer", "")).strip()
            if cached_answer:
                save_message(
                    payload.user_id,
                    payload.session_id,
                    "assistant",
                    cached_answer,
                    thinking=str(cached.get("thinking", "")),
                    confidence=str(cached.get("confidence", "medium")),
                    sources=cast(list[dict[str, str]], cached.get("sources", [])),
                    images=cast(list[dict[str, str]], cached.get("images", [])),
                    metadata={
                        "routing": {
                            "selected_route": "response_cache",
                            "reason": "recent_similar_query",
                            "score": 1.0,
                        },
                        "intent": intent_meta,
                    },
                )
                elapsed = int((perf_counter() - start) * 1000)
                return ChatResponse(
                    answer=cached_answer,
                    language=target_language,
                    confidence=cast(Literal["high", "medium", "low"], cached.get("confidence", "medium")),
                    sources=_source_models(cast(list[dict[str, Any]], cached.get("sources", []))),
                    images=[ImageResult(**img) for img in cast(list[dict[str, str]], cached.get("images", []))] if cached.get("images") else [],
                    suggestions=cast(list[str], cached.get("suggestions", [])),
                    thinking=str(cached.get("thinking", "")),
                    latency_ms=elapsed,
                    metadata={
                        "routing": {"selected_route": "response_cache", "reason": "recent_similar_query", "score": 1.0},
                        **({"suggested_skill": skill_hint} if skill_hint else {}),
                    },
                )

    # Numbered follow-up detection: "1", "2", "yes" → resolve to suggestion
    is_numbered, follow_number = _is_numbered_followup(cleaned_query)
    if is_numbered:
        resolved = _resolve_numbered_followup(follow_number, transcript)
        if resolved:
            cleaned_query = resolved
            followup_mode = False  # Treat as a fresh query

    if has_attachment_marker and not reply_context and not followup_mode:
        attachment_message = (
            "I can help with your image, but I currently received only an attachment marker, not the actual image bytes. "
            "Please add a short description of what is in the image (or send an image URL), and I will explain it clearly."
            if target_language == "en"
            else "Main image help kar sakta hoon, lekin abhi mujhe sirf attachment marker mila hai, actual image bytes nahi. "
            "Image ka short description do (ya image URL bhejo), phir main clearly explain karunga."
        )
        save_message(payload.user_id, payload.session_id, "assistant", attachment_message)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=attachment_message,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "attachment_guard", "reason": "missing_attachment_bytes", "score": 1.0}},
        )

    # ── attached document ──
    # Placed BEFORE the follow-up branch: a question about the file just
    # attached ("What is in the attached file?") looks like a contextual
    # follow-up, and that path would answer from the previous turn instead
    # of the file.
    # The file's text was sent but never read until now. A bare instruction
    # ("Answers") is answered FROM the file; an unreadable file gets the
    # honest can't-read reply instead of a web search.
    doc = _document_context_from_payload(payload)
    if not doc and not reply_context and (
        _is_document_summary_request(cleaned_query) or _is_document_task(cleaned_query)
    ):
        # Follow-up asked AFTER the attach message: the file rides no
        # longer with this request (the frontend clears attachments on
        # send), but the attach message ingested it. Recover it when it
        # is unambiguous; with a previous assistant turn to answer from
        # (reply_context) the follow-up branch below keeps that instead.
        doc = _recent_attached_document(payload.user_id)
    if doc:
        unreadable = _document_unreadable_note(doc)
        if unreadable and (_is_document_task(cleaned_query) or _mentions_attached_file(cleaned_query)):
            reply = _unreadable_document_reply(unreadable, target_language)
            save_message(payload.user_id, payload.session_id, "assistant", reply)
            elapsed = int((perf_counter() - start) * 1000)
            return ChatResponse(
                answer=reply,
                language=target_language,
                confidence="low",
                sources=[Source(title="Attached document", url="")],
                images=[],
                suggestions=[],
                thinking="",
                latency_ms=elapsed,
                metadata={"routing": {"selected_route": "document_unreadable", "reason": "attached_file_has_no_readable_text", "score": 1.0}},
            )
        if _is_document_task(cleaned_query):
            doc_answer, doc_sources = _answer_document_task(doc, cleaned_query, target_language)
            if doc_answer:
                save_message(payload.user_id, payload.session_id, "assistant", doc_answer)
                elapsed = int((perf_counter() - start) * 1000)
                return ChatResponse(
                    answer=doc_answer,
                    language=target_language,
                    confidence="low",
                    sources=_source_models([_document_source(doc)] + doc_sources),
                    images=[],
                    suggestions=[],
                    thinking="",
                    latency_ms=elapsed,
                    metadata={"routing": {"selected_route": "document_task", "reason": "answer_questions_in_attached_document", "score": 1.0}},
                )

    # ── attached CSV (csv-summarizer skill) ──
    # An attached CSV + a summarise/analyse ask (or a bare instruction
    # aimed at the file) is answered FROM the file itself — real column
    # stats, no model, no web search. Placed after the document-task
    # branch so a PYQ paper is never mistaken for a spreadsheet.
    if doc and looks_like_csv(doc) and (
        (skill_hint and skill_hint["skill"] == "csv-summarizer")
        or _is_document_task(cleaned_query)
        or _mentions_attached_file(cleaned_query)
    ):
        csv_reply = _csv_summary_reply(doc, target_language)
        if csv_reply:
            csv_hint: dict[str, Any] = (
                skill_hint
                if skill_hint and skill_hint["skill"] == "csv-summarizer"
                else {
                    "skill": "csv-summarizer",
                    "confidence": 1.0,
                    "route": "POST /api/v1/chat (query + document_context = CSV text)",
                    "mode": "chat",
                    "matched_phrase": "",
                }
            )
            save_message(payload.user_id, payload.session_id, "assistant", csv_reply)
            elapsed = int((perf_counter() - start) * 1000)
            return ChatResponse(
                answer=csv_reply,
                language=target_language,
                confidence="high",
                sources=[Source(title="Attached document", url="")],
                images=[],
                suggestions=["Which column has the highest average?", "Summarise one column for me"],
                thinking="",
                latency_ms=elapsed,
                metadata={
                    "routing": {"selected_route": "csv_skill", "reason": "attached_csv_summarised_from_file", "score": 1.0},
                    "suggested_skill": csv_hint,
                },
            )

    # ── attached document: summary request ──
    # A pure document-summary question ("Summarise the attached
    # document and list its key points") must be answered FROM the file
    # and must never consult web search: the general path below searches
    # the verbatim query and returns summarizer-tool pages, which then
    # dilute the document in the prompt. Placed after the CSV branch so
    # a CSV still gets real column stats, and before the follow-up
    # branch so the file — not the previous turn — is the source.
    # No model call either: the extractive summary uses the full
    # document text, which the model prompt would truncate to 600 chars.
    if doc and _is_document_summary_request(cleaned_query):
        unreadable = _document_unreadable_note(doc)
        if unreadable:
            reply = _unreadable_document_reply(unreadable, target_language)
            save_message(payload.user_id, payload.session_id, "assistant", reply)
            elapsed = int((perf_counter() - start) * 1000)
            return ChatResponse(
                answer=reply,
                language=target_language,
                confidence="low",
                sources=[Source(title="Attached document", url="")],
                images=[],
                suggestions=[],
                thinking="",
                latency_ms=elapsed,
                metadata={"routing": {"selected_route": "document_unreadable", "reason": "attached_file_has_no_readable_text", "score": 1.0}},
            )
        summary = _summarise_document(doc, target_language, cleaned_query)
        if summary:
            save_message(payload.user_id, payload.session_id, "assistant", summary)
            elapsed = int((perf_counter() - start) * 1000)
            return ChatResponse(
                answer=summary,
                language=target_language,
                confidence="high",
                sources=[Source(title="Attached document", url="")],
                images=[],
                suggestions=["Explain one key point in more detail", "What questions could come from this document?"],
                thinking="",
                latency_ms=elapsed,
                metadata={"routing": {"selected_route": "document_summary", "reason": "summary_built_from_attached_document", "score": 1.0}},
            )

    if followup_mode and reply_context and not _is_pdf_reference_query(cleaned_query):
        chosen_model = payload.model or _choose_internal_model(cleaned_query, False)
        followup_answer = generate_followup_from_context(
            cleaned_query,
            reply_context,
            target_language,
            model=chosen_model,
        )
        answer = _clean_answer(followup_answer)
        save_message(payload.user_id, payload.session_id, "assistant", answer)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=answer,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "followup_generation", "reason": "contextual_followup", "score": 1.0}},
        )

    from app.services.conversation_health import enforce_three_turn_rule_if_applicable
    health_stop = enforce_three_turn_rule_if_applicable(cleaned_query, transcript)
    if health_stop:
        save_message(payload.user_id, payload.session_id, "assistant", health_stop)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=health_stop,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "conversation_health_stop", "reason": "three_turn_rule", "score": 1.0}},
        )

    profile_update = profile_update_acknowledgement(cleaned_query, transcript, target_language)
    if profile_update:
        save_message(payload.user_id, payload.session_id, "assistant", profile_update)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=profile_update,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "profile_update_ack", "reason": "first_person_profile_update", "score": 1.0}},
        )

    memory_answer = memory_based_answer(cleaned_query, transcript, target_language)
    if memory_answer:
        save_message(payload.user_id, payload.session_id, "assistant", memory_answer)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=memory_answer,
            language=target_language,
            confidence="high",
            sources=[],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "memory_shortcut", "reason": "memory_match", "score": 1.0}},
        )

    # Personal profile questions should not trigger web search.
    personal_fallback = personal_query_fallback(cleaned_query, transcript, target_language)
    if personal_fallback:
        save_message(payload.user_id, payload.session_id, "assistant", personal_fallback)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=personal_fallback,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "personal_fallback", "reason": "profile_query", "score": 1.0}},
        )

    # ORDER 2d — "Why aren't you talking about my subject" and other
    # about-me questions: answer ONLY from the user's own saved
    # profile, with NO web sources. The shipped defect answered from
    # same-name strangers' LinkedIn/GitHub profiles and attributed
    # Deloitte / PitchBook / Java / Spring Boot expertise to him.
    if is_about_me_query(cleaned_query):
        about_me = _about_me_answer(cleaned_query, payload.metadata, target_language)
        save_message(payload.user_id, payload.session_id, "assistant", about_me)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=about_me,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "about_me_profile_only", "reason": "about_me_uses_saved_profile_only", "score": 1.0}},
        )

    # Self-referential questions ("What do you do", "Who are you") are
    # answered deterministically and never trigger web search — search
    # engines return a song/person/company of that name, never Credon.
    self_answer = answer_self_question(cleaned_query)
    if self_answer:
        save_message(payload.user_id, payload.session_id, "assistant", self_answer)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=self_answer,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            suggestions=["Do exam prep from my notes", "What can you do in Agent mode?", "Export this chat as PDF"],
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "self_question", "reason": "self_referential_query", "score": 1.0}},
        )

    news = news_answer(cleaned_query, target_language, max_items=_safe_int(intent_meta.get("news_top_n", 6), 6) or 6)
    if news:
        news_reply, news_sources, news_meta = news
        metadata = {"routing": {"selected_route": "news_agent", "reason": "free_gdelt_news", "score": 1.0}, "agent_plan": agent_plan, **news_meta}
        save_message(payload.user_id, payload.session_id, "assistant", news_reply, confidence="high", sources=news_sources, metadata=metadata)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(answer=news_reply, language=target_language, confidence="high", sources=[Source(title=s["title"], url=s["url"]) for s in news_sources], images=[], suggestions=["Explain headline 1 simply", "Show only India-related updates", "Give a timeline"], thinking="News Agent used GDELT free API.", latency_ms=elapsed, metadata=metadata)

    weather = weather_answer(cleaned_query, target_language, payload.latitude, payload.longitude)
    if weather:
        weather_reply, weather_sources, weather_meta = weather
        metadata = {"routing": {"selected_route": "weather_agent", "reason": "free_open_meteo", "score": 1.0}, "agent_plan": agent_plan, **weather_meta}
        save_message(payload.user_id, payload.session_id, "assistant", weather_reply, confidence="high", sources=weather_sources, metadata=metadata)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(answer=weather_reply, language=target_language, confidence="high", sources=[Source(title=s["title"], url=s["url"]) for s in weather_sources], images=[], suggestions=["Show hourly rain chances", "What about tomorrow?"], thinking="Weather Agent used Open-Meteo free API.", latency_ms=elapsed, metadata=metadata)

    # Real-time queries (time, date, day) — answered instantly from system clock
    if _is_realtime_query(cleaned_query):
        realtime_reply = _realtime_response(cleaned_query, target_language)
        save_message(payload.user_id, payload.session_id, "assistant", realtime_reply)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=realtime_reply,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            suggestions=[],
            thinking="Real-time query — answered from system clock.",
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "realtime_shortcut", "reason": "realtime_query", "score": 1.0}},
        )

    if _is_direct_image_request(cleaned_query):
        image_query = _image_search_query(cleaned_query)
        raw_images = search_images(image_query, max_results=6)
        image_reply = _image_answer(cleaned_query, len(raw_images), target_language)
        image_sources = [
            {"title": img.get("title") or img.get("source_url") or "Image source", "url": img.get("source_url") or img.get("image_url") or ""}
            for img in raw_images
            if img.get("source_url") or img.get("image_url")
        ]
        metadata = {
            "routing": {"selected_route": "image_search", "reason": "direct_image_request", "score": 1.0},
            "agent_plan": manager_plan(cleaned_query, use_web=True, deep_think=False, code_mode=False),
            **_image_response_metadata(),
        }
        save_message(
            payload.user_id, payload.session_id, "assistant", image_reply,
            confidence="high" if raw_images else "low",
            sources=image_sources,
            images=raw_images,
            metadata=metadata,
        )
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=image_reply,
            language=target_language,
            confidence="high" if raw_images else "low",
            sources=[Source(title=s["title"], url=s["url"]) for s in image_sources],
            images=[ImageResult(**img) for img in raw_images],
            suggestions=["Show more images", "Create an image generation prompt", "Find official sources"],
            thinking="Image request detected — searched image results.",
            latency_ms=elapsed,
            metadata=metadata,
        )

    greeting_reply = _greeting_response(cleaned_query, target_language)
    if greeting_reply:
        save_message(payload.user_id, payload.session_id, "assistant", greeting_reply)
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=greeting_reply,
            language=target_language,
            confidence="high",
            sources=[],
            images=[],
            suggestions=[],
            thinking="",
            latency_ms=elapsed,
            metadata={"routing": {"selected_route": "greeting_shortcut", "reason": "simple_greeting_or_intro", "score": 1.0}},
        )

    instant_mode = (not auto_use_web) and (not payload.deep_think)
    if instant_mode:
        # No Brain shortcut: the real model answers, even with web off.
        # If it cannot, generate_grounded_answer returns an honest fallback.
        # The attached document rides along as the FIRST (and here only)
        # source: this used to pass [] unconditionally, so in the default
        # chat mode — web off, Think off, i.e. every normal message —
        # the file was dropped entirely before the answer was built
        # (live 3 Dec 2026: quiz.pdf + "tell me about it" answered
        # from a random web snippet while the document sat unused).
        # Only the narrow task/summary branches above ever saw the
        # file; every other question about it ("What is Q3's answer?")
        # hit this branch with no document at all.
        instant_sources = [_document_source(doc)] if doc else []
        chosen_model = payload.model or _choose_internal_model(cleaned_query, False)
        fast_answer = generate_grounded_answer(
            working_query,
            instant_sources,
            target_language,
            model=chosen_model,
            thinking="",
            product_mode=product_mode,
            answer_style=answer_style,
            style_hints=style_hints or None,
        )
        answer = _clean_answer(fast_answer)
        # Deterministic rescue: if the model produced no usable answer
        # for an arithmetic question, compute it directly instead of
        # reporting "couldn't verify" for a sum the Brain does exactly.
        if _is_honest_fallback(answer) or not answer.strip():
            rescued = _rescue_math_answer(cleaned_query)
            if rescued:
                answer = rescued
        suggestions = extract_suggestions(answer, query=cleaned_query)
        answer = trim_answer_suggestions(answer)
        instant_confidence: Literal["high", "medium", "low"] = "low" if _is_honest_fallback(answer) else "high"
        save_message(payload.user_id, payload.session_id, "assistant", answer, sources=_source_payload(instant_sources))
        if not _is_honest_fallback(answer):
            learn_from_conversation(cleaned_query, answer, "high")
        elapsed = int((perf_counter() - start) * 1000)
        return ChatResponse(
            answer=answer,
            language=target_language,
            confidence=instant_confidence,
            sources=_source_models(instant_sources),
            images=[],
            suggestions=suggestions,
            thinking="",
            latency_ms=elapsed,
            metadata={
                "routing": {"selected_route": "instant_mode", "reason": "web_off_deepthink_off", "score": 1.0},
                **({"suggested_skill": skill_hint} if skill_hint else {}),
            },
        )

    has_model = _has_available_model()

    quick_knowledge = _tag_sources(retrieve_knowledge_context(payload.user_id, retrieval_query, top_k=3), "knowledge") if not _is_greeting(cleaned_query) else []
    if quick_knowledge:
        quick_knowledge, _ = _evaluate_sources(cleaned_query, quick_knowledge, keep=3, excluded_terms=name_terms)
    # Routing is scored on the user's question, not the shaped
    # working_query: the [USER_PROFILE] block and intent shaping in
    # working_query inflate complexity and break arithmetic detection,
    # so a sum scored as "general" and never reached the Brain.
    quick_score, quick_reason, quick_diagnostics = _routing_score(
        cleaned_query,
        quick_knowledge,
        has_model=has_model,
        use_web=auto_use_web,
    )
    # Deterministic intents (greeting / arithmetic) bypass the 0.78
    # score gate: the score can never reach it for them — a short
    # arithmetic question tops out near 0.76 with no knowledge sources
    # and a model available (even "hi" scores 0.775) — so the gate
    # silently disabled the Brain-first route it was meant to enable.
    # The Brain answer is only used when credon_answer actually
    # returns one; otherwise the code below falls through to model
    # generation unchanged. profile_recall keeps the gate: its Brain
    # answer is a fuzzy knowledge match, not a deterministic
    # computation. The Brain gets the bare question too: the profile
    # block in working_query used to defeat _try_math (digits in it)
    # and the length check in the deterministic-short path.
    quick_route = _should_try_brain_first(cleaned_query) and (
        quick_score >= 0.78
        or _routing_intent(cleaned_query) in {"greeting", "arithmetic"}
    )

    if quick_route:
        _log_routing("credon_answer", quick_reason, quick_score, quick_diagnostics)
        brain_answer = credon_answer(cleaned_query, sources=quick_knowledge or None, target_language=target_language)
        if brain_answer:
            answer = _clean_answer(brain_answer)
            quick_knowledge = _filter_sources_by_answer(answer, quick_knowledge, cleaned_query, name_terms)
            save_message(payload.user_id, payload.session_id, "assistant", answer)
            learn_from_conversation(cleaned_query, answer, "high")
            elapsed = int((perf_counter() - start) * 1000)
            return ChatResponse(
                answer=answer,
                language=target_language,
                confidence="high",
                sources=_source_models(quick_knowledge),
                images=[],
                latency_ms=elapsed,
                metadata={"routing": {"selected_route": "credon_answer", **quick_diagnostics}},
            )

    _log_routing("model_generation", quick_reason, quick_score, quick_diagnostics)

    retrieval_allowed = not _is_greeting(cleaned_query)
    master_mode_active = auto_use_web and payload.deep_think and code_mode_active
    use_web = (
        auto_use_web
        and retrieval_allowed
        and not is_personal_query(cleaned_query)
        and not is_about_me_query(cleaned_query)
        and not followup_mode
        and not _is_pdf_reference_query(cleaned_query)
        and (not code_mode_active or master_mode_active)
    )
    chosen_model = payload.model or _choose_internal_model(cleaned_query, use_web)

    knowledge_results = _tag_sources(retrieve_knowledge_context(payload.user_id, retrieval_query, top_k=4 if payload.deep_think else 3), "knowledge") if retrieval_allowed else []
    web_results = _tag_sources(retrieve_sources(
        retrieval_query,
        max_results=_web_result_budget(cleaned_query, deep_think=payload.deep_think),
    ), "web") if use_web else []
    merged_results = _merge_sources(knowledge_results, web_results)
    results, eval_diag = _evaluate_sources(cleaned_query, merged_results, excluded_terms=name_terms)

    # Attached document grounds the answer first (see the document branch
    # above): the file the user sent outranks web results.
    if doc:
        results = [_document_source(doc)] + results

    if len(results) >= 4:
        confidence = "high"
    elif len(results) >= 2:
        confidence = "medium"
    else:
        confidence = "low"

    # No Brain fallback when the model is unavailable: fall through to
    # model generation, which returns an honest "couldn't verify" answer
    # instead of a confident canned one.
    # Thinking step
    thinking = think_about_sources(working_query, results, model=chosen_model) if payload.deep_think else ""

    raw_model_answer = generate_grounded_answer(
        working_query, results, target_language,
        model=chosen_model, thinking=thinking,
        product_mode=product_mode, answer_style=answer_style,
        style_hints=style_hints or None,
    )
    model_answer = _clean_answer(raw_model_answer)

    if payload.deep_think:
        answer, arbitration_source = _maybe_prefer_brain_answer(
            working_query,
            model_answer,
            results,
            target_language,
            thinking,
            chosen_model,
        )
    else:
        answer, arbitration_source = model_answer, "model"

    # Deterministic rescue (same rule as the stream path): when the
    # model produced no usable answer for an arithmetic question,
    # compute it directly instead of reporting "couldn't verify" for
    # a sum the Brain can do exactly.
    if _is_honest_fallback(answer) or not answer.strip():
        rescued = _rescue_math_answer(cleaned_query, thinking)
        if rescued:
            answer = rescued
            arbitration_source = "deterministic_math"

    # Extract suggestions + trim from selected answer
    suggestions = extract_suggestions(answer, query=cleaned_query)
    answer = trim_answer_suggestions(answer)

    # Cross-check answer quality
    if payload.deep_think or len(results) >= 2:
        answer, confidence = _apply_cross_check(
            working_query, answer, results, thinking, chosen_model, confidence
        )

    # Honest fallback answers must never report high confidence, no matter
    # how many sources were retrieved — the count above is set before the
    # answer exists. The 1 Dec review showed every failing fallback at
    # "high"; a fallback that says it couldn't verify is a "low".
    if _is_honest_fallback(answer):
        confidence = "low"

    # ORDER 2b — only sources that support a claim in the FINAL answer
    # are shown or saved. Everything downstream (response, cache,
    # transcript, chat-export PDF) reads `results` from here, so a
    # filtered-out source can never resurface in the export.
    results = _filter_sources_by_answer(answer, results, cleaned_query, name_terms)
    eval_diag = {**eval_diag, "selected_sources_after_answer_filter": len(results)}
    sources_payload = _source_payload(results)
    route_meta = {
        "routing": {
            "selected_route": "model_generation",
            "score": round(quick_score, 4),
            "reason": quick_reason,
        },
        "mode": {"code_mode": code_mode_active, "master_mode": master_mode_active},
        "intent": intent_meta,
        "agent_plan": agent_plan,
        "answer_arbitration": {"chosen": arbitration_source},
        "evaluator": eval_diag,
        **({"suggested_skill": skill_hint} if skill_hint else {}),
    }
    # Image search for visual queries
    images: list[ImageResult] = []
    if use_web and _is_visual_query_local(cleaned_query):
        raw_images = search_images(cleaned_query, max_results=3)
        images = [ImageResult(**img) for img in raw_images]

    save_message(
        payload.user_id, payload.session_id, "assistant", answer,
        thinking=thinking, confidence=confidence,
        sources=sources_payload,
        images=[img.model_dump() for img in images],
        metadata={**route_meta, "suggestions": suggestions},
    )
    # Self-learning: save this Q&A so Credon gets smarter
    learn_from_conversation(cleaned_query, answer, confidence)

    elapsed = int((perf_counter() - start) * 1000)

    _response_cache_set(
        cache_key,
        {
            "answer": answer,
            "confidence": confidence,
            "sources": sources_payload,
            "images": [img.model_dump() for img in images],
            "suggestions": suggestions,
            "thinking": thinking,
        },
    )

    return ChatResponse(
        answer=answer,
        language=target_language,
        confidence=confidence,  # type: ignore[arg-type]
        sources=_source_models(results),
        images=images,
        suggestions=suggestions,
        thinking=thinking,
        latency_ms=elapsed,
        metadata={**route_meta, **(_image_response_metadata() if images else {})},
    )


# ── Streaming SSE endpoint ───────────────────────────────────────

@router.post("/chat/stream")
def chat_stream(payload: ChatRequest):
    """SSE endpoint with thinking → searching → answering stages."""
    start = perf_counter()
    cleaned_query, reply_context, has_attachment_marker = _extract_reply_context(payload.query, payload.reply_to)
    # Skills hook (same as the sync endpoint): annotates the final done
    # event on a confident match only; never changes routing.
    skill_hint = _skill_hint(cleaned_query)
    target_language = cast(
        Literal["en", "hinglish"],
        payload.language if payload.language != "auto" else detect_language(cleaned_query),
    )
    product_mode = _meta_str(payload.metadata, "product_mode")
    answer_style = _meta_str(payload.metadata, "answer_style")

    save_message(payload.user_id, payload.session_id, "user", cleaned_query)
    transcript = get_transcript(payload.user_id, payload.session_id)
    working_query = _contextual_query(cleaned_query, transcript)
    working_query, code_mode_active = _code_enhanced_query(working_query, payload.code_mode)
    working_query, intent_meta = _shape_query_for_user_intent(working_query, cleaned_query, transcript)
    # Style hints (concise/detailed/news/math/…) go into the model call's
    # SYSTEM message only — never into the user-visible query text.
    style_hints = str(intent_meta.get("style_hints", "") or "")
    working_query = _with_user_profile(working_query, payload.metadata)
    # ORDER 1 — same auto-decision as the sync endpoint: the request's
    # use_web is ignored; the backend decides per question.
    auto_use_web, _auto_search_reason = should_search_web(
        cleaned_query,
        has_pdf=bool(_document_context_from_payload(payload)),
        has_attachment=has_attachment_marker,
    )
    # ORDER 2a — retrieval never sees the [USER_PROFILE] block.
    retrieval_query = _strip_user_profile_block(working_query)
    name_terms = _profile_name_terms(payload.metadata)
    cache_key = _response_cache_key(
        user_id=payload.user_id,
        query=cleaned_query,
        language=target_language,
        use_web=auto_use_web,
        deep_think=payload.deep_think,
        code_mode=code_mode_active,
        detail_pref=str(intent_meta.get("detail_preference", "default")),
        news_top_n=_safe_int(intent_meta.get("news_top_n", 0), 0),
        product_mode=product_mode,
        answer_style=answer_style,
    )

    agent_plan = manager_plan(cleaned_query, use_web=auto_use_web, deep_think=payload.deep_think, code_mode=payload.code_mode)

    followup_mode = (
        _is_contextual_followup(cleaned_query)
        or _is_ambiguous_short_followup(cleaned_query)
        or _is_reference_followup(cleaned_query)
    )
    if followup_mode and not reply_context:
        reply_context = _latest_assistant_context(transcript)

    # Never serve a cached answer when a file is attached with this
    # message: the cache is keyed on the query, so a cached "Answers"
    # from before the file was attached would ignore the document.
    # The same holds for a bare document ask with NO file in this
    # request (see the sync handler): the answer depends on the
    # document recovered below, which is not in the cache key either.
    if (
        not followup_mode
        and not reply_context
        and not has_attachment_marker
        and not _document_context_from_payload(payload)
        and not _is_document_summary_request(cleaned_query)
        and not _is_document_task(cleaned_query)
    ):
        cached = _response_cache_get(cache_key)
        if cached and str(cached.get("answer", "")).strip():
            cached_answer = str(cached.get("answer", "")).strip()
            cached_conf = cast(Literal["high", "medium", "low"], str(cached.get("confidence", "medium")))
            cached_sources = cast(list[dict[str, str]], cached.get("sources", []))
            cached_images = cast(list[dict[str, str]], cached.get("images", []))
            cached_suggestions = cast(list[str], cached.get("suggestions", []))
            cached_thinking = str(cached.get("thinking", ""))
            save_message(
                payload.user_id,
                payload.session_id,
                "assistant",
                cached_answer,
                thinking=cached_thinking,
                confidence=cached_conf,
                sources=cached_sources,
                images=cached_images,
                metadata={
                    "routing": {
                        "selected_route": "response_cache_stream",
                        "reason": "recent_similar_query",
                        "score": 1.0,
                    },
                    "intent": intent_meta,
                },
            )
            elapsed = int((perf_counter() - start) * 1000)

            def _cached_events():
                if cached_thinking:
                    yield f"data: {_json.dumps({'type': 'thinking', 'content': cached_thinking})}\n\n"
                if cached_sources or cached_images:
                    yield f"data: {_json.dumps({'type': 'sources', 'sources': cached_sources, 'confidence': cached_conf, 'images': cached_images})}\n\n"
                yield f"data: {_json.dumps({'type': 'token', 'content': cached_answer})}\n\n"
                yield f"data: {_json.dumps({'type': 'done', 'confidence': cached_conf, 'sources': cached_sources, 'images': cached_images, 'suggestions': cached_suggestions, 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'response_cache_stream', 'reason': 'recent_similar_query', 'score': 1.0}}})}\n\n"

            return StreamingResponse(_cached_events(), media_type="text/event-stream")

    # Numbered follow-up detection: "1", "2", "yes" → resolve to suggestion
    is_numbered, follow_number = _is_numbered_followup(cleaned_query)
    if is_numbered:
        resolved = _resolve_numbered_followup(follow_number, transcript)
        if resolved:
            cleaned_query = resolved
            followup_mode = False

    if has_attachment_marker and not reply_context and not followup_mode:
        attachment_message = (
            "I can help with your image, but I currently received only an attachment marker, not the actual image bytes. "
            "Please add a short description of what is in the image (or send an image URL), and I will explain it clearly."
            if target_language == "en"
            else "Main image help kar sakta hoon, lekin abhi mujhe sirf attachment marker mila hai, actual image bytes nahi. "
            "Image ka short description do (ya image URL bhejo), phir main clearly explain karunga."
        )
        save_message(payload.user_id, payload.session_id, "assistant", attachment_message)
        elapsed = int((perf_counter() - start) * 1000)

        def _attachment_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': attachment_message})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'attachment_guard_stream', 'reason': 'missing_attachment_bytes', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_attachment_events(), media_type="text/event-stream")

    from app.services.conversation_health import enforce_three_turn_rule_if_applicable
    health_stop = enforce_three_turn_rule_if_applicable(cleaned_query, transcript)
    if health_stop:
        save_message(payload.user_id, payload.session_id, "assistant", health_stop)
        elapsed = int((perf_counter() - start) * 1000)
        def _health_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': health_stop})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'conversation_health_stop_stream', 'reason': 'three_turn_rule', 'score': 1.0}}})}\n\n"
        return StreamingResponse(_health_events(), media_type="text/event-stream")

    # ── attached document (same branch as the non-stream handler) ──
    # Placed BEFORE the follow-up branch: a question about the file just
    # attached ("What is in the attached file?") looks like a contextual
    # follow-up, and that path would answer from the previous turn instead
    # of the file.
    doc = _document_context_from_payload(payload)
    if not doc and not reply_context and (
        _is_document_summary_request(cleaned_query) or _is_document_task(cleaned_query)
    ):
        # Same follow-up recovery as the non-stream handler (see there):
        # the file is gone from this request but was ingested with the
        # attach message; recover it when it is the user's only document.
        doc = _recent_attached_document(payload.user_id)
    if doc:
        unreadable = _document_unreadable_note(doc)
        if unreadable and (_is_document_task(cleaned_query) or _mentions_attached_file(cleaned_query)):
            reply = _unreadable_document_reply(unreadable, target_language)
            save_message(payload.user_id, payload.session_id, "assistant", reply)
            elapsed = int((perf_counter() - start) * 1000)

            def _doc_unreadable_events():
                yield f"data: {_json.dumps({'type': 'token', 'content': reply})}\n\n"
                yield f"data: {_json.dumps({'type': 'done', 'confidence': 'low', 'sources': [{'title': 'Attached document', 'url': '', 'source_type': 'knowledge'}], 'images': [], 'suggestions': [], 'thinking': '', 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'document_unreadable', 'reason': 'attached_file_has_no_readable_text', 'score': 1.0}}})}\n\n"

            return StreamingResponse(_doc_unreadable_events(), media_type="text/event-stream")
        if _is_document_task(cleaned_query) and _extract_document_questions(doc):
            def _doc_task_events():
                yield f"data: {_json.dumps({'type': 'status', 'stage': 'thinking', 'message': 'Reading your document...'})}\n\n"
                doc_answer, doc_sources = _answer_document_task(doc, cleaned_query, target_language)
                if not doc_answer:
                    doc_answer = (
                        "I found questions in your document but couldn't reach the sources to answer them — "
                        "please try again in a moment."
                    )
                src_payload = _source_payload([_document_source(doc)] + doc_sources)
                save_message(payload.user_id, payload.session_id, "assistant", doc_answer)
                elapsed = int((perf_counter() - start) * 1000)
                yield f"data: {_json.dumps({'type': 'sources', 'sources': src_payload, 'confidence': 'low', 'images': []})}\n\n"
                yield f"data: {_json.dumps({'type': 'token', 'content': doc_answer})}\n\n"
                yield f"data: {_json.dumps({'type': 'done', 'confidence': 'low', 'sources': src_payload, 'images': [], 'suggestions': [], 'thinking': '', 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'document_task', 'reason': 'answer_questions_in_attached_document', 'score': 1.0}}})}\n\n"

            return StreamingResponse(_doc_task_events(), media_type="text/event-stream")
        # ── attached document: summary request (same branch as the
        # non-stream handler) ──
        # A pure document-summary question is answered FROM the file
        # only: no web search (the verbatim query returns summarizer
        # tool pages) and no model call (the prompt would truncate the
        # document to 600 chars). The unreadable case is already
        # handled above when the query mentions the file; the bare
        # "summarise this" form is covered here.
        if _is_document_summary_request(cleaned_query):
            unreadable = _document_unreadable_note(doc)
            reply = (
                _unreadable_document_reply(unreadable, target_language)
                if unreadable
                else _summarise_document(doc, target_language, cleaned_query)
            )
            if reply:
                src_payload = _source_payload([_document_source(doc)])
                save_message(payload.user_id, payload.session_id, "assistant", reply)
                elapsed = int((perf_counter() - start) * 1000)
                route = "document_unreadable" if unreadable else "document_summary"

                def _doc_summary_events(reply=reply, src_payload=src_payload, elapsed=elapsed, route=route):
                    yield f"data: {_json.dumps({'type': 'sources', 'sources': src_payload, 'confidence': 'high' if route == 'document_summary' else 'low', 'images': []})}\n\n"
                    yield f"data: {_json.dumps({'type': 'token', 'content': reply})}\n\n"
                    yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high' if route == 'document_summary' else 'low', 'sources': src_payload, 'images': [], 'suggestions': [], 'thinking': '', 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': route, 'reason': 'summary_built_from_attached_document' if route == 'document_summary' else 'attached_file_has_no_readable_text', 'score': 1.0}}})}\n\n"

                return StreamingResponse(_doc_summary_events(), media_type="text/event-stream")

# ── "make a PDF" — a real document file, never a URL in text ──
    # Plain chat had no handler for this: the model improvised (a DIY
    # fpdf script, or prose about the PDF format) and no file was ever
    # delivered. Detect the intent here, generate a structured document
    # PDF into the agent workspace, and deliver it as a file
    # attachment. Placed after the document branches so a summary ask
    # keeps its dedicated path, and before the general model path.
    if _is_make_pdf_request(cleaned_query):
        from app.routes.agent import (
            _derive_quiz_explanations,
            _extract_exam_structured,
            _extract_json,
            _file_download_url,
            _workspace,
        )
        from app.services.doc_generator import (
            build_cheat_sheet_prompt,
            generate_cheat_sheet_pdf,
            generate_notes_pdf,
            generate_pyq_pdf,
            normalize_cheat_sheet_points,
            parse_cheat_sheet_json,
        )

        q_lower = cleaned_query.lower()
        kind = "quiz" if "quiz" in q_lower else ("cheat" if "cheat" in q_lower else "notes")
        topic = _pdf_request_topic(cleaned_query)
        doc_text = doc  # attached document text ("" when none attached)

        def _pdf_reply_events(
            answer: str,
            file_infos: list[dict[str, Any]],
            srcs: list[dict[str, Any]],
            route: str,
            confidence: str = "high",
        ):
            src_payload = _source_payload(srcs)
            save_message(
                payload.user_id,
                payload.session_id,
                "assistant",
                answer,
                confidence=cast(Literal["high", "medium", "low"], confidence),
                sources=src_payload,
                files=file_infos,
                metadata={"routing": {"selected_route": route, "reason": "make_pdf_request", "score": 1.0}},
            )
            elapsed = int((perf_counter() - start) * 1000)

            def _events(
                answer=answer,
                file_infos=file_infos,
                src_payload=src_payload,
                elapsed=elapsed,
                route=route,
                confidence=confidence,
            ):
                yield f"data: {_json.dumps({'type': 'token', 'content': answer})}\n\n"
                for fi in file_infos:
                    yield f"data: {_json.dumps({'type': 'file', 'file': fi})}\n\n"
                yield f"data: {_json.dumps({'type': 'done', 'confidence': confidence, 'sources': src_payload, 'images': [], 'suggestions': [], 'thinking': '', 'latency_ms': elapsed, 'files': file_infos, 'metadata': {'routing': {'selected_route': route, 'reason': 'make_pdf_request', 'score': 1.0}}})}\n\n"

            return StreamingResponse(_events(), media_type="text/event-stream")

        if not topic:
            reply = (
                "What should the PDF be about? Tell me the topic and I'll make it — "
                "for example, \"Make a PDF cheat-sheet on Photosynthesis\"."
            )
            return _pdf_reply_events(reply, [], [], "make_pdf_no_topic")

        slug = re.sub(r"[^A-Za-z0-9]+", "-", topic).strip("-")[:30] or "document"
        if doc_text:
            sources: list[dict[str, Any]] = [
                {"title": "Attached document", "url": "", "snippet": doc_text[:6000], "source_type": "knowledge"}
            ]
            from_doc = True
        else:
            # No user toggle anymore: the backend decides whether the
            # PDF topic needs the web (a "latest …" topic searches;
            # a plain topic is built from knowledge).
            _pdf_needs_web, _ = should_search_web(topic)
            sources = retrieve_sources(topic, max_results=3 if kind != "notes" else 5) if _pdf_needs_web else []
            from_doc = False
        doc_note = " I built it from the document you attached." if from_doc else ""
        from datetime import datetime as _dt

        file_infos: list[dict[str, Any]] = []
        ws = _workspace(payload.user_id, payload.session_id)

        def _write_pdf(name: str, pdf_bytes: bytes) -> dict[str, Any]:
            (ws / name).write_bytes(pdf_bytes)
            return {
                "path": name,
                "size": len(pdf_bytes),
                "preview": f"[binary file, {len(pdf_bytes)} bytes]",
                "download_url": _file_download_url(payload.user_id, payload.session_id, name),
            }

        if kind in ("cheat", "quiz"):
            # Canonical cheat-sheet prompt: every point explained, never
            # bare one-line points. Quiz items ride along in the same JSON.
            prompt = build_cheat_sheet_prompt(topic, from_document=from_doc)
            if kind == "quiz":
                prompt += (
                    '\nAlso include "quiz": [{"question": "...", "answer": "...", '
                    '"explanation": "One line: why this is the answer."}] '
                    "with exactly 10 quiz items in the same JSON object. "
                    "Every quiz answer needs its one-line explanation of WHY it is the "
                    "answer — a bare answer with no explanation is not acceptable."
                )
            raw = generate_grounded_answer(prompt, sources, target_language, model=None, thinking="")
            points: list[str | dict[str, Any]] = []
            quiz: list[dict[str, str]] = []
            how_to_use = ""
            common_mistakes: list[str] | None = None
            parsed = _extract_json(raw or "")
            if isinstance(parsed, dict):
                points = normalize_cheat_sheet_points(parsed.get("cheat_sheet_points"))
                how_to_use = str(parsed.get("how_to_use") or "")
                common_mistakes = [str(m) for m in (parsed.get("common_mistakes") or []) if str(m).strip()]
                quiz = [
                    {
                        "question": str(item.get("question") or "").strip()[:400],
                        "answer": str(item.get("answer") or "").strip()[:400],
                        "explanation": str(item.get("explanation") or item.get("why") or "").strip()[:400],
                    }
                    for item in (parsed.get("quiz") or [])
                    if isinstance(item, dict) and str(item.get("question") or "").strip()
                ][:10]
            if len(points) < 3:
                # Lenient retry: the model may have used a different
                # key spelling ("cheatsheetpoints"), a trailing comma,
                # or prose around the JSON — all of which the strict
                # extractor rejects. Without this the raw JSON fell
                # through to a notes PDF and printed literally
                # (shipped notes-how-to-create-quickly.pdf).
                tolerant = parse_cheat_sheet_json(raw or "")
                if tolerant:
                    points = normalize_cheat_sheet_points(tolerant.get("cheat_sheet_points")) or points
                    how_to_use = str(tolerant.get("how_to_use") or "") or how_to_use
                    tolerant_mistakes = [str(m) for m in (tolerant.get("common_mistakes") or []) if str(m).strip()]
                    common_mistakes = tolerant_mistakes or common_mistakes
                    tolerant_quiz = [
                        {
                            "question": str(item.get("question") or "").strip()[:400],
                            "answer": str(item.get("answer") or "").strip()[:400],
                            "explanation": str(item.get("explanation") or item.get("why") or "").strip()[:400],
                        }
                        for item in (tolerant.get("quiz") or [])
                        if isinstance(item, dict) and str(item.get("question") or "").strip()
                    ][:10]
                    quiz = tolerant_quiz or quiz
            if len(points) < 3 or (kind == "quiz" and len(quiz) < 5):
                # Second chance: the model may have answered in markdown
                # sections instead of JSON — the agent's extractor parses those.
                points2, quiz2 = _extract_exam_structured(raw or "")
                points = points or points2
                quiz = quiz or quiz2
            if kind == "quiz" and quiz:
                # Backfill missing explanations from the cheat-sheet
                # points (same-document grounding, no invention) so a
                # quiz never ships bare answers when the model omits
                # the "explanation" field.
                quiz = _derive_quiz_explanations(quiz, points)
            if len(points) >= 3 and (kind == "cheat" or len(quiz) >= 5):
                sheet_bytes = generate_cheat_sheet_pdf(
                    title=topic, points=points, subject="",
                    how_to_use=how_to_use, common_mistakes=common_mistakes,
                )
                file_infos.append(_write_pdf(f"cheat-sheet-{slug}.pdf", sheet_bytes))
                if kind == "quiz":
                    quiz_bytes = generate_pyq_pdf(f"{topic} — Quiz", quiz, "")
                    file_infos.append(_write_pdf(f"quiz-{slug}.pdf", quiz_bytes))
                made = "a cheat-sheet and a quiz" if kind == "quiz" else "a cheat-sheet"
                reply = f"Here's your PDF — {made} on {topic}.{doc_note} Tap the file below to download it."
                return _pdf_reply_events(reply, file_infos, sources, "make_pdf")
            if len(raw or "") >= 100:
                # Structured extraction failed but the model did write
                # usable content — deliver it as a notes PDF instead of
                # failing outright.
                pdf_bytes = generate_notes_pdf(
                    title=f"Study Notes: {topic}",
                    content=raw,
                    subject="",
                    metadata={"generated": _dt.now().strftime("%B %d, %Y")},
                )
                file_infos.append(_write_pdf(f"notes-{slug}.pdf", pdf_bytes))
                reply = f"Here's your PDF — notes on {topic}.{doc_note} Tap the file below to download it."
                return _pdf_reply_events(reply, file_infos, sources, "make_pdf")
            reply = (
                "I couldn't generate the PDF content just now — the model didn't return anything usable. "
                "Please try again in a moment."
            )
            return _pdf_reply_events(reply, [], sources, "make_pdf_failed", confidence="low")

        notes_prompt = (
            f"Generate detailed study notes on: {topic}\n\n"
            "Structure with Key Concepts, Important Points, Examples, Common Mistakes, Quick Revision, Practice Questions."
        )
        if from_doc:
            notes_prompt += "\nUse ONLY the attached document as the source. Do not add facts from elsewhere."
        notes = generate_grounded_answer(notes_prompt, sources, target_language, model=None, thinking="")
        if not notes or len(notes) < 100:
            reply = (
                "I couldn't generate the PDF content just now — the model didn't return anything usable. "
                "Please try again in a moment."
            )
            return _pdf_reply_events(reply, [], sources, "make_pdf_failed", confidence="low")
        pdf_bytes = generate_notes_pdf(
            title=f"Study Notes: {topic}",
            content=notes,
            subject="",
            metadata={"generated": _dt.now().strftime("%B %d, %Y")},
        )
        file_infos.append(_write_pdf(f"notes-{slug}.pdf", pdf_bytes))
        reply = f"Here's your PDF — study notes on {topic}.{doc_note} Tap the file below to download it."
        return _pdf_reply_events(reply, file_infos, sources, "make_pdf")

    if followup_mode and reply_context and not _is_pdf_reference_query(cleaned_query):
        chosen_model = payload.model or _choose_internal_model(cleaned_query, False)
        answer_text = _clean_answer(
            generate_followup_from_context(
                working_query,
                reply_context,
                target_language,
                model=chosen_model,
            )
        )
        save_message(payload.user_id, payload.session_id, "assistant", answer_text)
        elapsed = int((perf_counter() - start) * 1000)

        def _followup_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': answer_text})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'followup_generation_stream', 'reason': 'contextual_followup', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_followup_events(), media_type="text/event-stream")

    profile_update = profile_update_acknowledgement(cleaned_query, transcript, target_language)
    if profile_update:
        save_message(payload.user_id, payload.session_id, "assistant", profile_update)
        elapsed = int((perf_counter() - start) * 1000)

        def _profile_update_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': profile_update})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'profile_update_ack_stream', 'reason': 'first_person_profile_update', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_profile_update_events(), media_type="text/event-stream")

    # Fast path: memory-based answer
    memory_answer = memory_based_answer(cleaned_query, transcript, target_language)
    if memory_answer:
        save_message(payload.user_id, payload.session_id, "assistant", memory_answer)
        elapsed = int((perf_counter() - start) * 1000)

        def _mem_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': memory_answer})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'memory_shortcut_stream', 'reason': 'memory_match', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_mem_events(), media_type="text/event-stream")

    personal_fallback = personal_query_fallback(cleaned_query, transcript, target_language)
    if personal_fallback:
        save_message(payload.user_id, payload.session_id, "assistant", personal_fallback)
        elapsed = int((perf_counter() - start) * 1000)

        def _personal_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': personal_fallback})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'personal_fallback_stream', 'reason': 'profile_query', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_personal_events(), media_type="text/event-stream")

    # ORDER 2d — about-me questions: saved profile only, no web, no
    # sources (same rule as the sync endpoint).
    if is_about_me_query(cleaned_query):
        about_me = _about_me_answer(cleaned_query, payload.metadata, target_language)
        save_message(payload.user_id, payload.session_id, "assistant", about_me)
        elapsed = int((perf_counter() - start) * 1000)

        def _about_me_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': about_me})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'about_me_profile_only_stream', 'reason': 'about_me_uses_saved_profile_only', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_about_me_events(), media_type="text/event-stream")

    # Self-referential questions ("What do you do", "Who are you") are
    # answered deterministically and never trigger web search — search
    # engines return a song/person/company of that name, never Credon.
    self_answer = answer_self_question(cleaned_query)
    if self_answer:
        save_message(payload.user_id, payload.session_id, "assistant", self_answer)
        elapsed = int((perf_counter() - start) * 1000)

        def _self_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': self_answer})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'suggestions': ['Do exam prep from my notes', 'What can you do in Agent mode?', 'Export this chat as PDF'], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'self_question_stream', 'reason': 'self_referential_query', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_self_events(), media_type="text/event-stream")

    news = news_answer(cleaned_query, target_language, max_items=_safe_int(intent_meta.get("news_top_n", 6), 6) or 6)
    if news:
        news_reply, news_sources, news_meta = news
        metadata = {"routing": {"selected_route": "news_agent_stream", "reason": "free_gdelt_news", "score": 1.0}, "agent_plan": agent_plan, **news_meta}
        save_message(payload.user_id, payload.session_id, "assistant", news_reply, confidence="high", sources=news_sources, metadata=metadata)
        elapsed = int((perf_counter() - start) * 1000)
        def _news_events():
            yield f"data: {_json.dumps({'type': 'status', 'stage': 'searching', 'message': 'News Agent is checking live sources...'})}\n\n"
            yield f"data: {_json.dumps({'type': 'sources', 'sources': news_sources, 'confidence': 'high', 'images': []})}\n\n"
            yield f"data: {_json.dumps({'type': 'token', 'content': news_reply})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': news_sources, 'images': [], 'suggestions': ['Explain headline 1 simply', 'Show only India-related updates', 'Give a timeline'], 'latency_ms': elapsed, 'metadata': metadata})}\n\n"
        return StreamingResponse(_news_events(), media_type="text/event-stream")

    weather = weather_answer(cleaned_query, target_language, payload.latitude, payload.longitude)
    if weather:
        weather_reply, weather_sources, weather_meta = weather
        metadata = {"routing": {"selected_route": "weather_agent_stream", "reason": "free_open_meteo", "score": 1.0}, "agent_plan": agent_plan, **weather_meta}
        save_message(payload.user_id, payload.session_id, "assistant", weather_reply, confidence="high", sources=weather_sources, metadata=metadata)
        elapsed = int((perf_counter() - start) * 1000)
        def _weather_events():
            yield f"data: {_json.dumps({'type': 'status', 'stage': 'searching', 'message': 'Weather Agent is checking live forecast...'})}\n\n"
            yield f"data: {_json.dumps({'type': 'sources', 'sources': weather_sources, 'confidence': 'high', 'images': []})}\n\n"
            yield f"data: {_json.dumps({'type': 'token', 'content': weather_reply})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': weather_sources, 'images': [], 'suggestions': ['Show hourly rain chances', 'What about tomorrow?'], 'latency_ms': elapsed, 'metadata': metadata})}\n\n"
        return StreamingResponse(_weather_events(), media_type="text/event-stream")

    # Real-time queries (time, date, day) — instant from system clock
    if _is_realtime_query(cleaned_query):
        realtime_reply = _realtime_response(cleaned_query, target_language)
        save_message(payload.user_id, payload.session_id, "assistant", realtime_reply)
        elapsed = int((perf_counter() - start) * 1000)

        def _realtime_events():
            yield f"data: {_json.dumps({'type': 'thinking', 'content': 'Real-time query detected — using system clock.'})}\n\n"
            yield f"data: {_json.dumps({'type': 'thinking_done', 'content': 'Real-time query detected — using system clock.'})}\n\n"
            yield f"data: {_json.dumps({'type': 'token', 'content': realtime_reply})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'suggestions': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'realtime_shortcut_stream'}}})}\n\n"

        return StreamingResponse(_realtime_events(), media_type="text/event-stream")

    if _is_direct_image_request(cleaned_query):
        image_query = _image_search_query(cleaned_query)
        raw_images = search_images(image_query, max_results=6)
        image_reply = _image_answer(cleaned_query, len(raw_images), target_language)
        image_sources = [
            {"title": img.get("title") or img.get("source_url") or "Image source", "url": img.get("source_url") or img.get("image_url") or ""}
            for img in raw_images
            if img.get("source_url") or img.get("image_url")
        ]
        metadata = {
            "routing": {"selected_route": "image_search_stream", "reason": "direct_image_request", "score": 1.0},
            "agent_plan": manager_plan(cleaned_query, use_web=True, deep_think=False, code_mode=False),
            **_image_response_metadata(),
        }
        save_message(
            payload.user_id, payload.session_id, "assistant", image_reply,
            confidence="high" if raw_images else "low",
            sources=image_sources,
            images=raw_images,
            metadata=metadata,
        )
        elapsed = int((perf_counter() - start) * 1000)

        def _image_events():
            yield f"data: {_json.dumps({'type': 'status', 'stage': 'searching', 'message': 'Finding image cards...'})}\n\n"
            yield f"data: {_json.dumps({'type': 'sources', 'sources': image_sources, 'confidence': 'high' if raw_images else 'low', 'images': raw_images})}\n\n"
            yield f"data: {_json.dumps({'type': 'token', 'content': image_reply})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high' if raw_images else 'low', 'sources': image_sources, 'images': raw_images, 'suggestions': ['Show more images', 'Create an image generation prompt', 'Find official sources'], 'latency_ms': elapsed, 'metadata': metadata})}\n\n"

        return StreamingResponse(_image_events(), media_type="text/event-stream")

    greeting_reply = _greeting_response(cleaned_query, target_language)
    if greeting_reply:
        save_message(payload.user_id, payload.session_id, "assistant", greeting_reply)
        elapsed = int((perf_counter() - start) * 1000)

        def _greeting_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': greeting_reply})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': [], 'images': [], 'suggestions': [], 'thinking': '', 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'greeting_shortcut_stream', 'reason': 'simple_greeting_or_intro', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_greeting_events(), media_type="text/event-stream")

    instant_mode = (not auto_use_web) and (not payload.deep_think)
    if instant_mode:
        # No Brain shortcut: the real model answers, even with web off.
        # If it cannot, generate_grounded_answer returns an honest fallback.
        # Same document drop as the sync path (see there): the attached
        # document is the first source here, never [].
        instant_sources = [_document_source(doc)] if doc else []
        chosen_model = payload.model or _choose_internal_model(cleaned_query, False)
        fast_answer = generate_grounded_answer(
            working_query,
            instant_sources,
            target_language,
            model=chosen_model,
            thinking="",
            product_mode=product_mode,
            answer_style=answer_style,
            style_hints=style_hints or None,
        )
        answer_text = _clean_answer(fast_answer)
        # Deterministic rescue (same rule as the sync path): a failed
        # model answer for an arithmetic question is computed directly
        # instead of reported as "couldn't verify".
        if _is_honest_fallback(answer_text) or not answer_text.strip():
            rescued = _rescue_math_answer(cleaned_query)
            if rescued:
                answer_text = rescued
        suggestions = extract_suggestions(answer_text, query=cleaned_query)
        answer_text = trim_answer_suggestions(answer_text)
        instant_confidence = "low" if _is_honest_fallback(answer_text) else "high"
        save_message(payload.user_id, payload.session_id, "assistant", answer_text, sources=_source_payload(instant_sources))
        if not _is_honest_fallback(answer_text):
            learn_from_conversation(cleaned_query, answer_text, "high")
        elapsed = int((perf_counter() - start) * 1000)

        def _instant_events():
            yield f"data: {_json.dumps({'type': 'token', 'content': answer_text})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': instant_confidence, 'sources': _source_payload(instant_sources), 'images': [], 'suggestions': suggestions, 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'instant_mode_stream', 'reason': 'web_off_deepthink_off', 'score': 1.0}}})}\n\n"

        return StreamingResponse(_instant_events(), media_type="text/event-stream")

    has_model = _has_available_model()

    quick_knowledge = _tag_sources(retrieve_knowledge_context(payload.user_id, retrieval_query, top_k=3), "knowledge") if not _is_greeting(cleaned_query) else []
    if quick_knowledge:
        quick_knowledge, _ = _evaluate_sources(cleaned_query, quick_knowledge, keep=3, excluded_terms=name_terms)
    # Routing is scored on the user's question, not the shaped
    # working_query (see the sync path: the profile block in
    # working_query breaks arithmetic detection and inflates
    # complexity, so a sum scored as "general").
    quick_score, quick_reason, quick_diagnostics = _routing_score(
        cleaned_query,
        quick_knowledge,
        has_model=has_model,
        use_web=auto_use_web,
    )
    # Deterministic intents bypass the 0.78 score gate (same reason as
    # the sync path: a short arithmetic question tops out near 0.76,
    # so the gate silently disabled the Brain-first route).
    quick_route = _should_try_brain_first(cleaned_query) and (
        quick_score >= 0.78
        or _routing_intent(cleaned_query) in {"greeting", "arithmetic"}
    )
    if quick_route:
        _log_routing("credon_answer_stream", quick_reason, quick_score, quick_diagnostics)
        brain_answer = credon_answer(cleaned_query, sources=quick_knowledge or None, target_language=target_language)
        if brain_answer:
            thinking = credon_think(working_query, sources=quick_knowledge or None) if payload.deep_think else ""
            answer_text = _clean_answer(brain_answer)
            quick_knowledge = _filter_sources_by_answer(answer_text, quick_knowledge, cleaned_query, name_terms)
            source_payload = _source_payload(quick_knowledge)
            save_message(
                payload.user_id, payload.session_id, "assistant", answer_text,
                thinking=thinking, confidence="high",
                sources=source_payload,
            )
            learn_from_conversation(cleaned_query, answer_text, "high")
            elapsed = int((perf_counter() - start) * 1000)

            def _brain_events():
                yield f"data: {_json.dumps({'type': 'status', 'stage': 'thinking', 'message': 'Evaluating intent and context...'})}\n\n"
                if thinking:
                    yield f"data: {_json.dumps({'type': 'thinking', 'content': thinking})}\n\n"
                if source_payload:
                    yield f"data: {_json.dumps({'type': 'sources', 'sources': source_payload, 'confidence': 'high', 'images': []})}\n\n"
                yield f"data: {_json.dumps({'type': 'token', 'content': answer_text})}\n\n"
                yield f"data: {_json.dumps({'type': 'done', 'confidence': 'high', 'sources': source_payload, 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'credon_answer_stream', **quick_diagnostics}}})}\n\n"

            return StreamingResponse(_brain_events(), media_type="text/event-stream")
    _log_routing("model_generation_stream", quick_reason, quick_score, quick_diagnostics)

    retrieval_allowed = not _is_greeting(cleaned_query)
    master_mode_active = auto_use_web and payload.deep_think and code_mode_active
    use_web = (
        auto_use_web
        and retrieval_allowed
        and not is_personal_query(cleaned_query)
        and not is_about_me_query(cleaned_query)
        and not followup_mode
        and not _is_pdf_reference_query(cleaned_query)
        and (not code_mode_active or master_mode_active)
    )
    chosen_model = payload.model or _choose_internal_model(cleaned_query, use_web)

    # Full pipeline with thinking stages
    def _stream_events() -> Iterator[str]:
        try:
            yield from _stream_events_inner()
        except Exception as exc:
            # RESILIENCE: if anything crashes, say so honestly — never
            # invent an answer from the canned Brain.
            logger.error("Stream pipeline error: %s", exc, exc_info=True)
            brain_recovery = (
                f"Something went wrong while answering **\"{cleaned_query}\"**. "
                "Please try again in a moment — or break the question into parts."
            )
            save_message(payload.user_id, payload.session_id, "assistant", brain_recovery)
            elapsed = int((perf_counter() - start) * 1000)
            yield f"data: {_json.dumps({'type': 'token', 'content': brain_recovery})}\n\n"
            yield f"data: {_json.dumps({'type': 'done', 'confidence': 'medium', 'sources': [], 'images': [], 'latency_ms': elapsed, 'metadata': {'routing': {'selected_route': 'error_recovery_stream', 'reason': str(exc)[:120]}}})}\n\n"

    def _stream_events_inner():
        results = []
        knowledge_results = _tag_sources(retrieve_knowledge_context(payload.user_id, retrieval_query, top_k=4 if payload.deep_think else 3), "knowledge") if retrieval_allowed else []
        if use_web:
            yield f"data: {_json.dumps({'type': 'status', 'stage': 'searching', 'message': 'Searching knowledge sources...'})}\n\n"
            web_results = _tag_sources(retrieve_sources(
                retrieval_query,
                max_results=_web_result_budget(cleaned_query, deep_think=payload.deep_think),
            ), "web")
            merged_results = _merge_sources(knowledge_results, web_results)
            results, eval_diag = _evaluate_sources(cleaned_query, merged_results, excluded_terms=name_terms)
        else:
            results, eval_diag = _evaluate_sources(cleaned_query, knowledge_results, excluded_terms=name_terms)

        # Attached document grounds the answer first (see the document
        # branch above): the file the user sent outranks web results.
        if doc:
            results = [_document_source(doc)] + results

        sources_payload = _source_payload(results)

        if len(results) >= 4:
            confidence = "high"
        elif len(results) >= 2:
            confidence = "medium"
        else:
            confidence = "low"

        # No Brain fallback when the model is unavailable: the pipeline
        # below returns an honest "couldn't verify" answer instead.
        # Stage 2: Thinking / Evaluating — only for complex queries
        should_think = payload.deep_think and (len(results) >= 2 or _is_math_query(cleaned_query) or len(cleaned_query.split()) > 8)
        if should_think:
            yield f"data: {_json.dumps({'type': 'status', 'stage': 'thinking', 'message': 'Analyzing sources and reasoning...'})}\n\n"

            thinking_tokens: list[str] = []
            for token in think_about_sources_stream(working_query, results, model=chosen_model):
                thinking_tokens.append(token)
                yield f"data: {_json.dumps({'type': 'thinking_token', 'content': token})}\n\n"

            thinking = "".join(thinking_tokens)
            if thinking:
                yield f"data: {_json.dumps({'type': 'thinking_done', 'content': thinking})}\n\n"
        else:
            thinking = ""

        # Image search for visual queries
        images_payload: list[dict[str, Any]] = []
        if use_web and _is_visual_query_local(cleaned_query):
            raw_images = search_images(cleaned_query, max_results=3)
            images_payload = raw_images

        # Send sources + images early
        yield f"data: {_json.dumps({'type': 'sources', 'sources': sources_payload, 'confidence': confidence, 'images': images_payload, 'metadata': _image_response_metadata() if images_payload else {}})}\n\n"

        # Stage 3: Generating
        yield f"data: {_json.dumps({'type': 'status', 'stage': 'generating', 'message': 'Composing response...'})}\n\n"

        full_answer: list[str] = []
        token_budget_sec = 15 if not payload.deep_think else 45
        budget_started = perf_counter()
        truncated_by_budget = False
        for token in generate_pipeline_stream(
            query=working_query,
            sources=results,
            target_language=target_language,
            transcript=transcript,
            model=chosen_model,
            context=reply_context,
            style_hints=style_hints or None,
        ):
            full_answer.append(token)
            yield f"data: {_json.dumps({'type': 'token', 'content': token})}\n\n"
            if (perf_counter() - budget_started) >= token_budget_sec and len("".join(full_answer).strip()) >= 120:
                # The time budget fired mid-generation: the answer is
                # cut off, usually mid-sentence. Flag it so the final
                # text is repaired (not silently left dangling) below.
                truncated_by_budget = True
                break

        answer_text = _clean_answer("".join(full_answer))

        # Anti-hallucination guard (round 3) applies to the streamed
        # path too: generate_grounded_answer sanitizes, but this path
        # goes through generate_pipeline_stream, which never did — an
        # invented model comparison streamed live would otherwise be
        # saved and shown as-is. The frontend's `done` handler
        # replaces the accumulated tokens with this final text, so the
        # cleaned answer is what the user ends up seeing (and what a
        # refresh shows).
        answer_text, removed_claims = sanitize_unverified_model_claims(
            answer_text, results, query=cleaned_query
        )

        if truncated_by_budget:
            answer_text = finalize_truncated_answer(answer_text)

        # A computed answer is never refused for being short: the user
        # asked for one short sentence, so the correct answer IS short
        # ("2 + 2 = 4."). The old `len < 20` rule replaced every short
        # model answer with "couldn't verify" — the exact failure in
        # the 3 Dec bug hunt, twice in Chat mode and once in Think mode
        # (where the Think trace itself showed "5 + 3 = 8."). Only a
        # genuinely empty / degenerate answer (no letters or digits at
        # all — a stray "." from a truncated stream) is refused, and a
        # deterministic math answer is rescued first, from the question
        # itself or from the Think trace that already computed it.
        if _is_honest_fallback(answer_text) or not answer_text.strip():
            rescued = _rescue_math_answer(cleaned_query, thinking)
            if rescued:
                answer_text = rescued
        if _is_degenerate_answer(answer_text):
            answer_text = (
                f"I couldn't verify an answer for **\"{cleaned_query}\"** right now. "
                f"{_model_failure_note()} "
                "Please try again in a moment, or make the question more specific."
            )
            yield f"data: {_json.dumps({'type': 'token', 'content': answer_text})}\n\n"

        # Extract suggestions before trimming
        suggestions = extract_suggestions(answer_text, query=cleaned_query)
        answer_text = trim_answer_suggestions(answer_text)

        # Cross-check answer quality
        _, adj_confidence = _apply_cross_check(
            working_query, answer_text, results, thinking, chosen_model, confidence
        )

        if removed_claims:
            # The model invented a model/spec the sources never
            # mention, so the answer was doctored after the fact —
            # never report it as confident, the same stance
            # validate_answer takes for unverified models.
            adj_confidence = "low"

        # Same rule as the non-stream path: an honest fallback answer is
        # never "high" confidence, however many sources were retrieved.
        if _is_honest_fallback(answer_text):
            adj_confidence = "low"

        # ORDER 2b — final answer filter (same rule as the sync path).
        # The early 'sources' event already went out with the
        # query-filtered list; the SAVED sources and the `done` event
        # carry the answer-filtered list, which is what a refresh and
        # the chat-export PDF show. (Frontend follow-up: the done
        # handler must apply event.sources — see the round-4 report.)
        results = _filter_sources_by_answer(answer_text, results, cleaned_query, name_terms)
        eval_diag = {**eval_diag, "selected_sources_after_answer_filter": len(results)}
        sources_payload = _source_payload(results)

        save_message(
            payload.user_id, payload.session_id, "assistant", answer_text,
            thinking=thinking, confidence=adj_confidence,
            sources=sources_payload,
            metadata={
                "routing": {"selected_route": "model_generation_stream", "score": round(quick_score, 4), "reason": quick_reason},
                "mode": {"code_mode": code_mode_active, "master_mode": master_mode_active},
                "intent": intent_meta,
                "agent_plan": agent_plan,
                "evaluator": eval_diag,
            },
            images=images_payload,
        )
        learn_from_conversation(cleaned_query, answer_text, adj_confidence)
        _response_cache_set(
            cache_key,
            {
                "answer": answer_text,
                "confidence": adj_confidence,
                "sources": sources_payload,
                "images": images_payload,
                "suggestions": suggestions,
                "thinking": thinking,
            },
        )
        elapsed = int((perf_counter() - start) * 1000)
        done_metadata = {
            'routing': {'selected_route': 'model_generation_stream', 'score': round(quick_score, 4), 'reason': quick_reason},
            'mode': {'code_mode': code_mode_active, 'master_mode': master_mode_active},
            'intent': intent_meta,
            'agent_plan': agent_plan,
            'evaluator': eval_diag,
            **({'suggested_skill': skill_hint} if skill_hint else {}),
            **(_image_response_metadata() if images_payload else {}),
        }
        yield f"data: {_json.dumps({'type': 'done', 'answer': answer_text, 'latency_ms': elapsed, 'confidence': adj_confidence, 'sources': sources_payload, 'suggestions': suggestions, 'metadata': done_metadata})}\n\n"

    return StreamingResponse(_stream_events(), media_type="text/event-stream")


# ── Session history ──────────────────────────────────────────────

@router.get("/chats/{user_id}", response_model=list[ChatSessionSummary])
def get_user_sessions(user_id: str) -> list[ChatSessionSummary]:
    sessions = list_sessions(user_id)
    return [
        ChatSessionSummary(
            session_id=str(item["session_id"]),
            last_updated=str(item["last_updated"]),
            message_count=int(item["message_count"]),
            preview=str(item.get("preview", "")),
        )
        for item in sessions
    ]


@router.get("/chats/{user_id}/{session_id}", response_model=ChatTranscriptResponse)
def get_user_transcript(user_id: str, session_id: str) -> ChatTranscriptResponse:
    transcript = get_transcript(user_id, session_id)
    messages: list[ChatMessage] = []
    for item in transcript:
        raw_sources_any = item.get("sources")
        raw_sources: list[dict[str, Any]] = []
        if isinstance(raw_sources_any, list):
            source_items = cast(list[object], raw_sources_any)
            for source_item_obj in source_items:
                if isinstance(source_item_obj, dict):
                    raw_sources.append(cast(dict[str, Any], source_item_obj))
        sources = [
            Source(
                title=str(source_item.get("title", "")),
                url=str(source_item.get("url", "")),
                source_type=_source_type_for(source_item),
            )
            for source_item in raw_sources
            if "title" in source_item and "url" in source_item
        ]
        raw_images_any = item.get("images")
        raw_images: list[dict[str, Any]] = []
        if isinstance(raw_images_any, list):
            image_items = cast(list[object], raw_images_any)
            for image_item_obj in image_items:
                if isinstance(image_item_obj, dict):
                    raw_images.append(cast(dict[str, Any], image_item_obj))
        images = [
            ImageResult(
                image_url=str(image_item.get("image_url", "")),
                thumbnail=str(image_item.get("thumbnail", "")),
                title=str(image_item.get("title", "")),
                source_url=str(image_item.get("source_url", "")),
            )
            for image_item in raw_images
            if "image_url" in image_item
        ]
        raw_meta = item.get("metadata")
        meta: dict[str, Any] = cast(dict[str, Any], raw_meta) if isinstance(raw_meta, dict) else {}
        raw_files_any = item.get("files")
        raw_files: list[dict[str, Any]] = []
        if isinstance(raw_files_any, list):
            for file_item_obj in cast(list[object], raw_files_any):
                if isinstance(file_item_obj, dict):
                    raw_files.append(cast(dict[str, Any], file_item_obj))
        files = [
            TranscriptFile(
                path=str(file_item.get("path", "")),
                size=int(file_item.get("size", 0) or 0),
                preview=str(file_item.get("preview", "")),
                download_url=str(file_item.get("download_url", "")),
                preview_url=str(file_item.get("preview_url", "")),
                modified=str(file_item.get("modified", "")),
            )
            for file_item in raw_files
            if "path" in file_item
        ]
        messages.append(ChatMessage(
            role=cast(Literal["user", "assistant"], item.get("role", "assistant")),
            text=item.get("text", ""),
            created_at=item.get("created_at", ""),
            thinking=item.get("thinking", ""),
            confidence=item.get("confidence", ""),
            sources=sources,
            images=images,
            files=files,
            metadata=meta,
        ))
    return ChatTranscriptResponse(user_id=user_id, session_id=session_id, messages=messages)


@router.patch("/chats/{user_id}/{session_id}")
def rename_user_session(user_id: str, session_id: str, payload: dict[str, str]) -> dict[str, bool]:
    rename_session(user_id, session_id, (payload.get("preview") or "New conversation").strip()[:120])
    return {"ok": True}


@router.delete("/chats/{user_id}/{session_id}")
def delete_user_session(user_id: str, session_id: str) -> dict[str, bool]:
    delete_session(user_id, session_id)
    return {"ok": True}


@router.post("/feedback")
def submit_feedback(payload: FeedbackRequest):
    """Accept feedback and use it for self-learning.
    Downvotes remove bad answers from the learned DB.
    Upvotes boost answer confidence."""
    print(
        "[Credon Feedback]",
        {
            "user_id": payload.user_id,
            "session_id": payload.session_id,
            "vote": payload.vote,
            "reason": payload.reason,
            "category": payload.category,
            "preview": payload.message_text[:120],
        },
    )
    try:
        from app.services.credon_brain import learned_qa_ref, save_learned_ref, lock_ref

        question_hint = ""
        transcript = get_transcript(payload.user_id, payload.session_id)
        target_answer = payload.message_text.strip()
        target_norm = re.sub(r"\s+", " ", target_answer.lower())
        for idx in range(len(transcript) - 1, -1, -1):
            item = transcript[idx]
            if str(item.get("role", "")).lower() != "assistant":
                continue
            item_text = str(item.get("text", "")).strip()
            item_norm = re.sub(r"\s+", " ", item_text.lower())
            if not item_norm:
                continue
            if item_norm == target_norm or item_norm[:120] == target_norm[:120]:
                for j in range(idx - 1, -1, -1):
                    prev = transcript[j]
                    if str(prev.get("role", "")).lower() == "user":
                        question_hint = str(prev.get("text", "")).strip()
                        break
                break

        if question_hint:
            register_feedback(
                question=question_hint,
                answer=payload.message_text,
                vote=payload.vote,
                category=payload.category,
                reason=payload.reason,
            )

        _qa_list = learned_qa_ref()
        _save_fn = save_learned_ref()
        answer_preview = payload.message_text[:100].lower().strip()
        with lock_ref:
            for entry in _qa_list:
                stored = entry.get("answer", "")[:100].lower().strip()
                if stored == answer_preview:
                    if payload.vote == "down":
                        _qa_list.remove(entry)
                        _save_fn()
                        print("[Credon Feedback] Removed bad answer from learned DB")
                    elif payload.vote == "up":
                        entry["confidence"] = "high"
                        _save_fn()
                        print("[Credon Feedback] Boosted answer confidence to 'high'")
                    break
    except Exception as exc:
        print(f"[Credon Feedback] Error updating learned DB: {exc}")

    return {"ok": True}


@router.post("/notifications/token")
def register_notification_token(payload: NotificationTokenRequest) -> dict[str, object]:
    """Register/update a user's push notification token."""
    token = payload.token.strip()
    save_user_push_token(payload.user_id, token, payload.platform)
    return {
        "ok": True,
        "user_id": payload.user_id,
        "platform": payload.platform,
        "token_preview": f"{token[:12]}...{token[-8:]}",
    }


@router.post("/notifications/test")
def send_notification_test(payload: NotificationTestRequest) -> dict[str, object]:
    """Send a test push notification to all registered tokens for a user."""
    result = send_test_push(payload.user_id, payload.title.strip(), payload.body.strip())
    return cast(dict[str, object], result)
