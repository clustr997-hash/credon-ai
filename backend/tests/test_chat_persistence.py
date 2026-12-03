"""Round-4 phone fixes (3 Dec 2026): chat persistence, profile and
scheduled jobs.

Swapnil reported, signed in on the live site: chats delete/disappear,
previous chats don't show, profile name doesn't show, scheduled tasks
don't work — "the Credon engine isn't running properly for messages."

Root causes pinned here:
1. ``chat_store._firebase_client`` RAISED (instead of returning None)
   when Firebase credentials were present but invalid: ``Certificate``
   raises ValueError, which was swallowed, and the following
   ``firestore.client()`` then raised ``ValueError: The default
   Firebase app does not exist``. Every caller invoked it outside any
   try/except, so ``GET /chats/{user}`` 500'd (empty sidebar) and
   ``save_message`` raised inside the chat endpoints (sends failed),
   while the local-file fallback that would have worked was never
   reached.
2. ``list_sessions`` / ``get_transcript`` read exactly ONE store, so
   chats saved to the local file while Firestore was down were
   invisible once Firestore recovered (and vice versa).
3. Scheduled jobs ran ONLY from ``GET /health``; daily rescheduling
   used ``due.replace(day=due.day + 1)`` (wrong on days 28-31: run_at
   reset to *now*, so the job re-ran on every health check) and weekly
   jobs were never rescheduled at all (re-ran on every health check
   forever). Failed runs were marked "done" with an empty result.
4. The profile name lived only in the browser's localStorage, so it
   never showed on another device and vanished when storage cleared.
5. Guest chats (``guest-<uuid>``) became unreachable after sign-in,
   when the app switches to the Firebase uid.

All offline: Firestore is faked in-process; no cloud keys used.
"""
from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services.chat_store as cs


# ── minimal in-memory Firestore fake ──────────────────────────────

def _new_coll() -> dict:
    return {"docs": {}, "subs": {}}


class _FakeDoc:
    def __init__(self, coll_store: dict, doc_id: str):
        self._coll = coll_store
        self.id = doc_id

    @property
    def exists(self) -> bool:
        return self.id in self._coll["docs"]

    def get(self) -> "_FakeDoc":
        return self

    def to_dict(self) -> dict:
        return copy.deepcopy(self._coll["docs"].get(self.id, {}))

    def set(self, data: dict, merge: bool = False) -> None:
        if merge:
            self._coll["docs"].setdefault(self.id, {}).update(copy.deepcopy(data))
        else:
            self._coll["docs"][self.id] = copy.deepcopy(data)

    def delete(self) -> None:
        self._coll["docs"].pop(self.id, None)
        self._coll["subs"].pop(self.id, None)

    @property
    def reference(self) -> "_FakeDoc":
        return self

    def collection(self, name: str) -> "_FakeCollection":
        subs = self._coll["subs"].setdefault(self.id, {})
        return _FakeCollection(subs.setdefault(name, _new_coll()))


class _FakeCollection:
    def __init__(self, store: dict, limit: int | None = None, order_field: str | None = None):
        self._store = store
        self._limit = limit
        self._order_field = order_field

    def document(self, doc_id: str | None = None) -> _FakeDoc:
        if doc_id is None:
            doc_id = uuid.uuid4().hex[:12]
        return _FakeDoc(self._store, doc_id)

    def stream(self) -> list[_FakeDoc]:
        docs = [_FakeDoc(self._store, doc_id) for doc_id in list(self._store["docs"])]
        if self._order_field:
            docs.sort(key=lambda d: str(d.to_dict().get(self._order_field, "")))
        if self._limit is not None:
            docs = docs[: self._limit]
        return docs

    def limit(self, n: int) -> "_FakeCollection":
        return _FakeCollection(self._store, limit=n, order_field=self._order_field)

    def order_by(self, field: str) -> "_FakeCollection":
        return _FakeCollection(self._store, limit=self._limit, order_field=field)

    def where(self, *args, **kwargs) -> "_FakeCollection":
        return self


class _FakeClient:
    def __init__(self) -> None:
        self._root: dict = {}

    def collection(self, name: str) -> _FakeCollection:
        return _FakeCollection(self._root.setdefault(name, _new_coll()))


class _FailingClient:
    """Firestore client that raises on every use (outage mid-request)."""

    def collection(self, *args, **kwargs):
        raise RuntimeError("firestore down")


# ── shared fixture: isolate the local file + in-memory stores ─────

class _IsolatedStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._saved_file = cs._LOCAL_STORE_FILE
        self._saved_store = copy.deepcopy(cs._LOCAL_STORE)
        self._saved_meta = copy.deepcopy(cs._SESSION_META)
        self._saved_profiles = copy.deepcopy(cs._USER_PROFILES)
        self._saved_warned = cs._FIRESTORE_WARNED
        cs._LOCAL_STORE_FILE = Path(self._tmp.name) / "chat_store.json"
        cs._LOCAL_STORE.clear()
        cs._SESSION_META.clear()
        cs._USER_PROFILES.clear()
        cs._FIRESTORE_WARNED = False

    def tearDown(self) -> None:
        cs._LOCAL_STORE_FILE = self._saved_file
        cs._LOCAL_STORE.clear()
        cs._LOCAL_STORE.update(self._saved_store)
        cs._SESSION_META.clear()
        cs._SESSION_META.update(self._saved_meta)
        cs._USER_PROFILES.clear()
        cs._USER_PROFILES.update(self._saved_profiles)
        cs._FIRESTORE_WARNED = self._saved_warned
        self._tmp.cleanup()


def _seed_firestore_session(client: _FakeClient, user_id: str, session_id: str, text: str) -> None:
    session_ref = client.collection("users").document(user_id).collection("sessions").document(session_id)
    session_ref.set({"last_updated": "2026-12-03T10:00:00+00:00", "preview": text[:120]}, merge=True)
    session_ref.collection("messages").document("m1").set(
        {"role": "user", "text": text, "created_at": "2026-12-03T10:00:00+00:00"}
    )


class TestFirebaseClientNeverRaises(_IsolatedStoreTest):
    def test_invalid_private_key_returns_none_instead_of_raising(self) -> None:
        """The exact round-4 failure: bad creds used to raise ValueError
        out of _firebase_client and 500 every chats endpoint."""
        env = {
            "FIREBASE_PROJECT_ID": "credonai",
            "FIREBASE_CLIENT_EMAIL": "x@credonai.iam.gserviceaccount.com",
            "FIREBASE_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nNOT-A-REAL-KEY\n-----END PRIVATE KEY-----\n",
        }
        with patch.dict(os.environ, env):
            os.environ.pop("FIREBASE_SERVICE_ACCOUNT_PATH", None)
            self.assertIsNone(cs._firebase_client())

    def test_missing_credentials_returns_none(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(cs._firebase_client())

    def test_clean_private_key_unquotes_and_unescapes(self) -> None:
        key = cs._clean_private_key('"-----BEGIN PRIVATE KEY-----\\nabc\\n-----END PRIVATE KEY-----"')
        self.assertTrue(key.startswith("-----BEGIN PRIVATE KEY-----\n"))
        self.assertNotIn('"', key)


class TestChatStoreFallbackAndMerge(_IsolatedStoreTest):
    def test_save_and_list_fall_back_to_local_when_no_firestore(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s1", "user", "hello there")
            cs.save_message("u1", "s1", "assistant", "hi back")
            sessions = cs.list_sessions("u1")
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["preview"], "hello there")
            self.assertEqual(sessions[0]["message_count"], 2)
            transcript = cs.get_transcript("u1", "s1")
            self.assertEqual([m["text"] for m in transcript], ["hello there", "hi back"])

    def test_firestore_op_failure_falls_back_to_local(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=_FailingClient()):
            cs.save_message("u1", "s1", "user", "still saved")
            self.assertEqual(len(cs.list_sessions("u1")), 1)
            self.assertEqual(cs.get_transcript("u1", "s1")[0]["text"], "still saved")

    def test_list_merges_firestore_and_local_sessions(self) -> None:
        fake = _FakeClient()
        _seed_firestore_session(fake, "u1", "s-cloud", "cloud chat")
        with patch.object(cs, "_firebase_client", return_value=fake):
            cs.save_message("u1", "s-local", "user", "local chat")
            # s-local went to Firestore too while it was up; now force
            # a local-only session by switching the client off.
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s-offline", "user", "saved during outage")
        with patch.object(cs, "_firebase_client", return_value=fake):
            ids = {s["session_id"] for s in cs.list_sessions("u1")}
            self.assertEqual(ids, {"s-cloud", "s-local", "s-offline"})

    def test_transcript_merges_both_stores_without_duplicates(self) -> None:
        fake = _FakeClient()
        _seed_firestore_session(fake, "u1", "s1", "same question")
        with patch.object(cs, "_firebase_client", return_value=None):
            # Same message saved locally during an outage (same
            # role/text/created_at as the Firestore copy).
            with patch.object(cs, "_now_iso", return_value="2026-12-03T10:00:00+00:00"):
                cs.save_message("u1", "s1", "user", "same question")
            cs.save_message("u1", "s1", "assistant", "local-only answer")
        with patch.object(cs, "_firebase_client", return_value=fake):
            texts = [m["text"] for m in cs.get_transcript("u1", "s1")]
            self.assertEqual(texts.count("same question"), 1)
            self.assertIn("local-only answer", texts)

    def test_delete_removes_from_both_stores(self) -> None:
        fake = _FakeClient()
        _seed_firestore_session(fake, "u1", "s1", "to delete")
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s1", "user", "to delete")
        with patch.object(cs, "_firebase_client", return_value=fake):
            cs.delete_session("u1", "s1")
            self.assertEqual(cs.list_sessions("u1"), [])
        with patch.object(cs, "_firebase_client", return_value=None):
            self.assertEqual(cs.list_sessions("u1"), [])

    def test_rename_updates_both_stores(self) -> None:
        fake = _FakeClient()
        _seed_firestore_session(fake, "u1", "s1", "old name")
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s1", "user", "old name")
        with patch.object(cs, "_firebase_client", return_value=fake):
            cs.rename_session("u1", "s1", "new name")
            previews = {s["session_id"]: s["preview"] for s in cs.list_sessions("u1")}
            self.assertEqual(previews.get("s1"), "new name")

    def test_storage_status_is_honest_about_durability(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            status = cs.storage_status()
            self.assertEqual(status["backend"], "local_file")
            self.assertFalse(status["durable"])


class TestUserProfile(_IsolatedStoreTest):
    def test_save_and_get_roundtrip_without_firestore(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            saved = cs.save_user_profile("u1", {"name": "Swapnil", "role": "student"})
            self.assertEqual(saved["name"], "Swapnil")
            self.assertEqual(cs.get_user_profile("u1")["name"], "Swapnil")
            self.assertEqual(cs.get_user_profile("nobody")["name"], "")

    def test_firestore_profile_wins_over_local_cache(self) -> None:
        fake = _FakeClient()
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_user_profile("u1", {"name": "Local Name"})
        with patch.object(cs, "_firebase_client", return_value=fake):
            cs.save_user_profile("u1", {"name": "Cloud Name"})
            self.assertEqual(cs.get_user_profile("u1")["name"], "Cloud Name")
        with patch.object(cs, "_firebase_client", return_value=None):
            # Outage: the local cache still answers.
            self.assertEqual(cs.get_user_profile("u1")["name"], "Cloud Name")

    def test_profile_fields_are_trimmed_and_capped(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            saved = cs.save_user_profile("u1", {"name": "  Swapnil  ", "notes": "x" * 500, "evil": "drop"})
            self.assertEqual(saved["name"], "Swapnil")
            self.assertEqual(len(saved["notes"]), 240)
            self.assertNotIn("evil", saved)


class TestMigrateSessions(_IsolatedStoreTest):
    def test_local_guest_chats_move_to_signed_in_id(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("guest-abc", "s1", "user", "guest question")
            cs.save_message("guest-abc", "s1", "assistant", "guest answer")
            result = cs.migrate_sessions("guest-abc", "uid-1")
            self.assertEqual(result["sessions_moved"], 1)
            self.assertEqual(result["messages_moved"], 2)
            self.assertEqual(cs.list_sessions("guest-abc"), [])
            self.assertEqual(len(cs.list_sessions("uid-1")), 1)
            self.assertEqual(len(cs.get_transcript("uid-1", "s1")), 2)

    def test_migrate_is_idempotent_and_noop_for_same_id(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            self.assertEqual(cs.migrate_sessions("uid-1", "uid-1")["sessions_moved"], 0)
            cs.save_message("guest-abc", "s1", "user", "q")
            cs.migrate_sessions("guest-abc", "uid-1")
            again = cs.migrate_sessions("guest-abc", "uid-1")
            self.assertEqual(again["sessions_moved"], 0)

    def test_firestore_guest_chats_move_too(self) -> None:
        fake = _FakeClient()
        _seed_firestore_session(fake, "guest-abc", "s1", "guest question")
        with patch.object(cs, "_firebase_client", return_value=fake):
            result = cs.migrate_sessions("guest-abc", "uid-1")
            self.assertEqual(result["sessions_moved"], 1)
            self.assertTrue(result["firestore"])
            self.assertEqual(len(cs.list_sessions("guest-abc")), 0)
            self.assertEqual(len(cs.list_sessions("uid-1")), 1)


# ── scheduled jobs ────────────────────────────────────────────────

import app.routes.platform as platform
from app.routes.platform import JobCreate


class _IsolatedJobsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._saved_jobs_file = platform._JOBS_FILE
        platform._JOBS_FILE = Path(self._tmp.name) / "scheduled_jobs.json"
        self._client_patch = patch.object(platform, "get_firestore_client", return_value=None)
        self._client_patch.start()
        self._push_patch = patch.object(platform, "_push", return_value={"ok": False})
        self._push_patch.start()
        self._run_patch = patch("app.routes.agent.run_job_sync", return_value="did the thing")
        self._mock_run = self._run_patch.start()

    def tearDown(self) -> None:
        self._run_patch.stop()
        self._push_patch.stop()
        self._client_patch.stop()
        platform._JOBS_FILE = self._saved_jobs_file
        self._tmp.cleanup()

    def _create(self, run_at: str, repeat: str = "once") -> dict:
        return platform.create_job(JobCreate(user_id="u1", goal="remind me", run_at=run_at, repeat=repeat))


class TestScheduledJobs(_IsolatedJobsTest):
    def test_create_list_delete_roundtrip(self) -> None:
        job = self._create("2030-01-01T10:00:00+00:00")
        self.assertEqual(len(platform.list_jobs("u1")["jobs"]), 1)
        self.assertEqual(platform.delete_job(job["id"]), {"ok": True})
        self.assertEqual(platform.list_jobs("u1")["jobs"], [])
        with self.assertRaises(Exception):
            platform.delete_job("nope-not-there")

    def test_due_once_job_runs_and_marks_done(self) -> None:
        self._create("2020-01-01T10:00:00+00:00")
        self.assertEqual(platform.run_due_jobs(), 1)
        job = platform.list_jobs("u1")["jobs"][0]
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result_preview"], "did the thing")
        self.assertEqual(platform.run_due_jobs(), 0)  # never runs twice

    def test_future_job_does_not_run(self) -> None:
        self._create("2999-01-01T10:00:00+00:00")
        self.assertEqual(platform.run_due_jobs(), 0)
        self.assertEqual(platform.list_jobs("u1")["jobs"][0]["status"], "pending")

    def test_empty_result_is_error_not_done(self) -> None:
        self._mock_run.return_value = ""
        self._create("2020-01-01T10:00:00+00:00")
        platform.run_due_jobs()
        job = platform.list_jobs("u1")["jobs"][0]
        self.assertEqual(job["status"], "error")
        self.assertIn("empty result", job["last_error"])

    def test_failed_run_text_is_error_not_done(self) -> None:
        self._mock_run.return_value = "Job failed: boom"
        self._create("2020-01-01T10:00:00+00:00")
        platform.run_due_jobs()
        job = platform.list_jobs("u1")["jobs"][0]
        self.assertEqual(job["status"], "error")

    def test_daily_reschedules_a_past_due_job_to_the_future(self) -> None:
        """A past-due daily job runs once and lands on a future day —
        never reset to *now* (the old replace(day=day+1) did exactly
        that for days 28-31, so the job re-ran on every health check)."""
        two_days_ago = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        self._create(two_days_ago, repeat="daily")
        platform.run_due_jobs()
        job = platform.list_jobs("u1")["jobs"][0]
        self.assertEqual(job["status"], "pending")
        next_run = datetime.fromisoformat(job["run_at"])
        self.assertGreater(next_run, datetime.now(timezone.utc))
        self.assertEqual(platform.run_due_jobs(), 0)

    def test_weekly_reschedules_plus_seven_days(self) -> None:
        """Weekly jobs previously never advanced: they re-ran on every
        health check forever."""
        self._create("2026-12-03T10:00:00+00:00", repeat="weekly")
        platform.run_due_jobs()
        job = platform.list_jobs("u1")["jobs"][0]
        self.assertEqual(job["status"], "pending")
        self.assertEqual(job["run_at"], "2026-12-10T10:00:00+00:00")

    def test_overdue_repeating_job_does_not_refire_immediately(self) -> None:
        five_days_ago = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        self._create(five_days_ago, repeat="daily")
        platform.run_due_jobs()
        job = platform.list_jobs("u1")["jobs"][0]
        next_run = datetime.fromisoformat(job["run_at"])
        self.assertGreater(next_run, datetime.now(timezone.utc))
        self.assertEqual(platform.run_due_jobs(), 0)

    def test_bad_run_at_is_error(self) -> None:
        # Worker 15 (final sweep): a job with an unparseable run_at is
        # rejected at creation now — creating it with 200 and only
        # failing on the next tick told the user it was scheduled when
        # it could never run. run_due_jobs still marks a corrupt row
        # that got in anyway as "error" instead of leaving it pending.
        with self.assertRaises(Exception):
            self._create("not-a-date")
        corrupt = {
            "id": "bad-date-row",
            "user_id": "u1",
            "goal": "remind me",
            "run_at": "not-a-date",
            "repeat": "once",
            "status": "pending",
            "created_at": "2026-12-03T00:00:00+00:00",
            "last_run": "",
        }
        platform._job_put(corrupt)
        platform.run_due_jobs()
        self.assertEqual(platform.list_jobs("u1")["jobs"][0]["status"], "error")

    def test_running_job_is_not_double_run(self) -> None:
        job = self._create("2020-01-01T10:00:00+00:00")
        job["status"] = "running"
        job["started_at"] = datetime.now(timezone.utc).isoformat()
        platform._job_put(job)
        self.assertEqual(platform.run_due_jobs(), 0)
        self._mock_run.assert_not_called()

    def test_stale_running_job_resets_to_pending(self) -> None:
        job = self._create("2020-01-01T10:00:00+00:00")
        job["status"] = "running"
        job["started_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        platform._job_put(job)
        platform.run_due_jobs()
        self.assertEqual(platform.list_jobs("u1")["jobs"][0]["status"], "pending")

    def test_next_run_unit_cases(self) -> None:
        self.assertIsNone(platform._next_run(datetime(2026, 12, 3, tzinfo=timezone.utc), "once"))
        # Month-end rollover: the old replace(day=day+1) crashed here
        # (and reset to *now* for days 28-31). These dues are in the
        # future, so the next run is exactly one step on.
        self.assertEqual(
            platform._next_run(datetime(2026, 12, 31, 10, tzinfo=timezone.utc), "daily"),
            datetime(2027, 1, 1, 10, tzinfo=timezone.utc),
        )
        self.assertEqual(
            platform._next_run(datetime(2027, 2, 28, 10, tzinfo=timezone.utc), "daily"),
            datetime(2027, 3, 1, 10, tzinfo=timezone.utc),
        )
        self.assertEqual(
            platform._next_run(datetime(2026, 12, 3, 10, tzinfo=timezone.utc), "weekly"),
            datetime(2026, 12, 10, 10, tzinfo=timezone.utc),
        )


class TestJobsFirestoreStore(_IsolatedJobsTest):
    def test_jobs_use_firestore_when_available(self) -> None:
        fake = _FakeClient()
        with patch.object(platform, "get_firestore_client", return_value=fake):
            job = self._create("2030-01-01T10:00:00+00:00")
            self.assertEqual(len(platform.list_jobs("u1")["jobs"]), 1)
            self.assertFalse(platform._JOBS_FILE.exists())  # nothing in the file
            platform.delete_job(job["id"])
            self.assertEqual(platform.list_jobs("u1")["jobs"], [])

    def test_file_jobs_heal_into_firestore_on_next_read(self) -> None:
        job = self._create("2030-01-01T10:00:00+00:00")
        self.assertTrue(platform._JOBS_FILE.exists())
        fake = _FakeClient()
        with patch.object(platform, "get_firestore_client", return_value=fake):
            jobs = platform.list_jobs("u1")["jobs"]
            self.assertEqual([j["id"] for j in jobs], [job["id"]])
            self.assertEqual(platform._read_json(platform._JOBS_FILE, None), [])


class TestSchedulerTicker(unittest.TestCase):
    def test_ticker_calls_run_due_jobs_repeatedly(self) -> None:
        import app.main as app_main

        calls = []
        with patch.object(app_main, "run_due_jobs", side_effect=lambda: calls.append(1) or 0):
            try:
                app_main.start_scheduler(interval_seconds=0.05)
                import time

                deadline = datetime.now(timezone.utc) + timedelta(seconds=2)
                while len(calls) < 2 and datetime.now(timezone.utc) < deadline:
                    time.sleep(0.05)
                self.assertGreaterEqual(len(calls), 2)
            finally:
                app_main.stop_scheduler()

    def test_start_scheduler_is_idempotent(self) -> None:
        import app.main as app_main

        try:
            first = app_main.start_scheduler(interval_seconds=60)
            second = app_main.start_scheduler(interval_seconds=60)
            self.assertIs(first, second)
        finally:
            app_main.stop_scheduler()


class TestPersistenceEndpoints(_IsolatedStoreTest):
    """Profile / migrate / storage-status endpoints over HTTP."""

    def setUp(self) -> None:
        super().setUp()
        self._saved_jobs = platform._JOBS_FILE
        platform._JOBS_FILE = Path(self._tmp.name) / "scheduled_jobs.json"
        self._client_patch = patch.object(cs, "_firebase_client", return_value=None)
        self._client_patch.start()
        self._platform_client_patch = patch.object(platform, "get_firestore_client", return_value=None)
        self._platform_client_patch.start()

    def tearDown(self) -> None:
        self._platform_client_patch.stop()
        self._client_patch.stop()
        platform._JOBS_FILE = self._saved_jobs
        try:
            import app.main as app_main

            app_main.stop_scheduler()
        except Exception:
            pass
        super().tearDown()

    def test_profile_migrate_and_storage_endpoints(self) -> None:
        import app.main as app_main
        from fastapi.testclient import TestClient

        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("guest-abc", "s1", "user", "guest question")
        with TestClient(app_main.app) as client:
            r = client.post("/api/v1/profile/u1", json={"name": "Swapnil", "role": "student"})
            self.assertEqual(r.status_code, 200, r.text)
            r = client.get("/api/v1/profile/u1")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["profile"]["name"], "Swapnil")

            r = client.post("/api/v1/chats/migrate", json={"from_user_id": "guest-abc", "to_user_id": "u1"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["sessions_moved"], 1)
            r = client.get("/api/v1/chats/u1")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(len(r.json()), 1)
            self.assertEqual(r.json()[0]["preview"], "guest question")

            r = client.get("/api/v1/storage/status")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["backend"], "local_file")
            self.assertFalse(r.json()["durable"])

    def test_chats_endpoint_survives_unusable_firestore(self) -> None:
        """Regression: with broken Firestore creds the endpoint used to
        500. Now the client returns None and the endpoint answers."""
        import app.main as app_main
        from fastapi.testclient import TestClient

        env = {
            "FIREBASE_PROJECT_ID": "credonai",
            "FIREBASE_CLIENT_EMAIL": "x@credonai.iam.gserviceaccount.com",
            "FIREBASE_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nNOT-A-REAL-KEY\n-----END PRIVATE KEY-----\n",
        }
        with patch.dict(os.environ, env):
            os.environ.pop("FIREBASE_SERVICE_ACCOUNT_PATH", None)
            with TestClient(app_main.app, raise_server_exceptions=False) as client:
                r = client.get("/api/v1/chats/u1")
                self.assertEqual(r.status_code, 200, r.text)
                self.assertIsInstance(r.json(), list)


if __name__ == "__main__":
    unittest.main()
