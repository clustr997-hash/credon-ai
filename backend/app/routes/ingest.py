from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel

from app.services.knowledge_store import ingest_knowledge_text, detect_query_subject
from app.services import ocr as ocr_client
from app.services.ocr_ingest import extract_text_from_pdf_bytes, ocr_image_bytes
from app.services.image_vision import describe_image_bytes

router = APIRouter()
IngestResponse = dict[str, Any]


def _extract_pdf_with_ocr_fallback(raw: bytes) -> tuple[dict[str, Any], bool, str | None]:
    """Extract PDF text, with OCR as a fallback when the flag is ON.

    Returns ``(parsed, ocr_attempted, ocr_error)`` where ``parsed`` has the
    usual ``{"text", "method", "chars"}`` shape.

    Flag OFF: exactly today's behaviour — ``extract_text_from_pdf_bytes``
    as before (on the Render native image the Tesseract step inside it is
    inert because no binary exists, so the honest failure path is
    unchanged). No new network calls.
    Flag ON + ``tesseract`` engine: same call — the local Tesseract
    page-OCR step inside it is the engine.
    Flag ON + ``ocr_space`` engine: text-only extraction first, then the
    OCR.space cloud client; its text flows into the same ``parsed`` shape
    so callers store it exactly like extracted text.
    """
    if ocr_client.is_ocr_enabled() and ocr_client.ocr_engine_name() == "ocr_space":
        parsed = ocr_client.extract_pdf_text_only(raw)
        if parsed["text"]:
            return parsed, False, None
        result = ocr_client.ocr_pdf(raw)
        if result["text"].strip():
            return (
                {"text": result["text"], "method": "pdf_ocr_space", "chars": len(result["text"])},
                True,
                None,
            )
        return parsed, True, result.get("error")
    return extract_text_from_pdf_bytes(raw), False, None


def _ocr_failure_note(ocr_attempted: bool, ocr_error: str | None) -> str:
    """Extra honest detail for the failure message when OCR was tried."""
    if not ocr_attempted:
        return ""
    detail = f" OCR was attempted but found no readable text.{f' ({ocr_error})' if ocr_error else ''}"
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
    parsed, ocr_attempted, ocr_error = _extract_pdf_with_ocr_fallback(raw)
    parsed_tags = [tag.strip().lower() for tag in tags.split(",") if tag.strip()]
    normalized_source_type = source_type.strip().lower() or "pdf"

    if not parsed["text"]:
        # Honest failure: do NOT store a placeholder sentence as knowledge.
        # A scanned/image-based PDF has no extractable text here (no
        # Tesseract OCR binary on the free tier), and pretending otherwise
        # pollutes retrieval with fake content. When the OCR flag is on and
        # OCR was attempted, say so — the failure is still honest, just
        # with more information about what was tried.
        message = (
            f"No readable text could be extracted from {file.filename or 'document.pdf'}. "
            "It is probably a scanned or image-based file — try a text-based PDF."
            f"{_ocr_failure_note(ocr_attempted, ocr_error)}"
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
        "chars": parsed["chars"],
        **stats,
    }


@router.post("/ingest/image")
async def ingest_image(
    user_id: str = Form(...),
    file: UploadFile = File(...),
) -> IngestResponse:
    raw = await file.read()
    # OCR first: on the free tier there is no Tesseract binary and no vision
    # model, so most images yield no text — say so honestly instead of
    # storing a placeholder sentence or a Brain-guessed description.
    # Flag OFF: exactly today's call (local Tesseract if a binary exists,
    # "" on Render). Flag ON + ocr_space engine: the cloud client instead.
    ocr_attempted = False
    ocr_error: str | None = None
    if ocr_client.is_ocr_enabled() and ocr_client.ocr_engine_name() == "ocr_space":
        ocr_attempted = True
        result = ocr_client.ocr_image(raw)
        ocr_text = result["text"]
        ocr_error = result.get("error")
    else:
        ocr_text = ocr_image_bytes(raw)
    if ocr_text.strip():
        document_id = f"img-{uuid4().hex[:10]}"
        stats = ingest_knowledge_text(
            user_id=user_id,
            document_id=document_id,
            text=ocr_text,
            source_type="image",
            filename=file.filename or "uploaded-image",
        )
        return {
            "ok": True,
            "filename": file.filename,
            "document_id": document_id,
            "chars": len(ocr_text),
            "image_context": "",
            "ocr_text": ocr_text,
            "vision_method": "ocr_space" if ocr_attempted else "ocr_only",
            "vision_warning": "",
            **stats,
        }

    vision = describe_image_bytes(
        raw, prompt="Analyze this uploaded image for chat context.", allow_synthesis=False
    )
    visual_context = vision.get("description", "")
    if visual_context.strip():
        document_id = f"img-{uuid4().hex[:10]}"
        stats = ingest_knowledge_text(
            user_id=user_id,
            document_id=document_id,
            text=visual_context,
            source_type="image",
            filename=file.filename or "uploaded-image",
        )
        return {
            "ok": True,
            "filename": file.filename,
            "document_id": document_id,
            "chars": len(visual_context),
            "image_context": visual_context,
            "ocr_text": "",
            "vision_method": vision.get("method", "ocr_only"),
            "vision_warning": vision.get("warning", ""),
            **stats,
        }

    message = (
        f"No readable text could be extracted from {file.filename or 'image'}. "
        "Text extraction from images needs Tesseract OCR, which is not installed on this deployment."
        f"{_ocr_failure_note(ocr_attempted, ocr_error)}"
    )
    return {
        "ok": False,
        "error": message,
        "warning": message,
        "filename": file.filename,
        "chars": 0,
        "image_context": "",
        "ocr_text": "",
        "vision_method": vision.get("method", "ocr_only"),
        "vision_warning": vision.get("warning", ""),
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
    parsed, ocr_attempted, ocr_error = _extract_pdf_with_ocr_fallback(raw)

    if not parsed["text"]:
        message = (
            f"No readable text could be extracted from {file.filename or 'document.pdf'}. "
            "It is probably a scanned or image-based file — try a text-based PDF."
            f"{_ocr_failure_note(ocr_attempted, ocr_error)}"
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
        "detected_subject": detected_subject,
        "source_type": source_type,
        "tags": tag_list,
        "chars": parsed["chars"],
        **stats,
    }