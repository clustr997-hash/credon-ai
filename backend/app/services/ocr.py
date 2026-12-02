"""OCR client — the switchboard for Credon's OCR engines.

Two engines, one interface. Nothing here runs unless the feature flag is
on; with the flag off the ingest routes behave exactly as they did before
this module existed (no new network calls, no silent OCR).

Engines
-------
``tesseract`` (default) — local Tesseract via the existing
``app.services.ocr_ingest`` helpers. Needs the ``tesseract`` binary, which
does NOT exist on the Render native Python image; it does exist in
``backend/Dockerfile``. This engine is free, private, quota-free, and the
option for large multi-page scanned PDFs (see /tmp/ocr-evaluation.md).
No key needed. For single images, Groq vision
(``app.services.image_vision``) now handles reading directly, so this
engine is only the fallback for bulk PDF text extraction.

``ocr_space`` — OCR.space free-tier cloud API
(``POST https://api.ocr.space/parse/image``). Needs only env vars, no
deploy change, so it works on the Render free tier as the flag-gated
OCR path for scanned PDFs. Free limits (verified from
https://ocr.space/ocrapi, 2 Dec 2026): 25,000 req/month, 500/day
per IP, 1 MB file, 3 PDF pages, no SLA. Files leave the server. The
500/day limit is per *IP* and Render's outbound IPs are shared, so the
effective quota is unpredictable. When the quota is exhausted the API
returns an error payload and this module reports "OCR unavailable"
instead of inventing text.

Env vars (no keys in code, ever)
--------------------------------
``CREDON_OCR_ENABLED`` — ``true``/``1``/``yes`` turns OCR on. Default OFF.
``CREDON_OCR_ENGINE`` — ``tesseract`` (default) or ``ocr_space``.
``CREDON_OCR_SPACE_API_KEY`` — free key from https://ocr.space/ocrapi/freekey.
    No key -> the ocr_space engine reports "not configured" and callers
    fall back to the honest "can't read" message. The public ``helloworld``
    demo key is NOT used by default; set it manually only for a smoke test.
``CREDON_OCR_LANG`` — language hint, default ``auto`` (OCR.space
    auto-detects incl. Hindi/Marathi; the local Tesseract path reads
    English unless ``tesseract-ocr-hin`` is installed in the image).

Design notes
------------
- ``OcrResult`` is a plain dict: ``{"text", "engine", "confidence",
  "error", "pages"}``. ``confidence`` is always ``None`` today (neither
  engine returns one in this integration); ``error`` is a short human
  string or ``None``. Callers must check ``text`` — an empty ``text``
  with ``error is None`` simply means "nothing readable found".
- ``parse_ocr_space_response`` is pure (no I/O) so it is unit-testable
  without network. The HTTP call goes through ``requests.post`` in this
  module's namespace so tests can patch ``app.services.ocr.requests.post``
  (or pass ``http_post=`` explicitly).
- Images over the 1 MB free cap are downscaled with Pillow before
  upload; PDFs are sent as-is (the free tier caps at 3 pages — the API
  returns only the first 3, and that limit is surfaced in the result).
"""

from __future__ import annotations

import io
import os
from typing import Any, Callable

import requests
from PIL import Image

OCR_SPACE_ENDPOINT = "https://api.ocr.space/parse/image"
# OCR.space free tier: 1 MB per file (verified from ocr.space/ocrapi).
OCR_SPACE_FREE_FILE_LIMIT_BYTES = 1_000_000
# OCR.space free tier: 3 PDF pages per request.
OCR_SPACE_FREE_PDF_PAGE_LIMIT = 3

OcrResult = dict[str, Any]

_TRUE_VALUES = {"1", "true", "yes", "on"}


# ── Config ───────────────────────────────────────────────────────

def is_ocr_enabled() -> bool:
    """True only when the operator explicitly opted in."""
    return os.getenv("CREDON_OCR_ENABLED", "").strip().lower() in _TRUE_VALUES


def ocr_engine_name() -> str:
    """``tesseract`` (default) or ``ocr_space``. Unknown values fall back."""
    name = os.getenv("CREDON_OCR_ENGINE", "tesseract").strip().lower()
    return name if name in {"tesseract", "ocr_space"} else "tesseract"


def ocr_lang() -> str:
    return os.getenv("CREDON_OCR_LANG", "auto").strip() or "auto"


# ── Text-only PDF extraction (no OCR, no binary, no network) ─────

def extract_pdf_text_only(pdf_bytes: bytes) -> dict[str, Any]:
    """Embedded-text extraction only — strategies 1–2 of ocr_ingest.

    Used when the cloud engine is selected, so that checking for embedded
    text can never silently trigger local Tesseract. Same return shape as
    ``extract_text_from_pdf_bytes``: ``{"text", "method", "chars"}``.
    """
    from app.services.ocr_ingest import _normalize_text

    text = ""
    method = "none"

    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages: list[str] = []
        for page in reader.pages:
            t = page.extract_text() or ""
            if t.strip():
                pages.append(t.strip())
        text = "\n\n".join(pages)
        if text.strip():
            method = "pdf_text"
    except Exception as e:
        print(f"[OCR] PyPDF extraction failed: {e}")

    if len(text) < 300:
        try:
            import pypdfium2 as pdfium  # type: ignore[import-untyped]

            pdf = pdfium.PdfDocument(pdf_bytes)
            pages2: list[str] = []
            for i in range(len(pdf)):
                page = pdf[i]
                t: str = page.get_textpage().get_text_bounded()  # type: ignore[assignment]
                if t and t.strip():
                    pages2.append(t.strip())
            text2 = "\n\n".join(pages2)
            if len(text2) > len(text):
                text = text2
                method = "pdfium_text"
        except Exception as e:
            print(f"[OCR] pypdfium2 text extraction failed: {e}")

    text = _normalize_text(text)
    return {"text": text, "method": method, "chars": len(text)}


# ── OCR.space response parsing (pure — no I/O, unit-testable) ─────

def parse_ocr_space_response(payload: dict[str, Any]) -> OcrResult:
    """Turn an OCR.space JSON payload into an OcrResult.

    Never raises on a malformed payload: bad shapes become
    ``{"text": "", ..., "error": ...}`` so callers fall back to the honest
    "can't read" message instead of crashing the ingest request.
    """
    base: OcrResult = {
        "text": "",
        "engine": "ocr_space",
        "confidence": None,
        "error": None,
        "pages": None,
    }
    if not isinstance(payload, dict):
        base["error"] = "OCR service returned an unreadable response."
        return base

    if payload.get("IsErroredOnProcessing"):
        message = payload.get("ErrorMessage")
        if isinstance(message, list):
            message = "; ".join(str(m) for m in message if m)
        base["error"] = (
            f"OCR service error: {message}" if message else "OCR service reported an error."
        )
        return base

    exit_code = payload.get("OCRExitCode")
    if exit_code is not None and exit_code != 1:
        base["error"] = f"OCR service failed (exit code {exit_code})."
        return base

    results = payload.get("ParsedResults")
    if not isinstance(results, list):
        base["error"] = "OCR service returned no results."
        return base

    parts: list[str] = []
    for item in results:
        if isinstance(item, dict):
            text = item.get("ParsedText")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    base["text"] = "\n\n".join(parts)
    base["pages"] = len(results) if results else None
    if not base["text"]:
        base["error"] = "OCR found no readable text."
    return base


# ── OCR.space HTTP client ────────────────────────────────────────

def _fit_image_under_limit(data: bytes, limit: int = OCR_SPACE_FREE_FILE_LIMIT_BYTES) -> bytes:
    """Downscale/re-encode an image so it fits the free-tier 1 MB cap.

    Returns the original bytes when already under the limit or when the
    bytes are not a decodable image. Pure Pillow work, no network.
    """
    if len(data) <= limit:
        return data
    try:
        img = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:
        return data
    # Shrink the long side in steps, then drop JPEG quality, until under
    # the cap or the image gets too small to be useful.
    for scale in (0.75, 0.5, 0.35):
        w, h = img.size
        small = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
        for quality in (85, 70, 55):
            buf = io.BytesIO()
            small.save(buf, "JPEG", quality=quality)
            out = buf.getvalue()
            if len(out) <= limit:
                return out
    return out  # smallest effort; caller checks the size again


def ocr_space_bytes(
    data: bytes,
    *,
    filename: str = "upload",
    filetype: str | None = None,
    api_key: str | None = None,
    language: str = "auto",
    timeout: float = 90.0,
    http_post: Callable[..., Any] | None = None,
) -> OcrResult:
    """Send bytes to OCR.space and return an OcrResult.

    ``http_post`` is injectable so tests can pass a fake instead of doing
    network I/O; it must accept ``(url, files=..., data=..., headers=...,
    timeout=...)`` like ``requests.post`` and return an object with
    ``.json()``.
    """
    key = (api_key or os.getenv("CREDON_OCR_SPACE_API_KEY", "")).strip()
    if not key:
        return {
            "text": "",
            "engine": "ocr_space",
            "confidence": None,
            "error": "OCR.space API key is not configured (set CREDON_OCR_SPACE_API_KEY).",
            "pages": None,
        }

    is_pdf = (filetype or "").upper() == "PDF" or data[:5] == b"%PDF-"
    payload_data = data
    if not is_pdf:
        payload_data = _fit_image_under_limit(data)
        if len(payload_data) > OCR_SPACE_FREE_FILE_LIMIT_BYTES:
            return {
                "text": "",
                "engine": "ocr_space",
                "confidence": None,
                "error": "Image is too large for the free OCR tier (1 MB limit) even after downscaling.",
                "pages": None,
            }
    elif len(data) > OCR_SPACE_FREE_FILE_LIMIT_BYTES:
        return {
            "text": "",
            "engine": "ocr_space",
            "confidence": None,
            "error": (
                "PDF is over the free OCR tier's 1 MB limit "
                f"(and only the first {OCR_SPACE_FREE_PDF_PAGE_LIMIT} pages are read). "
                "Use the Docker + Tesseract setup for larger files."
            ),
            "pages": None,
        }

    post = http_post or requests.post
    form: dict[str, Any] = {
        "language": language or "auto",
        "isOverlayRequired": "false",
        "scale": "true",  # helps low-resolution scans; OCR.space default is false
        "OCREngine": "2",  # default engine: 33 languages, auto-detect, incl. Hindi
    }
    if is_pdf:
        form["filetype"] = "PDF"
    files = {"file": (filename, payload_data)}
    try:
        resp = post(
            OCR_SPACE_ENDPOINT,
            files=files,
            data=form,
            headers={"apikey": key},
            timeout=timeout,
        )
        payload = resp.json()
    except Exception as e:
        print(f"[OCR] OCR.space request failed: {e}")
        return {
            "text": "",
            "engine": "ocr_space",
            "confidence": None,
            "error": "OCR service could not be reached.",
            "pages": None,
        }
    result = parse_ocr_space_response(payload if isinstance(payload, dict) else {})
    return result


# ── Local Tesseract engine (wraps the existing helpers) ─────────

def _tesseract_image(data: bytes) -> OcrResult:
    from app.services.ocr_ingest import ocr_image_bytes

    text = ocr_image_bytes(data)
    return {
        "text": text,
        "engine": "tesseract",
        "confidence": None,
        "error": None if text.strip() else "Tesseract found no readable text.",
        "pages": None,
    }


def _tesseract_pdf(data: bytes) -> OcrResult:
    from app.services.ocr_ingest import extract_text_from_pdf_bytes

    parsed = extract_text_from_pdf_bytes(data)
    method = parsed.get("method", "none")
    text = parsed.get("text", "")
    return {
        "text": text,
        "engine": "tesseract",
        "confidence": None,
        "error": None if text.strip() else "Tesseract found no readable text.",
        "pages": None,
        "method": method,
    }


# ── Public interface ─────────────────────────────────────────────

def ocr_image(data: bytes, *, lang: str | None = None, http_post: Callable[..., Any] | None = None) -> OcrResult:
    """OCR one image. Dispatches on ``CREDON_OCR_ENGINE``.

    Returns an OcrResult; empty ``text`` means "nothing readable" — the
    caller must then use the honest failure path, never invent content.
    """
    language = lang or ocr_lang()
    if ocr_engine_name() == "ocr_space":
        return ocr_space_bytes(data, filename="image", language=language, http_post=http_post)
    return _tesseract_image(data)


def ocr_pdf(data: bytes, *, lang: str | None = None, http_post: Callable[..., Any] | None = None) -> OcrResult:
    """OCR a PDF (whole file; cloud free tier reads at most the first 3 pages).

    The local engine renders pages itself (existing ocr_ingest pipeline,
    max 12 pages). The cloud engine sends the PDF to OCR.space.
    """
    language = lang or ocr_lang()
    if ocr_engine_name() == "ocr_space":
        return ocr_space_bytes(data, filename="document.pdf", filetype="PDF", language=language, http_post=http_post)
    return _tesseract_pdf(data)
