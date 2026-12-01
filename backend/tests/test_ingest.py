"""Upload / ingest path: extraction must be real, failures honest.

- A text PDF ingests with its real extracted text.
- A scanned / image-only PDF (no embedded text) returns ok:false and stores
  NOTHING — no "[PDF uploaded: ...]" placeholder in the knowledge store.
- An image with no OCR text returns ok:false and stores nothing — no
  "[Image uploaded: ...]" placeholder, no Brain-guessed description.
- ocr_image_bytes returns "" (not a placeholder sentence) when Tesseract
  is unavailable.

Run: python -m pytest tests/test_ingest.py -v   (from backend/)
No cloud keys needed: the knowledge store is mocked, OCR is local-only.
"""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from fpdf import FPDF
from PIL import Image

from app.routes import ingest as ingest_routes
from app.routes.ingest import router as ingest_router
from app.services.ocr_ingest import extract_text_from_pdf_bytes, ocr_image_bytes


def make_text_pdf() -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=14)
    pdf.multi_cell(0, 10, "MahaSarathi bus pass. Holder: Test User. Route 42, valid 2026.")
    return bytes(pdf.output())


def make_blank_pdf() -> bytes:
    # A page with no text at all — stands in for a scanned/image-only PDF.
    pdf = FPDF()
    pdf.add_page()
    return bytes(pdf.output())


def make_blank_png() -> bytes:
    img = Image.new("RGB", (400, 200), "white")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _fake_store(**kwargs):
    return {"document_id": kwargs["document_id"], "chunks": 1, "stored": 1}


class TestPdfExtraction(unittest.TestCase):
    def test_text_pdf_extracts(self):
        parsed = extract_text_from_pdf_bytes(make_text_pdf())
        self.assertEqual(parsed["method"], "pdf_text")
        self.assertIn("MahaSarathi", parsed["text"])
        self.assertGreater(parsed["chars"], 0)

    def test_blank_pdf_extracts_nothing(self):
        parsed = extract_text_from_pdf_bytes(make_blank_pdf())
        self.assertEqual(parsed["text"], "")
        self.assertEqual(parsed["method"], "none")
        self.assertEqual(parsed["chars"], 0)

    def test_image_ocr_returns_empty_not_placeholder(self):
        self.assertEqual(ocr_image_bytes(make_blank_png()), "")


class TestIngestRoutes(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(ingest_router, prefix="/api/v1")
        self.client = TestClient(app, raise_server_exceptions=False)

    def test_text_pdf_ingests_real_text(self):
        with patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store:
            r = self.client.post(
                "/api/v1/ingest/pdf",
                data={"user_id": "test-user"},
                files={"file": ("text.pdf", make_text_pdf(), "application/pdf")},
            )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertGreater(data["chars"], 0)
        self.assertEqual(data["extract_method"], "pdf_text")
        store.assert_called_once()
        self.assertIn("MahaSarathi", store.call_args.kwargs["text"])

    def test_scanned_pdf_fails_honestly_and_stores_nothing(self):
        with patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store:
            r = self.client.post(
                "/api/v1/ingest/pdf",
                data={"user_id": "test-user"},
                files={"file": ("MahaSarathiCard.pdf", make_blank_pdf(), "application/pdf")},
            )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertFalse(data["ok"])
        self.assertIn("No readable text", data["error"])
        self.assertEqual(data["chars"], 0)
        store.assert_not_called()

    def test_image_without_ocr_fails_honestly_and_stores_nothing(self):
        fake_vision = {"description": "", "ocr_text": "", "method": "ocr_only", "warning": "Vision model unavailable"}
        with (
            patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store,
            patch.object(ingest_routes, "describe_image_bytes", return_value=fake_vision),
        ):
            r = self.client.post(
                "/api/v1/ingest/image",
                data={"user_id": "test-user"},
                files={"file": ("photo.png", make_blank_png(), "image/png")},
            )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertFalse(data["ok"])
        self.assertIn("No readable text", data["error"])
        store.assert_not_called()

    def test_image_with_ocr_text_ingests(self):
        fake_vision = {"description": "", "ocr_text": "", "method": "ocr_only", "warning": ""}
        with (
            patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store,
            patch.object(ingest_routes, "describe_image_bytes", return_value=fake_vision),
            patch.object(ingest_routes, "ocr_image_bytes", return_value="Handwritten note: buy milk"),
        ):
            r = self.client.post(
                "/api/v1/ingest/image",
                data={"user_id": "test-user"},
                files={"file": ("note.png", make_blank_png(), "image/png")},
            )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["ocr_text"], "Handwritten note: buy milk")
        store.assert_called_once()
        self.assertEqual(store.call_args.kwargs["text"], "Handwritten note: buy milk")


if __name__ == "__main__":
    unittest.main()
