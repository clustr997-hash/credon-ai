"""Platform routes: memory transparency, profiles and scheduled jobs.

Scheduled jobs used to live only in ``backend/data/scheduled_jobs.json``
— a file Render wipes on every restart/redeploy — and nothing ever ran
them except an opportunistic call inside ``GET /health``. Both are fixed
here: jobs are stored in Firestore when it is available (same client as
chat history, which now never raises) with the local file as fallback,
and ``app.main`` runs a background ticker every 60s on top of the
``/health`` hook.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.chat_store import get_firestore_client, get_user_profile, save_user_profile

try:
    from app.services.push_notify import send_test_push as _push
except Exception:  # pragma: no cover
    def _push(user_id: str, title: str, body: str) -> dict[str, Any]:
        return {"ok": False}

router = APIRouter()

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_LEARNED_FILE = _DATA_DIR / "credon_learned.json"
_JOBS_FILE = _DATA_DIR / "scheduled_jobs.json"
_JOBS_COLLECTION = "scheduled_jobs"
# A job left "running" longer than this (crashed worker, redeploy
# mid-run) is stale: the next tick resets it to pending instead of
# leaving it stuck forever.
_STALE_RUNNING_AFTER = timedelta(minutes=30)

_lock = threading.Lock()


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, payload: Any) -> None:
    # Atomic write: a crash mid-write used to corrupt the whole jobs
    # file, and _read_json then silently returned [] — every job lost.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── Memory transparency ─────────────────────────────────────────

@router.get("/memory/{user_id}")
def list_memory(user_id: str, limit: int = 60) -> dict[str, Any]:
    """What Credon has learned — full transparency, editable."""
    entries = _read_json(_LEARNED_FILE, [])
    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        if entry.get("user_id") and entry.get("user_id") != user_id:
            continue
        items.append(
            {
                "id": str(idx),
                "question": str(entry.get("question", ""))[:160],
                "answer": str(entry.get("answer", ""))[:220],
                "ts": entry.get("ts") or entry.get("timestamp") or "",
            }
        )
    return {"items": items[-limit:], "total": len(items)}


@router.delete("/memory/{user_id}/{item_id}")
def forget_memory(user_id: str, item_id: str) -> dict[str, Any]:
    with _lock:
        entries = _read_json(_LEARNED_FILE, [])
        try:
            idx = int(item_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid id")
        if 0 <= idx < len(entries):
            entries.pop(idx)
            _write_json(_LEARNED_FILE, entries)
            return {"ok": True}
    raise HTTPException(status_code=404, detail="not found")


# ── Scheduled jobs ───────────────────────────────────────────────
# Storage: Firestore collection "scheduled_jobs" when the client is
# available (durable across Render restarts/redeploys), else the local
# JSON file. Jobs created while Firestore was down are migrated into
# Firestore on the next read that finds it healthy, so they are not
# silently orphaned in the file.

class JobCreate(BaseModel):
    user_id: str
    goal: str = Field(min_length=3, max_length=400)
    run_at: str  # ISO datetime
    repeat: str = "once"  # once | daily | weekly


def _jobs_from_firestore(client: Any) -> list[dict[str, Any]] | None:
    try:
        docs = list(client.collection(_JOBS_COLLECTION).stream())
        jobs = [doc.to_dict() for doc in docs if isinstance(doc.to_dict(), dict)]
        return [dict(job) for job in jobs]
    except Exception:
        return None


def _jobs_all() -> list[dict[str, Any]]:
    """All jobs, preferring Firestore; heals file-backed jobs into it."""
    client = get_firestore_client()
    if client is not None:
        jobs = _jobs_from_firestore(client)
        if jobs is not None:
            file_jobs = _read_json(_JOBS_FILE, [])
            if isinstance(file_jobs, list) and file_jobs:
                try:
                    for job in file_jobs:
                        if isinstance(job, dict) and job.get("id"):
                            client.collection(_JOBS_COLLECTION).document(str(job["id"])).set(job, merge=True)
                    _write_json(_JOBS_FILE, [])
                    # Re-read so the just-healed jobs are in THIS
                    # result, not only on the next call.
                    jobs = _jobs_from_firestore(client) or jobs
                except Exception:
                    pass  # file jobs stay in the file; retried next read
            return jobs
    with _lock:
        jobs = _read_json(_JOBS_FILE, [])
    return [dict(job) for job in jobs if isinstance(job, dict)]


def _job_put(job: dict[str, Any]) -> None:
    """Upsert one job in whichever store is live."""
    client = get_firestore_client()
    if client is not None:
        try:
            client.collection(_JOBS_COLLECTION).document(str(job["id"])).set(job, merge=True)
            return
        except Exception:
            pass
    with _lock:
        jobs = _read_json(_JOBS_FILE, [])
        jobs = [j for j in jobs if isinstance(j, dict) and j.get("id") != job.get("id")]
        jobs.append(job)
        _write_json(_JOBS_FILE, jobs)


def _job_delete(job_id: str) -> bool:
    removed = False
    client = get_firestore_client()
    if client is not None:
        try:
            client.collection(_JOBS_COLLECTION).document(job_id).delete()
            removed = True
        except Exception:
            pass
    with _lock:
        jobs = _read_json(_JOBS_FILE, [])
        remaining = [j for j in jobs if not (isinstance(j, dict) and j.get("id") == job_id)]
        if len(remaining) != len(jobs):
            removed = True
            _write_json(_JOBS_FILE, remaining)
    return removed


@router.post("/schedule")
def create_job(job: JobCreate) -> dict[str, Any]:
    if job.repeat not in {"once", "daily", "weekly"}:
        raise HTTPException(status_code=400, detail="repeat must be once, daily or weekly")
    # A job with an unparseable run_at used to be created happily (200)
    # and could then never run — run_due_jobs only marked it "error"
    # on the next tick, long after the user was told it was scheduled.
    # Reject it at creation, while the user is still looking at the form.
    try:
        due = datetime.fromisoformat(job.run_at.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail=f"run_at is not a valid ISO datetime: {job.run_at!r}") from None
    if due.tzinfo is None:
        due = due.replace(tzinfo=timezone.utc)
    entry = {
        "id": uuid.uuid4().hex[:12],
        "user_id": job.user_id,
        "goal": job.goal,
        "run_at": job.run_at,
        "repeat": job.repeat,
        "status": "pending",
        "created_at": _now_iso(),
        "last_run": "",
    }
    _job_put(entry)
    return entry


@router.get("/schedule/{user_id}")
def list_jobs(user_id: str) -> dict[str, Any]:
    jobs = [j for j in _jobs_all() if j.get("user_id") == user_id]
    return {"jobs": jobs}


@router.delete("/schedule/{job_id}")
def delete_job(job_id: str) -> dict[str, Any]:
    if not any(j.get("id") == job_id for j in _jobs_all()):
        raise HTTPException(status_code=404, detail="not found")
    _job_delete(job_id)
    return {"ok": True}


def _next_run(due: datetime, repeat: str) -> datetime | None:
    """Next run after `due`, always in the future.

    The old code did ``due.replace(day=due.day + 1)`` for daily jobs:
    it crashed on month ends and, for days 28–31, reset run_at to
    *now* — so the job re-ran on every single health check. Weekly
    had no branch at all, so a weekly job re-ran on every health
    check forever. timedelta handles month/year boundaries, and the
    while-loop skips missed periods instead of firing a burst.
    """
    step = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}.get(repeat)
    if step is None:
        return None
    nxt = due + step
    now = datetime.now(timezone.utc)
    while nxt <= now:
        nxt += step
    return nxt


def run_due_jobs() -> int:
    """Execute pending jobs whose time has arrived.

    Called by the background ticker in app.main (every 60s) and
    opportunistically on health checks. Uses the agent pipeline for
    the goal, then pushes a notification via FCM (best effort).
    Returns number of jobs run.

    The old version held the jobs lock for the whole agent run (which
    can take minutes), marked every finished job "done" even when the
    run produced nothing, and never advanced weekly jobs. This one
    only holds a lock for the file read-modify-write, marks "running"
    before executing so a concurrent tick cannot double-run a job,
    and records failures as "error" instead of silently "done".
    """
    now = datetime.now(timezone.utc)
    ran = 0
    for job in _jobs_all():
        status = job.get("status")
        if status == "running":
            try:
                started = datetime.fromisoformat(str(job.get("started_at", "")).replace("Z", "+00:00"))
            except Exception:
                started = None
            if started is None or now - started > _STALE_RUNNING_AFTER:
                job["status"] = "pending"
                job["last_error"] = "previous run did not finish (restart?)"
                _job_put(job)
            continue
        if status != "pending":
            continue
        try:
            due = datetime.fromisoformat(str(job.get("run_at")).replace("Z", "+00:00"))
        except Exception:
            job["status"] = "error"
            job["last_error"] = f"unparseable run_at: {job.get('run_at')!r}"
            _job_put(job)
            continue
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        if due > now:
            continue
        job["status"] = "running"
        job["started_at"] = _now_iso()
        _job_put(job)
        result = ""
        try:
            from app.routes.agent import run_job_sync

            result = run_job_sync(str(job.get("user_id")), str(job.get("goal", "")))[:3500]
        except Exception as exc:
            result = f"Job failed: {exc}"
        # A run that produced no usable answer is a failure even when it
        # returns a non-empty string: run_job_sync's honest no-model
        # reply ("I couldn't generate a final answer for ... — no working
        # AI model is available right now") used to be marked "done"
        # with an empty last_error, and the user got a "job finished"
        # push for a job that did nothing. The agent's failure phrasing
        # all starts with "I couldn't generate" (agent.py) — a genuine
        # finished answer never starts that way.
        failed = (
            (not result.strip())
            or result.startswith("Job failed:")
            or result.startswith("I couldn't generate")
            or "no working AI model is available" in result[:500]
        )
        job["last_run"] = _now_iso()
        job["result_preview"] = result[:300]
        if failed:
            job["status"] = "error"
            job["last_error"] = (result or "empty result from agent run")[:300]
        else:
            job["status"] = "done"
            job["last_error"] = ""
        repeat = str(job.get("repeat") or "once")
        nxt = _next_run(due, repeat)
        if nxt is not None:
            # Repeating jobs reschedule even after a failure, so one
            # bad run does not kill the schedule; the error stays
            # visible in last_error / status history.
            job["run_at"] = nxt.isoformat()
            job["status"] = "pending"
        _job_put(job)
        ran += 1
        try:
            _push(
                str(job.get("user_id")),
                "Credon job finished" if not failed else "Credon job failed",
                result[:180] or "Your scheduled task completed.",
            )
        except Exception:
            pass
    return ran


@router.get("/schedule/{user_id}/results")
def job_results(user_id: str) -> dict[str, Any]:
    jobs = [
        j for j in _jobs_all()
        if isinstance(j, dict) and j.get("user_id") == user_id and j.get("status") == "done"
    ]
    return {"jobs": jobs[-10:]}


# ── User profile (server-side; was localStorage-only) ─────────────
# The profile name a user typed in the Profile modal lived only in
# that browser's localStorage ("credon-memory"), so it never showed on
# another device and vanished when storage was cleared — the "profile
# name doesn't show" report. These endpoints persist it in Firestore
# (local file as cache) under the Firebase uid, so it survives reloads,
# sign-ins and devices. The frontend still prefers Firebase
# displayName, then this stored name.

class ProfileBody(BaseModel):
    name: str = ""
    role: str = ""
    subjects: str = ""
    language: str = ""
    notes: str = ""


@router.get("/profile/{user_id}")
def get_profile(user_id: str) -> dict[str, Any]:
    profile = get_user_profile(user_id)
    return {"user_id": user_id, "profile": profile, "source": "stored" if any(profile.values()) else "none"}


@router.post("/profile/{user_id}")
def save_profile(user_id: str, body: ProfileBody) -> dict[str, Any]:
    profile = save_user_profile(user_id, body.model_dump())
    return {"user_id": user_id, "profile": profile, "ok": True}


# ── Persistence status (honest fallback disclosure) ───────────────

@router.get("/storage/status")
def storage_status() -> dict[str, Any]:
    """Which store chat history actually lands in, and whether it is
    durable. The UI shows "saved on this device only" when the
    backend is local_file instead of pretending a chat is synced.

    Round 4.2: also reports the knowledge store (Supabase Postgres)
    health in the same payload, so the UI can name WHICH backend is
    down and what to do — the sidebar warning used to say only
    "cloud sync is unavailable" with no backend, no reason, no fix.
    ``detail`` / ``what_happens`` come from chat_store; ``knowledge``
    carries postgres_health() including its ``fix`` when the Supabase
    DSN needs the pooler URL (a human env change, not a code fix).
    """
    from app.services.chat_store import storage_status as _chat_storage_status

    status = _chat_storage_status()
    try:
        from app.services.knowledge_store import postgres_health as _pg_health

        status["knowledge"] = _pg_health()
    except Exception:
        status["knowledge"] = {"configured": False, "ok": False, "error": "health_check_failed"}
    return status

# NOTE (1 Dec 2026 dead-code audit): the share-snapshot endpoints
# (POST /share, GET /share/{share_id}, shares.json) were removed. The
# frontend Share button uses the native share sheet / clipboard since
# Phase 3 and nothing calls these endpoints; no test covers them.
