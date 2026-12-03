from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel

from app.services.knowledge_store import (
    delete_user_document,
    ingest_knowledge_text,
    detect_query_subject,
    list_user_documents,
)
from app.services import ocr as ocr_client
from app.services.ocr_ingest import extract_text_from_pdf_bytes, ocr_image_bytes
from app.services.image_vision import describe_image_bytes

router = APIRouter()
IngestResponse = dict[str, Any]


def _describe_pdf_images_with_vision(raw: bytes, max_images: int = 3) -> dict[str, Any]:
    """Describe a PDF's embedded images with the vision model.

    Each embedded image is described once (``allow_synthesis``
    off, so nothing is guessed) and the descriptions are joined as
    ``[Page N image: name]`` blocks — the format the chat summary
    parser consumes. Returns ``{"text", "attempted", "method",
    "warning"}``. Called when no text could be extracted at all
    (scanned/image PDFs) AND when text exists but the PDF also has
    embedded images, so diagrams in a text PDF become readable too
    (max 3 images per PDF, bounding the vision cost).
    """
    from app.services.ocr_ingest import extract_images_from_pdf_bytes

    images = extract_images_from_pdf_bytes(raw, max_images=max_images)
    if not images:
        return {"text": "", "attempted": False, "method": "", "warning": ""}
    parts: list[str] = []
    method = ""
    warning = ""
    for img in images:
        vision = describe_image_bytes(
            img["data"],
            want_transcription=True,
            allow_synthesis=False,
        )
        if vision.get("description", "").strip():
            parts.append(
                f"[Page {img['page'] + 1} image: {img['name']}]\n{vision['description'].strip()}"
            )
            method = vision.get("method", "")
        elif vision.get("warning"):
            warning = vision["warning"]
    return {
        "text": "\n\n".join(parts),
        "attempted": True,
        "method": method,
        "warning": warning,
    }


def _with_image_descriptions(
    parsed: dict[str, Any], raw: bytes, ocr_attempted: bool, ocr_error: str | None
) -> tuple[dict[str, Any], bool, str | None, dict[str, Any] | None]:
    """Append vision descriptions of a text PDF's embedded images.

    The text is the content; the image descriptions join it as
    ``[Page N image: name]`` blocks so diagrams become readable and
    retrievable. Returns vision_info only when descriptions were
    actually produced (so callers can surface them); otherwise the
    text-only result, unchanged.
    """
    vision = _describe_pdf_images_with_vision(raw)
    if not vision["text"].strip():
        return parsed, ocr_attempted, ocr_error, None
    merged = {
        "text": parsed["text"] + "\n\n" + vision["text"],
        "method": parsed["method"],
        "chars": len(parsed["text"]) + 2 + len(vision["text"]),
    }
    return merged, ocr_attempted, ocr_error, vision


def _extract_pdf_with_ocr_fallback(raw: bytes) -> tuple[dict[str, Any], bool, str | None, dict[str, Any] | None]:
    """Extract PDF text, with OCR as a fallback when the flag is ON.

    Returns ``(parsed, ocr_attempted, ocr_error, vision_info)`` where
    ``parsed`` has the usual ``{"text", "method", "chars"}`` shape and
    ``vision_info`` is None unless the vision path was attempted.

    Flag OFF: exactly today's behaviour — ``extract_text_from_pdf_bytes``
    as before (on the Render native image the Tesseract step inside it is
    inert because no binary exists, so the honest failure path is
    unchanged). No new network calls.
    Flag ON + ``tesseract`` engine: same call — the local Tesseract
    page-OCR step inside it is the engine.
    Flag ON + ``ocr_space`` engine: text-only extraction first, then the
    OCR.space cloud client; its text flows into the same ``parsed`` shape
    so callers store it exactly like extracted text.

    When no text exists at all, embedded images are described with the
    vision model (Groq qwen3.8-27b when a key is configured) and the
    descriptions become the content with method ``pdf_vision``.
    """
    if ocr_client.is_ocr_enabled() and ocr_client.ocr_engine_name() == "ocr_space":
        parsed = ocr_client.extract_pdf_text_only(raw)
        if parsed["text"]:
            return _with_image_descriptions(parsed, raw, False, None)
        result = ocr_client.ocr_pdf(raw)
        if result["text"].strip():
            return (
                {"text": result["text"], "method": "pdf_ocr_space", "chars": len(result["text"])},
                True,
                None,
                None,
            )
        vision = _describe_pdf_images_with_vision(raw)
        if vision["text"].strip():
            return (
                {"text": vision["text"], "method": "pdf_vision", "chars": len(vision["text"])},
                True,
                result.get("error"),
                vision,
            )
        return parsed, True, result.get("error"), vision if vision["attempted"] else None
    parsed = extract_text_from_pdf_bytes(raw)
    if parsed["text"]:
        return _with_image_descriptions(parsed, raw, False, None)
    vision = _describe_pdf_images_with_vision(raw)
    if vision["text"].strip():
        return (
            {"text": vision["text"], "method": "pdf_vision", "chars": len(vision["text"])},
            False,
            None,
            vision,
        )
    return parsed, False, None, vision if vision["attempted"] else None


def _ocr_failure_note(ocr_attempted: bool, ocr_error: str | None) -> str:
    """Extra honest detail for the failure message when OCR was tried."""
    if not ocr_attempted:
        return ""
    detail = f" OCR was attempted but found no readable text.{f' ({ocr_error})' if ocr_error else ''}"
    return detail


def _vision_failure_note(vision_info: dict[str, Any] | None) -> str:
    """Extra honest detail for the failure message when vision was tried."""
    if not vision_info or not vision_info.get("attempted"):
        return ""
    warning = (vision_info.get("warning") or "").strip()
    detail = " The images inside it were also sent to the vision model, but no description came back."
    if warning:
        detail += f" ({warning})"
    return detail


# ── Pydantic models for structured ingest ────────────────────────

class TextIngestRequest(BaseModel):
    user_id: str
    text: str
    title: str = "untitled-note"
    subject: str = ""        # e.g. "physics", "mathematics", "biology"
    tags: list[str] = []     # e.g. ["chapter-5", "thermodynamics", "exam-prep"]
    source_type: str = "note"  # "note", "question_paper", "cheat_sheet", "lecture"
    board: str = ""          # e.g. "CBSE", "ICSE", "state"
    university: str = ""     # e.g. "AKTU", "DU", "Mumbai University"
    semester: str = ""       # e.g. "sem-1", "sem-3", "year-2"


class TextIngestItem(BaseModel):
    text: str
    title: str = "untitled"
    subject: str = ""
    tags: list[str] = []
    source_type: str = "note"


class BulkTextIngestRequest(BaseModel):
    user_id: str
    items: list[TextIngestItem]


@router.post("/ingest/pdf")
async def ingest_pdf(
    user_id: str = Form(...),
    file: UploadFile = File(...),
    subject: str = Form(""),
    tags: str = Form(""),
    source_type: str = Form("pdf"),
    board: str = Form(""),
    university: str = Form(""),
    semester: str = Form(""),
) -> IngestResponse:
    raw = await file.read()
    parsed, ocr_attempted, ocr_error, vision_info = _extract_pdf_with_ocr_fallback(raw)
    parsed_tags = [tag.strip().lower() for tag in tags.split(",") if tag.strip()]
    normalized_source_type = source_type.strip().lower() or "pdf"

    if not parsed["text"]:
        # Honest failure: do NOT store a placeholder sentence as knowledge.
        # A scanned/image-based PDF has no extractable text here (no
        # Tesseract OCR binary on the free tier), and pretending otherwise
        # pollutes retrieval with fake content. When the OCR flag is on and
        # OCR was attempted, say so — the failure is still honest, just
        # with more information about what was tried. Same for vision.
        message = (
            f"No readable text could be extracted from {file.filename or 'document.pdf'}. "
            "It is probably a scanned or image-based file — try a text-based PDF."
            f"{_ocr_failure_note(ocr_attempted, ocr_error)}"
            f"{_vision_failure_note(vision_info)}"
        )
        return {
            "ok": False,
            "error": message,
            "warning": message,
            "filename": file.filename,
            "extract_method": parsed["method"],
            "chars": parsed["chars"],
        }

    document_id = f"pdf-{uuid4().hex[:10]}"
    stats = ingest_knowledge_text(
        user_id=user_id,
        document_id=document_id,
        text=parsed["text"],
        source_type=normalized_source_type,
        filename=file.filename or "uploaded.pdf",
        subject=subject,
        tags=parsed_tags,
        board=board,
        university=university,
        semester=semester,
    )

    return {
        "ok": True,
        "filename": file.filename,
        "document_id": document_id,
        "extract_method": parsed["method"],
        # OCR text when OCR produced it (lets a later frontend change feed
        # it into the chat's document_context); "" for plain text PDFs.
        "ocr_text": parsed["text"] if parsed["method"].startswith("pdf_ocr") else "",
        # Vision descriptions of embedded images, when the vision path
        # produced them — the whole text for image-only PDFs, just the
        # image blocks for text PDFs with diagrams.
        "vision_text": (vision_info or {}).get("text", "") if vision_info else "",
        "vision_method": (vision_info or {}).get("method", "") if vision_info else "",
        "chars": parsed["chars"],
        # Full extracted text (capped like document_context) so the
        # Knowledge library can open the document in the canvas to
        # refine it — previously the modal only ever got the filename,
        # so its rows could never be opened (round-4 live test, 3 Dec).
        "text": parsed["text"][:12000],
        **stats,
    }


def _ocr_lines_missing_from_transcription(transcription: str, ocr_text: str) -> str:
    """OCR lines the vision transcription does not already contain.

    Vision and OCR read the same page, so most OCR lines duplicate the
    transcription — storing both would double the text the answer is
    built from. A line counts as already read when its normalised form
    appears in the normalised transcription; the rest (usually lines
    the vision model skipped or misread) are kept as a complement.
    Comparison is normalised whitespace/case only, so an OCR typo still
    counts as a new line rather than silently replacing good text.
    """
    if not ocr_text.strip():
        return ""
    normalised = " ".join((transcription or "").lower().split())
    extra: list[str] = []
    for line in ocr_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if " ".join(stripped.lower().split()) in normalised:
            continue
        extra.append(stripped)
    return "\n".join(extra)


def _combine_image_reading(vision: dict[str, Any], ocr_text: str) -> tuple[str, str, str, str]:
    """Merge a vision reading + OCR text into storable/answerable text.

    Returns ``(combined, transcription, context, ocr_extra)`` where
    ``combined`` is what gets stored and sent to chat: the verbatim
    transcription first, then any OCR lines vision missed, then the
    image context (layout, diagrams, text↔visual relations). When the
    model ignored the section markers, the whole description is the
    context and there is no separate transcription — it is still real
    observed content, just not quotable as the image's exact words.
    """
    description = (vision.get("description") or "").strip()
    transcription = (vision.get("transcribed_text") or "").strip()
    context = (vision.get("image_context") or "").strip()
    if not transcription and description:
        context = description
    ocr_extra = _ocr_lines_missing_from_transcription(transcription, ocr_text)
    parts: list[str] = []
    if transcription:
        parts.append(transcription)
    if ocr_extra:
        # Labelled only when it joins other content; on its own (OCR
        # was the only reader) the text stands plain, as before.
        parts.append(f"[Text also found by OCR:]\n{ocr_extra}" if parts else ocr_extra)
    if context and context != transcription:
        parts.append(f"[Image context:]\n{context}" if parts else context)
    return "\n\n".join(parts), transcription, context, ocr_extra


@router.post("/ingest/image")
async def ingest_image(
    user_id: str = Form(...),
    file: UploadFile = File(...),
) -> IngestResponse:
    raw = await file.read()
    # Vision FIRST: Groq vision (same free key the live backend already
    # uses for chat) reads the image directly — no OCR.space key needed.
    # The old order was OCR first with a vague "analyze this image"
    # vision prompt as a fallback, so even when vision "succeeded" the
    # reply was a paraphrase ("a page of science notes with a table")
    # and none of the image's actual words ever reached the answer.
    # Vision now transcribes verbatim (want_transcription=True); OCR
    # runs as a complement and only adds lines vision missed.
    vision = describe_image_bytes(raw, want_transcription=True, allow_synthesis=False)

    # OCR complement — best effort, never fatal. Flag ON + ocr_space
    # engine: the cloud client (needs CREDON_OCR_SPACE_API_KEY, still
    # missing — only Swapnil can add it). Otherwise local Tesseract
    # ("" on Render, where no binary exists).
    ocr_attempted = False
    ocr_error: str | None = None
    if ocr_client.is_ocr_enabled() and ocr_client.ocr_engine_name() == "ocr_space":
        ocr_attempted = True
        result = ocr_client.ocr_image(raw)
        ocr_text = result["text"]
        ocr_error = result.get("error")
    else:
        ocr_text = ocr_image_bytes(raw)

    combined, transcription, context, _ocr_extra = _combine_image_reading(vision, ocr_text)
    if combined.strip():
        document_id = f"img-{uuid4().hex[:10]}"
        stats = ingest_knowledge_text(
            user_id=user_id,
            document_id=document_id,
            text=combined,
            source_type="image",
            filename=file.filename or "uploaded-image",
        )
        return {
            "ok": True,
            "filename": file.filename,
            "document_id": document_id,
            "chars": len(combined),
            # Full reading, transcription first — what the frontend
            # sends on as the document text for the answer.
            "vision_text": combined,
            "image_context": context,
            # Verbatim words read off the image ("" when the model
            # returned a description without a TRANSCRIPTION section).
            "transcribed_text": transcription,
            "ocr_text": ocr_text,
            "vision_method": vision.get("method", "ocr_only"),
            "vision_warning": vision.get("warning", ""),
            **stats,
        }

    # Honest failure: name what was actually tried. The old message
    # blamed Tesseract even when vision was the path that failed — on
    # this deployment there is no Tesseract binary, so that blamed a
    # tool that was never going to run and hid the real reason (no Groq
    # key, rate limit, retired model, empty reply), which the warning
    # carries.
    vision_warning = (vision.get("warning") or "").strip()
    message = (
        f"No readable text could be extracted from {file.filename or 'image'}. "
        + (
            f"The vision model did not return a reading of it ({vision_warning})"
            if vision_warning
            else "The vision model did not return a reading of it"
        )
        + "."
        + (
            f" OCR was also attempted but found no readable text.{f' ({ocr_error})' if ocr_error else ''}"
            if ocr_attempted
            else ""
        )
        + " Try a clearer, well-lit photo of the page, or re-upload it."
    )
    return {
        "ok": False,
        "error": message,
        "warning": message,
        "filename": file.filename,
        "chars": 0,
        "vision_text": "",
        "image_context": "",
        "transcribed_text": "",
        "ocr_text": ocr_text,
        "vision_method": vision.get("method", "ocr_only"),
        "vision_warning": vision_warning,
    }


# ── Text / Notes ingest (for students sharing notes, Q&A, cheat sheets) ──

@router.post("/ingest/text")
async def ingest_text(body: TextIngestRequest) -> IngestResponse:
    """Ingest plain text — notes, question papers, micro cheat sheets, lecture content.
    Subject is auto-detected if not provided."""
    if not body.text.strip():
        return {"ok": False, "error": "Text cannot be empty."}

    document_id = f"{body.source_type}-{uuid4().hex[:10]}"
    stats = ingest_knowledge_text(
        user_id=body.user_id,
        document_id=document_id,
        text=body.text,
        source_type=body.source_type,
        filename=body.title,
        subject=body.subject,
        tags=body.tags,
        board=body.board,
        university=body.university,
        semester=body.semester,
    )

    detected_subject = body.subject or detect_query_subject(body.text)

    return {
        "ok": True,
        "title": body.title,
        "document_id": document_id,
        "source_type": body.source_type,
        "detected_subject": detected_subject,
        "tags": body.tags,
        "chars": len(body.text),
        **stats,
    }


@router.post("/ingest/bulk")
async def ingest_bulk(body: BulkTextIngestRequest) -> IngestResponse:
    """Bulk ingest multiple notes/papers at once."""
    results: list[dict[str, Any]] = []
    total_stored = 0
    for item in body.items:
        if not item.text.strip():
            results.append({"title": item.title, "ok": False, "error": "empty"})
            continue
        document_id = f"{item.source_type}-{uuid4().hex[:10]}"
        stats = ingest_knowledge_text(
            user_id=body.user_id,
            document_id=document_id,
            text=item.text,
            source_type=item.source_type,
            filename=item.title,
            subject=item.subject,
            tags=item.tags,
        )
        stored = stats.get("stored", 0)
        if isinstance(stored, int):
            total_stored += stored
        detected_subject = item.subject or detect_query_subject(item.text)
        results.append({
            "title": item.title,
            "ok": True,
            "document_id": document_id,
            "detected_subject": detected_subject,
            **stats,
        })

    return {
        "ok": True,
        "total_items": len(body.items),
        "total_stored_chunks": total_stored,
        "results": results,
    }


@router.get("/ingest/documents/{user_id}")
def list_documents(user_id: str) -> dict[str, Any]:
    """Saved Knowledge library entries for the modal (title + full text)."""
    return {"ok": True, "documents": list_user_documents(user_id)}


@router.delete("/ingest/document/{document_id}")
def delete_document(document_id: str, user_id: str) -> dict[str, Any]:
    """Delete one saved entry (all its chunks). Irreversible — the
    frontend confirms before calling this."""
    deleted = delete_user_document(user_id, document_id)
    return {"ok": True, "deleted": deleted}


@router.post("/ingest/pdf-academic")
async def ingest_pdf_academic(
    user_id: str = Form(...),
    file: UploadFile = File(...),
    subject: str = Form(""),
    tags: str = Form(""),  # comma-separated
    source_type: str = Form("note"),
) -> IngestResponse:
    """Ingest PDF with academic metadata — subject, tags, source type."""
    raw = await file.read()
    parsed, ocr_attempted, ocr_error, vision_info = _extract_pdf_with_ocr_fallback(raw)

    if not parsed["text"]:
        message = (
            f"No readable text could be extracted from {file.filename or 'document.pdf'}. "
            "It is probably a scanned or image-based file — try a text-based PDF."
            f"{_ocr_failure_note(ocr_attempted, ocr_error)}"
            f"{_vision_failure_note(vision_info)}"
        )
        return {
            "ok": False,
            "error": message,
            "warning": message,
            "filename": file.filename,
            "method": parsed["method"],
            "chars": parsed["chars"],
        }

    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
    document_id = f"{source_type}-{uuid4().hex[:10]}"
    detected_subject = subject or detect_query_subject(parsed["text"])

    stats = ingest_knowledge_text(
        user_id=user_id,
        document_id=document_id,
        text=parsed["text"],
        source_type=source_type,
        filename=file.filename or "uploaded.pdf",
        subject=detected_subject,
        tags=tag_list,
    )

    return {
        "ok": True,
        "filename": file.filename,
        "document_id": document_id,
        "extract_method": parsed["method"],
        "ocr_text": parsed["text"] if parsed["method"].startswith("pdf_ocr") else "",
        "vision_text": (vision_info or {}).get("text", "") if vision_info else "",
        "vision_method": (vision_info or {}).get("method", "") if vision_info else "",
        "detected_subject": detected_subject,
        "source_type": source_type,
        "tags": tag_list,
        "chars": parsed["chars"],
        **stats,
    }