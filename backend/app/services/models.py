"""Multi-model orchestration layer with production-safe failover.

Supports local Ollama + cloud providers (DeepSeek, Groq) with
deterministic fallback order so behavior remains stable after deployment.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Any, Generator, cast
import math
import hashlib

import requests

# ── Available model registry ─────────────────────────────────────

CLOUD_PROVIDERS = {"groq", "openrouter", "gemini", "deepseek"}


@dataclass
class ModelInfo:
    id: str
    label: str
    provider: str          # internal: "ollama" | "groq" | "openrouter" | "gemini" | "deepseek"
    description: str
    default: bool = False


# ── Credon model: exactly ONE ────────────────────────────────────
# Credon is one model, not a family of renamed models. It is backed by
# DeepSeek (the only cloud provider with a working key on this deployment).
# Old brand ids (credon-alpha, credon-deep, credon-scout, ...) are mapped
# to "credon" so stale frontend selections keep working.
BRAND_MODELS: dict[str, dict[str, str]] = {
    "credon": {
        "provider": "deepseek",
        "api_model": "deepseek-reasoner",
        "label": "Credon",
        "description": "One model — real answers, checked against live sources",
    },
}

# Old brand ids → the single model (backwards compatibility only).
_LEGACY_MODEL_IDS: dict[str, str] = {
    "credon-alpha": "credon",
    "credon-alpha-reasoning": "credon",
    "credon-alpha-flash": "credon",
    "credon-deep": "credon",
    "credon-scout": "credon",
}

_BRAND_CHAIN = ["credon"]


def normalize_model_id(model: str | None) -> str:
    """Map any model id (including stale/legacy ones) to the single model."""
    if not model:
        return "credon"
    mid = model.strip()
    return _LEGACY_MODEL_IDS.get(mid, "credon" if mid.startswith("credon") else mid)


def _brand_entry(model: str) -> dict[str, str] | None:
    return BRAND_MODELS.get(normalize_model_id(model))


def _static_models_from_brands() -> list[ModelInfo]:
    models: list[ModelInfo] = []
    for brand_id, entry in BRAND_MODELS.items():
        models.append(
            ModelInfo(
                brand_id,
                entry["label"],
                entry["provider"],
                entry["description"],
                default=brand_id == "credon",
            )
        )
    return models


_STATIC_MODELS: list[ModelInfo] = _static_models_from_brands()


def _ollama_url() -> str:
    return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")


def _deepseek_url() -> str:
    return os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")


def _deepseek_api_key() -> str:
    return os.getenv("DEEPSEEK_API_KEY", "").strip()


def _groq_url() -> str:
    return os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")


def _groq_api_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


def _openrouter_url() -> str:
    return os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")


def _openrouter_api_key() -> str:
    return os.getenv("OPENROUTER_API_KEY", "").strip()


def _gemini_url() -> str:
    return os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")


def _gemini_api_key() -> str:
    return os.getenv("GEMINI_API_KEY", "").strip()


def _provider_credentials(provider: str) -> tuple[str, str]:
    """Return (api_key, base_url) for a cloud provider.
    Mesh lanes (nvidia/cerebras/mistral/zai) resolve through the registry."""
    from . import mesh

    if provider in {"nvidia", "cerebras", "mistral", "zai"}:
        api_key, base_url, _ = mesh.lane_credentials(provider)
        return api_key, base_url
    if provider == "deepseek":
        return _deepseek_api_key(), _deepseek_url()
    if provider == "groq":
        return _groq_api_key(), _groq_url()
    if provider == "openrouter":
        return _openrouter_api_key(), _openrouter_url()
    if provider == "gemini":
        return _gemini_api_key(), _gemini_url()
    return "", ""


def _provider_headers(provider: str, api_key: str) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://credon-ai.local"
        headers["X-Title"] = "Credon AI"
    return headers


def _runtime_mode() -> str:
    """Runtime mode: auto | cloud | local."""
    mode = os.getenv("MODEL_RUNTIME_MODE", "auto").strip().lower()
    return mode if mode in {"auto", "cloud", "local"} else "auto"


def _deepseek_default_model() -> str:
    return os.getenv("DEEPSEEK_MODEL", "deepseek-reasoner").strip() or "deepseek-reasoner"


# Agent synthesis model: the fast, non-reasoning DeepSeek model.
# deepseek-reasoner thinks out loud before answering, so on the agent's
# long prompts (work logs of several thousand chars) it regularly takes
# far longer than the 35s cloud timeout — the call then returns empty and
# the agent falls through to the Brain fallback, which is how exam-prep
# runs ended up with no cheat-sheet, no quiz and no PDFs. Agent prompts
# are synthesis, not deep reasoning, so deepseek-chat is the right model
# for them: faster, and it answers instead of timing out.
AGENT_MODEL = "deepseek-chat"
AGENT_TIMEOUT_SEC = 90
# Worst case across the whole agent fallback chain (DeepSeek → Groq →
# Gemini). Per-attempt timeouts above are capped by this deadline.
AGENT_TOTAL_TIMEOUT_SEC = 240


def _groq_default_model() -> str:
    # Groq free tier (no card, console.groq.com): the Llama chat models
    # left the free tier in Aug 2026, so the old default
    # llama-3.3-70b-versatile fails on a free key. openai/gpt-oss-20b is
    # the free-tier workhorse (30 RPM, 1,000 req/day). GROQ_MODEL still
    # overrides this for paid keys.
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b"
    return model if model.startswith("groq:") else f"groq:{model}"


def _openrouter_default_model() -> str:
    model = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free").strip()
    return model if model.startswith("or:") else f"or:{model}"


def _gemini_default_model() -> str:
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
    return model if model.startswith("gem:") else f"gem:{model}"


def _cloud_api_model(model: str) -> str:
    if model.startswith("mesh:"):
        return model.split("/", 1)[1] if "/" in model[5:] else model[5:]
    brand = _brand_entry(model)
    if brand:
        # Honour DEEPSEEK_MODEL env override for the single model.
        if brand["provider"] == "deepseek":
            return _deepseek_default_model()
        return brand["api_model"]
    if model.startswith("deepseek"):
        return model
    if ":" in model and model.split(":", 1)[0] in {"groq", "or", "gem"}:
        return model.split(":", 1)[1]
    return model


def _cloud_provider_for_model(model: str) -> str | None:
    if model.startswith("mesh:"):
        return model[5:].split("/", 1)[0]
    brand = _brand_entry(model)
    if brand:
        return brand["provider"]
    if model.startswith("groq:"):
        return "groq"
    if model.startswith("or:"):
        return "openrouter"
    if model.startswith("gem:"):
        return "gemini"
    if model.startswith("deepseek"):
        return "deepseek"
    for item in _STATIC_MODELS:
        if item.id == model and item.provider in CLOUD_PROVIDERS:
            return item.provider
    return None


def _is_cloud_model(model: str) -> bool:
    return _cloud_provider_for_model(model) is not None


def list_available_models() -> list[dict[str, Any]]:
    """Return the Credon model family with availability flags.

    Provider names never leave this module — the API only exposes
    the Credon-branded family.
    """
    available: list[dict[str, Any]] = []
    for m in _STATIC_MODELS:
        provider = _cloud_provider_for_model(m.id)
        api_key, _ = _provider_credentials(provider) if provider else ("", "")
        available.append({
            "id": m.id,
            "label": m.label,
            "provider": "credon",
            "description": m.description,
            "default": m.default,
            "available": bool(api_key),
        })
    return available


def default_model() -> str:
    """There is exactly one model: Credon (DeepSeek-backed)."""
    return "credon"


# ── Generation helpers ───────────────────────────────────────────

_available_models_cache: set[str] = set()
_cache_time: float = 0


def _refresh_ollama_cache() -> set[str]:
    global _available_models_cache, _cache_time
    now = time.time()
    if now - _cache_time <= 60 and _available_models_cache:
        return _available_models_cache
    try:
        resp = requests.get(f"{_ollama_url()}/api/tags", timeout=3)
        if not resp.ok:
            _available_models_cache = set()
            return _available_models_cache
        _available_models_cache = {m["name"] for m in resp.json().get("models", [])}
        _cache_time = now
    except Exception:
        _available_models_cache = set()
    return _available_models_cache


def _ollama_retry_candidates(chosen: str) -> list[str]:
    available = _refresh_ollama_cache()
    if not available:
        return [chosen]

    preferred_order = [
        chosen,
        "qwen3:8b",
        "deepseek-r1:8b",
        "qwen3:4b",
        "deepseek-r1:1.5b",
        "llama3.2:3b",
        "gemma3:4b",
        "phi4-mini:3.8b",
    ]
    ordered: list[str] = []
    for model_id in preferred_order:
        if model_id in available and model_id not in ordered:
            ordered.append(model_id)
    for model_id in sorted(available):
        if model_id not in ordered:
            ordered.append(model_id)
    return ordered or [chosen]

def _is_ollama_available(model: str | None = None) -> bool:
    """Health check — is Ollama responding AND does the model exist?"""
    available = _refresh_ollama_cache()
    if model:
        return model in available
    return bool(available)


def _is_deterministic_short(question: str) -> bool:
    """True only for greetings / simple math / very short fixed phrases.

    The hardcoded Brain knowledge base may answer ONLY these. A factual
    question — however short — must go to the real model or to an honest
    "I couldn't verify this" answer, never to a fuzzy-matched canned entry.
    """
    q = question.strip().lower()
    if not q or len(q) > 80:
        return False
    if re.fullmatch(r"(hi|hello|hey|hii+|yo|good (morning|afternoon|evening|night)|thanks?|thank you|bye|ok|okay)[!.? ]*", q):
        return True
    # Simple arithmetic, e.g. "12 + 8" / "what is 15*3?"
    if re.search(r"\d+\s*[+\-*/^%]\s*\d+", q):
        return True
    return False


def _fallback_builtin_answer(messages: list[dict[str, str]]) -> str:
    """Last resort when the real model is unavailable.

    Rules: the model is tried first by the caller. Here we may (a) answer
    a greeting / simple maths deterministically, (b) summarise real web
    sources with their URLs, or (c) say honestly that we could not verify
    an answer. We NEVER return a fuzzy-matched canned knowledge-base
    answer for a factual question.
    """
    from .credon_brain import (
        answer_self_question,
        credon_answer,
        _answer_from_sources_improved,
        _source_display_title,
    )

    user_msg = ""
    for m in messages:
        if m.get("role") == "user":
            user_msg = m.get("content", "")

    # Extract the actual question (before sources)
    question = user_msg.split("--- Sources ---")[0].strip()
    question = re.sub(r"^Question:\s*", "", question).strip()
    question = question.split("--- Internal Analysis ---")[0].strip()
    # Safety net: the question is echoed back as the fallback answer's
    # heading (capped at 200 chars), so a leaked '[Response style
    # instructions: ...]' block in it would appear verbatim in
    # user-visible text. Style hints belong in the system message only.
    question = re.sub(r"\[Response style instructions:[^\]]*\]", "", question, flags=re.DOTALL).strip()

    # Self-referential questions ("What do you do", "Who are you") are
    # answered deterministically here — never web-searched, where they
    # come back as a song/person/company.
    self_answer = answer_self_question(question)
    if self_answer:
        return self_answer

    # Agent synthesis prompts are long work logs, not questions. Never match
    # them against the hardcoded Knowledge Base — a fuzzy match (e.g. the
    # "how to train an ai model" entry, score > 0.58) would return a canned,
    # off-topic answer for the agent's final report. Skip to source
    # synthesis / the honest fallback instead.
    is_agent_synthesis = (
        len(question) > 500
        or "Work log:" in user_msg
        or "Synthesize" in user_msg
    )
    # Never echo a long prompt back as the answer's heading: the honest
    # fallback used to return "**{whole 9000-char work log}**", which the
    # agent then delivered as its final answer. Cap the echo at 200 chars.
    short_question = question[:200]

    # 1. Deterministic short answers only (greeting / simple maths).
    if not is_agent_synthesis and _is_deterministic_short(question):
        brain_answer = credon_answer(question)
        if brain_answer:
            return brain_answer

    # 2. Extract source content and synthesize from the sources only.
    sources_text = ""
    if "--- Sources ---" in user_msg:
        sources_text = user_msg.split("--- Sources ---")[1].strip()

    if sources_text:
        source_lines: list[str] = []
        current_source: list[str] = []
        for line in sources_text.split("\n"):
            if line.startswith("Source ") and current_source:
                source_lines.append("\n".join(current_source))
                current_source = [line]
            else:
                current_source.append(line)
        if current_source:
            source_lines.append("\n".join(current_source))

        # Build structured sources for Brain. The source block format
        # from _build_messages is "Source N: {title}\nURL: {url}\nContent:
        # {snippet}" — the old regex looked for "Title:" which never
        # matches, so every source was labelled the literal word "Source"
        # (that is the bare "Source" list in exported chat PDFs).
        # NOTE: the title pattern uses [ \t]* (not \s*) so an empty
        # title cannot swallow the newline and capture the "URL: ..."
        # line as the title.
        parsed_sources: list[dict[str, str]] = []
        for src in source_lines[:4]:
            title_match = re.search(r"^Source \d+:[ \t]*(.+)$", src, re.MULTILINE)
            url_match = re.search(r"URL:\s*(.+)", src)
            content_match = re.search(r"Content:\s*(.+)", src, re.DOTALL)
            entry = {
                "title": title_match.group(1).strip() if title_match else "",
                "url": url_match.group(1).strip() if url_match else "",
                "snippet": content_match.group(1).strip()[:400] if content_match else "",
            }
            # Drop sources with no URL or no content — they cannot be
            # cited or quoted, and labelling them "Source" is what made
            # past answers unverifiable.
            if entry["url"] and entry["snippet"]:
                entry["title"] = _source_display_title(entry)
                parsed_sources.append(entry)

        if not is_agent_synthesis and parsed_sources:
            synthesised = _answer_from_sources_improved(question, parsed_sources, "en")
            if synthesised:
                return synthesised

    # 3. DuckDuckGo web fallback when local/cloud generation and Credon Brain do not have enough context.
    # Never for agent synthesis: the "question" is a multi-thousand-char
    # work log, not a search query — querying with it wastes a slow web
    # call and can only return off-topic snippets. Fall through to the
    # honest fallback below instead.
    if not is_agent_synthesis:
        try:
            from .retrieval_v2 import retrieve_sources

            web_sources = retrieve_sources(question, max_results=4)
        except Exception:
            web_sources = []
        if web_sources:
            synthesised = _answer_from_sources_improved(question, web_sources, "en")
            if synthesised:
                return synthesised
            source_points = "\n".join(
                f"- **{_source_display_title(src)}**: {(src.get('snippet') or '').strip()[:220]}"
                for src in web_sources[:3]
                if (src.get('snippet') or '').strip() and src.get('url')
            )
            if source_points:
                source_links = "\n".join(
                    f"- [{_source_display_title(src)}]({src.get('url')})"
                    for src in web_sources[:3]
                    if src.get('url')
                )
                return (
                    f"**{short_question}**\n\n"
                    "I found relevant web context and summarized the strongest points below:\n\n"
                    f"{source_points}\n\n"
                    f"**Sources:**\n{source_links}"
                )

    # 4. Honest fallback — NEVER says "building understanding" / "try enabling web search" / "continuously learning"
    return (
        f"**{short_question}**\n\n"
        f"I wasn't able to find a strong answer for this right now. "
        f"Here's what might help:\n\n"
        f"- Rephrase your question with more specific details\n"
        f"- Break it into smaller, focused sub-questions\n"
        f"- Provide additional context about what you need\n\n"
        f"**You might also want to know:**\n"
        f"- What specific aspect are you most interested in?\n"
        f"- Can you give an example of what you're looking for?\n"
        f"- Would a related topic be helpful?"
    )


def generate_stream(
    messages: list[dict[str, str]],
    model: str | None = None,
) -> Generator[str, None, None]:
    """Stream tokens with deterministic fallback: selected → cloud → local → Brain."""
    chosen = normalize_model_id(model) if model else default_model()
    mode = _runtime_mode()

    cloud_candidates = _cloud_retry_candidates(chosen)
    for candidate in cloud_candidates:
        had_cloud_output = False
        for token in _generate_cloud_stream(messages, candidate):
            had_cloud_output = True
            yield token
        if had_cloud_output:
            return

        cloud_text = _generate_cloud_sync(messages, candidate)
        if cloud_text:
            yield cloud_text
            return

    if mode == "cloud":
        yield _fallback_builtin_answer(messages)
        return

    local_seed = chosen if not _is_cloud_model(chosen) else (os.getenv("OLLAMA_MODEL") or "qwen3:8b")
    if not _is_ollama_available(local_seed):
        print(f"[Credon] Ollama/{local_seed} unavailable, cloud exhausted, using Brain fallback")
        yield _fallback_builtin_answer(messages)
        return

    for candidate in _ollama_retry_candidates(local_seed):
        try:
            resp = requests.post(
                f"{_ollama_url()}/api/chat",
                json={"model": candidate, "messages": messages, "stream": True},
                stream=True,
                timeout=35,
            )
            resp.raise_for_status()
            import json as _json
            emitted = False
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    chunk = _json.loads(line)
                    token = chunk.get("message", {}).get("content", "")
                    if token:
                        emitted = True
                        yield token
                    if chunk.get("done"):
                        return
                except _json.JSONDecodeError:
                    continue
            if emitted:
                return
        except Exception as exc:
            print(f"[Credon] Model stream error ({candidate}): {exc}")

    # Fallback: still give an answer
    yield _fallback_builtin_answer(messages)


def generate_sync(
    messages: list[dict[str, str]],
    model: str | None = None,
    timeout: int = 35,
) -> str:
    """Synchronous generation with deterministic fallback: selected → cloud → local → Brain."""
    chosen = normalize_model_id(model) if model else default_model()
    mode = _runtime_mode()

    for candidate in _cloud_retry_candidates(chosen):
        cloud_text = _generate_cloud_sync(messages, candidate, timeout=timeout)
        if cloud_text:
            return cloud_text

    if mode == "cloud":
        return _fallback_builtin_answer(messages)

    local_seed = chosen if not _is_cloud_model(chosen) else (os.getenv("OLLAMA_MODEL") or "qwen3:8b")
    if not _is_ollama_available(local_seed):
        print(f"[Credon] Ollama/{local_seed} unavailable for sync after cloud fallback")
        return _fallback_builtin_answer(messages)

    for candidate in _ollama_retry_candidates(local_seed):
        try:
            resp = requests.post(
                f"{_ollama_url()}/api/chat",
                json={"model": candidate, "messages": messages, "stream": False},
                timeout=25,
            )
            resp.raise_for_status()
            text = (resp.json().get("message", {}).get("content") or "").strip()
            if text:
                return text
        except Exception as exc:
            print(f"[Credon] Model sync error ({candidate}): {exc}")

    for candidate in _cloud_retry_candidates(chosen):
        cloud_text = _generate_cloud_sync(messages, candidate, timeout=timeout)
        if cloud_text:
            return cloud_text

    return _fallback_builtin_answer(messages)


def generate_agent_sync(messages: list[dict[str, str]]) -> str:
    """Agent synthesis call: fast model, 90s timeout per attempt.

    Walks the same fallback chain as chat (DeepSeek → Groq → Gemini):
    each provider gets up to AGENT_TIMEOUT_SEC, but the whole chain is
    capped at AGENT_TOTAL_TIMEOUT_SEC so one agent step can never hang
    for 3 × 90s. Auth/balance failures (401/402) fail fast in seconds,
    so in practice the chain resolves in a few seconds either way.

    Calls the cloud model directly — deliberately NOT via generate_sync,
    whose Brain/web fallbacks would otherwise return non-model text that
    the agent would then treat as a real answer (e.g. a web-synthesised
    reply to a short prompt, or the honest-fallback text). Returns the
    model text, or "" when the model produced nothing usable. Callers
    must handle "" by retrying with a shorter prompt or by answering
    honestly — never by treating a fallback as a real answer. No retry
    here: the caller retries with a shorter prompt, which is the retry
    that helps.
    """
    deadline = time.time() + AGENT_TOTAL_TIMEOUT_SEC
    for candidate in _cloud_retry_candidates(AGENT_MODEL):
        remaining = deadline - time.time()
        if remaining <= 0:
            break
        timeout = min(AGENT_TIMEOUT_SEC, max(5, int(remaining)))
        text = _generate_cloud_sync(messages, candidate, timeout=timeout)
        if text.strip():
            return text.strip()
    print("[Credon] agent model call returned no usable text")
    return ""


# ── Free-tier fallback chain ─────────────────────────────────────
# DeepSeek's balance is exhausted (402, key still valid) and the Groq
# key on Render is dead (401), so when the primary provider fails Credon
# must try a free-tier provider before falling through to Ollama /
# Brain / web synthesis. Order: primary → Groq (openai/gpt-oss-20b) →
# Gemini (gemini-2.5-flash, small daily allowance, so last). Only
# providers with a configured key are tried, each at most once per
# call — a 401/402 fails fast to the next provider, never retries the
# same one.
def _fallback_chain(primary: str) -> list[str]:
    chain: list[str] = []
    seen_providers: set[str] = set()
    for candidate in (primary, _groq_default_model(), _gemini_default_model()):
        provider = _cloud_provider_for_model(candidate)
        if not provider or provider in seen_providers:
            continue
        api_key, _ = _provider_credentials(provider)
        if not api_key:
            continue
        seen_providers.add(provider)
        chain.append(candidate)
    return chain


def _cloud_retry_candidates(chosen: str) -> list[str]:
    """Priority-ordered cloud lanes: primary → Groq → Gemini.

    The primary lane is the caller's explicit model when it names one
    (deepseek-chat for the agent, a groq:/gem: lane, or the "credon"
    brand which resolves to the DeepSeek default); anything else also
    resolves to the DeepSeek default. Groq and Gemini are appended as
    free-tier fallbacks whenever their keys are configured. Returns []
    when no cloud provider has a key at all.
    """
    if chosen.startswith("deepseek"):
        primary = chosen
    elif chosen.startswith(("groq:", "gem:", "or:")):
        primary = chosen
    else:
        # "credon" brand, a local model id, or anything else: DeepSeek.
        primary = _deepseek_default_model()
    return _fallback_chain(primary)


def cloud_retry_candidates(chosen: str) -> list[str]:
    """Public wrapper for cloud retry order."""
    return _cloud_retry_candidates(chosen)


def _generate_cloud_sync(messages: list[dict[str, str]], model: str, timeout: int = 35) -> str:
    from . import mesh

    provider = _cloud_provider_for_model(model)
    if not provider:
        return ""
    api_key, base_url = _provider_credentials(provider)
    if not api_key:
        return ""

    payload_text = " ".join(m.get("content", "") for m in messages)
    tokens = mesh.estimate_tokens(payload_text)
    started = time.time()
    try:
        resp = requests.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers=_provider_headers(provider, api_key),
            json={
                "model": _cloud_api_model(model),
                "messages": messages,
                "stream": False,
            },
            timeout=timeout,
        )
        if resp.status_code in (429, 500, 502, 503):
            mesh.report_cooldown(provider, resp.status_code)
            return ""
        resp.raise_for_status()
        data = resp.json()
        text = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
        )
        if text:
            print(f"[Credon] model served by {provider}:{_cloud_api_model(model)}")
            mesh.record_usage(provider, tokens)
            mesh.report_success(provider, (time.time() - started) * 1000)
        return text
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else 0
        if status in (429, 500, 502, 503):
            mesh.report_cooldown(provider, status)
        print(f"[Credon] Cloud model error ({provider}:{_cloud_api_model(model)}): {exc}")
        return ""
    except Exception as exc:
        print(f"[Credon] Cloud model error ({provider}:{_cloud_api_model(model)}): {exc}")
        return ""


def generate_cloud_sync(messages: list[dict[str, str]], model: str, timeout: int = 35) -> str:
    """Public wrapper for cloud sync generation."""
    return _generate_cloud_sync(messages, model, timeout=timeout)


def _generate_cloud_stream(
    messages: list[dict[str, str]], model: str
) -> Generator[str, None, None]:
    """Stream tokens from any OpenAI-compatible cloud provider (mesh-aware)."""
    from . import mesh

    provider = _cloud_provider_for_model(model)
    if not provider:
        return
    api_key, base_url = _provider_credentials(provider)
    if not api_key:
        return
    payload_text = " ".join(m.get("content", "") for m in messages)
    tokens = mesh.estimate_tokens(payload_text)
    started = time.time()
    first_token_at = 0.0
    try:
        import json as _json
        resp = requests.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers=_provider_headers(provider, api_key),
            json={
                "model": _cloud_api_model(model),
                "messages": messages,
                "stream": True,
            },
            stream=True,
            timeout=30,
        )
        if resp.status_code in (429, 500, 502, 503):
            mesh.report_cooldown(provider, resp.status_code)
            return
        resp.raise_for_status()
        emitted = False
        for line in resp.iter_lines():
            if not line:
                continue
            decoded = line.decode("utf-8", errors="ignore")
            if not decoded.startswith("data: "):
                continue
            payload_str = decoded[6:].strip()
            if payload_str == "[DONE]":
                break
            try:
                chunk = _json.loads(payload_str)
                delta = chunk.get("choices", [{}])[0].get("delta", {})
                token = delta.get("content", "")
                if token:
                    if not emitted:
                        first_token_at = time.time()
                        print(f"[Credon] model served by {provider}:{_cloud_api_model(model)}")
                        mesh.report_success(provider, (first_token_at - started) * 1000)
                        mesh.record_usage(provider, tokens)
                    emitted = True
                    yield token
            except _json.JSONDecodeError:
                continue
        if not emitted:
            mesh.report_cooldown(provider, 0)
    except Exception as exc:
        print(f"[Credon] Cloud stream error ({provider}:{_cloud_api_model(model)}): {exc}")


def _fallback_embedding(text: str, dim: int = 256) -> list[float]:
    vec = [0.0] * dim
    tokens = re.findall(r"\w+", text.lower())
    if not tokens:
        return vec
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        idx = int(digest[:8], 16) % dim
        sign = -1.0 if int(digest[8:10], 16) % 2 else 1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def generate_embedding(text: str, model: str | None = None) -> list[float]:
    """Create embeddings using Ollama with automatic local-model failover.
    Falls back to deterministic hashing embeddings if Ollama is unavailable."""
    chosen = model or os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
    if not text.strip():
        return _fallback_embedding(text)

    if not _is_ollama_available():
        return _fallback_embedding(text)

    base_candidates = [
        chosen,
        os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text"),
        "nomic-embed-text",
        "mxbai-embed-large",
        "all-minilm",
    ]
    seen_candidates: set[str] = set()
    candidates: list[str] = []
    for item in base_candidates:
        cid = (item or "").strip()
        if not cid or cid in seen_candidates:
            continue
        if "cloud" in cid:
            continue
        seen_candidates.add(cid)
        candidates.append(cid)

    for candidate in candidates:
        try:
            resp = requests.post(
                f"{_ollama_url()}/api/embeddings",
                json={"model": candidate, "prompt": text},
                timeout=4,
            )
            resp.raise_for_status()
            emb_payload = cast(dict[str, Any], resp.json())
            vec_any: Any = emb_payload.get("embedding")
            if isinstance(vec_any, list):
                vec = cast(list[Any], vec_any)
                if vec:
                    return [float(x) for x in vec]
        except Exception as exc:
            print(f"[Credon] Embedding error ({candidate}): {exc}")

    return _fallback_embedding(text)
