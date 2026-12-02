"""Free-tier model fallback chain — DeepSeek 402 -> Groq -> Gemini.

Live facts (1 Dec 2026): DeepSeek returns 402 Insufficient Balance
(key valid, balance exhausted); the Groq key on Render returns 401;
Gemini has no key. When the primary fails, Credon must try a free-tier
provider (Groq openai/gpt-oss-20b, then Gemini gemini-2.5-flash) BEFORE
falling through to Ollama / Brain / web synthesis.

All offline: HTTP is mocked; no cloud keys used. Run with pytest from
backend/ (needs fastapi for the health-check tests) or unittest for
the models-only tests.
"""
from __future__ import annotations

import contextlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services as _services_pkg
import types as _types

# retrieval_v2 needs trafilatura/DDGS, which are not installed in every
# local python. Stub it in sys.modules so the lazy
# `from .retrieval_v2 import retrieve_sources` inside the fallbacks
# resolves to this stub (returning no results) instead of hitting the
# network.
_retrieval_stub = _types.ModuleType("app.services.retrieval_v2")
_retrieval_stub.retrieve_sources = lambda *args, **kwargs: []
_retrieval_stub.search_images = lambda *args, **kwargs: []
sys.modules.setdefault("app.services.retrieval_v2", _retrieval_stub)
_services_pkg.retrieval_v2 = _retrieval_stub

from app.services.models import (
    _cloud_retry_candidates,
    _groq_default_model,
    _gemini_default_model,
    generate_agent_sync,
    generate_stream,
    generate_sync,
)

try:
    import app.main as _app_main
except Exception:
    _app_main = None

MESSAGES = [{"role": "user", "content": "What is the capital of France?"}]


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


def _completion_payload(text):
    return {"choices": [{"message": {"content": text}}]}


def _provider_from_url(url):
    if "deepseek" in url:
        return "deepseek"
    if "groq" in url:
        return "groq"
    if "generativelanguage" in url:
        return "gemini"
    return "unknown"


def _mock_post_factory(behaviour):
    """behaviour: provider -> ("error", status) | ("ok", text) | ("stream", text)."""
    calls = []

    def _mock_post(url, headers=None, json=None, stream=False, timeout=None, **kwargs):
        provider = _provider_from_url(url)
        calls.append({"provider": provider, "url": url, "json": json or {}, "stream": stream})
        action = behaviour.get(provider, ("error", 500))
        if action[0] == "error":
            return _FakeResponse(action[1], {"error": {"message": f"fake {action[1]}"}})
        if action[0] == "stream":
            text = action[1]
            sse = (
                f'data: {{"choices": [{{"delta": {{"content": "{text}"}}}}]}}'.encode(),
                b"data: [DONE]",
            )
            return _FakeResponse(200, lines=list(sse))
        return _FakeResponse(200, _completion_payload(action[1]))

    _mock_post.calls = calls
    return _mock_post


@contextlib.contextmanager
def _env(**kwargs):
    """Set env vars (None value removes the var), restoring afterwards."""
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
        "GEMINI_API_KEY": "fake-gemini-key",
        "GROQ_MODEL": None,
        "GEMINI_MODEL": None,
        "DEEPSEEK_MODEL": None,
        "MODEL_RUNTIME_MODE": "auto",
    }
    env.update(overrides)
    return env


class _MeshPatchedTestCase(unittest.TestCase):
    """Patch mesh usage/cooldown reporting so tests never touch data files."""

    def setUp(self):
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


class TestFallbackChainOrder(_MeshPatchedTestCase):
    def test_chain_is_deepseek_groq_gemini(self):
        with _env(**_keys_env()):
            self.assertEqual(
                _cloud_retry_candidates("credon"),
                ["deepseek-reasoner", "groq:openai/gpt-oss-20b", "gem:gemini-2.5-flash"],
            )

    def test_agent_chain_keeps_fast_deepseek_model_first(self):
        with _env(**_keys_env()):
            self.assertEqual(
                _cloud_retry_candidates("deepseek-chat"),
                ["deepseek-chat", "groq:openai/gpt-oss-20b", "gem:gemini-2.5-flash"],
            )

    def test_chain_skips_providers_without_keys(self):
        with _env(**_keys_env(GROQ_API_KEY=None, GEMINI_API_KEY=None)):
            self.assertEqual(_cloud_retry_candidates("credon"), ["deepseek-reasoner"])
        with _env(**_keys_env(DEEPSEEK_API_KEY=None, GEMINI_API_KEY=None)):
            self.assertEqual(_cloud_retry_candidates("credon"), ["groq:openai/gpt-oss-20b"])

    def test_chain_empty_when_no_keys(self):
        with _env(**_keys_env(DEEPSEEK_API_KEY=None, GROQ_API_KEY=None, GEMINI_API_KEY=None)):
            self.assertEqual(_cloud_retry_candidates("credon"), [])

    def test_groq_default_model_is_free_tier_gpt_oss(self):
        with _env(**_keys_env(GROQ_MODEL=None)):
            self.assertEqual(_groq_default_model(), "groq:openai/gpt-oss-20b")
            self.assertNotIn("llama", _groq_default_model())

    def test_groq_model_env_override_still_works(self):
        with _env(**_keys_env(GROQ_MODEL="openai/gpt-oss-120b")):
            self.assertEqual(_groq_default_model(), "groq:openai/gpt-oss-120b")

    def test_gemini_default_model(self):
        with _env(**_keys_env(GEMINI_MODEL=None)):
            self.assertEqual(_gemini_default_model(), "gem:gemini-2.5-flash")


class TestGenerateSyncFallback(_MeshPatchedTestCase):
    def test_deepseek_402_falls_through_to_groq(self):
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("ok", "Groq says Paris."),
        })
        with _env(**_keys_env()), patch("app.services.models.requests.post", side_effect=mock_post):
            answer = generate_sync(MESSAGES)
        self.assertEqual(answer, "Groq says Paris.")
        tried = [c["provider"] for c in mock_post.calls]
        self.assertEqual(tried[0], "deepseek")
        self.assertIn("groq", tried)
        # Groq was tried exactly once for the sync path (no same-provider retry).
        self.assertEqual(tried.count("groq"), 1)

    def test_deepseek_402_and_groq_401_fall_through_to_gemini(self):
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("error", 401),
            "gemini": ("ok", "Gemini says Paris."),
        })
        with _env(**_keys_env()), patch("app.services.models.requests.post", side_effect=mock_post):
            answer = generate_sync(MESSAGES)
        self.assertEqual(answer, "Gemini says Paris.")
        tried = [c["provider"] for c in mock_post.calls]
        self.assertEqual(tried, ["deepseek", "groq", "gemini"])

    def test_all_providers_fail_gives_honest_fallback_not_crash(self):
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("error", 401),
            "gemini": ("error", 429),
        })
        env = _keys_env(MODEL_RUNTIME_MODE="cloud")  # skip Ollama entirely
        with (
            _env(**env),
            patch("app.services.models.requests.post", side_effect=mock_post),
            # The Brain fallback does a LIVE web retrieval when the models
            # fail, and synthesises a real answer when it finds sources —
            # so whether DDG answers must not change this test's outcome.
            # Pin retrieval to "no sources" here. (The retrieval stub at
            # the top of this file only installs via setdefault, so it is
            # a no-op once another test file has imported the real
            # retrieval_v2 first — that is why this test was flaky in
            # full-suite runs and green alone.)
            patch("app.services.retrieval_v2.retrieve_sources", return_value=[]),
        ):
            answer = generate_sync(MESSAGES)
        self.assertIn("wasn't able to find a strong answer", answer)
        self.assertNotIn("Groq says", answer)

    def test_groq_serves_when_deepseek_key_missing_entirely(self):
        mock_post = _mock_post_factory({"groq": ("ok", "Groq says Paris.")})
        with _env(**_keys_env(DEEPSEEK_API_KEY=None)), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            answer = generate_sync(MESSAGES)
        self.assertEqual(answer, "Groq says Paris.")


class TestGenerateStreamFallback(_MeshPatchedTestCase):
    def test_stream_falls_through_to_groq(self):
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("stream", "Groq streamed Paris."),
        })
        with _env(**_keys_env()), patch("app.services.models.requests.post", side_effect=mock_post):
            answer = "".join(generate_stream(MESSAGES))
        self.assertEqual(answer, "Groq streamed Paris.")


class TestGenerateAgentFallback(_MeshPatchedTestCase):
    def test_agent_deepseek_402_falls_through_to_groq(self):
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("ok", "Groq agent synthesis."),
        })
        with _env(**_keys_env()), patch("app.services.models.requests.post", side_effect=mock_post):
            answer = generate_agent_sync(MESSAGES)
        self.assertEqual(answer, "Groq agent synthesis.")
        tried = [c["provider"] for c in mock_post.calls]
        self.assertEqual(tried[0], "deepseek")
        self.assertIn("groq", tried)

    def test_agent_all_fail_returns_empty(self):
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("error", 401),
            "gemini": ("error", 402),
        })
        with _env(**_keys_env()), patch("app.services.models.requests.post", side_effect=mock_post):
            answer = generate_agent_sync(MESSAGES)
        self.assertEqual(answer, "")


@unittest.skipUnless(_app_main is not None, "app.main not importable (needs fastapi)")
class TestHealthCheckProbes(unittest.TestCase):
    def _fake_get(self, status=200):
        return _FakeResponse(status, {"data": [{"id": "model"}]})

    def test_groq_probe_ok_on_real_completion(self):
        mock_post = _mock_post_factory({"groq": ("ok", "OK")})
        with _env(**_keys_env(GROQ_MODEL=None)), patch(
            "app.main.requests.get", return_value=self._fake_get(200)
        ), patch("app.main.requests.post", side_effect=mock_post):
            result = _app_main._provider_check_groq()
        self.assertTrue(result["ok"])
        self.assertEqual(result["error"], "")
        self.assertEqual(result["models_http_status"], 200)
        groq_calls = [c for c in mock_post.calls if c["provider"] == "groq"]
        self.assertEqual(len(groq_calls), 1)
        self.assertEqual(groq_calls[0]["json"]["model"], "openai/gpt-oss-20b")
        # 128, not 5: gpt-oss-20b reasons first, so a 5-token probe budget
        # returns empty visible text on the live model.
        self.assertEqual(groq_calls[0]["json"]["max_tokens"], 128)

    def test_groq_probe_401_reports_auth_failed(self):
        mock_post = _mock_post_factory({"groq": ("error", 401)})
        with _env(**_keys_env(GROQ_API_KEY="gsk-fake-groq-key", GROQ_MODEL=None)), patch(
            "app.main.requests.get", return_value=self._fake_get(200)
        ), patch("app.main.requests.post", side_effect=mock_post):
            result = _app_main._provider_check_groq()
        self.assertFalse(result["ok"])
        self.assertIn("auth failed", result["error"])
        self.assertEqual(result["http_status"], 401)
        self.assertNotIn("gsk-fake-groq-key", result["error"])

    def test_gemini_probe_ok_on_real_completion(self):
        mock_post = _mock_post_factory({"gemini": ("ok", "OK")})
        with _env(**_keys_env(GEMINI_MODEL=None)), patch(
            "app.main.requests.get", return_value=self._fake_get(200)
        ), patch("app.main.requests.post", side_effect=mock_post):
            result = _app_main._provider_check_gemini()
        self.assertTrue(result["ok"])
        gemini_calls = [c for c in mock_post.calls if c["provider"] == "gemini"]
        self.assertEqual(gemini_calls[0]["json"]["model"], "gemini-2.5-flash")

    def test_gemini_probe_402_reports_insufficient_balance(self):
        mock_post = _mock_post_factory({"gemini": ("error", 402)})
        with _env(**_keys_env()), patch(
            "app.main.requests.get", return_value=self._fake_get(200)
        ), patch("app.main.requests.post", side_effect=mock_post):
            result = _app_main._provider_check_gemini()
        self.assertFalse(result["ok"])
        self.assertIn("insufficient balance", result["error"])
        self.assertEqual(result["http_status"], 402)

    def test_deepseek_probe_still_reports_402(self):
        mock_post = _mock_post_factory({"deepseek": ("error", 402)})
        with _env(**_keys_env()), patch(
            "app.main.requests.get", return_value=self._fake_get(200)
        ), patch("app.main.requests.post", side_effect=mock_post):
            result = _app_main._provider_check_deepseek()
        self.assertFalse(result["ok"])
        self.assertIn("insufficient balance", result["error"])
        self.assertEqual(result["http_status"], 402)

    def test_probe_missing_key_reports_not_configured(self):
        with _env(**_keys_env(GEMINI_API_KEY=None)):
            result = _app_main._provider_check_gemini()
        self.assertFalse(result["configured"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "missing_api_key")


class TestAgentTemperature(_MeshPatchedTestCase):
    """Agent calls run at temperature=0 so a re-run regenerates the same
    plan/code — the run_code approval binds to the exact code text, so
    sampling variance alone used to make an approved run un-runnable
    (new code → new approval card, forever). Chat calls keep provider
    defaults (no temperature sent)."""

    def test_agent_calls_send_temperature_zero(self):
        mock_post = _mock_post_factory({
            "deepseek": ("error", 402),
            "groq": ("ok", "print(1)"),
        })
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            text = generate_agent_sync(MESSAGES)
        self.assertEqual(text, "print(1)")
        self.assertTrue(mock_post.calls)
        for call in mock_post.calls:
            self.assertEqual(call["json"].get("temperature"), 0)

    def test_chat_calls_omit_temperature(self):
        mock_post = _mock_post_factory({"deepseek": ("ok", "Paris")})
        with _env(**_keys_env()), patch(
            "app.services.models.requests.post", side_effect=mock_post
        ):
            text = generate_sync(MESSAGES)
        self.assertEqual(text, "Paris")
        self.assertTrue(mock_post.calls)
        for call in mock_post.calls:
            self.assertNotIn("temperature", call["json"])


if __name__ == "__main__":
    unittest.main()
