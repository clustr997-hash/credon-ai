"""Round 4.2 (3 Dec 2026, live outage): cloud-sync diagnostics.

Live evidence: the sidebar warns "cloud sync is unavailable" and
/health/providers reports firestore "client_init_failed" and supabase
"failed to resolve host 'db.vywbkohuthpvfxvahwso.supabase.co' …
Name or service not known". Swapnil's phone chats are missing
because both durable stores are down — chats fall back to an on-disk
file Render wipes on every restart/redeploy.

What is pinned here (all offline — no cloud keys, no network):
1. firestore_health() names the REAL init failure instead of the
   bare "client_init_failed": a service-account path that names a
   file which is not on the host, and a bad inline key (the detail
   after the prefix).
2. postgres_health() fails fast on a direct `db.<ref>.supabase.co`
   DSN with the pooler fix and needs_env_change — the region is not
   derivable from the project ref, so code cannot rewrite the URL;
   a human must copy the pooler string from the Supabase dashboard.
3. storage_status() is honest about which backend is down and what
   survives: detail names Firestore + the reason, what_happens says
   the on-disk file is wiped by Render restarts/redeploys.
4. /storage/status (platform.py) carries the knowledge-store health
   in the same payload, so the UI can show the fix in one place.
5. knowledge_store cleans a pasted private key the same way
   chat_store does (surrounding quotes + literal \\n), so the two
   Firestore paths cannot disagree about the same env var.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services.chat_store as cs
import app.services.knowledge_store as ks


_FIREBASE_VARS = (
    "FIREBASE_PROJECT_ID",
    "FIREBASE_CLIENT_EMAIL",
    "FIREBASE_PRIVATE_KEY",
    "FIREBASE_SERVICE_ACCOUNT_PATH",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (*_FIREBASE_VARS, "SUPABASE_DB_URL", "KNOWLEDGE_STORE_BACKEND"):
        monkeypatch.delenv(var, raising=False)
    yield


def _needs_firebase_admin():
    if cs.firebase_admin is None:
        pytest.skip("firebase_admin not installed")


def test_firestore_health_no_credentials():
    _needs_firebase_admin()
    result = cs.firestore_health()
    assert result["configured"] is False
    assert result["ok"] is False
    assert result["error"] == "missing_FIREBASE_credentials"


def test_firestore_health_missing_service_account_file(monkeypatch):
    _needs_firebase_admin()
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_PATH", "/tmp/credon-no-such-sa-42.json")
    result = cs.firestore_health()
    assert result["configured"] is True
    assert result["ok"] is False
    assert "service_account_file_missing" in result["error"]
    assert "/tmp/credon-no-such-sa-42.json" in result["error"]


def test_firestore_health_bad_inline_key_names_the_reason(monkeypatch):
    _needs_firebase_admin()
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "credonai")
    monkeypatch.setenv("FIREBASE_CLIENT_EMAIL", "x@credonai.iam.gserviceaccount.com")
    monkeypatch.setenv("FIREBASE_PRIVATE_KEY", "not-a-real-private-key")
    result = cs.firestore_health()
    assert result["configured"] is True
    assert result["ok"] is False
    # Not the old opaque string: the prefix stays (so /status keeps
    # mapping it) but a real reason must follow it.
    assert result["error"].startswith("client_init_failed:")
    assert len(result["error"]) > len("client_init_failed: ")


def test_postgres_health_missing_dsn():
    result = ks.postgres_health()
    assert result["configured"] is False
    assert result["ok"] is False
    assert result["error"] == "missing_SUPABASE_DB_URL"


def test_postgres_health_direct_host_fails_fast_with_pooler_fix(monkeypatch):
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:secret@db.vywbkohuthpvfxvahwso.supabase.co:5432/postgres",
    )
    result = ks.postgres_health()
    assert result["configured"] is True
    assert result["ok"] is False
    assert "db.vywbkohuthpvfxvahwso.supabase.co" in result["error"]
    assert "IPv6-only" in result["error"]
    # The fix names the pooler host format and the alternative; the
    # flag tells the UI this needs a human env change, not code.
    assert "pooler.supabase.com" in result["fix"]
    assert "postgres.<project-ref>" in result["fix"]
    assert "KNOWLEDGE_STORE_BACKEND=firestore" in result["fix"]
    assert result["needs_env_change"] is True


def test_postgres_health_direct_host_detection_variants():
    assert ks._is_direct_supabase_host("db.abcdefghijklm.supabase.co") is True
    assert ks._is_direct_supabase_host("aws-0-ap-south-1.pooler.supabase.com") is False
    assert ks._is_direct_supabase_host("localhost") is False
    assert ks._supabase_dsn_host("postgresql://u:p@db.abc.supabase.co:5432/db") == "db.abc.supabase.co"
    assert ks._supabase_dsn_host("not a url at all") == ""


def test_storage_status_names_firestore_and_the_consequence():
    _needs_firebase_admin()
    status = cs.storage_status()
    assert status["backend"] == "local_file"
    assert status["durable"] is False
    assert "Firestore is down" in status["detail"]
    assert "missing_FIREBASE_credentials" in status["detail"]
    assert "Render wipes" in status["what_happens"]
    assert "will not appear on your other devices" in status["what_happens"]


def test_platform_storage_status_carries_knowledge_health():
    _needs_firebase_admin()
    from app.routes.platform import storage_status as endpoint

    status = endpoint()
    assert status["backend"] == "local_file"
    assert status["durable"] is False
    assert "knowledge" in status
    assert status["knowledge"]["ok"] is False
    assert status["knowledge"]["error"] == "missing_SUPABASE_DB_URL"


def test_private_key_cleaning_is_shared():
    # One cleaning rule for both Firestore paths: a quoted key with
    # literal \n sequences (the usual Render paste) must work.
    assert ks._clean_private_key is cs._clean_private_key
    assert cs._clean_private_key('"-----BEGIN PRIVATE KEY-----\\nabc\\n-----END PRIVATE KEY-----"') == (
        "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"
    )
    assert cs._clean_private_key("plain-key") == "plain-key"
