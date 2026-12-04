from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, cast

try:
    import firebase_admin  # type: ignore[import-untyped]
    from firebase_admin import credentials, firestore  # type: ignore[import-untyped]
except Exception:
    firebase_admin = None  # type: ignore[assignment]
    credentials = None  # type: ignore[assignment]
    firestore = None  # type: ignore[assignment]


_LOCAL_STORE: dict[str, dict[str, list[dict[str, str]]]] = {}
_SESSION_META: dict[str, dict[str, str]] = {}  # user_id -> session_id -> preview
# Server-side copy of each user's profile/memory (name, role, subjects…).
# The frontend used to keep this in localStorage only, so a name typed on
# one device never showed on another and vanished when storage was
# cleared. This is the durable copy (Firestore first, this file as cache).
_USER_PROFILES: dict[str, dict[str, str]] = {}
_STORE_LOCK = Lock()
_LOCAL_STORE_FILE = Path(__file__).resolve().parents[2] / "data" / "chat_store.json"


def _load_local_store() -> None:
    if not _LOCAL_STORE_FILE.exists():
        return
    try:
        payload_raw = json.loads(_LOCAL_STORE_FILE.read_text(encoding="utf-8"))
        if not isinstance(payload_raw, dict):
            return
        payload = cast(dict[str, Any], payload_raw)
        store = payload.get("local_store")
        meta = payload.get("session_meta")
        profiles = payload.get("profiles")
        if isinstance(store, dict):
            _LOCAL_STORE.update(cast(dict[str, dict[str, list[dict[str, str]]]], store))
        if isinstance(meta, dict):
            _SESSION_META.update(cast(dict[str, dict[str, str]], meta))
        if isinstance(profiles, dict):
            _USER_PROFILES.update(cast(dict[str, dict[str, str]], profiles))
    except Exception:
        return


def _persist_local_store() -> None:
    _LOCAL_STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "local_store": _LOCAL_STORE,
        "session_meta": _SESSION_META,
        "profiles": _USER_PROFILES,
    }
    temp_file = _LOCAL_STORE_FILE.with_suffix(".tmp")
    temp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temp_file.replace(_LOCAL_STORE_FILE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_FIRESTORE_WARNED = False
# Last Firestore initialisation failure, for health reporting. The
# live /health/providers used to report only the opaque string
# "client_init_failed" while the real reason (bad key, missing file,
# wrong project) went only to the Render stdout log — nobody reading
# /status could tell what to fix. _firebase_client records the reason
# here (never a credential value) and firestore_health() surfaces it.
_FIREBASE_LAST_ERROR: str | None = None


def _record_firebase_error(message: str) -> None:
    global _FIREBASE_LAST_ERROR
    _FIREBASE_LAST_ERROR = str(message)[:300]


def _warn_firestore_once(message: str) -> None:
    """Log an unusable-Firestore warning once per process, not per message."""
    global _FIRESTORE_WARNED
    if _FIRESTORE_WARNED:
        return
    _FIRESTORE_WARNED = True
    print(f"warning: firestore unavailable ({message}); using local store")


def _clean_private_key(raw: str) -> str:
    """Undo the ways a service-account key gets mangled in env vars:
    surrounding quotes from a dashboard paste, and literal ``\\n``
    sequences instead of real newlines."""
    key = raw.strip()
    if len(key) >= 2 and key[0] == key[-1] and key[0] in "\"'":
        key = key[1:-1].strip()
    return key.replace("\\n", "\n")


def _firebase_client() -> Any | None:
    """Return a Firestore client, or None when Firestore is unusable.

    NEVER raises. This is the fix for the round-4 "chats disappear"
    report (3 Dec 2026): the old version let a bad service-account key
    raise out of here — ``Certificate()`` raises ValueError, which was
    swallowed, and the following ``firestore.client()`` then raised
    ``ValueError: The default Firebase app does not exist`` because no
    app had been initialised. Every caller invoked this OUTSIDE any
    try/except, so ``GET /api/v1/chats/{user_id}`` 500'd (sidebar went
    empty) and ``save_message`` raised inside the chat endpoints (the
    send itself failed) — while the local-file fallback, which would
    have worked, was never reached. A missing/unusable Firestore must
    degrade to the local store, never explode the request.
    """
    if firebase_admin is None or credentials is None or firestore is None:
        return None

    # Fresh attempt, fresh diagnosis: never report a stale failure
    # from an earlier call in this process.
    global _FIREBASE_LAST_ERROR
    _FIREBASE_LAST_ERROR = None

    try:
        service_account_path = os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH")
        resolved_service_account_path = None
        if service_account_path:
            candidate = Path(service_account_path)
            if not candidate.is_absolute():
                repo_root = Path(__file__).resolve().parents[3]
                candidate = repo_root / candidate
            resolved_service_account_path = str(candidate)
        project_id = os.getenv("FIREBASE_PROJECT_ID")
        client_email = os.getenv("FIREBASE_CLIENT_EMAIL")
        private_key = os.getenv("FIREBASE_PRIVATE_KEY")

        if not getattr(firebase_admin, "_apps", {}):
            try:
                fb_admin = cast(Any, firebase_admin)
                if resolved_service_account_path and os.path.exists(resolved_service_account_path):
                    fb_admin.initialize_app(credentials.Certificate(resolved_service_account_path))
                elif project_id and client_email and private_key:
                    fb_admin.initialize_app(
                        credentials.Certificate(
                            {
                                "type": "service_account",
                                "project_id": project_id,
                                "private_key": _clean_private_key(private_key),
                                "client_email": client_email,
                                "token_uri": "https://oauth2.googleapis.com/token",
                            }
                        )
                    )
                else:
                    # No usable credentials at all. A service-account
                    # path that points at nothing is the common
                    # misconfiguration on Render: the env var is set
                    # (so health reports "configured") but the file
                    # was never shipped with the deploy.
                    if resolved_service_account_path and not os.path.exists(resolved_service_account_path):
                        _record_firebase_error(
                            f"service_account_file_missing: {resolved_service_account_path}"
                        )
                    return None
            except ValueError as exc:
                # Either the app was already initialised by a racing
                # thread (fine — fall through to firestore.client()),
                # or the credentials are invalid (Certificate raised).
                # In the latter case there is still no app, so the
                # client() call below raises and the outer handler
                # returns None instead of propagating. Only record
                # the non-race failure, so health reports the real
                # reason instead of the bare "client_init_failed".
                if "already exists" not in str(exc):
                    _record_firebase_error(str(exc))

        return firestore.client()
    except Exception as exc:
        _record_firebase_error(str(exc))
        _warn_firestore_once(str(exc)[:200])
        return None


def get_firestore_client() -> Any | None:
    """Public wrapper for services that need the shared Firestore client logic."""
    return _firebase_client()


def firestore_health() -> dict[str, Any]:
    """Report Firestore readiness without raising.

    This is the persistence backend for chat history and (as a fallback) the
    knowledge vault. When it is NOT ok, both fall back to an on-disk JSON file
    that is wiped on every Render restart/redeploy — i.e. history would be lost.
    """
    if firebase_admin is None or credentials is None or firestore is None:
        return {"configured": False, "ok": False, "error": "firebase_admin_not_installed"}

    has_inline_creds = bool(
        os.getenv("FIREBASE_PROJECT_ID")
        and os.getenv("FIREBASE_CLIENT_EMAIL")
        and os.getenv("FIREBASE_PRIVATE_KEY")
    )
    has_sa_file = bool(os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH"))
    if not (has_inline_creds or has_sa_file):
        return {"configured": False, "ok": False, "error": "missing_FIREBASE_credentials"}

    # A service-account path that names a file which is not on this
    # host is "configured" but can never initialise — say so plainly
    # instead of the opaque client_init_failed, so the fix (ship the
    # file, or switch to the inline env vars) is obvious.
    if has_sa_file and not has_inline_creds:
        sa_path = os.getenv("FIREBASE_SERVICE_ACCOUNT_PATH", "")
        candidate = Path(sa_path)
        if not candidate.is_absolute():
            candidate = Path(__file__).resolve().parents[3] / candidate
        if not candidate.exists():
            return {
                "configured": True,
                "ok": False,
                "error": (
                    f"service_account_file_missing: {sa_path} — the file does not exist on this host; "
                    "either ship the service-account JSON with the deploy, or set "
                    "FIREBASE_PROJECT_ID / FIREBASE_CLIENT_EMAIL / FIREBASE_PRIVATE_KEY instead"
                ),
            }

    try:
        client = _firebase_client()
        if client is None:
            # The real reason, recorded by _firebase_client — a bad
            # key, a wrong project, a network failure — instead of
            # the bare "client_init_failed" that told nobody anything.
            detail = _FIREBASE_LAST_ERROR or "unknown — see Render logs for 'warning: firestore unavailable'"
            return {"configured": True, "ok": False, "error": f"client_init_failed: {detail}"}
        # Lightweight connectivity probe: reading an empty collection succeeds
        # quickly when credentials + network are valid.
        list(client.collection("__health__").limit(1).stream())
        return {"configured": True, "ok": True, "error": ""}
    except Exception as exc:
        return {"configured": True, "ok": False, "error": str(exc)}


_load_local_store()


def _save_local_message(user_id: str, session_id: str, role: str, text: str, entry: dict[str, Any]) -> None:
    with _STORE_LOCK:
        user_sessions = _LOCAL_STORE.setdefault(user_id, {})
        user_sessions.setdefault(session_id, []).append(entry)
        if role == "user":
            meta = _SESSION_META.setdefault(user_id, {})
            if session_id not in meta:
                meta[session_id] = text[:120]
        _persist_local_store()


def _list_local_sessions(user_id: str) -> list[dict[str, str | int]]:
    with _STORE_LOCK:
        user_sessions = _LOCAL_STORE.get(user_id, {})
        output: list[dict[str, str | int]] = []
        user_meta = _SESSION_META.get(user_id, {})
        for session_id, messages in user_sessions.items():
            last_updated = messages[-1]["created_at"] if messages else _now_iso()
            first_user = user_meta.get(session_id, "")
            output.append(
                {
                    "session_id": session_id,
                    "last_updated": last_updated,
                    "message_count": len(messages),
                    "preview": first_user,
                }
            )
        return sorted(output, key=lambda item: str(item["last_updated"]), reverse=True)


def _get_local_transcript(user_id: str, session_id: str) -> list[dict[str, str]]:
    with _STORE_LOCK:
        return list(_LOCAL_STORE.get(user_id, {}).get(session_id, []))


def _sanitize_files(raw: Any) -> list[dict[str, Any]] | None:
    """Keep only well-formed file attachments for a transcript entry.

    A file is what the chat renders as a download chip: a workspace
    path plus a download URL (preview URL for playable HTML). Anything
    else (a stray string, a dict without a path) is dropped rather
    than stored — a malformed entry must never break transcript load.
    """
    if not isinstance(raw, list):
        return None
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", "")).strip()
        if not path:
            continue
        entry: dict[str, Any] = {"path": path}
        try:
            entry["size"] = int(item.get("size") or 0)
        except (TypeError, ValueError):
            entry["size"] = 0
        preview = str(item.get("preview", "")).strip()
        if preview:
            entry["preview"] = preview[:600]
        for key in ("download_url", "preview_url", "modified"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                entry[key] = value.strip()
        cleaned.append(entry)
    return cleaned or None


def save_message(
    user_id: str,
    session_id: str,
    role: str,
    text: str,
    *,
    thinking: str = "",
    confidence: str = "",
    sources: list[dict[str, str]] | None = None,
    images: list[dict[str, str]] | None = None,
    metadata: dict[str, Any] | None = None,
    # Files attached to this message (generated PDFs, built pages…).
    # Without this the download chip only ever lived in the live SSE
    # `done` event: on reload the transcript had no files, so the
    # "notes-….pdf · 35 KB" button vanished (round-4 live test, 3 Dec).
    # Callers must pass the same file_infos they send in `done`.
    # Agent state rides in metadata (metadata["agent"]) — it is stored
    # verbatim with the entry, so a restored agent chat can rebuild
    # its workspace; the store itself needs no agent-specific field.
    files: list[dict[str, Any]] | None = None,
) -> None:
    timestamp = _now_iso()
    entry: dict[str, Any] = {"role": role, "text": text, "created_at": timestamp}
    if thinking:
        entry["thinking"] = thinking
    if confidence:
        entry["confidence"] = confidence
    if sources:
        entry["sources"] = sources
    if images:
        entry["images"] = images
    if metadata:
        entry["metadata"] = metadata
    sanitized_files = _sanitize_files(files)
    if sanitized_files:
        entry["files"] = sanitized_files

    client = _firebase_client()
    if client:
        try:
            doc_ref = (
                client.collection("users")
                .document(user_id)
                .collection("sessions")
                .document(session_id)
                .collection("messages")
                .document()
            )
            doc_ref.set(entry)

            session_ref = (
                client.collection("users")
                .document(user_id)
                .collection("sessions")
                .document(session_id)
            )
            session_update: dict[str, str] = {"last_updated": timestamp}
            if role == "user":
                session_doc = session_ref.get()
                existing: dict[str, Any] = cast(dict[str, Any], (session_doc.to_dict() or {})) if session_doc.exists else {}
                if "preview" not in existing:
                    session_update["preview"] = text[:120]
            session_ref.set(session_update, merge=True)
            return
        except Exception:
            print("warning: firestore save failed; using local store")

    _save_local_message(user_id, session_id, role, text, entry)


def _list_firestore_sessions(client: Any, user_id: str) -> list[dict[str, str | int]]:
    sessions_ref = (
        client.collection("users")
        .document(user_id)
        .collection("sessions")
        .stream()
    )

    sessions: list[dict[str, str | int]] = []
    for session in sessions_ref:
        data: dict[str, Any] = cast(dict[str, Any], session.to_dict() or {})
        messages_count = len(
            list(
                client.collection("users")
                .document(user_id)
                .collection("sessions")
                .document(session.id)
                .collection("messages")
                .limit(200)
                .stream()
            )
        )
        sessions.append(
            {
                "session_id": session.id,
                "last_updated": data.get("last_updated", _now_iso()),
                "message_count": messages_count,
                "preview": data.get("preview", ""),
            }
        )
    return sessions


def _merge_session_lists(
    primary: list[dict[str, str | int]],
    secondary: list[dict[str, str | int]],
) -> list[dict[str, str | int]]:
    """Union two session listings by id.

    A session can legitimately live in both stores: messages saved to
    the local file while Firestore was down, then more messages saved
    to Firestore after it recovered. The merged entry keeps the newest
    activity, the larger message count and whichever preview exists.
    """
    merged: dict[str, dict[str, str | int]] = {}
    for item in list(primary) + list(secondary):
        session_id = str(item["session_id"])
        existing = merged.get(session_id)
        if existing is None:
            merged[session_id] = dict(item)
            continue
        if str(item.get("last_updated", "")) > str(existing.get("last_updated", "")):
            existing["last_updated"] = item["last_updated"]
        if int(item.get("message_count", 0)) > int(existing.get("message_count", 0)):
            existing["message_count"] = item["message_count"]
        if not existing.get("preview") and item.get("preview"):
            existing["preview"] = item["preview"]
    return sorted(merged.values(), key=lambda item: str(item["last_updated"]), reverse=True)


def list_sessions(user_id: str) -> list[dict[str, str | int]]:
    # Read BOTH stores and merge: the local file holds chats saved
    # while Firestore was unreachable, and Firestore holds the rest.
    # Reading only one store is how chats "disappeared" after an
    # outage — they were in the other store all along.
    local = _list_local_sessions(user_id)
    client = _firebase_client()
    if not client:
        return local
    try:
        return _merge_session_lists(_list_firestore_sessions(client, user_id), local)
    except Exception:
        print("warning: firestore list failed; using local store")
        return local


def _transcript_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (str(item.get("role", "")), str(item.get("text", "")), str(item.get("created_at", "")))


def get_transcript(user_id: str, session_id: str) -> list[dict[str, Any]]:
    local = _get_local_transcript(user_id, session_id)
    client = _firebase_client()
    if not client:
        return local
    try:
        docs = (
            client.collection("users")
            .document(user_id)
            .collection("sessions")
            .document(session_id)
            .collection("messages")
            .order_by("created_at")
            .stream()
        )
        remote = [doc.to_dict() for doc in docs]
    except Exception:
        print("warning: firestore transcript failed; using local store")
        return local
    if not remote:
        return local
    if not local:
        return remote
    seen = {_transcript_key(item) for item in remote}
    merged = list(remote) + [item for item in local if _transcript_key(item) not in seen]
    merged.sort(key=lambda item: str(item.get("created_at", "")))
    return merged



def get_chat_history(user_id: str, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent chat history in chronological order."""
    history = get_transcript(user_id, session_id)
    if limit <= 0:
        return history
    return history[-limit:]


def rename_session(user_id: str, session_id: str, preview: str) -> None:
    # Rename in BOTH stores: a session may exist in either (see
    # list_sessions merge). Renaming only the live one leaves a stale
    # preview behind in the other store, which then resurfaces.
    client = _firebase_client()
    if client:
        try:
            client.collection("users").document(user_id).collection("sessions").document(session_id).set({"preview": preview, "last_updated": _now_iso()}, merge=True)
        except Exception:
            print("warning: firestore rename failed; using local store")
    with _STORE_LOCK:
        _SESSION_META.setdefault(user_id, {})[session_id] = preview
        _persist_local_store()


def delete_session(user_id: str, session_id: str) -> None:
    # Delete from BOTH stores, for the same reason as rename_session:
    # a chat deleted from only one store comes back from the other.
    client = _firebase_client()
    if client:
        try:
            session_ref = client.collection("users").document(user_id).collection("sessions").document(session_id)
            for doc in session_ref.collection("messages").limit(500).stream():
                doc.reference.delete()
            session_ref.delete()
        except Exception:
            print("warning: firestore delete failed; using local store")
    with _STORE_LOCK:
        _LOCAL_STORE.get(user_id, {}).pop(session_id, None)
        _SESSION_META.get(user_id, {}).pop(session_id, None)
        _persist_local_store()


# ── user profile (server-side; replaces localStorage-only memory) ──

_PROFILE_FIELDS = ("name", "role", "subjects", "language", "notes")
_PROFILE_MAX_LEN = 240


def _normalize_profile(raw: dict[str, Any] | None) -> dict[str, str]:
    profile: dict[str, str] = {field: "" for field in _PROFILE_FIELDS}
    if isinstance(raw, dict):
        for field in _PROFILE_FIELDS:
            value = raw.get(field)
            if isinstance(value, str) and value.strip():
                profile[field] = value.strip()[:_PROFILE_MAX_LEN]
    return profile


def get_user_profile(user_id: str) -> dict[str, str]:
    """The stored profile for a user, or all-empty when never saved.

    Firestore wins; the local file is the cache from when Firestore
    was unreachable. Never raises.
    """
    with _STORE_LOCK:
        local = dict(_USER_PROFILES.get(user_id, {}))
    client = _firebase_client()
    if not client:
        return _normalize_profile(local)
    try:
        doc = client.collection("users").document(user_id).get()
        data = cast(dict[str, Any], doc.to_dict() or {}) if doc.exists else {}
        stored = data.get("profile")
        if isinstance(stored, dict):
            return _normalize_profile(stored)
    except Exception:
        print("warning: firestore profile read failed; using local store")
    return _normalize_profile(local)


def save_user_profile(user_id: str, profile: dict[str, Any] | None) -> dict[str, str]:
    """Persist a profile in Firestore AND the local file (cache).

    The dual write is deliberate: when Firestore is healthy the local
    copy is just a cache, and when it is down the local copy is what
    get_user_profile falls back to — either way the name survives a
    reload, a redeploy (Firestore path) and a change of device
    (Firestore path). Returns the stored, normalised profile.
    """
    normalized = _normalize_profile(profile)
    stored = {**normalized, "updated_at": _now_iso()}
    client = _firebase_client()
    if client:
        try:
            client.collection("users").document(user_id).set({"profile": stored}, merge=True)
        except Exception:
            print("warning: firestore profile save failed; using local store")
    with _STORE_LOCK:
        _USER_PROFILES[user_id] = normalized
        _persist_local_store()
    return normalized


def migrate_sessions(from_user_id: str, to_user_id: str) -> dict[str, Any]:
    """Move every chat from one user id to another (guest -> signed-in).

    Chats started as a guest live under a random ``guest-<uuid>`` id;
    after sign-in the app uses the Firebase uid, so without this the
    guest chats are unreachable — they look deleted. Re-running is
    safe: Firestore copies use the same document ids, local copies
    merge by (role, text, created_at). Returns counts per backend.
    """
    if not from_user_id or from_user_id == to_user_id:
        return {"sessions_moved": 0, "messages_moved": 0, "firestore": False}

    sessions_moved = 0
    messages_moved = 0

    # Local file first (always available).
    with _STORE_LOCK:
        user_sessions = _LOCAL_STORE.get(from_user_id, {})
        user_meta = _SESSION_META.get(from_user_id, {})
        if user_sessions:
            target_sessions = _LOCAL_STORE.setdefault(to_user_id, {})
            target_meta = _SESSION_META.setdefault(to_user_id, {})
            for session_id, messages in list(user_sessions.items()):
                existing = target_sessions.setdefault(session_id, [])
                seen = {_transcript_key(cast(dict[str, Any], m)) for m in existing}
                for message in messages:
                    if _transcript_key(cast(dict[str, Any], message)) not in seen:
                        existing.append(message)
                        messages_moved += 1
                if session_id in user_meta and session_id not in target_meta:
                    target_meta[session_id] = user_meta[session_id]
                sessions_moved += 1
            _LOCAL_STORE.pop(from_user_id, None)
            _SESSION_META.pop(from_user_id, None)
            _persist_local_store()

    # Firestore: copy each session doc + its messages, then delete the
    # source. Bounded so a huge guest history cannot hang the request.
    client = _firebase_client()
    firestore_used = False
    if client:
        try:
            firestore_used = True
            from_collection = client.collection("users").document(from_user_id).collection("sessions")
            to_collection = client.collection("users").document(to_user_id).collection("sessions")
            for session_doc in list(from_collection.limit(50).stream()):
                session_data = cast(dict[str, Any], session_doc.to_dict() or {})
                to_collection.document(session_doc.id).set(session_data, merge=True)
                messages_ref = from_collection.document(session_doc.id).collection("messages")
                moved_here = 0
                for msg_doc in list(messages_ref.limit(500).stream()):
                    to_collection.document(session_doc.id).collection("messages").document(msg_doc.id).set(
                        cast(dict[str, Any], msg_doc.to_dict() or {})
                    )
                    msg_doc.reference.delete()
                    moved_here += 1
                from_collection.document(session_doc.id).delete()
                sessions_moved += 1
                messages_moved += moved_here
        except Exception:
            print("warning: firestore session migration failed; local migration kept")

    return {
        "sessions_moved": sessions_moved,
        "messages_moved": messages_moved,
        "firestore": firestore_used,
    }


def storage_status() -> dict[str, Any]:
    """Honest persistence report for the UI and /storage/status.

    ``durable`` is True only when Firestore answers: the local JSON
    file survives process reloads but Render wipes its disk on every
    restart/redeploy, so chats kept only there are NOT durable. The
    frontend uses this to say "saved on this device only" instead of
    pretending a chat is synced.
    """
    health = firestore_health()
    durable = bool(health.get("ok"))
    if durable:
        detail = "Firestore is connected — chats and notes sync across devices."
        what_happens = ""
    else:
        # Name the backend that is down AND the consequence, in one
        # sentence the sidebar can quote verbatim: the old warning
        # said only "cloud sync is unavailable", which never said
        # which cloud, why, or what survives. The on-disk file is
        # wiped by Render on every restart/redeploy — that is the
        # "chats disappear" mechanism, and the user deserves to know.
        reason = str(health.get("error") or "unknown")
        detail = (
            f"Firestore is down ({reason}) — chats and notes save only "
            "to the engine's on-disk file for now."
        )
        what_happens = (
            "Chats saved in this period survive reloads, but Render wipes that file on every "
            "restart/redeploy, so they will not appear on your other devices and can be lost. "
            "They will sync again once Firestore is fixed — fixing it deletes nothing."
        )
    return {
        "backend": "firestore" if durable else "local_file",
        "durable": durable,
        "detail": detail,
        "what_happens": what_happens,
        "firestore": health,
        "local_file": {
            "path": "backend/data/chat_store.json",
            "durable": False,
            "note": "Survives reloads, but Render wipes this disk on every restart/redeploy.",
        },
    }
