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
from app.routes.ingest import _combine_image_reading, router as ingest_router
from app.services import image_vision
from app.services.image_vision import (
    IMAGE_TRANSCRIPTION_PROMPT,
    _describe_with_groq_vision,
    _fit_image_for_vision,
    _split_transcription,
    describe_image_bytes,
)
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


# ── Round 4: a text-dense image must be READ, not described ──────
# Swapnil (3 Dec 2026): an attached image full of text came back as
# "no text". Repro before the fix: with no Groq key the ingest failed
# blaming Tesseract; with a key and the old vague prompt ("Analyze this
# uploaded image for chat context.") Groq "succeeded" yet 0 of the
# image's words reached the response or the knowledge store. The fix:
# vision first with a verbatim-transcription prompt, instruct mode
# (reasoning_effort="none", so thinking can't eat the token budget),
# OCR only as a complement for lines vision missed.

TEXTBOOK_WORDS = [
    "Photosynthesis",
    "Chlorophyll",
    "Sunlight",
    "Carbon dioxide",
    "Mitochondria",
    "Respiration",
    "Glucose",
    "Oxygen",
]

# What a vision model returns for the textbook image when asked to
# transcribe it verbatim (the fake stands in for the live model — no
# key, no network — and asserts the wiring, not the model).
TRANSCRIPTION_REPLY = """TRANSCRIPTION:
Photosynthesis Notes
Chapter 4 - Life Processes
Photosynthesis is the process by which green plants make Glucose from Sunlight, Carbon dioxide and water.
Chlorophyll in the leaves traps Sunlight for the reaction.
Table: Cell parts and jobs
Cell part | Job
Mitochondria | Respiration releases energy
Chlorophyll | Traps Sunlight
Nucleus | Controls the cell
Label: The diagram shows a leaf with veins
Q1. What gas is released as Oxygen?
Q2. Name the pigment: Chlorophyll

IMAGE CONTEXT:
A study-notes page with a heading, a paragraph and a table. The table lists cell parts in the left column and their jobs in the right column; the label under the table describes a leaf diagram."""


def make_textbook_png() -> bytes:
    """A real text-dense image: paragraph + table + labels (PIL text)."""
    from PIL import ImageDraw, ImageFont

    img = Image.new("RGB", (1000, 900), "white")
    d = ImageDraw.Draw(img)
    try:
        bold = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
        body = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
    except OSError:
        bold = body = ImageFont.load_default()
    d.text((40, 30), "Photosynthesis Notes", fill="black", font=bold)
    d.multiline_text(
        (40, 100),
        "Photosynthesis is the process by which green plants make\nGlucose from Sunlight, Carbon dioxide and water.",
        fill="black",
        font=body,
        spacing=8,
    )
    d.text((40, 260), "Mitochondria | Respiration releases energy", fill="black", font=body)
    d.text((40, 310), "Chlorophyll | Traps Sunlight", fill="black", font=body)
    d.text((40, 360), "Q1. What gas is released as Oxygen?", fill="black", font=body)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _words_found(text: str) -> list[str]:
    return [w for w in TEXTBOOK_WORDS if w.lower() in (text or "").lower()]


class TestSplitTranscription(unittest.TestCase):
    def test_sections_split(self):
        transcription, context = _split_transcription(TRANSCRIPTION_REPLY)
        self.assertIn("Photosynthesis Notes", transcription)
        self.assertIn("Mitochondria", transcription)
        self.assertNotIn("TRANSCRIPTION:", transcription)
        self.assertIn("left column", context)
        self.assertNotIn("IMAGE CONTEXT:", context)
        self.assertNotIn("Photosynthesis Notes", context)

    def test_no_markers_means_whole_reply_is_context(self):
        transcription, context = _split_transcription(
            "The image shows a page of science notes with a table."
        )
        self.assertEqual(transcription, "")
        self.assertIn("science notes", context)

    def test_empty_is_empty(self):
        self.assertEqual(_split_transcription(""), ("", ""))
        self.assertEqual(_split_transcription("   "), ("", ""))


class TestGroqVisionTranscriptionCall(unittest.TestCase):
    def test_transcription_prompt_and_instruct_mode(self):
        """The Groq request for a text image asks for verbatim text,
        runs in instruct mode (no thinking to burn the token budget),
        and has room for a dense page (4096 output tokens)."""
        calls: list = []
        env = {"GROQ_API_KEY": "test-key"}
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(image_vision.requests, "post", side_effect=_fake_post_factory(calls)),
            patch.object(image_vision, "generate_sync", return_value=""),
        ):
            result = describe_image_bytes(
                make_textbook_png(), want_transcription=True, allow_synthesis=False
            )
        self.assertEqual(result["method"], "groq_vision")
        self.assertEqual(len(calls), 1)
        payload = calls[0]["json"]
        prompt_sent = payload["messages"][0]["content"][0]["text"]
        self.assertIn("transcribe ALL visible text exactly", prompt_sent)
        self.assertIn("TRANSCRIPTION:", prompt_sent)
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertEqual(payload["max_completion_tokens"], 4096)
        self.assertLessEqual(payload["temperature"], 0.5)
        # The transcription prompt constant is what was sent.
        self.assertEqual(prompt_sent, IMAGE_TRANSCRIPTION_PROMPT)

    def test_explicit_prompt_still_wins_over_transcription(self):
        calls: list = []
        env = {"GROQ_API_KEY": "test-key"}
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(image_vision.requests, "post", side_effect=_fake_post_factory(calls)),
            patch.object(image_vision, "generate_sync", return_value=""),
        ):
            describe_image_bytes(
                make_textbook_png(), prompt="What is this?", want_transcription=True, allow_synthesis=False
            )
        prompt_sent = calls[0]["json"]["messages"][0]["content"][0]["text"]
        self.assertEqual(prompt_sent, "What is this?")


class TestTextDenseImageIngest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(ingest_router, prefix="/api/v1")
        self.client = TestClient(app, raise_server_exceptions=False)

    def _post_image(self, groq_resp, env=None):
        calls: list = []

        def fake_post(url, **kwargs):
            calls.append({"url": url, "json": kwargs.get("json")})
            if "api.groq.com" in url:
                return groq_resp
            raise ConnectionError("connection refused: localhost:11434")

        with (
            patch.dict(os.environ, env or {"GROQ_API_KEY": "test-key"}, clear=False),
            patch.object(image_vision.requests, "post", side_effect=fake_post),
            patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store,
        ):
            r = self.client.post(
                "/api/v1/ingest/image",
                data={"user_id": "test-user"},
                files={"file": ("notes.png", make_textbook_png(), "image/png")},
            )
        return r, calls, store

    def test_text_dense_image_words_reach_response_and_store(self):
        """The fix's core assertion: every word on the page reaches
        the ingest response (what the frontend forwards as the
        document text for the answer) AND the knowledge store."""
        r, calls, store = self._post_image(_groq_ok_response(TRANSCRIPTION_REPLY))
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["vision_method"], "groq_vision")
        # The request actually asked for a transcription.
        prompt_sent = calls[0]["json"]["messages"][0]["content"][0]["text"]
        self.assertIn("transcribe ALL visible text exactly", prompt_sent)
        # All 8 words of the page are in the response fields...
        self.assertEqual(_words_found(data["vision_text"]), TEXTBOOK_WORDS)
        self.assertEqual(_words_found(data["transcribed_text"]), TEXTBOOK_WORDS)
        # ...and in what gets stored for later questions.
        store.assert_called_once()
        self.assertEqual(_words_found(store.call_args.kwargs["text"]), TEXTBOOK_WORDS)
        # ...and the text<->image relations survive as context.
        self.assertIn("left column", data["image_context"])
        self.assertIn("right column", data["image_context"])

    def test_vague_paraphrase_reply_is_not_presented_as_text(self):
        """If the model returns a description with no TRANSCRIPTION
        section, transcribed_text stays "" — the paraphrase is context,
        never passed off as the image's words."""
        r, _calls, store = self._post_image(
            _groq_ok_response("The image shows a page of science notes with a table.")
        )
        data = r.json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["transcribed_text"], "")
        self.assertIn("science notes", data["image_context"])
        self.assertIn("science notes", store.call_args.kwargs["text"])

    def test_vision_failure_names_vision_not_tesseract(self):
        """No key / empty vision reply: honest failure that names the
        vision failure (the real reason) and stores nothing. The old
        message blamed Tesseract, a tool that never runs here."""
        # No key: Groq skipped, Ollama unreachable.
        r, _calls, store = self._post_image(
            _groq_ok_response("unused"), env={"GROQ_API_KEY": ""}
        )
        data = r.json()
        self.assertFalse(data["ok"])
        self.assertIn("vision model did not return a reading", data["error"])
        self.assertIn("no GROQ_API_KEY", data["vision_warning"])
        store.assert_not_called()
        # Key present but the model returns empty (thinking budget
        # exhausted on a dense page): same honest failure.
        r, _calls, store = self._post_image(_groq_ok_response(""))
        data = r.json()
        self.assertFalse(data["ok"])
        self.assertIn("vision model did not return a reading", data["error"])
        self.assertIn("empty description", data["vision_warning"])
        store.assert_not_called()

    def test_ocr_complements_vision_without_duplicating_it(self):
        """OCR lines vision already transcribed are dropped; a line
        vision missed is appended once."""
        calls: list = []

        def fake_post(url, **kwargs):
            calls.append(url)
            if "api.groq.com" in url:
                return _groq_ok_response(TRANSCRIPTION_REPLY)
            raise ConnectionError("connection refused: localhost:11434")

        ocr_text = (
            "Photosynthesis Notes\n"  # already transcribed -> dropped
            "Chlorophyll in the leaves traps Sunlight for the reaction.\n"  # dropped
            "Vacuole stores water"  # vision missed -> kept
        )
        with (
            patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=False),
            patch.object(image_vision.requests, "post", side_effect=fake_post),
            patch.object(ingest_routes, "ingest_knowledge_text", side_effect=_fake_store) as store,
            patch.object(ingest_routes, "ocr_image_bytes", return_value=ocr_text),
        ):
            r = self.client.post(
                "/api/v1/ingest/image",
                data={"user_id": "test-user"},
                files={"file": ("notes.png", make_textbook_png(), "image/png")},
            )
        data = r.json()
        self.assertTrue(data["ok"], data)
        combined = data["vision_text"]
        self.assertEqual(combined.count("Photosynthesis Notes"), 1)
        self.assertIn("Vacuole stores water", combined)
        self.assertIn("Vacuole stores water", store.call_args.kwargs["text"])
        self.assertEqual(data["ocr_text"], ocr_text)


class TestCombineImageReading(unittest.TestCase):
    def test_ocr_only_stays_plain_text(self):
        combined, transcription, context, _extra = _combine_image_reading(
            {"description": "", "transcribed_text": "", "image_context": ""},
            "Handwritten note: buy milk",
        )
        self.assertEqual(combined, "Handwritten note: buy milk")

    def test_empty_everything_is_empty(self):
        self.assertEqual(
            _combine_image_reading(
                {"description": "", "transcribed_text": "", "image_context": ""}, ""
            )[0],
            "",
        )


if __name__ == "__main__":
    unittest.main()
