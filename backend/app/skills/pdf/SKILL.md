---
name: pdf
description: Read a PDF and answer questions about it, summarise it, or turn it into notes, a cheat sheet or a PYQ answer PDF. Use when the user shares a .pdf or asks for a PDF file.
when_to_use: .pdf attached; "answer the questions in this PDF", "summarise this PDF", "make a PDF of this"
inputs: attached .pdf (text-based; scanned/image-only PDFs have no readable text), or markdown/structured text to write
outputs: answers grounded on the PDF text, a summary, or a .pdf file download
route: POST /api/v1/ingest/pdf (read), POST /api/v1/chat with document_context (answer), /api/v1/generate/export/* (generate)
mode: agent
---
# PDF

Credon's oldest document skill. PDF reading uses pypdf text extraction with
a pypdfium2/OCR fallback (`app.services.ocr_ingest`); PDF writing uses fpdf2
(`app.services.doc_generator`).

## Read

1. Upload the file to `POST /api/v1/ingest/pdf` (multipart `file`).
   Success returns `ok: true` plus the extracted text, stored as a knowledge
   source. A scanned or image-only PDF has no embedded text: the endpoint
   returns `ok: false` with an honest message and stores NOTHING — never
   guess or summarise a file that could not be read.
2. `POST /api/v1/ingest/pdf-academic` is the same read tuned for academic
   papers (keeps section structure).
3. To answer questions inside the PDF, send `POST /api/v1/chat` with the
   extracted text as `document_context` (the document task in
   `app/routes/chat.py`). Answers must be grounded on that text and cite it;
   if the PDF does not contain the answer, say so instead of searching the
   web for a replacement answer.

## Generate

- `GET /api/v1/generate/export/notes-pdf` — structured notes PDF.
- `GET /api/v1/generate/export/cheatsheet-pdf` — compact cheat-sheet PDF.
- `GET /api/v1/generate/export/pyq-pdf` — previous-year-questions PDF.
- `POST /api/v1/generate/export/answer-pdf` — answer PDF for a question set.

## Limits

- No vision model: an image-only PDF cannot be read (no OCR text on the
  free tier). Say this plainly.
- Generating the *content* of a PDF (notes, answers, summaries) needs a
  working model key; the file-writing itself does not.
