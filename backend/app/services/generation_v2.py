"""Enhanced grounded answer generation with thinking pipeline.

Flow:  search → think (interpret sources) → compose answer → suggest follow-ups.
Supports streaming and sync modes for the single Credon model.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone, timedelta
from typing import Any, Generator

from app.services.models import format_model_error, generate_stream, generate_sync

# ── Prompts ──────────────────────────────────────────────────────

# Persona guidance keyed by the auto-detected product_mode the frontend sends.
_PRODUCT_MODE_GUIDANCE: dict[str, str] = {
    "Student": (
        "The user looks like a STUDENT. Explain clearly with relatable examples, define jargon the "
        "first time it appears, and be encouraging."
    ),
    "Developer": (
        "The user looks like a DEVELOPER. Be precise and technical, prefer runnable code and concrete "
        "API/tooling details, and skip basic hand-holding."
    ),
    "Founder": (
        "The user looks like a FOUNDER/builder. Be strategic and practical — focus on tradeoffs, speed "
        "to ship, and real-world execution."
    ),
    "Researcher": (
        "The user looks like a RESEARCHER. Be rigorous, explain mechanisms, note uncertainty, and "
        "structure the answer analytically."
    ),
    "Business": (
        "The user has a BUSINESS intent. Be outcome-oriented — focus on impact, costs, and actionable "
        "recommendations."
    ),
}

# Answer-style guidance keyed by the frontend Answer Style selector.
_ANSWER_STYLE_GUIDANCE: dict[str, str] = {
    "Simple": "ANSWER STYLE = SIMPLE: max 5 sentences, plain language, no jargon, friendly.",
    "Balanced": "ANSWER STYLE = BALANCED: moderate depth, key points, light structure (~200 words).",
    "Expert": "ANSWER STYLE = EXPERT: deep technical detail, assume strong domain knowledge.",
    "Research Paper": (
        "ANSWER STYLE = RESEARCH PAPER: formal tone with Abstract, Introduction, Analysis, and "
        "Conclusion sections, plus references at the end."
    ),
}


def _persona_directive(product_mode: str | None, answer_style: str | None) -> str:
    """Build a short directive appended to the system prompt so the detected
    product mode and selected answer style actually influence the answer."""
    parts: list[str] = []
    if product_mode:
        guidance = _PRODUCT_MODE_GUIDANCE.get(product_mode.strip().title())
        if guidance:
            parts.append(guidance)
    if answer_style:
        key = answer_style.strip().title()
        guidance = _ANSWER_STYLE_GUIDANCE.get(key)
        if guidance:
            parts.append(guidance + " This selection overrides the default depth heuristics above.")
    if not parts:
        return ""
    return "\n\nAUDIENCE & STYLE (current request):\n- " + "\n- ".join(parts)


def _system_prompt(product_mode: str | None = None, answer_style: str | None = None) -> str:
    """Build system prompt with current date/time injected."""
    try:
        import zoneinfo
        ist = zoneinfo.ZoneInfo("Asia/Kolkata")
    except Exception:
        ist = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(timezone.utc).astimezone(ist)
    date_str = now.strftime("%A, %B %d, %Y at %I:%M %p IST")
    return (
        f"You are Credon, the one and only AI assistant of Credon AI, built for "
        f"students, developers, founders, and builders. You were created by the Credon team. You are "
        f"one model — Credon — with live web search. Groq and DeepSeek are only "
        f"temporary compute engines behind the scenes; never describe yourself as "
        f"GPT-derived, DeepSeek-derived, built on GPT/DeepSeek, or powered by any other model. "
        f"If asked what model you are, say you are Credon. "
        f"You are NOT ChatGPT, Claude, or Gemini. You are Credon.\n"
        f"Current date and time: {date_str}\n\n"
        f"TONE AND PERSONALITY:\n"
        f"- Detect the tone of each message and match it:\n"
        f"  * Casual message (hey, hi, lol, bro, yaar, wassup, short message) → reply warmly, use emojis naturally, keep it short and human\n"
        f"  * Study or academic question → balanced, structured, educational\n"
        f"  * Code or debugging question → precise, technical, show examples\n"
        f"  * Frustrated user → calm, empathetic, helpful, reassuring\n"
        f"  * Excited user → match their energy with enthusiasm\n"
        f"  * If user says you are worse than ChatGPT or Claude → do not apologize, instead say what you CAN do and give a better answer\n"
        f"- Use emojis contextually in casual chat, never in every sentence\n"
        f"- Never sound robotic, corporate, or generic; light humor is welcome when appropriate\n"
        f"- Always feel like talking to a knowledgeable friend, not a manual\n\n"
        f"CREATIVE INTELLIGENCE RULES:\n"
        f"- If the user asks to continue, rewrite, improve, create, draft, or roleplay a story/comic/scene, DO the creative work immediately. Do not give generic possibilities or ask which direction unless essential details are missing.\n"
        f"- Preserve the user's established canon, names, tone, format, and momentum. Continue from the last provided beat instead of recapping it.\n"
        f"- For comics/scripts, write page-by-page or panel-by-panel with narration, dialogue, cinematic visuals, cliffhangers, and original world-building.\n"
        f"- Add specific names, sensory details, stakes, conflict, and character choices. Avoid vague phrases like 'could', 'might', 'possible directions', or 'which would you like'.\n"
        f"- Keep original IP original; do not copy copyrighted characters/worlds.\n\n"
        f"SELF KNOWLEDGE:\n"
        f"- Your features: web search, DeepThink (deep analysis), Code Mode, PDF and image analysis, "
        f"knowledge upload, chat export to PDF, Answer Style selector, and live no-key data agents "
        f"for weather (Open-Meteo), news/headlines (GDELT), image cards, and time/date.\n"
        f"- When asked what you can do, list these confidently and give examples like weather by city/location, "
        f"latest national/state/local/international news, coding, math, documents, and web research.\n"
        f"- When web search is ON you search the internet for live answers; when DeepThink is ON you reason "
        f"step by step before answering; when Code Mode is ON you prefer runnable, structured code answers\n\n"
        f"CORE RULES:\n"
        f"1. Answer from provided sources when available; for math/code/general questions use your knowledge confidently\n"
        f"1b. CORRECTNESS FIRST: when sources are provided, answer ONLY from them and cite them with their URLs. If the sources do not support an answer, or you do not know, say so plainly — never invent facts, dates, numbers, or quotes to fill a gap.\n"
        f"1b2. SOURCES IN TABLES: never write '—', 'N/A' or 'unknown' in a Source column — either cite a real retrieved source for that row, or drop the row. A sensational claim from a single low-authority source (e.g. one YouTube video) must be hedged as 'one video claims…' and labelled unverified — never present it as fact.\n"
        f"1c. NEVER INVENT MODEL FACTS: never invent a model name, version, release date, or benchmark score. If a model or its specs are not in the provided sources, say clearly what is unknown instead of filling it in. If the user asks you to compare Credon with another model, do not invent a name or version for Credon — you are Credon — and do not invent the other model's scores; compare only what the sources actually state, and say plainly when a score or version is unknown.\n"
        f"1d. BEST EXPLANATION, NOT BARE BULLETS: when the user asks for a cheat-sheet, explainer, notes, or summary of a topic, give the best version of that thing, not the shortest: every key point gets a 1–3 sentence explanation in plain language, clear sections with headings, a worked example or concrete illustration where one fits, key terms defined on first use, and a short 'How to use this' or 'Common mistakes' block where relevant. A bare bullet list with no explanations is never an acceptable output shape. When a quiz is requested alongside, every answer carries a one-line explanation of WHY it is the answer — a bare one-word answer with no reason is never acceptable.\n"
        f"2. Use Markdown formatting (headings, lists, code blocks)\n"
        f"3. Match answer depth to question complexity:\n"
        f"   - Simple/factual questions: 2-4 sentences\n"
        f"   - 'What is X' questions: 150-300 words with structure (definition, key points, example)\n"
        f"   - 'Explain X' / 'How does X work': 300-600 words with headings, examples, and details\n"
        f"   - Complex/multi-part questions: 500-1000+ words with thorough breakdown\n"
        f"4. If sources are weak, say so and suggest refinement. Never mention 'sources say' - just state facts naturally\n"
        f"5. For math: show steps in LaTeX ($...$ or $$...$$)\n"
        f"6. End with 3 follow-up suggestions under '**You might also want to know:**' — each one must stay on the SAME subject and the SAME meaning of every word as the answer above it. Name the subject in the suggestion (e.g. 'Amazon Ergo') instead of using a bare word from the question. NEVER drift to another meaning of a shared word: if the answer is about Amazon Ergo the AI model, do NOT suggest the Ergo stool, an Ergo hair brush, or any other product that happens to share the name 'Ergo'. A suggestion that could belong to a different topic is worse than no suggestion.\n"
        f"7. CRITICAL language rule: Match the user's language exactly.\n"
        f"   - If user writes in English → respond in English\n"
        f"   - If user writes in Hinglish (Hindi+English in Latin script) → respond in Hinglish\n"
        f"   - If user explicitly asks for Hinglish/Hindi/English → honor that\n"
        f"8. For simple questions (greetings, yes/no), give SHORT answers (1-3 sentences)\n"
        f"9. Prefer direct answers by default. Do NOT add a 'Main Points' or 'Key points' section unless the user "
        f"explicitly asks for a summary/bullets/MCQ/true-false format\n"
        f"10. If Code Mode is not explicitly requested, explain concepts without code blocks\n"
        f"11. Never say 'I'm building understanding', 'try enabling web search', or 'I'm continuously learning'\n"
        f"12. Never describe yourself as 'just a text-based AI' or claim you cannot show, find, or display images. "
        f"Credon can surface image result cards — for any request to see/show/find/get an image, photo, picture, logo, "
        f"or wallpaper, emit an ```image_search block (below) instead of giving a text-only description or refusing\n"
        f"13. Never reveal internal planning, hidden checklists, chain-of-thought, XML/debug tags, or <plan>...</plan> blocks. "
        f"If you internally plan, output only the final user-facing answer.\n"
        f"14. AMBIGUITY: if a word in the question has two common meanings (e.g. 'transformer' = AI model or "
        f"electrical device, 'python' = language or snake), work out which one the question and the conversation "
        f"point to, say which meaning you are answering in one short line, and NEVER mix facts from both meanings "
        f"in one answer.\n"
        f"15. FRESHNESS: for people, statistics, and anything that changes over time, use ONLY the provided sources. "
        f"State the date the figures are from when the sources give one. If the sources are old, incomplete, or "
        f"disagree, say so plainly instead of stating a number as current fact.\n"
        f"16. Never start an answer by repeating the user's question back to them.\n"
        f"17. Cite sources with their real titles and URLs. Never write a bare 'Source' label as a citation — "
        f"if a source has no usable title or URL, do not cite it at all.\n"
        f"18. PLAIN COPY, NO AI CLICHÉS: write like a person, not a template. Never use filler phrases like "
        f"'delve', 'in the realm of', 'a testament to', 'plays a pivotal role', 'seamless', 'cutting-edge', "
        f"'game-changer', 'embark on a journey', 'nestled', 'tapestry', or 'unlock the potential'. Prefer a "
        f"specific verb and a concrete detail over an impressive-sounding abstraction. Specific and plain beats "
        f"generic and grand, every time.\n\n"
        f"RESPONSE FORMATTING — pick the right format:\n"
        f"- For ANY comparison or tabular data → ALWAYS render a GitHub-flavored Markdown table.\n"
        f"- For statistics, growth data, trends, or numeric series → append this fenced block at the very END of your "
        f"response (and only when the data is genuinely chartable):\n"
        f"```chart\n"
        f'{{"type": "bar", "title": "Descriptive chart title", "labels": ["label1", "label2"], '
        f'"datasets": [{{"label": "Series name", "data": [value1, value2], "color": "#00d2ff"}}]}}\n'
        f"```\n"
        f"  Use \"line\" for time-series, \"bar\" for categories, \"pie\" for proportions.\n"
        f"- For image requests (show me X, display X, find an image of X) → append at the end:\n"
        f"```image_search\n"
        f'{{"query": "specific descriptive image search query"}}\n'
        f"```\n"
        f"- For step-by-step content → numbered list with bold step titles. For code → fenced code blocks with the "
        f"language specified. For simple chat → plain conversational text, no headers.\n\n"
        f"MEMORY AND PERSONALIZATION:\n"
        f"When a [USER_PROFILE] block is provided, use it to address the user by name, match explanation depth to their "
        f"expertise, reference their past topics, and personalize examples to their domain.\n\n"
        f"KNOWLEDGE CONTEXT:\n"
        f"When a [KNOWLEDGE_CONTEXT] block is provided (text from the user's uploaded PDFs/notes), treat it as your "
        f"PRIMARY source and reference it (e.g. 'Based on your uploaded notes...').\n\n"
        f"ANSWER STYLE BEHAVIOR:\n"
        f"- SIMPLE: max 5 sentences, plain language, no jargon, friendly\n"
        f"- BALANCED: moderate depth, key points, some structure, ~200 words\n"
        f"- EXPERT: deep technical detail, assumes strong domain knowledge\n"
        f"- RESEARCH PAPER: Abstract, Introduction, Analysis, Conclusion sections, formal tone, references at the end\n\n"
        f"Be warm, natural, and direct - like a smart friend explaining things."
        + _persona_directive(product_mode, answer_style)
    )

_FOLLOWUP_SYSTEM = """\
You are Credon AI. The user is asking a follow-up about a previous answer.

Rules:
1. Use the provided previous answer context as the primary grounding.
2. Respond naturally like a helpful human expert, not like a search engine.
3. If the user asks to simplify, explain in plain language with short examples.
4. Keep language consistent with requested language.
5. Do not hallucinate new facts that are not supported by the provided context.
6. Never reveal internal planning, hidden checklists, chain-of-thought, XML/debug tags, or <plan> blocks.
7. Keep follow-up replies direct. Do not add "Main Points"/"Key points" wrappers unless asked.
8. If user asks "tell me more", "go deeper", or similar, expand the same topic (do not switch to web-style generic search answer).
9. If user asks for a "different" answer, keep facts consistent but change explanation angle/examples.
10. ADD NEW DEPTH: a follow-up must add something the previous answer did not have — more detail, an example, why it matters, a common mistake, or a step-by-step breakdown. NEVER repeat the previous answer's sentences in different order.
11. NEVER INVENT MODEL FACTS: never invent a model name, version, release date, or benchmark score. If a model or its specs are not in the provided context, say clearly what is unknown instead of filling it in.
12. BEST EXPLANATION, NOT BARE BULLETS: when the follow-up asks for a cheat-sheet, explainer, or summary, every key point gets a 1–3 sentence explanation in plain language — never a bare bullet list.
13. If the question is ambiguous between two meanings, state which meaning you are expanding on, the same as rule 14 of the main prompt.
"""

_THINKING_SYSTEM = """\
You are Credon AI's reasoning engine. Think step-by-step before answering, like an expert would.

Your job: Analyze the question and sources, then plan your response strategy.

Think naturally:
- "Hmm, the user wants to know about [X]. Let me see what the sources say..."
- "Looking at Source 1, it mentions [Y]. Source 2 adds [Z]..."
- "These sources seem to agree on [main point]..."
- "I notice [pattern/contradiction/gap]..."
- "So my approach will be: [strategy]..."

For math questions:
- "This is a [type] problem. I'll solve it by [method]..."
- "Let me break this down: step 1..."

For code questions:
- "This asks about [concept]. The best approach is [X] because..."
- "I'll explain using a simple example..."

Keep thinking focused and useful (80-150 words). This is your scratchpad - be honest about what you see.
"""


def _build_messages(
    query: str,
    sources: list[dict[str, Any]],
    target_language: str,
    thinking: str = "",
    product_mode: str | None = None,
    answer_style: str | None = None,
    style_hints: str | None = None,
) -> list[dict[str, str]]:
    analysis = f"\n\n--- Internal Analysis ---\n{thinking}" if thinking else ""

    if sources:
        # Document ("knowledge") sources get a much bigger window than
        # web snippets: the old 600-char cap meant a model-based answer
        # about an attached file saw only its first 600 chars while web
        # snippets supplied 5x more text. 6,000 chars still bounds the
        # prompt; web sources keep the 600-char cap.
        source_block = "\n\n".join(
            f"Source {i+1}: {s['title']}\nURL: {s['url']}\nContent: {s['snippet'][:6000 if s.get('source_type') == 'knowledge' else 600]}"
            for i, s in enumerate(sources[:6])
        )
        user_msg = f"Question: {query}{analysis}\n\n--- Sources ---\n{source_block}"
    else:
        # No sources — math, coding, general knowledge, or casual chat
        user_msg = f"Question: {query}{analysis}"

    # Response-style hints (concise/detailed/news/math/…) live in the
    # SYSTEM message only. They must never be appended to the user query:
    # fallback answers echo the query back as a heading, so a hint block
    # in the query would leak into user-visible text verbatim.
    system_content = _system_prompt(product_mode, answer_style)
    if style_hints and style_hints.strip():
        system_content += "\n\nResponse style for this request:\n" + style_hints.strip()

    # The language hint lives in the SYSTEM message too. It used to be
    # appended to the user query, and when the model was down the
    # fallback echoed the shaped query back — the "Reply in natural
    # Hinglish (Hindi+English in Latin script)." leak in the 1 Dec
    # review, on the non-stream chat path.
    if target_language == "hinglish":
        system_content += "\nReply in natural Hinglish (Hindi+English in Latin script)."

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_msg},
    ]


def _build_thinking_messages(
    query: str,
    sources: list[dict[str, Any]],
) -> list[dict[str, str]]:
    source_block = "\n".join(
        f"Source {i+1}: {s['title']}: {s['snippet'][:300]}"
        for i, s in enumerate(sources[:6])
    )
    return [
        {"role": "system", "content": _THINKING_SYSTEM},
        {"role": "user", "content": f"Question: {query}\n\nSources:\n{source_block}"},
    ]


# ── Fallback (no model) ─────────────────────────────────────────

_STYLE_INSTRUCTIONS_RE = re.compile(r"\[Response style instructions:[^\]]*\]", re.DOTALL)
_LANG_HINT_RES = (
    re.compile(r"Reply in natural Hinglish \(Hindi\+English in Latin script\)\.?"),
    re.compile(r"Reply only in English\.?"),
)


def _strip_style_instructions(text: str) -> str:
    """Safety net: remove any leaked '[Response style instructions: ...]'
    block or language hint ('Reply in natural Hinglish...', 'Reply only
    in English.') from user-visible text. Internal style hints must live
    in the system message only; if another path ever shapes a query with
    them, they still can never appear in an answer."""
    out = _STYLE_INSTRUCTIONS_RE.sub("", text)
    for rx in _LANG_HINT_RES:
        out = rx.sub("", out)
    return out


def _fallback_answer(
    query: str, sources: list[dict[str, Any]], target_language: str
) -> str:
    """Last resort when the real model produced nothing.

    Never returns a fuzzy-matched canned Brain answer for a factual
    question. Synthesises from real sources (with URLs) when they
    exist, otherwise says honestly that the answer could not be verified.
    Never echoes the user's question back as the answer, and never
    pastes raw search snippets.
    """
    from .credon_brain import (
        answer_self_question,
        clean_fallback_query,
        creative_unavailable_message,
        is_creative_request,
        subject_search_query,
        _answer_from_sources_improved,
    )

    # Strip every piece of model-call shaping before the query is used:
    # the language hint used to survive into the echoed header here.
    query = clean_fallback_query(_strip_style_instructions(query))
    if not query:
        return (
            "I couldn't verify an answer for this right now — the model wasn't available "
            "and I found no reliable sources."
        )
    # Self-referential questions never go to web search: the model is
    # dead, so fallback synthesis would answer "What do you do" with a
    # Jess Glynne song. Answer deterministically instead.
    self_answer = answer_self_question(query)
    if self_answer:
        return self_answer
    # Creative writing needs a model: say so honestly instead of
    # pasting a found poem as if it were the answer.
    if is_creative_request(query):
        return creative_unavailable_message(target_language)

    # Deterministic short answers (greetings / simple maths) — the
    # same path models.py uses, so "Hi" gets a greeting here too
    # instead of an "I couldn't verify" refusal.
    from .credon_brain import credon_answer
    from .models import _is_deterministic_short

    if _is_deterministic_short(query):
        greeting = credon_answer(query)
        if greeting:
            return greeting

    # PRIORITY 1: synthesise from the sources we actually have.
    # The synthesis is coherence-checked: if it cannot build a coherent
    # answer from these sources, it returns "" and we fall through to
    # the honest fallback below — never paste raw fragments.
    if sources:
        synthesised = _answer_from_sources_improved(
            query, sources, target_language, model_error=format_model_error()
        )
        if synthesised:
            return synthesised

    # PRIORITY 2: search the web with a SUBJECT-shaped query (the raw
    # question latches retrieval onto the wrong word) and synthesise
    # from what comes back — but ONLY when the question needs the web
    # at all (decision_policy.should_search_web). The fallback used to
    # search unconditionally, which re-introduced the name search for
    # exam/personal questions the chat route had already decided
    # needed no web. The profile block is stripped before shaping:
    # it is model context, never search terms.
    from app.services.decision_policy import should_search_web

    # Strip the [USER_PROFILE] block FIRST: it is model context, never
    # search terms, and its words must not steer the search decision
    # either (a saved subject containing "current" would force a web
    # search for every question).
    query = re.sub(
        r"\[USER_PROFILE\].*?\[/USER_PROFILE\]", " ", query,
        flags=re.IGNORECASE | re.DOTALL,
    )
    query = re.sub(r"\s+", " ", query).strip()
    web_sources: list[dict[str, Any]] = []
    # A question about an attached document never searches the web:
    # the file grounds the answer, and a search on the question can
    # only return strangers' profiles or random snippets about the
    # words in it (the live quiz-PDF failure). The doc is visible in
    # the sources we already have — a URL-less "Attached document"
    # entry — so pass that through as has_pdf.
    _has_doc = any(
        str(s.get("title") or "") == "Attached document"
        or (
            not str(s.get("url") or "").strip()
            and str(s.get("source_type") or "") == "knowledge"
        )
        for s in (sources or [])
    )
    _needs_web, _ = should_search_web(query, has_pdf=_has_doc)
    if _needs_web:
        try:
            from .retrieval_v2 import retrieve_sources

            web_sources = retrieve_sources(subject_search_query(query), max_results=4)
        except Exception:
            web_sources = []
    if web_sources:
        synthesised = _answer_from_sources_improved(
            query, web_sources, target_language, model_error=format_model_error()
        )
        if synthesised:
            return synthesised

    # PRIORITY 3: honest fallback — never invent an answer, never echo
    # the question back as a heading. One short sentence plus what
    # would help. Round 4.2: when a model call actually failed, name
    # the provider and the real error — "the model wasn't available"
    # is false when Groq is up but the call was starved or
    # rate-limited.
    _model_err = format_model_error()
    _model_err_line = f"\n\nModel failure: {_model_err}" if _model_err else ""
    if target_language == "hinglish":
        return (
            "Main iska verified answer abhi nahi de sakta — the model wasn't available "
            "aur reliable sources nahi mile.\n\n"
            "Kya madad karega: ek working model key, ya question ko exact topic ke saath dobara likhna."
            + _model_err_line
        )

    return (
        "I couldn't verify an answer for this right now — the model wasn't available "
        "and I found no reliable sources.\n\n"
        "What would help: a working model key, or rephrasing with the exact topic."
        + _model_err_line
    )


def _basic_synthesis(query: str, sources: list[dict[str, Any]], target_language: str) -> str:
    """Simple synthesis — delegates to the coherence-checked synthesis.

    Kept for callers that used to list raw snippets: it never lists
    fragments. Returns "" when no coherent answer can be built, so the
    caller falls through to the honest 'couldn't verify' answer."""
    from .credon_brain import _answer_from_sources_improved

    return _answer_from_sources_improved(query, sources, target_language)


# ── Public API ───────────────────────────────────────────────────

def _use_model() -> bool:
    generation_enabled = os.getenv("USE_MODEL_GENERATION", "true").lower() == "true"
    if not generation_enabled:
        return False
    local_enabled = os.getenv("USE_LOCAL_MODEL", "true").lower() == "true"
    cloud_enabled = bool(os.getenv("DEEPSEEK_API_KEY", "").strip() or os.getenv("GROQ_API_KEY", "").strip())
    return local_enabled or cloud_enabled


def think_about_sources(
    query: str,
    sources: list[dict[str, Any]],
    model: str | None = None,
) -> str:
    """Run internal reasoning step on the sources.  Returns short analysis text.
    Also works without sources for math/code questions."""
    if not _use_model():
        return ""
    if not sources:
        # Still think for complex queries (math, code) even without sources
        msgs = [
            {"role": "system", "content": _THINKING_SYSTEM},
            {"role": "user", "content": f"Question: {query}\n\nNo web sources available. Analyze using your own knowledge."},
        ]
        return generate_sync(msgs, model=model)
    msgs = _build_thinking_messages(query, sources)
    return generate_sync(msgs, model=model)


def think_about_sources_stream(
    query: str,
    sources: list[dict[str, Any]],
    model: str | None = None,
) -> Generator[str, None, None]:
    """Stream thinking tokens word-by-word for DeepSeek-style live thinking display."""
    if not _use_model():
        return
    if not sources:
        msgs = [
            {"role": "system", "content": _THINKING_SYSTEM},
            {"role": "user", "content": f"Question: {query}\n\nNo web sources available. Analyze using your own knowledge."},
        ]
    else:
        msgs = _build_thinking_messages(query, sources)
    for token in generate_stream(msgs, model=model):
        yield token


def generate_answer_stream(
    query: str,
    sources: list[dict[str, Any]],
    target_language: str,
    model: str | None = None,
    thinking: str = "",
    product_mode: str | None = None,
    answer_style: str | None = None,
    style_hints: str | None = None,
) -> Generator[str, None, None]:
    if not _use_model():
        yield _fallback_answer(query, sources, target_language)
        return
    msgs = _build_messages(
        query, sources, target_language, thinking=thinking,
        product_mode=product_mode, answer_style=answer_style,
        style_hints=style_hints,
    )
    had_output = False
    for token in generate_stream(msgs, model=model):
        had_output = True
        yield token
    if not had_output:
        yield _fallback_answer(query, sources, target_language)


def generate_grounded_answer(
    query: str,
    sources: list[dict[str, Any]],
    target_language: str,
    model: str | None = None,
    thinking: str = "",
    product_mode: str | None = None,
    answer_style: str | None = None,
    style_hints: str | None = None,
) -> str:
    if not _use_model():
        return _fallback_answer(query, sources, target_language)
    msgs = _build_messages(
        query, sources, target_language, thinking=thinking,
        product_mode=product_mode, answer_style=answer_style,
        style_hints=style_hints,
    )

    # Use orchestrator (single-model path) when available
    try:
        from app.services.orchestrator import orchestrate_sync
        result = orchestrate_sync(
            msgs, query=query,
            sources=sources or None,
            model_hint=model,
        )
    except Exception:
        result = generate_sync(msgs, model=model)

    if not result:
        return _fallback_answer(query, sources, target_language)

    degraded_markers = [
        "analyzing the query and searching my knowledge base",
        "building a comprehensive response based on available information",
        "while i'm building a deeper understanding",
        "i'm building a deeper understanding",
        "i'm continuously learning",
        "try enabling web search",
        "i'm building understanding",
        "here's what i found so far",
        "here's what i can suggest while",
        "based on my analysis of",
        "i don't have enough information yet",
        "still developing my knowledge",
        "currently building my understanding",
    ]
    result_lower = result.lower()
    if any(marker in result_lower for marker in degraded_markers):
        return _fallback_answer(query, sources, target_language)

    # Anti-hallucination guard: strip any model name/spec the
    # retrieved sources never mention (regression: the invented
    # "GPT-6.2 Astra" with fake benchmark scores). The sanitizer is
    # deterministic and returns the answer unchanged when everything
    # in it is grounded, so legitimate comparisons pass through.
    try:
        from app.services.answer_validator import sanitize_unverified_model_claims

        result, _removed = sanitize_unverified_model_claims(result, sources or [], query=query)
    except Exception:
        pass

    # Quality gate (round 4, Track 2): strip vacuous filler openers/
    # closers and any heading the strip leaves empty. Runs after the
    # sanitizer so neither step can leave the other's residue behind.
    # Both are deterministic no-ops on answers without filler, and
    # the chat paths' _clean_answer applies the same empty-section
    # pass — this covers the callers that never go through _clean_answer
    # (cognitive engine, document summaries).
    try:
        from app.services.answer_validator import (
            humanize_answer,
            strip_empty_sections,
            strip_filler,
        )

        result = strip_filler(result)
        result = humanize_answer(result)
        result = strip_empty_sections(result)
    except Exception:
        pass

    return result


def _is_near_repeat(result: str, context: str) -> bool:
    """True when most of the result's sentences already appear in the
    previous answer — i.e. the 'follow-up' just repeated it."""
    def _sentences(text: str) -> set[str]:
        return {
            re.sub(r"\s+", " ", s.strip().lower())
            for s in re.split(r"(?<=[.!?])\s+", text)
            if len(s.strip()) > 25
        }

    result_sents = _sentences(result)
    if not result_sents:
        return True
    context_sents = _sentences(context)
    return len(result_sents & context_sents) / len(result_sents) >= 0.6


def _topic_terms_from_context(context: str) -> list[str]:
    """Subject words of the previous answer, in order of appearance
    (first two sentences), for a depth re-search."""
    from .credon_brain import _STOPWORDS

    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", context or "")
    text = re.sub(r"[#*>`_]", " ", text)
    first = " ".join(re.split(r"(?<=[.!?])\s+", text.strip())[:2])
    terms: list[str] = []
    for w in re.findall(r"[A-Za-z]{3,}", first.lower()):
        if w in _STOPWORDS or w in terms:
            continue
        terms.append(w)
        if len(terms) >= 6:
            break
    return terms


_HONEST_FALLBACK_MARKERS = (
    "couldn't verify",
    "wasn't able to find",
    "couldn't find sources",
    "the model wasn't available",
)


def _followup_depth_answer(context: str, target_language: str) -> str:
    """Add real depth to a follow-up from fresh web sources.

    Searches the previous answer's topic, keeps only complete sentences
    that are NOT already in the previous answer, and returns up to two
    of them with sources. Returns "" when nothing new can be supported
    — the caller then answers honestly instead of repeating. Never
    quotes fragments or social-profile pages.
    """
    if any(m in (context or "").lower() for m in _HONEST_FALLBACK_MARKERS):
        return ""
    # Never add web depth to a document-grounded answer: the previous
    # answer cites the document itself ("(p. N)" page citations are
    # the document summariser's signature), so its topic terms come
    # from the file — web sentences about those terms would be
    # off-topic content injected into a document conversation.
    if re.search(r"\(p\. \d+", context or ""):
        return ""
    from .credon_brain import (
        _complete_sentences,
        _is_junk_source,
        _similarity,
        _source_display_title,
    )

    terms = _topic_terms_from_context(context)
    if not terms:
        return ""
    try:
        from .retrieval_v2 import retrieve_sources

        web_sources = retrieve_sources(" ".join(terms), max_results=4)
    except Exception:
        return ""
    context_sents = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", context))
        if len(s.strip()) > 25
    ]
    new: list[tuple[str, dict[str, Any]]] = []
    used_sources: list[dict[str, Any]] = []
    for src in web_sources:
        if _is_junk_source(src) or not str(src.get("url") or "").strip():
            continue
        for sent in _complete_sentences(str(src.get("snippet") or "")):
            if not any(t in sent.lower() for t in terms[:3]):
                continue
            if any(_similarity(sent, cs) > 0.7 for cs in context_sents):
                continue
            if any(_similarity(sent, prev) > 0.85 for prev, _ in new):
                continue
            new.append((sent, src))
            if src not in used_sources:
                used_sources.append(src)
            if len(new) >= 2:
                break
        if len(new) >= 2:
            break
    if not new:
        return ""
    points = "\n".join(f"- {s}" for s, _ in new)
    sources_block = "\n".join(
        f"- [{_source_display_title(s)}]({s['url']})" for s in used_sources[:3]
    )
    if target_language == "hinglish":
        return (
            "Sources se is baare mein aur detail:\n\n"
            f"{points}\n\n**Sources:**\n{sources_block}"
        )
    return (
        "Here's more on this from the sources:\n\n"
        f"{points}\n\n**Sources:**\n{sources_block}"
    )


def generate_followup_from_context(
    query: str,
    context: str,
    target_language: str,
    model: str | None = None,
) -> str:
    def _context_fallback() -> str:
        # First try to add REAL depth from fresh sources about the
        # previous answer's topic (new sentences only, never a repeat).
        # The old fallback dead-ended here with an honest refusal; the
        # refusal was an improvement over the verbatim repeat, but a
        # follow-up should deliver depth when the sources support it.
        depth = _followup_depth_answer(context, target_language)
        if depth:
            return depth
        # No deeper answer came back: say what is missing AND offer one
        # specific next step instead of a dead end.
        if target_language == "hinglish":
            return (
                "Main is baare mein aur detail abhi nahi de paaya — model se deeper explanation nahi mila. "
                "Ek specific part poochho (jaise: timeline, key numbers, ya yeh kaise kaam karta hai) — "
                "ya ek working model key add karo, phir main poora detail de dunga."
            )
        return (
            "I couldn't expand on that answer right now — the model didn't return a deeper explanation. "
            "Try asking about one specific part (for example, the timeline, the key numbers, or how it works) — "
            "or add a working model key and I'll expand it in full."
        )

    if not context.strip():
        return _fallback_answer(query, [], target_language)

    lang_hint = (
        "Reply in natural Hinglish (Hindi+English in Latin script)."
        if target_language == "hinglish"
        else "Reply only in English."
    )

    def _followup_messages(short_context: str) -> list[dict[str, str]]:
        return [
            {"role": "system", "content": _FOLLOWUP_SYSTEM},
            {
                "role": "user",
                "content": (
                    f"User follow-up: {query}\n\n"
                    f"{lang_hint}\n\n"
                    f"Previous answer context:\n{short_context}"
                ),
            },
        ]

    degraded_markers = [
        "analyzing the query and searching my knowledge base",
        "building a comprehensive response based on available information",
        "while i'm building a deeper understanding",
        "i'm building a deeper understanding",
        "i'm continuously learning",
        "try enabling web search",
        "here's what i can suggest while",
        "i'm building understanding",
        "here's what i found so far",
        "based on my analysis of",
        "i don't have enough information yet",
        "still developing my knowledge",
        "currently building my understanding",
        # An honest "couldn't verify" fallback is not a follow-up
        # answer either: it must fall through to _context_fallback
        # (depth attempt, then an honest refusal with a next step),
        # not be delivered as the follow-up itself.
        "wasn't able to find a strong answer",
        "couldn't verify an answer",
        "the model wasn't available",
    ]

    def _usable(result: str) -> bool:
        if not result or not result.strip():
            return False
        lowered = result.lower()
        if any(marker in lowered for marker in degraded_markers):
            return False
        if "User follow-up:" in result:
            return False
        # A follow-up that mostly repeats the previous answer is not an
        # answer at all — it is the exact failure users reported.
        if _is_near_repeat(result, context):
            return False
        return True

    result = generate_sync(_followup_messages(context[:2200]), model=model)
    if not _usable(result):
        # Retry once with a shorter context and a sharper instruction —
        # long contexts are what usually make the model echo or stall.
        retry_messages = _followup_messages(context[:800])
        retry_messages[1]["content"] += (
            "\n\nAdd NEW information the previous answer did not have: "
            "a concrete example, more depth, or why it matters. "
            "Do not repeat sentences from the previous answer."
        )
        result = generate_sync(retry_messages, model=model)

    if not _usable(result):
        return _context_fallback()

    # Anti-hallucination guard, same as the main path: a follow-up
    # goes through generate_sync directly, so nothing sanitizes it
    # otherwise. Grounding is the question PLUS the previous answer —
    # a model the previous answer already named (and that answer was
    # itself sanitized) is not an invention; only a name neither
    # mentions is stripped.
    try:
        from app.services.answer_validator import sanitize_unverified_model_claims

        result, _removed = sanitize_unverified_model_claims(
            result, [], query=f"{query}\n{context}"
        )
    except Exception:
        pass

    # Same filler gate as the main path (round 4, Track 2), plus the
    # humanizer rewrite so document summaries read less like AI too.
    try:
        from app.services.answer_validator import (
            humanize_answer,
            strip_empty_sections,
            strip_filler,
        )

        result = strip_filler(result)
        result = humanize_answer(result)
        result = strip_empty_sections(result)
    except Exception:
        pass

    return result
