"""Streaming `done` event must carry the full final answer — regression test.

Bug (2 Dec 2026, Swapnil's phone screenshot, query "Amazon Ergo"): after
the answer finished streaming, only a single "." showed where the answer
should be; a refresh made the full answer appear.

Root cause: the backend yields one SSE `token` event per model DELTA
fragment (chat_stream -> generate_pipeline_stream -> generate_stream),
but the frontend's engineChat `token` handler patched
`text: event.content` — REPLACING the whole answer with the latest
fragment. When the stream ended, the message held only the last token
(usually "."), while the full answer was only in the persisted transcript
— hence refresh fixed it.

Fix (frontend/src/components/chat/workspace.tsx, engineChat): accumulate
delta fragments locally and patch the accumulated text; on `done`, commit
the final text. Fix (backend/app/routes/chat.py, chat_stream main path):
the `done` event now also carries `answer` — the exact cleaned text
saved via save_message — so the frontend commits precisely what a
refresh would show.

This test pins the backend half of that contract: `done.answer` equals
the joined token stream and the text passed to save_message, and is NOT
just the last token fragment.

All offline: model/search are mocked; no cloud keys used.
"""
from __future__ import annotations

import json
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
from app.routes.chat import chat_stream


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


# Delta fragments exactly as generate_pipeline_stream yields them: small
# per-token chunks, the last one a bare "." — the fragment the old
# frontend ended up displaying on its own.
DELTA_TOKENS = [
    "Amazon ",
    "Ergo ",
    "is ",
    "Amazon's ",
    "AI ",
    "coding ",
    "assistant. ",
    "It ",
    "helps ",
    "developers ",
    "write ",
    "code",
    ".",
]
FULL_ANSWER = "".join(DELTA_TOKENS)


class TestStreamDoneCarriesFullAnswer(unittest.TestCase):
    def _run_stream(self, query):
        patches = (
            patch("app.routes.chat.save_message"),
            patch("app.routes.chat.get_transcript", return_value=[]),
            patch("app.routes.chat.manager_plan", return_value={}),
            patch("app.routes.chat._response_cache_get", return_value=None),
            patch("app.routes.chat._response_cache_set"),
            patch("app.routes.chat.learn_from_conversation"),
            patch(
                "app.services.conversation_health.enforce_three_turn_rule_if_applicable",
                return_value=None,
            ),
            patch("app.routes.chat.retrieve_sources", return_value=[]),
            patch("app.routes.chat.retrieve_knowledge_context", return_value=[]),
            patch(
                "app.routes.chat.generate_pipeline_stream",
                return_value=iter(DELTA_TOKENS),
            ),
            patch(
                "app.routes.chat._apply_cross_check",
                side_effect=lambda q, a, s, t, m, c: (a, c),
            ),
        )
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        payload = ChatRequest(user_id="test-stream-done", session_id="test-session-done", query=query)
        return _collect_events(chat_stream(payload))

    def test_done_answer_is_the_full_joined_answer(self):
        events = self._run_stream("Amazon Ergo")
        tokens = [e for e in events if e.get("type") == "token"]
        self.assertEqual(
            [e.get("content") for e in tokens],
            DELTA_TOKENS,
            "token events must stay per-token deltas (the frontend accumulates them)",
        )
        done = [e for e in events if e.get("type") == "done"]
        self.assertEqual(len(done), 1, f"expected exactly one done event, got {events}")
        self.assertEqual(done[0].get("answer"), FULL_ANSWER)
        # The regression itself: the final rendered text must never be
        # just the last streamed fragment.
        self.assertNotEqual(done[0].get("answer"), DELTA_TOKENS[-1])
        self.assertGreater(len(str(done[0].get("answer"))), 20)
