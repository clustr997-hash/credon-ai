"""Round 4.2 — live outage: chat says "no model" while /health says Groq is OK.

Root cause (verified by code + Groq docs + the repo's own two precedents
in main.py's probe comment and image_vision.py): the health probe sends
max_tokens=128 + temperature=0 on a one-word prompt, but the chat path
sent NO token budget and NO reasoning_effort on a ~2,500-token system
prompt to openai/gpt-oss-20b — a reasoning model whose Groq default is
max_completion_tokens=1024 at medium reasoning effort, with reasoning
tokens coming out of the same budget. On a long chat prompt the model
can spend the whole budget thinking and return finish_reason="length"
with empty content, which the code read as "no usable text" and
silently downgraded to web snippets. Every failure mode (401/402/429/
400/timeout/empty/length) collapsed to "" with only a print(), so the
fallback could only claim the generic "no model is available".

These tests are all offline: HTTP is mocked; no cloud keys used.
"""
from __future__ import annotations

import contextlib
import os
import sys
import types as _types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg

_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.services import models as _models
from app.services.credon_brain import _answer_from_sources_improved
from app.services.models import (
    _generate_cloud_sync,
    format_model_error,
    generate_agent_sync,
    generate_stream,
    generate_sync,
    last_model_error,
)

MESSAGES = [{"role": "user", "content": "What is the capital of France?"}]

IDIS_SOURCE = {
    "title": "IDIS User Guide",
    "url": "https://example.com/idis-guide",
    "snippet": (
        "Learn about how an IDIS user can be searched by using either "
        "Username or Name. The search returns the user details and "
        "their assigned roles in the system."
    ),
}
UNIX_SOURCE = {
    "title": "Unix groups",
    "url": "https://en.wikipedia.org/wiki/Group_(computing)",
    "snippet": (
        "Learn about Unix groups and how they manage access permissions "
        "for users on the system."
    ),
}
PHOTO_SOURCE = {
    "title": "Photosynthesis - Wikipedia",
    "url": "https://en.wikipedia.org/wiki/Photosynthesis",
    "snippet": (
        "Photosynthesis is the process by which green plants convert "
        "sunlight, water and carbon dioxide into oxygen and glucose."
    ),
}
PHOTO_SOURCE_2 = {
    "title": "Photosynthesis - Britannica",
    "url": "https://www.britannica.com/science/photosynthesis",
    "snippet": (
        "Photosynthesis is the process by which plants use sunlight to "
        "synthesize foods from carbon dioxide and water."
    ),
}


class _FakeResponse:
    """Minimal stand-in for requests.Response."""

    def __init__(self, status_code, payload=None, lines=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self._lines = lines
        self.ok = 200 <= status_code < 300

    def json(self):
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code} Error", response=self)

    def iter_lines(self):
        return iter(self._lines or [])


def _completion_payload(text, finish_reason="stop", reasoning=""):
    message: dict[str, object] = {"content": text}
    if reasoning:
        message["reasoning"] = reasoning
    return {"choices": [{"message": message, "finish_reason": finish_reason}]}


def _provider_from_url(url):
    if "deepseek" in url:
        return "deepseek"
    if "groq" in url:
        return "groq"
    if "generativelanguage" in url:
        return "gemini"
    return "unknown"


def _mock_post_factory(behaviour):
    """behaviour: (provider, stream) -> action, or provider -> action.

    action: ("error", status) | ("ok", text) | ("length", reasoning)
          | ("stream", text) | ("stream_error", status)
          | ("raise_timeout",) — raises requests.Timeout.
    """
    calls = []

    def _mock_post(url, headers=None, json=None, stream=False, timeout=None, **kwargs):
        provider = _provider_from_url(url)
        calls.append({"provider": provider, "url": url, "json": json or {}, "stream": stream})
        action = behaviour.get((provider, stream), behaviour.get(provider, ("error", 500)))
        if action[0] == "error":
            return _FakeResponse(action[1], {"error": {"message": f"fake {action[1]}"}})
        if action[0] == "raise_timeout":
            raise requests.Timeout("timed out")
        if action[0] == "ok":
            return _FakeResponse(200, _completion_payload(action[1]))
        if action[0] == "length":
            return _FakeResponse(
                200, _completion_payload("", finish_reason="length", reasoning=action[1])
            )
        if action[0] == "stream":
            text = action[1]
            sse = (
                f'data: {{"choices": [{{"delta": {{"content": "{text}"}}}}]}}'.encode(),
                b"data: [DONE]",
            )
            return _FakeResponse(200, lines=list(sse))
        if action[0] == "stream_error":
            return _FakeResponse(action[1], {"error": {"message": f"fake {action[1]}"}})
        raise AssertionError(f"unknown mock action {action!r}")

    _mock_post.calls = calls
    return _mock_post


@contextlib.contextmanager
def _env(**kwargs):
    old = {}
    for key, value in kwargs.items():
        old[key] = os.environ.get(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _keys_env(**overrides):
    env = {
        "DEEPSEEK_API_KEY": "sk-fake-deepseek",
        "GROQ_API_KEY": "gsk-fake-groq",
        "GEMINI_API_KEY": None,
        "GROQ_MODEL": None,
        "GEMINI_MODEL": None,
        "DEEPSEEK_MODEL": None,
        "GROQ_MAX_COMPLETION_TOKENS": None,
        "GROQ_REASONING_EFFORT": None,
        "MODEL_RUNTIME_MODE": "auto",
    }
    env.update(overrides)
    return env


class _MeshPatchedTestCase(unittest.TestCase):
    """Patch mesh usage/cooldown reporting so tests never touch data files."""

    def setUp(self):
        _models._clear_cloud_error()
        self._patchers = [
            patch("app.services.mesh.record_usage"),
            patch("app.services.mesh.report_success"),
            patch("app.services.mesh.report_cooldown"),
        ]
        for p in self._patchers:
            p.start()

    def tearDown(self):
        for p in self._patchers:
            p.stop()


class TestGroqChatParams(_MeshPatchedTestCase):
    def test_groq_sync_call_sends_budget_and_low_reasoning(self):
        """The live bug: chat sent no budget/effort to gpt-oss-20b while
        the probe sent max_tokens=128. Chat must now send both."""
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("ok", "Groq says Paris."),
        })
        with _env(**_keys_env(MODEL_RUNTIME_MODE="cloud")), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ), patch("app.services.retrieval_v2.retrieve_sources", return_value=[]):
            answer = generate_sync(MESSAGES)
        self.assertEqual(answer, "Groq says Paris.")
        groq_calls = [c for c in mock_post.calls if c["provider"] == "groq"]
        self.assertEqual(len(groq_calls), 1)
        self.assertEqual(groq_calls[0]["json"]["model"], "openai/gpt-oss-20b")
        self.assertEqual(groq_calls[0]["json"]["max_completion_tokens"], 2048)
        self.assertEqual(groq_calls[0]["json"]["reasoning_effort"], "low")

    def test_deepseek_calls_get_no_groq_params(self):
        mock_post = _mock_post_factory({"deepseek": ("ok", "Paris")})
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            answer = generate_sync(MESSAGES)
        self.assertEqual(answer, "Paris")
        deepseek_calls = [c for c in mock_post.calls if c["provider"] == "deepseek"]
        self.assertTrue(deepseek_calls)
        for call in deepseek_calls:
            self.assertNotIn("max_completion_tokens", call["json"])
            self.assertNotIn("reasoning_effort", call["json"])

    def test_groq_budget_env_override(self):
        mock_post = _mock_post_factory({"groq": ("ok", "Groq says Paris.")})
        with _env(**_keys_env(
            DEEPSEEK_API_KEY=None, GROQ_MAX_COMPLETION_TOKENS="4096",
        )), patch("app.services.models.requests.post", side_effect=mock_post):
            answer = generate_sync(MESSAGES)
        self.assertEqual(answer, "Groq says Paris.")
        groq_calls = [c for c in mock_post.calls if c["provider"] == "groq"]
        self.assertEqual(groq_calls[0]["json"]["max_completion_tokens"], 4096)

    def test_agent_sync_sends_larger_groq_budget(self):
        """Agent synthesis outputs are long; 2048 would truncate a
        cheat-sheet + quiz, so the agent gets 4096."""
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("ok", "Agent synthesis."),
        })
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            answer = generate_agent_sync(MESSAGES)
        self.assertEqual(answer, "Agent synthesis.")
        groq_calls = [c for c in mock_post.calls if c["provider"] == "groq"]
        self.assertEqual(groq_calls[0]["json"]["max_completion_tokens"], 4096)
        self.assertEqual(groq_calls[0]["json"]["temperature"], 0)


class TestLastModelError(_MeshPatchedTestCase):
    def test_empty_length_completion_is_recorded_not_silent(self):
        """gpt-oss-20b spending its budget on reasoning returns
        finish_reason=length with empty content and reasoning only.
        That must be recorded as a specific failure, not bare ''."""
        mock_post = _mock_post_factory({
            "groq": ("length", "thinking about Paris..."),
        })
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            text = _generate_cloud_sync(MESSAGES, "groq:openai/gpt-oss-20b")
        self.assertEqual(text, "")
        err = last_model_error()
        self.assertEqual(err["provider"], "groq")
        self.assertEqual(err["model"], "openai/gpt-oss-20b")
        self.assertIn("length", err["detail"])
        self.assertFalse(err["retryable"])
        formatted = format_model_error()
        self.assertIn("Groq", formatted)
        self.assertIn("openai/gpt-oss-20b", formatted)
        self.assertIn("length", formatted)

    def test_429_is_recorded_with_status(self):
        mock_post = _mock_post_factory({"groq": ("error", 429)})
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            text = _generate_cloud_sync(MESSAGES, "groq:openai/gpt-oss-20b")
        self.assertEqual(text, "")
        err = last_model_error()
        self.assertEqual(err["status"], 429)
        self.assertIn("rate limited", err["label"])
        self.assertFalse(err["retryable"])
        self.assertIn("rate limited", format_model_error())

    def test_error_cleared_on_success(self):
        mock_post = _mock_post_factory({"groq": ("error", 429)})
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            _generate_cloud_sync(MESSAGES, "groq:openai/gpt-oss-20b")
        self.assertTrue(last_model_error())
        mock_post_ok = _mock_post_factory({"groq": ("ok", "Groq says Paris.")})
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post_ok
        ):
            text = _generate_cloud_sync(MESSAGES, "groq:openai/gpt-oss-20b")
        self.assertEqual(text, "Groq says Paris.")
        self.assertEqual(last_model_error(), {})
        self.assertEqual(format_model_error(), "")

    def test_honest_fallback_names_the_real_error(self):
        """All providers failing must name Groq + the real error, not
        just the generic 'no model is available'."""
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("error", 429),
        })
        env = _keys_env(MODEL_RUNTIME_MODE="cloud")
        with _env(**env), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ), patch("app.services.retrieval_v2.retrieve_sources", return_value=[]):
            answer = generate_sync(MESSAGES)
        self.assertIn("wasn't able to find a strong answer", answer)
        self.assertIn("Groq", answer)
        self.assertIn("rate limited", answer)
        self.assertIn("429", answer)


class TestStreamRetrySkipping(_MeshPatchedTestCase):
    def test_stream_skips_sync_retry_after_groq_429(self):
        """A 429 fails identically on sync retry and only burns quota:
        the stream path must move on instead of calling Groq twice."""
        mock_post = _mock_post_factory({
            ("deepseek", True): ("stream_error", 402),
            ("groq", True): ("stream_error", 429),
        })
        with _env(**_keys_env(MODEL_RUNTIME_MODE="cloud")), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ), patch("app.services.retrieval_v2.retrieve_sources", return_value=[]):
            answer = "".join(generate_stream(MESSAGES))
        groq_calls = [c for c in mock_post.calls if c["provider"] == "groq"]
        self.assertEqual(len(groq_calls), 1)
        self.assertTrue(groq_calls[0]["stream"])
        self.assertIn("wasn't able to find a strong answer", answer)
        self.assertIn("Groq", answer)

    def test_stream_still_retries_sync_after_timeout(self):
        """Transient failures (timeout) DO get the sync retry — only
        definitive failures skip it."""
        mock_post = _mock_post_factory({
            ("deepseek", True): ("stream_error", 402),
            ("groq", True): ("raise_timeout",),
            ("groq", False): ("ok", "Groq sync Paris."),
        })
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            answer = "".join(generate_stream(MESSAGES))
        self.assertEqual(answer, "Groq sync Paris.")
        groq_calls = [c for c in mock_post.calls if c["provider"] == "groq"]
        self.assertEqual(len(groq_calls), 2)


class TestCloudExhausted(_MeshPatchedTestCase):
    def test_generate_sync_cloud_exhausted_never_calls_cloud(self):
        """The orchestrator already walked the chain; re-walking it
        would fire the same failing Groq calls again."""
        mock_post = _mock_post_factory({"groq": ("ok", "Groq says Paris.")})
        with _env(**_keys_env(MODEL_RUNTIME_MODE="cloud")), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ), patch("app.services.retrieval_v2.retrieve_sources", return_value=[]):
            answer = generate_sync(MESSAGES, cloud_exhausted=True)
        self.assertEqual(mock_post.calls, [])
        self.assertIn("wasn't able to find a strong answer", answer)

    def test_orchestrator_passes_cloud_exhausted(self):
        from app.services.orchestrator import orchestrate_sync

        cloud_mock = MagicMock(return_value="")
        single_mock = MagicMock(return_value="single-model fallback")
        patches = [
            patch("app.services.orchestrator.cloud_retry_candidates",
                  return_value=["deepseek-reasoner", "groq:openai/gpt-oss-20b"]),
            patch("app.services.orchestrator.generate_cloud_sync", cloud_mock),
            patch("app.services.orchestrator._single_model_sync", single_mock),
        ]
        for p in patches:
            p.start()
        try:
            answer = orchestrate_sync(
                MESSAGES, "What is the capital of France?", model_hint="credon"
            )
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(answer, "single-model fallback")
        single_mock.assert_called_once()
        self.assertTrue(single_mock.call_args.kwargs.get("cloud_exhausted"))


class TestSubjectlessSynthesisRefusal(unittest.TestCase):
    """A web-only answer must never present a snippet as the answer to
    a question it does not address. "tell me about it" has no specific
    terms, so the old gate passed vacuously and the old candidate
    election matched the generic stem "about" — an IDIS-user snippet
    became the 'answer' to a quiz-PDF question live."""

    def test_tell_me_about_it_refuses_idis_snippet(self):
        answer = _answer_from_sources_improved("tell me about it", [IDIS_SOURCE], "en")
        self.assertEqual(answer, "")

    def test_two_plus_two_refuses_unix_snippet(self):
        answer = _answer_from_sources_improved("What is 2 + 2?", [UNIX_SOURCE], "en")
        self.assertEqual(answer, "")

    def test_irrelevant_source_still_refused(self):
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [IDIS_SOURCE], "en"
        )
        self.assertEqual(answer, "")

    def test_genuine_source_still_synthesised(self):
        """Guard against over-blocking: a source that really covers
        the subject must still produce an answer."""
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [PHOTO_SOURCE], "en"
        )
        self.assertIn("Photosynthesis is the process", answer)
        self.assertIn("put together from web sources only", answer)


class TestDisclaimerNamesModelError(unittest.TestCase):
    def test_thin_synthesis_note_names_the_error(self):
        err = "Groq (openai/gpt-oss-20b) failed: rate limited (HTTP 429)"
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [PHOTO_SOURCE], "en", model_error=err
        )
        self.assertIn("put together from web sources only", answer)
        self.assertIn("Groq", answer)
        self.assertIn("rate limited", answer)
        self.assertNotIn("no model is available right now", answer)

    def test_thick_synthesis_also_carries_the_note(self):
        """A 2-source synthesis used to carry NO model-failure note at
        all, reading as a confident model answer."""
        err = "Groq (openai/gpt-oss-20b) failed: rate limited (HTTP 429)"
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [PHOTO_SOURCE, PHOTO_SOURCE_2],
            "en", model_error=err,
        )
        self.assertIn("Photosynthesis is the process", answer)
        self.assertIn("Groq", answer)

    def test_no_error_keeps_old_wording(self):
        answer = _answer_from_sources_improved(
            "What is photosynthesis?", [PHOTO_SOURCE], "en"
        )
        self.assertIn("put together from web sources only", answer)
        self.assertIn("no model is available right now", answer)


if __name__ == "__main__":
    unittest.main()
