"""Image understanding helpers for chat attachments.

Vision order (first success wins):
1. Groq vision — ``qwen/qwen3.8-27b`` via the same Groq key the live
   backend already uses for chat (``openai/gpt-oss-20b``). Verified
   2 Dec 2026 against Groq's own docs
   (console.groq.com/docs/vision, /docs/models, /docs/rate-limits):
   the old Llama 4 vision models are RETIRED — Maverick shut down
   9 Mar 2026, Scout 17 Jul 2026 — and the only vision model Groq
   lists now is ``qwen/qwen3.8-27b`` (27B multimodal, 131K context,
   max 3 images/request, each image counts as 2048 input tokens).
   It sits on the same free-tier limits as gpt-oss-20b (30 RPM,
   1,000 req/day, 8K TPM), so the existing free Groq key can call it.
   It is a *preview* model, so Groq may retire it at short notice;
   a 404 is surfaced in the warning so that is diagnosable.
2. Local Ollama vision model (``OLLAMA_VISION_MODEL``, default
   ``llava:latest``) — local dev only; there is no Ollama on Render.
3. OCR + cloud text synthesis — honest about its limits.

Env vars (no keys in code, ever)
--------------------------------
``GROQ_API_KEY`` — the key already in the Render env for chat.
    No key -> Groq vision is skipped, never faked.
``GROQ_BASE_URL`` — default ``https://api.groq.com/openai/v1``.
``GROQ_VISION_MODEL`` — override, default ``qwen/qwen3.8-27b``.
``CREDON_VISION_ENABLED`` — ``false``/``0``/``no``/``off`` disables
    Groq vision. Default ON whenever a key is present.
"""

from __future__ import annotations

import base64
import io
import os
from typing import Any, Callable

import requests
from PIL import Image

from app.services.ocr_ingest import ocr_image_bytes
from app.services.models import generate_sync

# Groq vision docs: max image size 20 MB per request; each image counts
# as 2048 input tokens against the free tier's 8K TPM cap, so one image
# plus a short prompt always fits.
GROQ_VISION_MODEL_DEFAULT = "qwen/qwen3.8-27b"
GROQ_VISION_TIMEOUT_SEC = 60
GROQ_VISION_MAX_TOKENS = 1024
# Downscale so the base64 payload stays small and fast; 1568px on the
# long side is plenty for reading text and describing a scene.
_VISION_MAX_SIDE = 1568
_VISION_JPEG_QUALITY = 82

_FALSE_VALUES = {"0", "false", "no", "off"}


def _groq_api_key() -> str:
    return os.getenv("GROQ_API_KEY", "").strip()


def _groq_base_url() -> str:
    return os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")


def _groq_vision_model() -> str:
    return os.getenv("GROQ_VISION_MODEL", GROQ_VISION_MODEL_DEFAULT).strip() or GROQ_VISION_MODEL_DEFAULT


def _groq_vision_enabled() -> bool:
    return os.getenv("CREDON_VISION_ENABLED", "").strip().lower() not in _FALSE_VALUES


def _ollama_url() -> str:
    return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")


def _vision_model() -> str:
    return os.getenv("OLLAMA_VISION_MODEL", "llava:latest").strip() or "llava:latest"


def _is_ocr_placeholder(text: str) -> bool:
    return not text.strip() or text.startswith("[Image uploaded:")


def _image_facts(image_bytes: bytes) -> dict[str, Any]:
    try:
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        width, height = image.size
        return {"width": width, "height": height, "format": image.format or "image"}
    except Exception:
        return {"width": 0, "height": 0, "format": "image"}


def _fit_image_for_vision(image_bytes: bytes) -> tuple[bytes, str]:
    """Return ``(bytes, mime)`` sized for a vision API call.

    Small images pass through untouched; large ones are downscaled to
    1568px on the long side and re-encoded as JPEG. Never raises — on
    any failure the original bytes are returned as-is.
    """
    try:
        opened = Image.open(io.BytesIO(image_bytes))
        fmt = opened.format or "JPEG"
        image = opened.convert("RGB")
        width, height = image.size
        if max(width, height) <= _VISION_MAX_SIDE and len(image_bytes) <= 1_000_000:
            return image_bytes, Image.MIME.get(fmt, "image/jpeg")
        scale = _VISION_MAX_SIDE / max(width, height)
        small = image.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))),
            Image.Resampling.LANCZOS,
        )
        buf = io.BytesIO()
        small.save(buf, "JPEG", quality=_VISION_JPEG_QUALITY)
        return buf.getvalue(), "image/jpeg"
    except Exception:
        return image_bytes, "image/jpeg"


def _describe_with_groq_vision(
    image_bytes: bytes,
    question: str,
    *,
    timeout: float = GROQ_VISION_TIMEOUT_SEC,
    http_post: Callable[..., Any] | None = None,
) -> tuple[str, str]:
    """Describe an image with Groq's vision model.

    Returns ``(description, warning)``. ``description`` is "" when the
    call was skipped or failed; ``warning`` explains why (empty on
    success). ``http_post`` is injectable so tests can pass a fake
    instead of doing network I/O.
    """
    if not _groq_vision_enabled():
        return "", "Groq vision is disabled (CREDON_VISION_ENABLED=false)."
    api_key = _groq_api_key()
    if not api_key:
        return "", "Groq vision is not configured (no GROQ_API_KEY)."
    model = _groq_vision_model()
    payload_bytes, mime = _fit_image_for_vision(image_bytes)
    encoded = base64.b64encode(payload_bytes).decode("ascii")
    post = http_post or requests.post
    try:
        resp = post(
            f"{_groq_base_url()}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": question},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime};base64,{encoded}"},
                            },
                        ],
                    }
                ],
                "max_completion_tokens": GROQ_VISION_MAX_TOKENS,
                "stream": False,
            },
            timeout=timeout,
        )
    except Exception as exc:
        return "", f"Groq vision request failed: {str(exc)[:120]}"
    if not resp.ok:
        status = getattr(resp, "status_code", "?")
        if status == 404:
            detail = (
                f"Groq vision model {model} returned 404 — it may have been "
                "retired (Groq retired Llama 4 Scout/Maverick in 2026; check "
                "console.groq.com/docs/vision for the current vision model)."
            )
        elif status == 429:
            detail = "Groq vision rate limit reached (free tier: 30 req/min, 1,000 req/day)."
        elif status == 401:
            detail = "Groq vision rejected the API key (401)."
        else:
            detail = f"Groq vision request failed (HTTP {status})."
        return "", detail
    try:
        content = (
            resp.json()
            .get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
    except Exception:
        return "", "Groq vision returned an unreadable response."
    description = (content or "").strip()
    if not description:
        return "", "Groq vision returned an empty description."
    return description, ""


def _describe_with_ollama(image_bytes: bytes, question: str) -> tuple[str, str]:
    """Describe an image with a local Ollama vision model.

    Returns ``(description, warning)``; "" description when unavailable.
    """
    try:
        encoded = base64.b64encode(image_bytes).decode("ascii")
        resp = requests.post(
            f"{_ollama_url()}/api/chat",
            json={
                "model": _vision_model(),
                "messages": [
                    {
                        "role": "system",
                        "content": "You are Credon Vision. Analyze uploaded images directly and be specific, visual, and concise.",
                    },
                    {"role": "user", "content": question, "images": [encoded]},
                ],
                "stream": False,
            },
            timeout=45,
        )
        if resp.ok:
            description = (resp.json().get("message", {}).get("content") or "").strip()
            if description:
                return description, ""
            return "", "Vision model returned an empty description."
        return "", f"Vision model unavailable ({resp.status_code}). Configure OLLAMA_VISION_MODEL with a local vision model."
    except Exception as exc:
        return "", f"Vision model unavailable. Configure OLLAMA_VISION_MODEL with a local vision model. Detail: {str(exc)[:120]}"


def describe_image_bytes(image_bytes: bytes, prompt: str = "", allow_synthesis: bool = True) -> dict[str, Any]:
    """Return OCR + optional visual description for an uploaded image.

    The function never fails hard: if no vision model is reachable, it
    still returns OCR and image dimensions so the chat layer can provide
    a useful answer and explain what additional setup enables full
    visual understanding.

    With allow_synthesis=False the slow cloud/Brain synthesis fallback is
    skipped (used by the upload path, where a guessed description must not
    be stored as if it were the image's real content).
    """
    facts = _image_facts(image_bytes)
    ocr_text = ocr_image_bytes(image_bytes)
    description = ""
    method = "ocr_only"
    warning = ""
    question = prompt.strip() or (
        "Describe this image for a user. Identify visible objects, layout, text, style, mood, and any likely purpose. "
        "If it is a comic/page/design, summarize panels and notable visual details."
    )

    # 1. Groq vision — the live path (same key as chat).
    description, warning = _describe_with_groq_vision(image_bytes, question)
    if description:
        method = "groq_vision"
        warning = ""

    # 2. Local Ollama vision — local dev only.
    if not description:
        ollama_description, ollama_warning = _describe_with_ollama(image_bytes, question)
        if ollama_description:
            description = ollama_description
            method = "ollama_vision"
            warning = ""
        elif warning:
            warning = f"{warning} {ollama_warning}"
        else:
            warning = ollama_warning

    if not description and allow_synthesis:
        clean_ocr = "" if _is_ocr_placeholder(ocr_text) else ocr_text
        fallback_prompt = (
            "Create a helpful image-reading response from the OCR text and image metadata below. "
            "Be honest that visual model analysis was not available if OCR is limited, but do not talk about indexed files.\n\n"
            f"Image metadata: {facts}\n"
            f"OCR text: {clean_ocr or '[no readable OCR text]'}\n"
            f"User request: {prompt or 'Analyze the uploaded image.'}"
        )
        description = generate_sync([
            {"role": "system", "content": "You help users understand uploaded images from OCR and metadata when full vision is unavailable."},
            {"role": "user", "content": fallback_prompt},
        ])
        method = "ocr_synthesis"

    return {
        "description": description,
        "ocr_text": "" if _is_ocr_placeholder(ocr_text) else ocr_text,
        "method": method,
        "warning": warning,
        **facts,
    }
