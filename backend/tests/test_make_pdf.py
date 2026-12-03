"""\"Make a PDF\" in plain chat — regression tests.

Bug (2 Dec 2026, Swapnil's phone): asking plain chat to "make a PDF"
produced no file at all — the model improvised (a DIY fpdf script, or
prose about the PDF format) and, in the agent flow, a bare URL in the
answer text. There was no backend handler for the intent.

Fix: chat_stream() detects the intent, generates a structured document
PDF (cheat-sheet / quiz / notes) into the agent workspace, and delivers
it as a file attachment (download_url + done-event files) — never a URL
in the answer text.

All offline: model/search are mocked; no cloud keys used. The generated
PDF bytes are real (doc_generator), written to a scratch workspace that
the tests clean up.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import fastapi  # noqa: F401
except ImportError:  # pragma: no cover - local env without user site on path
    import site

    sys.path.insert(0, site.getusersitepackages())

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg

_retrieval_stub = types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.models.schemas import ChatRequest
from app.routes.chat import (
    _is_make_pdf_request,
    _pdf_request_topic,
    chat_stream,
)

WS_ROOT = Path(__file__).resolve().parents[1] / "data" / "workspaces" / "test-make-pdf"

CHEAT_JSON = json.dumps(
    {
        "cheat_sheet_points": [
            "Photosynthesis converts light energy into chemical energy.",
            "It takes place in chloroplasts, in the thylakoid membranes.",
            "Light reactions produce ATP and NADPH.",
            "The Calvin cycle fixes carbon dioxide into sugars.",
            "Chlorophyll a absorbs red and blue light.",
            "Water is split, releasing oxygen as a byproduct.",
            "It is the basis of nearly all food chains on Earth.",
            "Factors: light intensity, CO2 concentration, temperature.",
        ],
        "quiz": [
            {"question": "Where does photosynthesis take place?", "answer": "In chloroplasts."},
            {"question": "What gas is released during photosynthesis?", "answer": "Oxygen."},
            {"question": "What is the main pigment?", "answer": "Chlorophyll."},
            {"question": "What does the Calvin cycle fix?", "answer": "Carbon dioxide."},
            {"question": "Name one product of the light reactions.", "answer": "ATP."},
            {"question": "Which organelle hosts the Calvin cycle?", "answer": "The chloroplast stroma."},
            {"question": "What provides energy for photosynthesis?", "answer": "Sunlight."},
            {"question": "What is split to release oxygen?", "answer": "Water."},
            {"question": "Name a factor affecting the rate.", "answer": "Light intensity."},
            {"question": "What sugar is the main product?", "answer": "Glucose."},
        ],
    }
)


def _collect_events(resp):
    import asyncio

    async def _drain():
        events = []
        async for chunk in resp.body_iterator:
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            for line in text.splitlines():
                if line.startswith("data: "):
                    events.append(json.loads(line[len("data: "):]))
        return events

    return asyncio.run(_drain())


class TestMakePdfIntent(unittest.TestCase):
    def test_detects_make_pdf_requests(self):
        for q in (
            "Make a PDF cheat-sheet on Photosynthesis",
            "Create a PDF cheat sheet for HVAC systems",
            "make pdf on DBMS",
            "Generate a quiz PDF about thermodynamics",
            "Give me the notes as a PDF on Photosynthesis",
        ):
            self.assertTrue(_is_make_pdf_request(q), q)

    def test_ignores_transcript_export_and_plain_questions(self):
        for q in (
            "Export this chat as PDF",
            "export the conversation as a pdf",
            "What is a PDF?",
            "Explain photosynthesis",
            "Summarise the attached document",
        ):
            self.assertFalse(_is_make_pdf_request(q), q)

    def test_topic_extraction(self):
        self.assertEqual(_pdf_request_topic("Make a PDF cheat-sheet on Photosynthesis"), "Photosynthesis")
        self.assertEqual(_pdf_request_topic("Create a PDF cheat sheet for HVAC systems"), "HVAC systems")
        self.assertEqual(_pdf_request_topic("Generate a quiz PDF about thermodynamics"), "thermodynamics")
        self.assertEqual(_pdf_request_topic("make pdf"), "")
        self.assertEqual(_pdf_request_topic("Make a PDF of that"), "")
        # Round 4, defect B: a format word that IS the subject must
        # survive — the old global strip left "how to create
        # quickly", and the sheet drifted to creating websites and
        # Minecraft builds instead of cheat-sheets.
        self.assertEqual(
            _pdf_request_topic("Make a cheat-sheet on how to create a cheat-sheet quickly"),
            "how to create a cheat-sheet quickly",
        )
        self.assertEqual(
            _pdf_request_topic("Create a quiz for me on Thermodynamics"),
            "Thermodynamics",
        )
        self.assertEqual(_pdf_request_topic("make a pdf for me"), "")


class TestMakePdfStream(unittest.TestCase):
    def tearDown(self):
        shutil.rmtree(WS_ROOT, ignore_errors=True)

    def _payload(self, query, **overrides):
        data = {
            "user_id": "test-make-pdf",
            "session_id": "test-session-pdf",
            "query": query,
        }
        data.update(overrides)
        return ChatRequest(**data)

    def _run_stream(self, payload, model_text):
        patches = (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat._response_cache_get", return_value=None),
            patch(
                "app.services.conversation_health.enforce_three_turn_rule_if_applicable",
                return_value=None,
            ),
            patch("app.routes.chat.retrieve_sources", return_value=[{"title": "Photosynthesis", "url": "https://example.org/photo", "snippet": "Photosynthesis is how plants make food."}]),
            patch("app.routes.chat.generate_grounded_answer", return_value=model_text),
        )
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        return _collect_events(chat_stream(payload))

    def test_cheat_sheet_pdf_delivered_as_file_not_url(self):
        events = self._run_stream(
            self._payload("Make a PDF cheat-sheet on Photosynthesis"), CHEAT_JSON
        )
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        files = done[0].get("files") or []
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0]["path"].startswith("cheat-sheet-"))
        self.assertTrue(files[0]["path"].endswith(".pdf"))
        self.assertIn("/api/v1/agent/file?", files[0]["download_url"])
        self.assertEqual(done[0]["metadata"]["routing"]["selected_route"], "make_pdf")
        answer = next(e["content"] for e in events if e.get("type") == "token")
        self.assertNotIn("http", answer)
        self.assertIn("Tap the file below", answer)
        # The file really exists in the workspace with real PDF bytes.
        written = WS_ROOT / "test-session-pdf" / files[0]["path"]
        self.assertTrue(written.exists())
        self.assertTrue(written.read_bytes().startswith(b"%PDF"))

    def test_quiz_request_makes_cheat_sheet_and_quiz(self):
        events = self._run_stream(
            self._payload("Make a PDF quiz on Photosynthesis"), CHEAT_JSON
        )
        done = [e for e in events if e.get("type") == "done"][0]
        files = done.get("files") or []
        self.assertEqual(len(files), 2)
        self.assertTrue(any(f["path"].startswith("cheat-sheet-") for f in files))
        self.assertTrue(any(f["path"].startswith("quiz-") for f in files))

    def test_no_topic_asks_for_one(self):
        events = self._run_stream(self._payload("make pdf"), "unused")
        done = [e for e in events if e.get("type") == "done"][0]
        self.assertEqual(done.get("files") or [], [])
        self.assertEqual(done["metadata"]["routing"]["selected_route"], "make_pdf_no_topic")
        answer = next(e["content"] for e in events if e.get("type") == "token")
        self.assertIn("What should the PDF be about?", answer)

    def test_alias_key_json_still_makes_a_cheat_sheet_not_raw_json_notes(self):
        # Round 4, defect A: the shipped notes-how-to-create-quickly.pdf
        # printed the model's raw JSON literally. The model used the
        # key "cheatsheetpoints" (no underscores) with a trailing comma,
        # so the strict extractor failed and the raw JSON fell through
        # to a notes PDF. The lenient parse must recover it into a real
        # cheat-sheet file instead.
        alias_json = json.dumps(
            {
                "cheatsheetpoints": [
                    {
                        "title": "Pick one topic",
                        "explanation": "A focused topic keeps the sheet usable and quick to revise.",
                        "example": "Photosynthesis, not all of biology.",
                    },
                    {
                        "title": "List the must-know points",
                        "explanation": "Write down only the points you must remember for the exam or task.",
                        "example": "Five formulas you always forget.",
                    },
                    {
                        "title": "Keep it to one page",
                        "explanation": "A cheat sheet you cannot scan in a minute is just notes.",
                        "example": "One A4 page, front side only.",
                    },
                ],
                "how_to_use": "Read one point, cover it, and say it back in your own words.",
                "common_mistakes": ["Trying to cover everything."],
            }
        )
        # Trailing comma inside the points array, as the model emitted it.
        alias_json = alias_json.replace('"example": "One A4 page, front side only."}',
                                        '"example": "One A4 page, front side only."},')
        events = self._run_stream(
            self._payload("Make a cheat-sheet on how to create a cheat-sheet quickly"),
            alias_json,
        )
        done = [e for e in events if e.get("type") == "done"][0]
        files = done.get("files") or []
        self.assertEqual(len(files), 1)
        # A cheat-sheet file — not the notes fallback that leaked JSON.
        self.assertTrue(files[0]["path"].startswith("cheat-sheet-"), files[0]["path"])
        self.assertFalse(files[0]["path"].startswith("notes-"))
        from pypdf import PdfReader

        written = WS_ROOT / "test-session-pdf" / files[0]["path"]
        text = "\n".join(
            (page.extract_text() or "") for page in PdfReader(io.BytesIO(written.read_bytes())).pages
        )
        self.assertNotIn('{"', text)
        self.assertNotIn("cheatsheetpoints", text)
        self.assertIn("Pick one topic", text)
        self.assertIn("A focused topic keeps the sheet usable", text)


if __name__ == "__main__":
    unittest.main()
