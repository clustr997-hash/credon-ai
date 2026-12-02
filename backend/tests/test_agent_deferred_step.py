"""Agent PDF step: deferred write-files step + file downloads.

Regression tests for Swapnil's 2 Dec 2026 phone screenshot: Agent Plan
step 3 "Write cheat-sheet and quiz files" rendered as a red ✗
("Empty — No files written yet …") even though the deferral is BY DESIGN
— the PDFs are generated from the final answer in the PDF step. And the
generated PDFs had no download route at all: the Files tab only showed a
text preview, and plain chat "make a PDF" could only answer with a bare
URL pasted into the answer text.

Covered here (all offline — model + web calls are mocked, no keys used):
1. The deferred step's first step_done is status "deferred" with an
   empty `missing` (the field that drives the red ✗) — never "empty".
2. Once the PDFs land, the same step resolves to status "ok" with the
   file names as `produced`; the done event's step_outcomes agree.
3. When PDF generation genuinely fails, the step resolves to a real
   "empty" carrying the genuine reason — the first event is still
   "deferred", so the deferral itself is never shown as failed.
4. Every file info carries a download_url, and GET /agent/file serves
   the bytes as an attachment while blocking path traversal.

Run from backend/:  PYTHONPATH=$HOME/.local/lib/python3.12/site-packages \
    python3 -m unittest tests.test_agent_deferred_step -v
(fastapi/fpdf2 live in the user site-packages on this machine; the
retrieval_v2 stub below mirrors tests/test_free_model_fallback.py.)
"""
from __future__ import annotations

import asyncio
import json as _json
import shutil
import sys
import types as _types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# retrieval_v2 needs trafilatura, which is not installed in every local
# python — stub it before importing the agent route (same pattern as
# tests/test_free_model_fallback.py).
_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)

import app.services as _services_pkg  # noqa: E402

_services_pkg.retrieval_v2 = _retrieval_stub

from fastapi import HTTPException  # noqa: E402

import app.routes.agent as agent  # noqa: E402
from app.routes.agent import AgentRunRequest, AgentToolbox, _agent_stream, _file_download_url  # noqa: E402

FINAL_MD = """## Cheat Sheet
- Supervised learning maps inputs to labelled outputs.
- Unsupervised learning finds structure without labels.
- Overfitting means memorising training noise.
- Cross-validation estimates out-of-sample error.
- Gradient descent minimises loss step by step.
- Regularisation penalises large weights.
- Bias-variance tradeoff balances both errors.
- Precision is true positives over predicted positives.
- Recall is true positives over actual positives.
- F1 is the harmonic mean of precision and recall.

## Quiz
1. What is overfitting?
Answer: Memorising training noise so test error rises.
2. What does cross-validation estimate?
Answer: Out-of-sample error.
3. What is gradient descent?
Answer: Iterative loss minimisation by stepping downhill.
4. What is regularisation?
Answer: Penalising large weights to reduce overfitting.
5. What is precision?
Answer: True positives over predicted positives.
6. What is recall?
Answer: True positives over actual positives.
7. What is F1?
Answer: Harmonic mean of precision and recall.
8. What is supervised learning?
Answer: Learning from labelled input-output pairs.
9. What is unsupervised learning?
Answer: Finding structure without labels.
10. What is the bias-variance tradeoff?
Answer: Balancing underfitting against overfitting.
"""

GOAL = "Machine Learning exam revision — cheat-sheet and quiz"
USER_ID = "test-deferred-user"
SESSION_ID = "test-deferred-session"


def _collect(req: AgentRunRequest) -> list[dict]:
    async def _run() -> list[str]:
        return [chunk async for chunk in _agent_stream(req)]

    events = []
    for chunk in asyncio.run(_run()):
        text = chunk.removeprefix("data: ").strip()
        try:
            events.append(_json.loads(text))
        except _json.JSONDecodeError:
            continue
    return events


class DeferredStepTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = agent._WORKSPACES / USER_ID / SESSION_ID
        shutil.rmtree(self.ws, ignore_errors=True)

    def tearDown(self) -> None:
        shutil.rmtree(agent._WORKSPACES / USER_ID, ignore_errors=True)

    def _run_exam(self, model_text: str) -> list[dict]:
        req = AgentRunRequest(user_id=USER_ID, session_id=SESSION_ID, goal=GOAL)
        with (
            patch.object(agent, "retrieve_sources",
                         return_value=[{"title": "ML notes", "url": "https://example.com/ml",
                                        "snippet": "machine learning basics"}]),
            patch.object(agent, "search_arxiv", return_value=[]),
            patch.object(agent, "generate_agent_sync", return_value=model_text),
        ):
            return _collect(req)

    def test_deferred_step_resolves_to_ok_when_pdfs_land(self) -> None:
        events = self._run_exam(FINAL_MD)
        step3 = [e for e in events if e.get("type") == "step_done" and e.get("step_id") == 3]
        self.assertEqual(len(step3), 2, "deferred step must emit exactly two step_done events")

        first, resolved = step3
        self.assertEqual(first.get("status"), "deferred")
        self.assertTrue(first.get("deferred"))
        self.assertFalse(first.get("ok"))
        self.assertEqual(first.get("missing"), "",
                         "a deliberate deferral must not set `missing` — that is what renders the red ✗")
        self.assertIn("outcome: deferred", "\n".join(first.get("terminal") or []))

        self.assertEqual(resolved.get("status"), "ok")
        self.assertTrue(resolved.get("ok"))
        self.assertFalse(resolved.get("deferred"))
        self.assertIn("cheat-sheet.pdf", resolved.get("produced") or "")
        self.assertIn("quiz.pdf", resolved.get("produced") or "")

        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        outcomes = {o["id"]: o for o in done[0].get("step_outcomes") or []}
        self.assertEqual(outcomes[3]["status"], "ok")
        self.assertFalse(outcomes[3]["deferred"])
        paths = [f["path"] for f in done[0].get("files") or []]
        self.assertIn("cheat-sheet.pdf", paths)
        self.assertIn("quiz.pdf", paths)
        # Every file the answer carries must be downloadable as an
        # attachment — never a bare URL pasted into answer text.
        for info in done[0]["files"]:
            url = info.get("download_url") or ""
            self.assertTrue(url.startswith("/api/v1/agent/file?"),
                            f"file info lacks a download_url: {info}")
            self.assertIn(f"path={info['path']}", url)

    def test_deferred_step_never_reports_missing_for_the_deferral(self) -> None:
        events = self._run_exam(FINAL_MD)
        first = next(e for e in events
                     if e.get("type") == "step_done" and e.get("step_id") == 3)
        self.assertNotIn("No files written yet", first.get("missing") or "")
        self.assertNotIn("No files written yet",
                         "\n".join(first.get("terminal") or []))

    def test_deferred_step_resolves_to_real_empty_when_pdfs_fail(self) -> None:
        events = self._run_exam("I couldn't generate a final answer from the research I found.")
        step3 = [e for e in events if e.get("type") == "step_done" and e.get("step_id") == 3]
        self.assertEqual(len(step3), 2)
        first, resolved = step3
        # The deferral itself is still never a failure…
        self.assertEqual(first.get("status"), "deferred")
        self.assertEqual(first.get("missing"), "")
        # …but a genuine PDF failure IS an honest empty, with the real reason.
        self.assertEqual(resolved.get("status"), "empty")
        self.assertFalse(resolved.get("ok"))
        self.assertTrue((resolved.get("missing") or "").strip(),
                        "a real failure must name its reason in `missing`")

    def test_download_url_shape(self) -> None:
        url = _file_download_url("user 1", "sess/2", "cheat-sheet.pdf")
        self.assertEqual(url, "/api/v1/agent/file?user_id=user%201&session_id=sess%2F2&path=cheat-sheet.pdf")


class FileDownloadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(__file__).resolve().parent / ".tmp-agent-file-test"
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.ws_root = self.tmp / "workspaces"
        self.session_ws = self.ws_root / "u1" / "s1"
        self.session_ws.mkdir(parents=True)
        (self.session_ws / "cheat-sheet.pdf").write_bytes(b"%PDF-1.4 fake")
        self._orig = agent._WORKSPACES
        agent._WORKSPACES = self.ws_root

    def tearDown(self) -> None:
        agent._WORKSPACES = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_agent_file_serves_pdf_as_attachment(self) -> None:
        resp = agent.agent_file("u1", "s1", "cheat-sheet.pdf")
        self.assertEqual(resp.media_type, "application/pdf")
        self.assertEqual(resp.filename, "cheat-sheet.pdf")
        self.assertEqual(resp.path, self.session_ws / "cheat-sheet.pdf")

    def test_agent_file_blocks_traversal(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            agent.agent_file("u1", "s1", "../secret.txt")
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(HTTPException) as ctx:
            agent.agent_file("..", "..", "cheat-sheet.pdf")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_agent_file_missing_is_404(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            agent.agent_file("u1", "s1", "nope.pdf")
        self.assertEqual(ctx.exception.status_code, 404)

    def test_write_file_bytes_carries_download_url(self) -> None:
        req = AgentRunRequest(user_id="u1", session_id="s1", goal=GOAL)
        tools = AgentToolbox(req, self.session_ws)
        info = tools.write_file_bytes("quiz.pdf", b"%PDF-1.4 fake")
        self.assertEqual(info["download_url"],
                         "/api/v1/agent/file?user_id=u1&session_id=s1&path=quiz.pdf")
        info2 = tools.write_file("report-x.md", "# hi")
        self.assertTrue(info2["download_url"].endswith("path=report-x.md"))


if __name__ == "__main__":
    unittest.main()
