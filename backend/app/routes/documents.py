"""Document-format endpoints: read and generate .docx / .pptx / .xlsx.

Reading and file-writing here need NO model key — they are pure format
work (stdlib ZIP+XML, see app/services/doc_formats.py). Generating the
*content* that goes into a file (a cheat sheet, a summary, a slide outline)
still needs a working model, exactly like chat does; these endpoints take
already-structured content and turn it into a downloadable file.

PDFs are NOT served here — Credon already reads PDFs at
POST /api/v1/ingest/pdf and POST /api/v1/ingest/pdf-academic, answers
questions about them through POST /api/v1/chat (document task), and
generates PDFs at /api/v1/generate/export/*.
"""
from __future__ import annotations

import io
from typing import Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services.doc_formats import (
    SUPPORTED_FORMATS,
    _slug_filename,
    read_document_bytes,
    write_docx,
    write_pptx,
    write_xlsx,
)

router = APIRouter(prefix="/documents", tags=["Documents"])

_MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

_MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB, same spirit as the ingest routes


def _download(data: bytes, filename: str, fmt: str) -> StreamingResponse:
    return StreamingResponse(
        io.BytesIO(data),
        media_type=_MIME[fmt],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/formats")
def list_formats() -> dict[str, Any]:
    """Which document formats Credon can read and generate."""
    return {
        "read": ["docx", "pptx", "xlsx"],
        "generate": ["docx", "pptx", "xlsx"],
        "pdf_note": (
            "PDFs are handled by the existing routes: read via "
            "POST /api/v1/ingest/pdf, answer via POST /api/v1/chat, "
            "generate via /api/v1/generate/export/*"
        ),
    }


@router.post("/read")
async def read_document(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload a .docx / .pptx / .xlsx and get its extracted text back.

    Response: {format, filename, text, char_count, paragraphs|slides|sheets,
    tables|rows}. A file that is not a real document of the claimed type
    returns 400 with an honest error — never a guessed summary.
    """
    filename = file.filename or "document"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SUPPORTED_FORMATS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"unsupported file type '.{ext}' — Credon reads .docx, .pptx "
                "and .xlsx here (PDFs go through POST /api/v1/ingest/pdf)"
            ),
        )
    raw = await file.read()
    if len(raw) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file too large (max 25 MB)")
    if not raw:
        raise HTTPException(status_code=400, detail="uploaded file is empty")
    try:
        result = read_document_bytes(raw, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    text = result.get("text", "")
    if not text.strip():
        raise HTTPException(
            status_code=400,
            detail=(
                f"No readable text could be extracted from {filename}. "
                "It may be empty or contain only images."
            ),
        )
    result["char_count"] = len(text)
    return result


class DocxRequest(BaseModel):
    title: str = Field(default="Document", max_length=200)
    content: str = Field(
        default="",
        description="Markdown-ish text: '# ' headings, '- ' bullets, '1. ' numbered lists, '> ' quotes, **bold**.",
    )


class XlsxRequest(BaseModel):
    title: str = Field(default="Sheet1", max_length=200)
    headers: list[str] | None = Field(default=None, description="Column headers (optional).")
    rows: list[Any] = Field(
        default_factory=list,
        description="Rows: list of lists, or list of objects (headers inferred from keys).",
    )


class SlideRequest(BaseModel):
    title: str = ""
    bullets: list[str] | str = Field(default_factory=list)


class PptxRequest(BaseModel):
    title: str = Field(default="Presentation", max_length=200)
    slides: list[SlideRequest | str] | str = Field(
        default_factory=list,
        description=(
            "Slides: list of {title, bullets}, list of plain title strings, "
            "or a markdown string ('## ' starts a slide, '- ' bullets)."
        ),
    )


@router.post("/docx")
def generate_docx(body: DocxRequest) -> StreamingResponse:
    """Generate a .docx from a title + markdown-ish content. Returns the file."""
    if not body.title.strip() and not body.content.strip():
        raise HTTPException(status_code=400, detail="title or content is required")
    data = write_docx(body.title, body.content)
    return _download(data, _slug_filename(body.title, "docx"), "docx")


@router.post("/xlsx")
def generate_xlsx(body: XlsxRequest) -> StreamingResponse:
    """Generate an .xlsx from headers + rows. Returns the file."""
    if not body.rows and not body.headers:
        raise HTTPException(status_code=400, detail="rows or headers are required")
    try:
        data = write_xlsx(body.title, body.rows, body.headers)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"invalid rows: {exc}") from exc
    return _download(data, _slug_filename(body.title, "xlsx"), "xlsx")


@router.post("/pptx")
def generate_pptx(body: PptxRequest) -> StreamingResponse:
    """Generate a .pptx from a title + slides. Returns the file."""
    slides = body.slides
    if isinstance(slides, list):
        # SlideRequest models -> plain dicts for write_pptx.
        slides = [
            s.model_dump(exclude_none=True) if hasattr(s, "model_dump") else s
            for s in slides
        ]
        if not slides:
            raise HTTPException(status_code=400, detail="at least one slide is required")
    if isinstance(slides, str) and not slides.strip():
        raise HTTPException(status_code=400, detail="at least one slide is required")
    data = write_pptx(body.title, slides)
    return _download(data, _slug_filename(body.title, "pptx"), "pptx")
