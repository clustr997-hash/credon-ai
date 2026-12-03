"""Agent build-tool path: dino game / racing game / calculator.

Regression tests for Swapnil's 3 Dec 2026 ~21:31 IST phone report
("make a dino game, a racing game, or a calculator — Credon cannot do
it"), the SAME failure as his 1 Dec calculator job (Agent ticked Plan
done and delivered no files). Root causes, all in
backend/app/routes/agent.py:

1. _build_plan's fallback plan (model returns no plan JSON — the normal
   case when no model is live) was research + reason: NO code step at
   all, so no file could ever be produced.
2. A model-planned code step puts HTML in "python_code", but the
   executor only wrote a file when the text did NOT look like Python —
   HTML in a code step went down the run_code path instead.
3. run_code is ASK-gated (approval tap + re-send), so a static HTML
   file that never needs executing at all was blocked behind an
   execution approval.

Covered here (all offline — model + web calls are mocked, no keys used):
1. Build-goal detection: dino/racing/calculator/tool goals are builds;
   research/exam questions are not.
2. A build goal gets the forced 2-step plan (design + build) WITHOUT
   any model call to draft the plan.
3. With NO model at all (generate_agent_sync returns ""), "Build a
   dino game" still ends with a real playable index.html in the done
   event, step 2 ok, and NO approval_required event anywhere.
4. Same for a racing game and a calculator (built-in templates), and
   for a generic build.
5. When the model DOES return a complete HTML page, the model HTML is
   used, not the template.
6. A model-planned code step carrying HTML in python_code writes
   index.html directly, with no approval event.
7. Every HTML file info carries preview_url; GET /agent/file with
   inline=1 serves it as text/html (the preview/share URL), while
   PDFs still download as attachments and traversal is still blocked.

Run from backend/:  PYTHONPATH=$HOME/.local/lib/python3.12/site-packages \
    python3 -m unittest tests.test_agent_build_tool -v
(fastapi lives in the user site-packages on this machine; the
retrieval_v2 stub below mirrors tests/test_free_model_fallback.py.)
"""
from __future__ import annotations

import asyncio
import json as _json
import re
import shutil
import sys
import types as _types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)

import app.services as _services_pkg  # noqa: E402

_services_pkg.retrieval_v2 = _retrieval_stub

from fastapi import HTTPException  # noqa: E402

import app.routes.agent as agent  # noqa: E402
from app.routes.agent import (  # noqa: E402
    AgentRunRequest,
    _agent_stream,
    _build_kind,
    _build_plan,
    _extract_html,
    _fallback_build_html,
    _file_preview_url,
    _html_is_playable,
    _is_build_goal,
)

USER_ID = "test-build-user"
SESSION_ID = "test-build-session"

MODEL_CALC_HTML = """<!DOCTYPE html>
<html><head><title>Calc</title><style>body{margin:0}</style></head><body>
<div id="display">0</div>
<button>7</button><button>8</button><button>9</button>
<button>1</button><button>2</button><button>3</button>
<button>0</button><button>+</button><button>=</button>
<script>var display=document.getElementById('display');
/* MODEL-CALC: model-written calculator, must be used as-is */
document.querySelectorAll('button').forEach(function(b){b.addEventListener('click',function(){display.textContent=b.textContent;});});
</script>
<!-- padding to clear the 800-char playable minimum: a real model page is far longer than this comment, but the test fixture must be too. Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo consequat. Duis aute irure dolor in reprehenderit in voluptate velit esse cillum dolore eu fugiat nulla pariatur. Excepteur sint occaecat cupidatat non proident, sunt in culpa qui officia deserunt mollit anim id est laborum. -->
</body></html>
"""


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


class BuildGoalDetectionTest(unittest.TestCase):
    def test_build_goals_detected(self) -> None:
        for goal in (
            "Build a dino game",
            "make a racing game",
            "build me a calculator",
            "Build a small tool: Calculator",
            "create a snake game",
            "make a small tool that converts units",
            "build a website for my shop",
        ):
            self.assertTrue(_is_build_goal(goal), f"should be a build goal: {goal}")

    def test_non_build_goals_not_detected(self) -> None:
        for goal in (
            "What is the capital of France?",
            "Research the current state of solid-state batteries",
            "Machine Learning exam revision — cheat-sheet and quiz",
            "Explain how transformers work in simple words",
            "Summarise today's tech news",
        ):
            self.assertFalse(_is_build_goal(goal), f"should NOT be a build goal: {goal}")

    def test_build_kind(self) -> None:
        self.assertEqual(_build_kind("Build a dino game"), "dino")
        self.assertEqual(_build_kind("make a racing game"), "racing")
        self.assertEqual(_build_kind("build me a calculator"), "calculator")
        self.assertEqual(_build_kind("make a snake game"), "snake")
        self.assertEqual(_build_kind("Build a small tool: tip splitter"), "generic")

    def test_forced_plan_needs_no_model_call(self) -> None:
        ws = agent._WORKSPACES / USER_ID / SESSION_ID
        with patch.object(agent, "generate_agent_sync",
                          side_effect=AssertionError("plan must not call the model")):
            plan = _build_plan("Build a dino game", 4, "", ws, False)
        self.assertEqual(len(plan), 2)
        self.assertEqual(plan[0]["kind"], "reason")
        self.assertEqual(plan[1]["kind"], "build")
        self.assertEqual(plan[1].get("filename"), "index.html")


class FallbackTemplateTest(unittest.TestCase):
    def test_each_template_is_a_complete_working_page(self) -> None:
        for kind in ("calculator", "dino", "racing", "snake", "generic"):
            html = _fallback_build_html(kind, "Build a dino game")
            self.assertTrue(_html_is_playable(html, kind), f"{kind} template must pass the playable check")
            self.assertIn("<!DOCTYPE html>", html)
            self.assertIn("</html>", html)
            self.assertIn("<script>", html)

    def test_calculator_template_has_digits_and_display(self) -> None:
        html = _fallback_build_html("calculator", "build me a calculator")
        for digit in "0123456789":
            self.assertIn(f'data-k="{digit}"', html)
        self.assertIn('id="display"', html)

    def test_game_templates_have_canvas_and_controls(self) -> None:
        dino = _fallback_build_html("dino", "Build a dino game")
        self.assertIn("<canvas", dino)
        self.assertIn("Space", dino)
        racing = _fallback_build_html("racing", "make a racing game")
        self.assertIn("<canvas", racing)
        self.assertIn("ArrowLeft", racing)
        snake = _fallback_build_html("snake", "make a snake game")
        self.assertIn("<canvas", snake)
        self.assertIn("ArrowUp", snake)

    def test_inline_scripts_parse(self) -> None:
        """The template JS must be syntactically valid — node --check
        when node exists, else skip (the suite still checks markers)."""
        import shutil as _shutil
        import subprocess

        node = _shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        for kind in ("calculator", "dino", "racing", "snake", "generic"):
            html = _fallback_build_html(kind, "Build a dino game")
            scripts = re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
            self.assertTrue(scripts, f"{kind} template must contain an inline script")
            for script in scripts:
                proc = subprocess.run(
                    [node, "--check", "-"], input=script.encode(),
                    capture_output=True, timeout=15)
                self.assertEqual(proc.returncode, 0,
                                 f"{kind} template JS does not parse: {proc.stderr.decode()[:300]}")

    def test_extract_html_strips_fences(self) -> None:
        fenced = "Here is your game:\n```html\n" + MODEL_CALC_HTML + "\n```\nEnjoy!"
        extracted = _extract_html(fenced)
        self.assertIn("MODEL-CALC", extracted)
        self.assertTrue(extracted.startswith("<!DOCTYPE html>"))
        self.assertTrue(extracted.endswith("</html>"))
        self.assertEqual(_extract_html("no html here at all"), "")
        self.assertEqual(_extract_html("I can't help with that."), "")


class BuildStreamTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = agent._WORKSPACES / USER_ID / SESSION_ID
        shutil.rmtree(self.ws, ignore_errors=True)

    def tearDown(self) -> None:
        shutil.rmtree(agent._WORKSPACES / USER_ID, ignore_errors=True)

    def _run(self, goal: str, model_text: str) -> list[dict]:
        req = AgentRunRequest(user_id=USER_ID, session_id=SESSION_ID, goal=goal)
        with patch.object(agent, "generate_agent_sync", return_value=model_text):
            return _collect(req)

    def _assert_build_landed(self, events: list[dict], marker: str) -> dict:
        approvals = [e for e in events
                     if e.get("type") == "tool" and "approval" in str(e.get("name") or "")]
        self.assertEqual(approvals, [],
                         "a build must never ask for a run approval — writing a static file is not executing code")
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        paths = [f["path"] for f in done[0].get("files") or []]
        self.assertIn("index.html", paths)
        html_info = next(f for f in done[0]["files"] if f["path"] == "index.html")
        self.assertIn("preview_url", html_info,
                      "HTML file info must carry preview_url for Play + Share")
        self.assertTrue(html_info["preview_url"].endswith("path=index.html&inline=1"))
        self.assertTrue(html_info["download_url"].endswith("path=index.html"))
        content = (self.ws / "index.html").read_text(encoding="utf-8")
        self.assertIn(marker, content)
        outcomes = {o["id"]: o for o in done[0].get("step_outcomes") or []}
        self.assertTrue(outcomes[2]["ok"], "build step must be ok when the file lands")
        self.assertEqual(outcomes[2]["status"], "ok")
        self.assertIn("index.html", outcomes[2]["produced"] or "")
        return done[0]

    def test_dino_game_builds_with_no_model_at_all(self) -> None:
        events = self._run("Build a dino game", "")
        done = self._assert_build_landed(events, "<canvas")
        content = (self.ws / "index.html").read_text(encoding="utf-8")
        self.assertIn("Dino Runner", content)
        # The file landed, so the answer must say so — never the
        # "couldn't generate a final answer" failure text.
        answer = done.get("answer") or ""
        self.assertIn("index.html", answer)
        self.assertIn("Preview", answer)
        self.assertNotIn("couldn't generate", answer)

    def test_racing_game_builds_with_no_model_at_all(self) -> None:
        events = self._run("make a racing game", "")
        self._assert_build_landed(events, "Street Racer")

    def test_calculator_builds_with_no_model_at_all(self) -> None:
        events = self._run("build me a calculator", "")
        self._assert_build_landed(events, 'id="display"')

    def test_generic_build_falls_back_to_starter(self) -> None:
        events = self._run("Build a small tool: tip splitter", "")
        self._assert_build_landed(events, "tip splitter")

    def test_model_html_is_used_when_the_model_delivers(self) -> None:
        events = self._run("build me a calculator", MODEL_CALC_HTML)
        done = self._assert_build_landed(events, "MODEL-CALC")
        content = (self.ws / "index.html").read_text(encoding="utf-8")
        self.assertIn("MODEL-CALC", content)
        self.assertNotIn('id="hist"', content,
                         "model HTML must win over the built-in template")
        outcomes = {o["id"]: o for o in done.get("step_outcomes") or []}
        self.assertIn("model", outcomes[2]["produced"] or "")

    def test_broken_model_html_falls_back_to_template(self) -> None:
        events = self._run("Build a dino game",
                           "Sure! Here is your game: <html><body>TODO: add the game</body></html>")
        self._assert_build_landed(events, "Dino Runner")

    def test_code_step_html_writes_without_approval(self) -> None:
        """A model-planned code step carrying HTML in python_code must
        write index.html directly — never route to run_code approval."""
        req = AgentRunRequest(user_id=USER_ID, session_id=SESSION_ID,
                              goal="Write a page about the solar system")
        plan = [{"id": 1, "kind": "code", "title": "Write the page",
                 "detail": "Write index.html", "filename": "index.html",
                 "python_code": MODEL_CALC_HTML}]
        with (
            patch.object(agent, "_build_plan", return_value=plan),
            patch.object(agent, "generate_agent_sync", return_value="Solar system page."),
        ):
            events = _collect(req)
        approvals = [e for e in events
                     if e.get("type") == "tool" and "approval" in str(e.get("name") or "")]
        self.assertEqual(approvals, [])
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1)
        self.assertIn("index.html", [f["path"] for f in done[0].get("files") or []])
        self.assertIn("MODEL-CALC", (self.ws / "index.html").read_text(encoding="utf-8"))


class FilePreviewUrlTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(__file__).resolve().parent / ".tmp-agent-build-test"
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.ws_root = self.tmp / "workspaces"
        self.session_ws = self.ws_root / "u1" / "s1"
        self.session_ws.mkdir(parents=True)
        (self.session_ws / "index.html").write_text("<!DOCTYPE html><html></html>", encoding="utf-8")
        (self.session_ws / "cheat-sheet.pdf").write_bytes(b"%PDF-1.4 fake")
        self._orig = agent._WORKSPACES
        agent._WORKSPACES = self.ws_root

    def tearDown(self) -> None:
        agent._WORKSPACES = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_preview_url_shape(self) -> None:
        self.assertEqual(
            _file_preview_url("u1", "s1", "index.html"),
            "/api/v1/agent/file?user_id=u1&session_id=s1&path=index.html&inline=1")

    def test_inline_html_served_as_text_html(self) -> None:
        resp = agent.agent_file("u1", "s1", "index.html", inline=True)
        self.assertEqual(resp.media_type, "text/html")
        self.assertIsNone(resp.filename,
                          "inline serve must not set an attachment filename")
        self.assertEqual(resp.path, self.session_ws / "index.html")

    def test_pdf_still_downloads_as_attachment(self) -> None:
        resp = agent.agent_file("u1", "s1", "cheat-sheet.pdf")
        self.assertEqual(resp.media_type, "application/pdf")
        self.assertEqual(resp.filename, "cheat-sheet.pdf")

    def test_html_without_inline_still_downloads(self) -> None:
        resp = agent.agent_file("u1", "s1", "index.html")
        self.assertEqual(resp.media_type, "application/octet-stream")
        self.assertEqual(resp.filename, "index.html")

    def test_inline_traversal_still_blocked(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            agent.agent_file("u1", "s1", "../secret.txt", inline=True)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_files_endpoint_carries_preview_url_for_html(self) -> None:
        result = agent.agent_files("u1", "s1")
        by_path = {f["path"]: f for f in result["files"]}
        self.assertIn("preview_url", by_path["index.html"])
        self.assertTrue(by_path["index.html"]["preview_url"].endswith("path=index.html&inline=1"))
        self.assertNotIn("preview_url", by_path["cheat-sheet.pdf"])


if __name__ == "__main__":
    unittest.main()
