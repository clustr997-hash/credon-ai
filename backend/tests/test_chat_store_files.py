"""Round-4 phone fixes, Worker 7 (3 Dec 2026): message files + agent
state must survive in the transcript.

Live failures from the 3 Dec 21:18-21:38 browser test, signed in as
Swapnil:

1. PDF ATTACHMENTS VANISH ON REVISIT — the cheat-sheet chat's
   "notes-how-to-create-quickly.pdf · 35 KB" download button was gone
   after reload; only the text and "3 sources" remained. Root cause:
   ``save_message`` had no ``files`` parameter at all, so the
   make-PDF path (chat.py ``_pdf_reply_events``) could only put the
   file_infos into the live SSE ``done`` event — never into the
   transcript. The store half of the fix is here: ``save_message(...,
   files=file_infos)`` stores the files verbatim with the entry, and
   ``get_transcript`` returns them.
2. AGENT CHATS VANISH — agent.py never calls ``save_message`` at all
   (verified: no ``chat_store`` import in agent.py), so agent runs
   never reach ``list_sessions``. That backend call is a fix for
   agent.py (reported, not this file). The store half pinned here is
   the contract the agent fix relies on: agent state rides in
   ``metadata["agent"]`` and must round-trip untouched through both
   stores, so a restored agent chat can rebuild its workspace.

All offline: Firestore is faked in-process; no cloud keys used.
"""
from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.services.chat_store as cs


# ── minimal in-memory Firestore fake (mirrors test_chat_persistence;
# kept local so this file runs standalone under pytest's package
# import mode, where `import test_chat_persistence` does not resolve) ─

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
            import uuid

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


class _IsolatedStoreTest(unittest.TestCase):
    """Isolate the local file + in-memory stores per test."""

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


PDF_FILE = {
    "path": "notes-how-to-create-quickly.pdf",
    "size": 35000,
    "preview": "[binary file, 35000 bytes]",
    "download_url": "https://example.invalid/api/v1/agent/files/u1/s1/notes-how-to-create-quickly.pdf",
}
HTML_FILE = {
    "path": "index.html",
    "size": 4200,
    "preview": "<!doctype html>…",
    "download_url": "https://example.invalid/api/v1/agent/files/u1/s1/index.html",
    "preview_url": "https://example.invalid/api/v1/agent/files/u1/s1/index.html?inline=1",
}


class TestSaveMessageFiles(_IsolatedStoreTest):
    def test_files_roundtrip_in_local_transcript(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s1", "assistant", "Here's your PDF — notes on Photosynthesis.",
                            files=[PDF_FILE])
            transcript = cs.get_transcript("u1", "s1")
        self.assertEqual(len(transcript), 1)
        files = transcript[0].get("files")
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["path"], "notes-how-to-create-quickly.pdf")
        self.assertEqual(files[0]["size"], 35000)
        self.assertEqual(files[0]["download_url"], PDF_FILE["download_url"])

    def test_files_survive_local_file_reload(self) -> None:
        """The local JSON file is the fallback store — files must
        survive a process restart, not just the in-memory dict."""
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s1", "assistant", "Here's your PDF.", files=[PDF_FILE, HTML_FILE])
        cs._LOCAL_STORE.clear()
        cs._SESSION_META.clear()
        cs._load_local_store()
        with patch.object(cs, "_firebase_client", return_value=None):
            transcript = cs.get_transcript("u1", "s1")
        self.assertEqual(len(transcript), 1)
        self.assertEqual(
            [f["path"] for f in transcript[0]["files"]],
            ["notes-how-to-create-quickly.pdf", "index.html"],
        )
        # The playable-HTML preview URL survives too (Play + Share).
        self.assertEqual(transcript[0]["files"][1]["preview_url"], HTML_FILE["preview_url"])

    def test_files_roundtrip_through_firestore(self) -> None:
        fake = _FakeClient()
        with patch.object(cs, "_firebase_client", return_value=fake):
            cs.save_message("u1", "s1", "assistant", "Here's your PDF.", files=[PDF_FILE])
            transcript = cs.get_transcript("u1", "s1")
        self.assertEqual(len(transcript), 1)
        self.assertEqual(transcript[0]["files"][0]["path"], "notes-how-to-create-quickly.pdf")

    def test_no_files_means_no_files_key(self) -> None:
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s1", "assistant", "plain answer")
            transcript = cs.get_transcript("u1", "s1")
        self.assertNotIn("files", transcript[0])

    def test_agent_metadata_roundtrips_untouched(self) -> None:
        """The contract agent.py's save fix relies on: the run's plan,
        steps and tool events ride in metadata["agent"] and come back
        byte-for-byte, from either store."""
        agent_state = {
            "goal": "Make a simple calculator",
            "steps": [
                {"id": 1, "kind": "reason", "title": "Plan the calculator", "status": "done"},
                {"id": 2, "kind": "build", "title": "Build index.html", "status": "done"},
            ],
            "toolEvents": [{"name": "plan_approval", "status": "ask", "output": "{}"}],
        }
        with patch.object(cs, "_firebase_client", return_value=None):
            cs.save_message("u1", "s1", "user", "Make a simple calculator")
            cs.save_message("u1", "s1", "assistant", "Done — calculator built.",
                            files=[HTML_FILE], metadata={"agent": agent_state})
            transcript = cs.get_transcript("u1", "s1")
        self.assertEqual(transcript[1]["metadata"]["agent"], agent_state)
        self.assertEqual(transcript[1]["files"][0]["path"], "index.html")
        # The user message is what lists the session in the sidebar.
        self.assertEqual(cs.list_sessions("u1")[0]["preview"], "Make a simple calculator")

    def test_agent_metadata_roundtrips_through_firestore(self) -> None:
        fake = _FakeClient()
        agent_state = {"goal": "Make a simple calculator", "steps": []}
        with patch.object(cs, "_firebase_client", return_value=fake):
            cs.save_message("u1", "s1", "assistant", "Done.",
                            metadata={"agent": agent_state})
            transcript = cs.get_transcript("u1", "s1")
        self.assertEqual(transcript[0]["metadata"]["agent"], agent_state)


class TestSanitizeFiles(unittest.TestCase):
    def test_malformed_entries_are_dropped_not_stored(self) -> None:
        cleaned = cs._sanitize_files([
            "just-a-string",
            {"size": 10},                       # no path
            {"path": "   "},                    # blank path
            {"path": "ok.pdf", "size": "123"},  # size coerced to int
            {"path": "bad-size.pdf", "size": "nonsense"},
            None,
        ])
        assert cleaned is not None
        self.assertEqual([f["path"] for f in cleaned], ["ok.pdf", "bad-size.pdf"])
        self.assertEqual(cleaned[0]["size"], 123)
        self.assertEqual(cleaned[1]["size"], 0)

    def test_non_list_input_returns_none(self) -> None:
        self.assertIsNone(cs._sanitize_files("notes.pdf"))
        self.assertIsNone(cs._sanitize_files(None))
        self.assertIsNone(cs._sanitize_files([]))

    def test_preview_is_capped(self) -> None:
        cleaned = cs._sanitize_files([{"path": "a.pdf", "preview": "x" * 5000}])
        assert cleaned is not None
        self.assertEqual(len(cleaned[0]["preview"]), 600)


if __name__ == "__main__":
    unittest.main()
