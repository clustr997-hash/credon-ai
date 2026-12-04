"""Credon AI Team — route.

POST /api/v1/team/run streams the lean sequential team run
(see ``app/services/team_runner.py``) as SSE, and
GET /api/v1/team/files lists one run's files. Files download/preview
through the existing GET /api/v1/agent/file endpoint — team paths live
under the session workspace, so no second download endpoint exists.

SSE events (frozen contract — the frontend implements against exactly
this):
    {"type": "plan", "goal": <task>, "steps": [{"id": 1, "kind": "code",
      "title": "Planner — plan the build"}, ...]}
    {"type": "step_start", "step_id": N, "kind": "code", "title": ...}
    {"type": "step_done", "step_id": N, "terminal": [<1-3 short lines>]}
    {"type": "file", "step_id": N, "file": {path, size, preview, download_url}}
    {"type": "status", "stage": "working", "message": <short>}  (optional)
    {"type": "done", "run_id": <id>,
     "verdict": {"score": <float 0-1 or null>, "text": <verdict text>},
     "files": [...same file objects...],
     "answer": <one short human sentence summarising the run + score>}
  On failure the done event carries "error" instead of "verdict":
    {"type": "done", "run_id": <id>, "error": <honest one-sentence reason>,
     "files": [...files produced so far...], "answer": <same honest reason>}

Registration (main.py, same pattern as the other routers):
    from app.routes.team import router as team_router
    app.include_router(team_router, prefix="/api/v1", tags=["Team"])
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.routes.agent import (
    AgentRunRequest,
    AgentToolbox,
    _check_guest_rate_limit,
    _file_download_url,
    _sse,
    _workspace,
)
from app.services.team_runner import DEFAULT_TASK, MAX_TASK_CHARS, run_team

router = APIRouter()


class TeamRunRequest(BaseModel):
    user_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    task: str = Field(default="", max_length=MAX_TASK_CHARS)
    auth_email: str = ""
    stub: bool = False


def _run_dir(user_id: str, session_id: str, run_id: str) -> Path:
    """The run's folder under the session workspace. run_id is an
    8-char hex id from the runner; anything else is rejected so the
    path can never escape the workspace."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id or ""):
        raise HTTPException(status_code=400, detail="Invalid run_id")
    return _workspace(user_id, session_id) / "team" / run_id


def _file_info(user_id: str, session_id: str, ws: Path, path: Path) -> dict[str, Any]:
    """One file object, same shape as agent.py emits: path relative to
    the session workspace, size, preview (first 1200 chars) and
    download_url through GET /api/v1/agent/file."""
    rel = str(path.relative_to(ws))
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        content = ""
    return {
        "path": rel,
        "size": path.stat().st_size,
        "preview": content[:1200],
        "modified": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
        "download_url": _file_download_url(user_id, session_id, rel),
    }


def _run_files(user_id: str, session_id: str, run_id: str) -> list[dict[str, Any]]:
    """All deliverable files of one run, sorted by path. Pytest side
    products (__pycache__, .pytest_cache) are not deliverables."""
    run_dir = _run_dir(user_id, session_id, run_id)
    if not run_dir.is_dir():
        return []
    ws = _workspace(user_id, session_id)
    files: list[dict[str, Any]] = []
    for item in sorted(run_dir.rglob("*")):
        if not item.is_file():
            continue
        if "__pycache__" in item.parts or item.name.startswith("."):
            continue
        if ".pytest_cache" in item.parts:
            continue
        files.append(_file_info(user_id, session_id, ws, item))
    return files


def _team_stream(body: TeamRunRequest) -> Iterator[str]:
    """Drive the runner and enrich its events: file objects get their
    download_url, and the done event's file list becomes full objects."""
    ws = _workspace(body.user_id, body.session_id)
    run_id: str | None = None
    for event in run_team(
        body.user_id,
        body.session_id,
        task=body.task.strip() or DEFAULT_TASK,
        stub=body.stub,
    ):
        if event.get("type") == "done":
            run_id = str(event.get("run_id") or "")
            files = _run_files(body.user_id, body.session_id, run_id) if run_id else []
            event = {**event, "files": files}
        elif event.get("type") == "file":
            info = dict(event.get("file") or {})
            info["download_url"] = _file_download_url(
                body.user_id, body.session_id, str(info.get("path") or "")
            )
            event = {**event, "file": info}
        yield _sse(event)
    _ = ws  # workspace was created by _workspace above; kept for clarity


@router.post("/team/run")
async def team_run(body: TeamRunRequest):
    probe_ws = _workspace(body.user_id, body.session_id)
    # Same auth + guest rate limit as POST /agent/run: a non-empty
    # user_id is an authenticated session; guests are capped at
    # 10 runs/hour.
    if not AgentToolbox(
        AgentRunRequest(
            user_id=body.user_id,
            session_id=body.session_id,
            goal=body.task.strip() or "team run",
            auth_email=body.auth_email,
        ),
        probe_ws,
    ).authenticated:
        raise HTTPException(
            status_code=401, detail="Authenticated session required for agent tools"
        )
    _check_guest_rate_limit(body.user_id, body.auth_email)
    return StreamingResponse(
        _team_stream(body),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/team/files")
def team_files(user_id: str, session_id: str, run_id: str):
    """List one run's files (same file-object shape as the SSE file
    events). Empty list when the run doesn't exist."""
    return {"files": _run_files(user_id, session_id, run_id)}
