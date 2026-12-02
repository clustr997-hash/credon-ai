"""Groq vision + PDF embedded-image paths.

- Groq vision (qwen/qwen3.8-27b) is the live path: same key as chat,
  mocked HTTP here — no keys, no network.
- A scanned PDF's embedded images are described with vision and stored
  as the PDF's content (method ``pdf_vision``); a PDF with no images
  still fails honestly and stores nothing.

Run: python -m unittest tests.test_image_vision -v   (from backend/)
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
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
from app.services import image_vision
from app.services.image_vision import _describe_with_groq_vision, _fit_image_for_vision, describe_image_bytes
from app.services.ocr_ingest import extract_images_from_pdf_bytes


def make_png(width: int = 400, height: int = 200, color: str = "white") -> bytes:
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def make_pdf_with_image() -> bytes:
    png_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(make_png(300, 150, "red"))
            png_path = tmp.name
        pdf = FPDF()
        pdf.add_page()
        pdf.image(png_path, x=10, y=10, w=100)
        return bytes(pdf.output())
    finally:
        if png_path:
            os.unlink(png_path)


def make_blank_pdf() -> bytes:
    pdf = FPDF()
    pdf.add_page()
    return bytes(pdf.output())


class _FakeResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._payload = payload or {}

    def json(self):
        return self._payload


def _groq_ok_response(description: str = "A red rectangle on a white page."):
    return _FakeResponse(200, {"choices": [{"message": {"content": description}}]})


def _fake_post_factory(calls: list, groq_resp: _FakeResponse | None = None):
    def fake_post(url, **kwargs):
        calls.append({"url": url, "json": kwargs.get("json")})
        if "api.groq.com" in url:
            return groq_resp if groq_resp is not None else _groq_ok_response()
        # Ollama: unreachable on this machine / on Render.
        raise ConnectionError("connection refused: localhost:11434")

    return fake_post


def _fake_store(**kwargs):
    return {"document_id": kwargs["document_id"], "chunks": 1, "stored": 1}


class TestGroqVision(unittest.TestCase):
    def test_success_returns_description_and_method(self):
        calls: list = []
        env = {"GROQ_API_KEY": "test-key", "GROQ_BASE_URL": "https://api.groq.com/openai/v1"}
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(image_vision.requests, "post", side_effect=_fake_post_factory(calls)),
            patch.object(image_vision, "generate_sync", return_value="") as synth,
        ):
            result = describe_image_bytes(make_png(), prompt="What is in this image?")
        self.assertEqual(result["method"], "groq_vision")
        self.assertEqual(result["description"], "A red rectangle on a white page.")
        self.assertEqual(result["warning"], "")
        synth.assert_not_called()
        self.assertEqual(len(calls), 1)
        payload = calls[0]["json"]
        self.assertEqual(calls[0]["url"], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(payload["model"], "qwen/qwen3.8-27b")
        content = payload["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertIn("What is in this image?", content[0]["text"])
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_404_falls_through_to_synthesis_with_retired_warning(self):
        calls: list = []
        env = {"GROQ_API_KEY": "test-key"}
        resp_404 = _FakeResponse(404, {"error": {"message": "model not found"}})
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(image_vision.requests, "post", side_effect=_fake_post_factory(calls, groq_resp=resp_404)),
            patch.object(image_vision, "generate_sync", return_value="OCR-based guess") as synth,
        ):
            result = describe_image_bytes(make_png())
        self.assertEqual(result["method"], "ocr_synthesis")
        self.assertEqual(result["description"], "OCR-based guess")
        self.assertIn("404", result["warning"])
        synth.assert_called_once()

    def test_disabled_flag_skips_groq(self):
        calls: list = []
        env = {"GROQ_API_KEY": "test-key", "CREDON_VISION_ENABLED": "false"}
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(image_vision.requests, "post", side_effect=_fake_post_factory(calls)),
            patch.object(image_vision, "generate_sync", return_value="fallback text"),
        ):
            result = describe_image_bytes(make_png())
        self.assertEqual(result["method"], "ocr_synthesis")
        self.assertFalse(any("api.groq.com" in c["url"] for c in calls))

    def test_no_key_skips_groq_and_uses_ollama(self):
        calls: list = []

        def fake_ollama(url, **kwargs):
            calls.append(url)
            if "api.groq.com" in url:
                raise AssertionError("Groq must not be called without a key")
            return _FakeResponse(200, {"message": {"content": "Seen locally: a white box."}})

        env = {"GROQ_API_KEY": ""}
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(image_vision.requests, "post", side_effect=fake_ollama),
            patch.object(image_vision, "generate_sync", return_value="") as synth,
        ):
            result = describe_image_bytes(make_png())
        self.assertEqual(result["method"], "ollama_vision")
        self.assertEqual(result["description"], "Seen locally: a white box.")
        synth.assert_not_called()

    def test_describe_with_groq_vision_429(self):
        env = {"GROQ_API_KEY": "test-key"}
        resp_429 = _FakeResponse(429, {"error": {"message": "rate limit"}})
        with patch.dict(os.environ, env, clear=False):
            desc, warning = _describe_with_groq_vision(
                make_png(), "Describe it.", http_post=lambda url, **kw: resp_429
            )
        self.assertEqual(desc, "")
        self.assertIn("rate limit", warning.lower())


class TestFitImageForVision(unittest.TestCase):
    def test_small_png_passes_through(self):
        data, mime = _fit_image_for_vision(make_png(400, 200))
        self.assertEqual(mime, "image/png")
        self.assertEqual(data, make_png(400, 200))

    def test_large_image_is_downscaled_to_jpeg(self):
        data, mime = _fit_image_for_vision(make_png(3000, 2000, "blue"))
        self.assertEqual(mime, "image/jpeg")
        img = Image.open(io.BytesIO(data))
        self.assertLessEqual(max(img.size), 1568)
        self.assertGreaterEqual(max(img.size), 1560)  # ~1568, minus float rounding
        self.assertLess(len(data), 1_000_000)  # small enough for the vision API


class TestPdfImageExtraction(unittest.TestCase):
    def test_embedded_image_extracted(self):
        images = extract_images_from_pdf_bytes(make_pdf_with_image())
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["page"], 0)
        self.assertEqual((images[0]["width"], images[0]["height"]), (300, 150))
        self.assertGreater(len(images[0]["data"]), 0)

    def test_blank_pdf_has_no_images(self):
        self.assertEqual(extract_images_from_pdf_bytes(make_blank_pdf()), [])

    def test_tiny_images_skipped(self):
        images = extract_images_from_pdf_bytes(make_pdf_with_image(), min_width=1000)
        self.assertEqual(images, [])


class TestIngestVisionRoutes(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(ingest_router, prefix="/api/v1")
        self.client = TestClient(app, raise_server_exceptions=False)

    def test_scanned_pdf_with_image_ingests_via_vision(self):
        fake_vision = {
            "description": "Page shows a bus pass. Holder: Test User. Route 42.",
            "ocr_text": "",
            "method": "groq_vision",
            "warning": "",
            "width": 300,
            "height": 150,
            "format": "image",
        }
        with (
            patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store,
            patch.object(ingest_routes, "describe_image_bytes", return_value=fake_vision),
        ):
            r = self.client.post(
                "/api/v1/ingest/pdf",
                data={"user_id": "test-user"},
                files={"file": ("scanned.pdf", make_pdf_with_image(), "application/pdf")},
            )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["extract_method"], "pdf_vision")
        self.assertEqual(data["vision_method"], "groq_vision")
        self.assertIn("bus pass", data["vision_text"])
        store.assert_called_once()
        self.assertIn("Route 42", store.call_args.kwargs["text"])

    def test_pdf_without_images_still_fails_honestly(self):
        with patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store:
            r = self.client.post(
                "/api/v1/ingest/pdf",
                data={"user_id": "test-user"},
                files={"file": ("blank.pdf", make_blank_pdf(), "application/pdf")},
            )
        data = r.json()
        self.assertFalse(data["ok"])
        self.assertIn("No readable text", data["error"])
        store.assert_not_called()

    def test_image_upload_ingests_via_groq_vision(self):
        calls: list = []
        env = {"GROQ_API_KEY": "test-key"}
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(image_vision.requests, "post", side_effect=_fake_post_factory(calls)),
            patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store,
        ):
            r = self.client.post(
                "/api/v1/ingest/image",
                data={"user_id": "test-user"},
                files={"file": ("photo.png", make_png(), "image/png")},
            )
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["vision_method"], "groq_vision")
        self.assertEqual(data["image_context"], "A red rectangle on a white page.")
        store.assert_called_once()
        self.assertIn("red rectangle", store.call_args.kwargs["text"])


if __name__ == "__main__":
    unittest.main()
