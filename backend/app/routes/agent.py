"""Credon Agent v2 — autonomous plan → research → code → files → report.

Devin-style workflow with a persistent per-session workspace:
- Drafts a plan (research / reason / code / browse steps)
- Executes each step, writing real files into backend/data/workspaces/
- Runs Python in an isolated, timeout-bounded subprocess
- Can open and read live web pages (Camoufox when installed, else trafilatura)
- Accepts follow-up goals in the same session and iterates ("now change X")

Streams SSE events: status, plan, step_start, step_output, file, step_done, done.
"""

from __future__ import annotations

import json as _json
import os
import re
import requests
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.services.models import (
    AGENT_MODEL,
    _cloud_api_model,
    _cloud_provider_for_model,
    _provider_credentials,
    _provider_headers,
    cloud_retry_candidates,
    generate_agent_sync,
)
from app.services.decision_policy import (
    APPROVAL_TTL_SECONDS,
    APPROVALS,
    MAX_PLAN_STEPS_NO_APPROVAL,
    classify_intent,
    contains_approval_language,
    log_decision,
)
from app.services.retrieval_v2 import retrieve_sources
from app.services.browse import read_page, search_arxiv, youtube_transcript
from app.services import github_svc

router = APIRouter()

_MAX_STEPS = 6
_PY_TIMEOUT_SEC = 15
_PY_OUTPUT_CAP = 8000

_WORKSPACES = Path(__file__).resolve().parents[2] / "data" / "workspaces"

_ALLOWED_PY_IMPORTS = {
    "math", "random", "json", "re", "statistics", "datetime",
    "itertools", "functools", "collections", "string", "textwrap",
    "fractions", "decimal", "heapq", "bisect", "array", "csv",
    "io", "hashlib", "uuid", "time",
}


class AgentRunRequest(BaseModel):
    user_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    use_web: bool = True
    max_steps: int = Field(default=4, ge=2, le=_MAX_STEPS)
    context: str = ""
    is_follow_up: bool = False
    auth_email: str = ""
    unsafe_tools_enabled: bool = False


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {_json.dumps(payload, ensure_ascii=False)}\n\n"


_SAFE_COMMANDS = {"python", "python3", "pytest", "npm", "pnpm", "yarn", "node", "git"}
_MUTATING_GIT = {"commit", "push", "pull"}


def _owner_email() -> str:
    return os.getenv("OWNER_EMAIL", "").strip().lower()


# Guest (no-email) agent runs are allowed, but capped so one user_id
# cannot burn through paid cloud keys: 10 runs per rolling hour.
_GUEST_AGENT_LIMIT = 10
_GUEST_AGENT_WINDOW_SEC = 3600
_guest_agent_runs: dict[str, list[float]] = {}
_guest_agent_lock = threading.Lock()


def _check_guest_rate_limit(user_id: str, auth_email: str) -> None:
    """Raise 429 if a guest user_id has exceeded the hourly agent cap.

    Signed-in users (any non-empty email) are not capped here.
    """
    if auth_email.strip():
        return
    now = time.time()
    with _guest_agent_lock:
        runs = [t for t in _guest_agent_runs.get(user_id, []) if now - t < _GUEST_AGENT_WINDOW_SEC]
        if len(runs) >= _GUEST_AGENT_LIMIT:
            raise HTTPException(
                status_code=429,
                detail="Guest agent limit reached (10 runs/hour). Sign in to continue.",
            )
        runs.append(now)
        _guest_agent_runs[user_id] = runs


def _is_owner(email: str) -> bool:
    owner = _owner_email()
    return bool(owner and email.strip().lower() == owner)


def _unsafe_tools_enabled(req: AgentRunRequest) -> bool:
    return _is_owner(req.auth_email) and req.unsafe_tools_enabled and os.getenv("AGENT_UNSAFE_TOOLS_ENABLED", "false").lower() == "true"


def _safe_workspace_path(ws: Path, rel_path: str) -> Path:
    candidate = (ws / rel_path).resolve()
    root = ws.resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("Path escapes workspace")
    return candidate


def _file_download_url(user_id: str, session_id: str, rel_path: str) -> str:
    """Relative download URL for one workspace file.

    Every file info the agent emits carries this, so the chat can render
    the file as a download chip. Files are NEVER pasted as a bare URL
    into answer text — the model has no download mechanism of its own,
    and a URL in prose is what Swapnil saw for "make a PDF".
    """
    return (
        "/api/v1/agent/file?user_id=" + quote(user_id, safe="")
        + "&session_id=" + quote(session_id, safe="")
        + "&path=" + quote(rel_path, safe="/")
    )


class AgentToolbox:
    """Capability-gated tools exposed to the agent runtime after authorization."""

    def __init__(self, req: AgentRunRequest, ws: Path):
        self.req = req
        self.ws = ws
        # Guests (user_id only, no email) may use agent tools. Email is
        # optional; unsafe tools stay owner-gated via unsafe_enabled.
        self.authenticated = bool(req.user_id.strip())
        self.owner = _is_owner(req.auth_email)
        self.unsafe_enabled = _unsafe_tools_enabled(req)

    def capabilities(self) -> dict[str, bool]:
        return {
            "workspace_read": self.authenticated,
            "workspace_write": self.authenticated,
            "command_execute": self.unsafe_enabled,
            "git_status": self.authenticated,
            "git_diff": self.authenticated,
            "git_commit": self.unsafe_enabled,
            "github_push_pull_pr": self.unsafe_enabled and github_svc.token_present(),
            "codebase_search": self.authenticated,
        }

    def _require(self, capability: str) -> None:
        if not self.capabilities().get(capability):
            raise PermissionError(f"Tool disabled: {capability}")

    def event(self, name: str, status: str, output: str = "", **extra: Any) -> dict[str, Any]:
        return {"type": "tool", "name": name, "status": status, "output": output[-4000:], **extra}

    def read_file(self, path: str) -> str:
        self._require("workspace_read")
        return _safe_workspace_path(self.ws, path).read_text(encoding="utf-8", errors="replace")[:60000]

    def write_file(self, path: str, content: str) -> dict[str, Any]:
        self._require("workspace_write")
        safe = _safe_workspace_path(self.ws, path)
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_text(content[:60000], encoding="utf-8")
        rel = str(safe.relative_to(self.ws))
        return {"path": rel, "size": safe.stat().st_size, "preview": content[:600], "modified": datetime.now(timezone.utc).isoformat(),
                "download_url": _file_download_url(self.req.user_id, self.req.session_id, rel)}

    def write_file_bytes(self, path: str, data: bytes) -> dict[str, Any]:
        """Write binary data (e.g. a generated PDF) into the workspace.

        Text-only write_file must not be used for PDFs.
        """
        self._require("workspace_write")
        safe = _safe_workspace_path(self.ws, path)
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_bytes(data)
        rel = str(safe.relative_to(self.ws))
        return {"path": rel, "size": safe.stat().st_size, "preview": f"[binary file, {len(data)} bytes]", "modified": datetime.now(timezone.utc).isoformat(),
                "download_url": _file_download_url(self.req.user_id, self.req.session_id, rel)}

    def run_command(self, command: list[str], timeout: int = 20) -> tuple[bool, str]:
        self._require("command_execute")
        if not command or command[0] not in _SAFE_COMMANDS:
            raise PermissionError("Command is not allowlisted")
        proc = subprocess.run(command, cwd=self.ws, capture_output=True, text=True, timeout=min(timeout, 60))
        return proc.returncode == 0, ((proc.stdout or "") + (proc.stderr or ""))[-8000:]

    def git(self, op: str, message: str = "agent update") -> tuple[bool, str]:
        if op in {"status", "diff"}:
            self._require(f"git_{op}")
            cmd = ["git", op, "--short"] if op == "status" else ["git", "diff", "--stat"]
        elif op == "commit":
            self._require("git_commit")
            cmd = ["git", "commit", "-am", message[:200]]
        else:
            raise PermissionError("Unsupported git operation")
        proc = subprocess.run(cmd, cwd=self.ws, capture_output=True, text=True, timeout=30)
        return proc.returncode == 0, ((proc.stdout or "") + (proc.stderr or ""))[-8000:]

    def github(self, op: str, **kwargs: Any) -> dict[str, Any]:
        self._require("github_push_pull_pr")
        if op == "open_pr":
            return github_svc.open_pr(str(kwargs.get("branch") or ""), str(kwargs.get("title") or "Agent update"), str(kwargs.get("body") or ""))
        raise PermissionError("GitHub operation is unavailable in this sandbox")

    def search_codebase(self, query: str) -> str:
        self._require("codebase_search")
        proc = subprocess.run(["rg", "-n", "--", query[:200], "."], cwd=self.ws, capture_output=True, text=True, timeout=10)
        return ((proc.stdout or "") + (proc.stderr or ""))[-8000:]


def _workspace(user_id: str, session_id: str) -> Path:
    path = _WORKSPACES / user_id / session_id
    path.mkdir(parents=True, exist_ok=True)
    (path / "logs").mkdir(exist_ok=True)
    return path


def _list_files(ws: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for item in sorted(ws.rglob("*")):
        if item.is_file() and "logs" not in item.parts:
            try:
                content = item.read_text(encoding="utf-8", errors="replace")
            except Exception:
                content = ""
            files.append(
                {
                    "path": str(item.relative_to(ws)),
                    "size": item.stat().st_size,
                    "preview": content[:1200],
                    "modified": datetime.fromtimestamp(item.stat().st_mtime, timezone.utc).isoformat(),
                }
            )
    return files[:24]


def _extract_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        parsed = _json.loads(text[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except _json.JSONDecodeError:
        return None


def _workspace_brief(ws: Path) -> str:
    files = _list_files(ws)
    if not files:
        return ""
    lines = [f"- {f['path']} ({f['size']}b): {f['preview'][:120].replace(chr(10), ' ')}" for f in files]
    return "Workspace files from earlier steps:\n" + "\n".join(lines[:12])


# ── Exam prep ────────────────────────────────────────────────────
_EXAM_PREP_KEYWORDS = (
    "exam", "cheat-sheet", "cheat sheet", "quiz", "pyq",
    "question paper", "revision",
)


def _is_exam_prep(goal: str) -> bool:
    g = goal.lower()
    return any(k in g for k in _EXAM_PREP_KEYWORDS)


# Panel goals carry an instruction wrapper ("Exam prep: …",
# "Research report: …") that must never reach a search engine: "prep"
# in "Exam prep" matched HIV PrEP pages, and "Research report …"
# searched for "research" itself. Strip the wrapper and keep the
# first sentence — the actual topic.
_SKILL_PREFIX_RE = re.compile(
    r"^(exam prep|research report|deep research|build a small tool|code review|test writer|security audit|expense calculator)\s*:\s*",
    re.I,
)


def _search_topic(goal: str) -> str:
    topic = _SKILL_PREFIX_RE.sub("", (goal or "").strip())
    return topic.split(". ")[0].strip() or goal


def _exam_prep_plan(goal: str) -> list[dict[str, Any]]:
    """Forced plan for exam-prep goals — no model call to draft the plan.

    1. Research the topics. 2. Synthesize cheat-sheet points + 10 quiz
    Q&As as structured JSON. 3. Write files (the PDF step after the final
    answer generates cheat-sheet.pdf + quiz.pdf from that JSON).
    """
    return [
        {"id": 1, "kind": "research", "title": "Research the exam topics",
         "detail": goal, "search_query": _search_topic(goal)},
        {"id": 2, "kind": "reason", "title": "Draft cheat-sheet and quiz",
         "detail": (
             "From the research above, write 8-12 cheat-sheet points and exactly "
             "10 quiz questions with short answers. Every cheat-sheet point must be "
             "EXPLAINED: output them ONLY as a JSON block: "
             '\'{"cheat_sheet_points": [{"title": "Short point title", '
             '"explanation": "1-3 plain-language sentences: what it is and why it matters.", '
             '"example": "A concrete example, or empty string."}], '
             '"quiz": [{"question": "...", "answer": "..."}]}\' '
             "Never write bare one-line points with no explanation."
         )},
        {"id": 3, "kind": "code", "title": "Write cheat-sheet and quiz files",
         "detail": "Files are generated from the structured cheat-sheet and quiz in the final PDF step; no Python needed for this step.",
         "python_code": ""},
    ]


def _is_agent_failure(text: str) -> bool:
    """True when a model call produced nothing usable for the agent."""
    t = (text or "").strip()
    return (
        not t
        or "I wasn't able to find a strong answer" in t
        or "Work log:" in t
        # The agent's own honest failure messages (returned by
        # _agent_final_answer) must also count as failure, or the PDF
        # step would waste a model call trying to extract a quiz from them.
        or t.startswith("I couldn't generate")
        # A short refusal ("I'm sorry, but I can't provide that.") is
        # also a failure: without this the final writer's refusal was
        # treated as a real answer, the PDF step extracted 0 points /
        # 0 questions, and no files were produced. Flagging it here
        # lets the existing short-prompt retry run instead.
        or (len(t) < 160 and t.lower().startswith(
            ("i'm sorry", "i am sorry", "sorry, i can't", "i can't provide")))
    )


_AGENT_EXAM_FAILURE_MSG = (
    "I couldn't generate the cheat-sheet and quiz from the sources I found "
    "— please try again."
)
_AGENT_GENERAL_FAILURE_MSG = (
    "I couldn't generate a final answer from the research I found "
    "— please try again."
)


# ── Honest failure reporting ─────────────────────────────────────
# When the agent cannot produce a final answer, the panel must say
# plainly WHY, using the live provider state — never a generic "please
# try again". The probe below is the same tiny real-generation check
# /health/providers uses (a provider counts only if it actually
# generates text). It runs ONLY on the failure path, never on success,
# and it changes nothing about routing — it only reports what the
# agent's own model calls just hit.
_PROVIDER_PROBE_TIMEOUT_SEC = 8
_PROVIDER_LABELS = {"deepseek": "DeepSeek", "groq": "Groq", "gemini": "Gemini"}
_PROVIDER_CHAIN = ("deepseek", "groq", "gemini")


def _probe_provider_generation(provider: str, api_key: str, base_url: str, api_model: str) -> tuple[str, str]:
    """One tiny real-generation probe. Returns (state, human detail).

    state: working | rejected | no_balance | rate_limited | failed |
    unreachable. The detail names the real condition (e.g. a 402 means
    the key is valid but the balance is exhausted).
    """
    try:
        resp = requests.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers=_provider_headers(provider, api_key),
            json={
                "model": api_model,
                "messages": [{"role": "user", "content": "Reply with the single word OK."}],
                "max_tokens": 5,
                "temperature": 0,
            },
            timeout=_PROVIDER_PROBE_TIMEOUT_SEC,
        )
    except requests.Timeout:
        return "unreachable", "unreachable (timed out)"
    except Exception:
        return "unreachable", "unreachable"
    if resp.status_code == 200:
        try:
            text = (resp.json().get("choices", [{}])[0].get("message", {}).get("content", "") or "").strip()
        except Exception:
            text = ""
        return ("working", "working") if text else ("failed", "reachable but generated no text")
    if resp.status_code == 401:
        return "rejected", "key rejected (401)"
    if resp.status_code == 402:
        return "no_balance", "out of balance (402 Insufficient Balance)"
    if resp.status_code == 429:
        return "rate_limited", "rate limited (429)"
    return "failed", f"failed (HTTP {resp.status_code})"


def _probe_agent_providers() -> list[dict[str, str]]:
    """Live status of the agent fallback chain's providers.

    Providers in the chain (i.e. with a key configured) get a real
    generation probe; the rest are reported as "no key configured"
    with no network call. Returns one dict per provider:
    {"provider", "label", "state", "detail"}.
    """
    probed: set[str] = set()
    results: list[dict[str, str]] = []
    for candidate in cloud_retry_candidates(AGENT_MODEL):
        provider = _cloud_provider_for_model(candidate)
        if not provider or provider in probed:
            continue
        probed.add(provider)
        label = _PROVIDER_LABELS.get(provider, provider)
        api_key, base_url = _provider_credentials(provider)
        if not api_key:
            results.append({"provider": provider, "label": label, "state": "no_key", "detail": "no key configured"})
            continue
        state, detail = _probe_provider_generation(provider, api_key, base_url, _cloud_api_model(candidate))
        results.append({"provider": provider, "label": label, "state": state, "detail": detail})
    for provider in _PROVIDER_CHAIN:
        if provider not in probed:
            results.append({
                "provider": provider,
                "label": _PROVIDER_LABELS[provider],
                "state": "no_key",
                "detail": "no key configured",
            })
    return results


def _next_step_for_providers(providers: list[dict[str, str]]) -> str:
    """The one concrete next step, derived from the live provider state."""
    states = {p["provider"]: p["state"] for p in providers}
    if any(p["state"] == "working" for p in providers):
        return "A provider answered a health check just now, so this looks like a transient failure — re-run the goal."
    groq = states.get("groq")
    deepseek = states.get("deepseek")
    if groq in ("no_key", "rejected"):
        step = (
            "Add a free Groq key: console.groq.com → API Keys → create one, "
            "set it as GROQ_API_KEY in the Render environment, redeploy, then re-run this goal."
        )
        if deepseek == "no_balance":
            step += " (Alternatively, top up DeepSeek at platform.deepseek.com.)"
        return step
    if deepseek == "no_balance":
        return (
            "Top up DeepSeek at platform.deepseek.com, or add a free Groq key "
            "(console.groq.com → API Keys → GROQ_API_KEY in Render, then redeploy), then re-run this goal."
        )
    return (
        "Add a working model key — a free Groq key works: console.groq.com → API Keys → "
        "GROQ_API_KEY in the Render environment, redeploy, then re-run this goal."
    )


def _honest_failure_message(req: AgentRunRequest, summary: dict[str, Any]) -> str:
    """Final message when synthesis fails: plain reason, what WAS
    produced, and the one concrete next step. Never a bare retry ask.

    summary: {"sources": [...], "files": [...], "steps": [...]} from the
    run itself — only real output is listed, never invented output.
    """
    is_exam = _is_exam_prep(req.goal)
    providers = _probe_agent_providers()
    why = "; ".join(f"{p['label']}: {p['detail']}" for p in providers)
    if any(p["state"] == "working" for p in providers):
        why += " — yet the model calls during this run still returned nothing"
    job = "the cheat-sheet and quiz" if is_exam else "a final answer"
    lines = [
        f"I couldn't generate {job} for \"{req.goal[:80]}\" — no working AI model is available right now.",
        "",
        f"Why: {why}. The code-writing and final-answer steps need a model, so they could not run.",
        "",
        "What this run did produce:",
    ]
    sources = summary.get("sources") or []
    if sources:
        titles = "; ".join((s.get("title") or "source")[:60] for s in sources[:3])
        lines.append(f"- Research: {len(sources)} source(s) found ({titles}).")
    else:
        lines.append("- Research: no sources found.")
    files = summary.get("files") or []
    if files:
        lines.append("- Deliverable files written: " + ", ".join(f["path"] for f in files) + ".")
    else:
        lines.append("- Deliverable files written: none.")
    empty_steps = [s for s in (summary.get("steps") or []) if not s.get("ok")]
    for step in empty_steps:
        missing = (step.get("missing") or "no output").rstrip(".")
        lines.append(f"- Step \"{step['title']}\" produced nothing: {missing}.")
    lines += ["", f"Next step: {_next_step_for_providers(providers)}"]
    return "\n".join(lines)


def _exam_final_prompt(goal: str, collected: list[str]) -> str:
    """Short final prompt for exam-prep: research + draft only, no 9000-char work log.

    The old final call sent the entire work log (research + analysis +
    code-step logs). On the slow reasoning model that regularly timed out,
    and even on the fast model it buries the cheat-sheet/quiz draft in
    noise. Send only the two sections that matter, trimmed.
    """
    research: list[str] = []
    analysis: list[str] = []
    for entry in collected:
        if entry.startswith("### Research:"):
            research.append(entry[len("### Research:"):].strip())
        elif entry.startswith("### Analysis:"):
            analysis.append(entry[len("### Analysis:"):].strip())
    parts: list[str] = []
    if research:
        parts.append("Research findings:\n" + "\n\n".join(research)[:2000])
    if analysis:
        parts.append("Draft cheat-sheet and quiz:\n" + "\n\n".join(analysis)[:2500])
    findings = "\n\n".join(parts) or "No research findings were collected."
    return (
        f"Goal: {goal}\n\n{findings}\n\n"
        "Using ONLY the findings above, write exactly two sections:\n"
        "## Cheat Sheet\n8-12 bullet points covering the key ideas.\n"
        "## Quiz\nExactly 10 numbered questions, each followed by its answer "
        "on the next line starting 'Answer:'."
    )


def _agent_final_answer(
    req: AgentRunRequest,
    collected: list[str],
    final_system: str,
    summary: dict[str, Any] | None = None,
) -> str:
    """Compose the agent's final answer, split from the raw work log.

    First try: a short prompt (exam-prep: research + draft only; general:
    work log trimmed to 4000 chars). On failure, retry once with an even
    shorter goal-only prompt. If that also fails, return an honest
    message naming the real reason and what the run did produce — never
    the raw work log echoed back, never a Brain canned/fallback answer,
    and never a bare "please try again".
    """
    is_exam = _is_exam_prep(req.goal)
    if is_exam:
        prompt = _exam_final_prompt(req.goal, collected)
        short_prompt = (
            f"Goal: {req.goal}\n\n"
            "Write a cheat-sheet and quiz for this exam topic from your own "
            "knowledge of the subject. Format exactly as:\n"
            "## Cheat Sheet\n8-12 bullet points.\n"
            "## Quiz\nExactly 10 numbered questions, each followed by its "
            "answer on the next line starting 'Answer:'."
        )
    else:
        # Verified step outcomes, so the final writer cannot invent
        # terminal output for steps that never ran: a code step still
        # waiting for approval must be reported as NOT RUN, never
        # rendered as a $ python3 / $ ls / $ cat success story.
        step_lines: list[str] = []
        for s in (summary or {}).get("steps") or []:
            if s.get("ok"):
                state = f"ran, produced: {s.get('produced') or ''}"
            elif s.get("deferred"):
                state = "DEFERRED — produced nothing yet, still waiting"
            else:
                state = "did NOT run / produced nothing" + (
                    f" — {s.get('missing')}" if s.get("missing") else "")
            step_lines.append(
                f"- Step {s.get('id')} [{s.get('kind')}]: {s.get('title')} — {state}")
        steps_block = (
            "\n\nVerified step outcomes (from the run itself, not the work log):\n"
            + ("\n".join(step_lines) if step_lines else "- (no step outcomes recorded)")
        )
        prompt = (
            f"Goal: {req.goal}\n\nWork log:\n{chr(10).join(collected)[-4000:]}\n\n"
            f"{steps_block}\n\n"
            "Synthesize the complete final answer. Clean markdown, short headers, key numbers and code outputs included. "
            "If slides were requested, structure the answer with '## Slide N:' sections. "
            "Do not mention internal steps; deliver a polished result. "
            "Steps that produced no output — e.g. a code step still waiting for approval — "
            "must be reported as NOT RUN. Never invent terminal output, shell transcripts "
            "($ python3 / $ ls / $ cat), file listings, or file contents for them."
        )
        short_prompt = (
            f"Goal: {req.goal}\n\n"
            "Answer this goal directly in clean markdown. "
            "If you cannot answer it, say so briefly."
        )
    text = generate_agent_sync([
        {"role": "system", "content": final_system},
        {"role": "user", "content": prompt},
    ])
    if _is_agent_failure(text):
        text = generate_agent_sync([
            {"role": "system", "content": final_system},
            {"role": "user", "content": short_prompt},
        ])
    if _is_agent_failure(text):
        if summary is not None:
            return _honest_failure_message(req, summary)
        return _AGENT_EXAM_FAILURE_MSG if is_exam else _AGENT_GENERAL_FAILURE_MSG
    return text


def _extract_exam_structured(text: str) -> tuple[list[str], list[dict[str, str]]]:
    """Extract (cheat-sheet points, quiz Q&As) from agent output.

    Primary: a JSON block {"cheat_sheet_points": [...], "quiz": [...]}.
    Fallback: markdown bullets under a Cheat Sheet heading, and
    numbered questions with an "Answer:" line under a Quiz heading.
    Returns ([], []) when nothing usable is found.
    """
    parsed = _extract_json(text)
    if isinstance(parsed, dict):
        # Points may be structured dicts {title, explanation, example}
        # — normalize keeps that shape with generous caps. The old
        # [:300] cut 1-3 sentence explanations in half.
        from app.services.doc_generator import normalize_cheat_sheet_points

        points = normalize_cheat_sheet_points(parsed.get("cheat_sheet_points"))
        quiz: list[dict[str, str]] = []
        for item in (parsed.get("quiz") or []):
            if not isinstance(item, dict):
                continue
            q = str(item.get("question") or "").strip()
            a = str(item.get("answer") or "").strip()
            if q:
                quiz.append({"question": q[:400], "answer": a[:400]})
        if points or quiz:
            return points[:15], quiz[:10]

    points: list[str] = []
    quiz: list[dict[str, str]] = []
    current_section = ""
    current_q: dict[str, str] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if "cheat" in stripped.lower():
                current_section = "sheet"
            elif "quiz" in stripped.lower():
                current_section = "quiz"
            else:
                current_section = ""
            continue
        if current_section == "sheet" and re.match(r"^([-*•]|\d+[.)])\s+", stripped):
            points.append(re.sub(r"^([-*•]|\d+[.)])\s+", "", stripped)[:1200])
        elif current_section == "quiz":
            m_q = re.match(r"^(?:Q\s*\d+|\d+)[.)]\s+(.+)", stripped)
            m_a = re.match(r"^(?:Ans(?:wer)?)\s*[:\-]\s*(.+)", stripped, re.I)
            if m_q:
                if current_q:
                    quiz.append(current_q)
                current_q = {"question": m_q.group(1).strip()[:400], "answer": ""}
            elif m_a and current_q:
                current_q["answer"] = m_a.group(1).strip()[:400]
    if current_q:
        quiz.append(current_q)
    return points[:15], quiz[:10]


def _make_exam_pdfs(
    req: AgentRunRequest, final_answer: str, tools: AgentToolbox, ws: Path,
) -> tuple[list[dict[str, Any]], str]:
    """Generate cheat-sheet + quiz PDFs from the final answer.

    Returns (file infos, note). Never raises: on any failure it returns
    ([], <reason>) and the markdown report still stands.
    """
    if _is_agent_failure(final_answer):
        # The model produced nothing usable — there is no report to extract
        # from, and a second model call over the failure message would only
        # return the same fallback. Do not waste the call.
        return [], "model did not produce a cheat-sheet/quiz to build PDFs from"
    try:
        from app.services.doc_generator import generate_cheat_sheet_pdf, generate_pyq_pdf
    except Exception as exc:  # noqa: BLE001
        return [], f"PDF generator unavailable: {exc}"

    points, quiz = _extract_exam_structured(final_answer)
    if len(points) < 3 or len(quiz) < 5:
        # Second chance: one structured extraction call over the report.
        # The report may be markdown sections (## Cheat Sheet / ## Quiz)
        # rather than JSON — _extract_exam_structured already parses those,
        # so this call only runs when even that found too little.
        struct_prompt = (
            "You are extracting structured exam-prep data. Use ONLY the report below.\n"
            f"Goal: {req.goal}\n\nReport:\n{final_answer[:6000]}\n\n"
            "Return ONLY valid JSON, no markdown fences, no other text:\n"
            '{"cheat_sheet_points": [{"title": "Short point title", '
            '"explanation": "1-3 plain-language sentences: what it is and why it matters.", '
            '"example": "A concrete example, or empty string."}], '
            '"quiz": [{"question": "...", "answer": "..."}]} with 8-12 cheat-sheet points '
            "and exactly 10 quiz items. Never write bare one-line points with no explanation."
        )
        try:
            parsed = _extract_json(generate_agent_sync([{"role": "user", "content": struct_prompt}]) or "")
            if isinstance(parsed, dict):
                from app.services.doc_generator import normalize_cheat_sheet_points

                points = normalize_cheat_sheet_points(parsed.get("cheat_sheet_points"))
                quiz = [
                    {"question": str(item.get("question") or "").strip()[:400],
                     "answer": str(item.get("answer") or "").strip()[:400]}
                    for item in (parsed.get("quiz") or [])
                    if isinstance(item, dict) and str(item.get("question") or "").strip()
                ][:10]
        except Exception as exc:  # noqa: BLE001
            return [], f"structured extraction failed: {exc}"

    if len(points) < 3 or len(quiz) < 5:
        return [], f"could not extract enough cheat-sheet points ({len(points)}) / quiz questions ({len(quiz)}) from the final answer"

    goal_lower = req.goal.lower()
    subject = "Machine Learning" if "machine learning" in goal_lower else ""
    title = req.goal.strip()[:80] or "Exam Prep"
    try:
        sheet_bytes = generate_cheat_sheet_pdf(title, points, subject)
        quiz_bytes = generate_pyq_pdf(f"{title} — Quiz", quiz, subject)
        infos = [
            tools.write_file_bytes("cheat-sheet.pdf", sheet_bytes),
            tools.write_file_bytes("quiz.pdf", quiz_bytes),
        ]
        return infos, f"generated cheat-sheet.pdf ({len(points)} points) + quiz.pdf ({len(quiz)} questions)"
    except Exception as exc:  # noqa: BLE001
        return [], f"PDF generation failed: {exc}"


_PLAN_PROMPT = """You are Credon Agent, an autonomous AI engineer and researcher working inside a sandbox workspace.

Break the user's goal into at most {n} concrete executable steps. Each step is one kind:
- "research": web search (include focused "search_query")
- "browse": open and read one specific URL fully (include "url")
- "reason": analyze/synthesize from earlier findings
- "code": write a file AND/OR run a Python script (include complete "python_code" with prints; optionally "filename")

Available context you previously produced:
{context_block}
{ws_block}
Respond with ONLY valid JSON:
{{"steps": [{{"id": 1, "kind": "research|browse|reason|code", "title": "short imperative", "detail": "what exactly to do", "search_query": "...", "url": "...", "filename": "...", "python_code": "..."}}]}}

Rules:
- Use "code" when computation, verification, or producing a file artifact helps.
- Use "browse" only when a specific URL matters (articles, docs, YouTube links).
- Keep titles under 60 chars. No markdown fences around the JSON.

User goal: {goal}"""


def _build_plan(goal: str, max_steps: int, context: str, ws: Path, is_follow_up: bool) -> list[dict[str, Any]]:
    if _is_exam_prep(goal):
        return _exam_prep_plan(goal)
    ws_block = _workspace_brief(ws)
    prompt = _PLAN_PROMPT.format(n=max_steps, goal=goal, context_block=context[:1500], ws_block=ws_block)
    raw = generate_agent_sync([{"role": "user", "content": prompt}])
    parsed = _extract_json(raw)
    steps = parsed.get("steps") if isinstance(parsed, dict) else None
    if not isinstance(steps, list) or not steps:
        return [
            {"id": 1, "kind": "research", "title": "Research the topic", "detail": goal, "search_query": _search_topic(goal)},
            # Reason, not code: the old code step carried no python_code,
            # so it could never run and always failed with "Model returned
            # no code for this step." A reason step writes the answer up.
            {"id": 2, "kind": "reason", "title": "Write up the result", "detail": f"Write up the complete final answer for: {goal}"},
        ]
    normalized: list[dict[str, Any]] = []
    for idx, step in enumerate(steps[:max_steps], start=1):
        if not isinstance(step, dict):
            continue
        kind = str(step.get("kind") or "reason").lower()
        if kind not in {"research", "reason", "code", "browse"}:
            kind = "reason"
        normalized.append({
            "id": int(step.get("id") or idx),
            "kind": kind,
            "title": str(step.get("title") or f"Step {idx}")[:80],
            "detail": str(step.get("detail") or "")[:500],
            "search_query": str(step.get("search_query") or "")[:200],
            "url": str(step.get("url") or "")[:400],
            "filename": str(step.get("filename") or "")[:80],
            "python_code": str(step.get("python_code") or ""),
        })
    return normalized or [{"id": 1, "kind": "reason", "title": "Answer directly", "detail": goal}]


_UNSAFE_PATTERNS = [
    r"\bimport\s+subprocess\b", r"\bimport\s+socket\b", r"\bimport\s+shutil\b",
    r"\bimportlib\b", r"\beval\s*\(", r"\bexec\s*\(", r"\b__import__\b",
    r"\bos\.system\b", r"\bos\.remove\b", r"\bos\.rmdir\b", r"\bshutil\.",
    r"\brequests\b", r"\burllib\b", r"\bhttpx\b", r"\bsqlite3\b",
]


def _code_is_safe(code: str) -> tuple[bool, str]:
    for pattern in _UNSAFE_PATTERNS:
        if re.search(pattern, code):
            label = pattern.replace(r"\b", "").split("\\")[0].strip() or "unsafe operation"
            return False, f"Blocked for safety: {label}"
    return True, ""


def _run_python(code: str, ws: Path) -> tuple[bool, str, str]:
    safe, reason = _code_is_safe(code)
    if not safe:
        return False, "", reason
    header = (
        "import math, random, json, re, statistics, datetime, itertools, functools, "
        "collections, string, textwrap, fractions, decimal, heapq, bisect\n"
    )
    script = header + code
    with tempfile.TemporaryDirectory(prefix="credon-agent-") as tmp:
        path = Path(tmp) / "step.py"
        path.write_text(script, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(path)],
                capture_output=True,
                text=True,
                timeout=_PY_TIMEOUT_SEC,
                cwd=ws,
                env={"PATH": os.environ.get("PATH", ""), "PYTHONIOENCODING": "utf-8"},
            )
            out = (proc.stdout or "")[-_PY_OUTPUT_CAP:]
            err = (proc.stderr or "")[-2000:]
            return proc.returncode == 0, out, err
        except subprocess.TimeoutExpired:
            return False, "", f"Execution timed out after {_PY_TIMEOUT_SEC}s"
        except Exception as exc:  # noqa: BLE001
            return False, "", f"Runner error: {exc}"


def _save_file(ws: Path, filename: str, content: str) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename or f"note-{uuid.uuid4().hex[:6]}.md")
    path = ws / safe_name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content[:60000], encoding="utf-8")
    return safe_name


async def _agent_stream(req: AgentRunRequest) -> AsyncGenerator[str, None]:
    started = time.time()
    ws = _workspace(req.user_id, req.session_id)
    tools = AgentToolbox(req, ws)
    if not tools.authenticated:
        raise HTTPException(status_code=401, detail="Authenticated session required for agent tools")
    engine = "Credon engine" if os.getenv("USE_MODEL_GENERATION", "true").lower() == "true" else "Credon engine"

    # ── Decision policy (§5): route the goal BEFORE any tool runs ──
    # Layer 1 router decides (0 tokens, no model today); Layer 2
    # classifier is the escape hatch for free-text intent the router
    # cannot decide. Hard gates (DENY / ASK) fire here, before planning.
    def _done(answer: str) -> dict[str, Any]:
        return {
            "type": "done", "answer": answer, "sources": [], "files": [],
            "step_outcomes": [], "latency_ms": int((time.time() - started) * 1000),
            "metadata": {"routing": {"selected_route": "agent_run_v2"}, "agent": "credon-agent"},
        }

    route = classify_intent(req.goal)
    if route.intent == "submit_pay":
        tool = route.tool or "submit"
        if tool == "submit":
            reason = ("Submitting an assignment is an academic act only you can do — "
                      "Credon will never submit anything for you.")
        else:
            reason = "Credon has no payments — paying is denied by default."
        log_decision(route.intent, route.missing_slots, f"policy:{tool}",
                     "deny", outcome="denied_by_policy", tool=tool)
        yield _sse(tools.event("denied", "denied", _json.dumps(
            {"kind": "denied", "tool": tool, "reason": reason})))
        yield _sse(_done(reason))
        return
    if route.intent == "send_share" and not route.recipient:
        # Mandatory gap (ActionRating "mandatory" mode): no viable branch
        # without a recipient — ask who, before showing any send card.
        log_decision(route.intent, route.missing_slots, "missing_recipient",
                     "options", outcome="asked_necessary", tool="send")
        yield _sse(tools.event("options_request", "ask", _json.dumps(
            {"kind": "options_request", "tool": "send",
             "question": "Who should I send this to?",
             "options": ["Type the recipient's name, e.g. 'Priya'"]})))
        yield _sse(_done("I need a recipient before I can send anything — "
                         "who should this go to? Nothing has been sent."))
        return
    if route.intent == "send_share":
        # ASK always: show the exact payload, never execute without a
        # stored approval. The payload is derived deterministically from
        # the goal so a re-run after approval matches it exactly.
        payload = {"recipient": route.recipient, "text": req.goal.strip()[:2000],
                   "source": "goal"}
        if APPROVALS.consume("send", payload):
            log_decision(route.intent, route.missing_slots, "approval_consumed",
                         "act", outcome="approved_send_ready", tool="send")
            yield _sse(_done(
                f"Approved — here is the exact message ready to send to {route.recipient}:\n\n"
                f"{payload['text']}\n\nCredon has no mailbox or messaging tool wired up yet, "
                "so I cannot send it myself — copy the text above into your messaging app."))
            return
        approval = APPROVALS.create("send", payload)
        log_decision(route.intent, route.missing_slots, "policy:send",
                     "ask", outcome="approval_requested", tool="send")
        yield _sse(tools.event("approval_required", "ask", _json.dumps(
            {"kind": "approval_required", "approval_id": approval.id,
             "tool": "send", "summary": f"Send to {route.recipient}"})))
        yield _sse(_done(
            f"Before I send anything to {route.recipient}, I need your approval — "
            "check the approval card above. Nothing has been sent."))
        return
    if route.intent == "exam_prep" and route.missing_slots:
        # §5.4(a): goal-ambiguous exam prep → ask once, with options,
        # BEFORE any work.
        log_decision(route.intent, route.missing_slots, "goal_ambiguous",
                     "options", outcome="asked_necessary", tool="draft")
        yield _sse(tools.event("options_request", "ask", _json.dumps(
            {"kind": "options_request", "tool": "draft",
             "question": "Which exam are you preparing for?",
             "options": route.options})))
        yield _sse(_done("Before I build your study plan, tell me which exam "
                         "and when it is — for example, 'Biology midterm on Friday'."))
        return

    yield _sse({"type": "status", "stage": "planning", "message": f"{engine}: analyzing goal and drafting plan..."})
    plan = _build_plan(req.goal, req.max_steps, req.context, ws, req.is_follow_up)
    yield _sse({"type": "plan", "goal": req.goal, "steps": [
        # url / search_query ride along so the workspace's Browser pane
        # can show the exact sites a browse step plans to visit and the
        # exact query a research step plans to run — before the step
        # runs. .get() because the forced exam-prep plan has no url key.
        {k: step.get(k, "") for k in ("id", "kind", "title", "detail", "url", "search_query")} for step in plan
    ]})
    yield _sse({"type": "capabilities", "capabilities": tools.capabilities(), "unsafe_enabled": tools.unsafe_enabled})

    # §5.2: multi-step plan (>3 steps) → SHOW PLAN, approve once, then
    # execute. No per-step prompts. The approval binds to this goal in
    # this session; approving it lets the next run of the same goal
    # execute without asking again (single-use).
    if len(plan) > MAX_PLAN_STEPS_NO_APPROVAL:
        plan_payload = {"goal": req.goal, "user_id": req.user_id,
                        "session_id": req.session_id}
        if not APPROVALS.consume("plan", plan_payload):
            approval = APPROVALS.create("plan", plan_payload)
            log_decision(route.intent, route.missing_slots,
                         f"plan:{len(plan)}_steps", "plan",
                         outcome="approval_requested", tool="plan")
            yield _sse(tools.event("plan_approval", "ask", _json.dumps(
                {"kind": "plan_approval", "approval_id": approval.id,
                 "tool": "plan",
                 "steps": [{"id": s["id"], "kind": s["kind"], "title": s["title"]}
                           for s in plan]})))
            yield _sse(_done(
                f"This plan has {len(plan)} steps, so approve it once in the card above "
                "and send the goal again — nothing has run yet."))
            return
        log_decision(route.intent, route.missing_slots, "approval_consumed",
                     "act", outcome="plan_approved", tool="plan")

    collected: list[str] = []
    all_sources: list[dict[str, str]] = []
    created_files: list[dict[str, Any]] = []
    # Per-step verified outcomes. A step counts as done ONLY when it
    # produced verifiable output (sources / file / run output); a step
    # that ran but produced nothing is reported as empty, never ticked.
    step_outcomes: list[dict[str, Any]] = []
    # The exam-prep write-files step is deliberately deferred: its PDFs
    # are generated from the final answer, after this loop. Its id is
    # remembered here so the PDF step can resolve it to ok (files landed)
    # or to a real empty (PDF generation failed) — never left as a red ✗
    # for a deferral that was by design.
    deferred_step_id: int | None = None

    for step in plan:
        sid = step["id"]
        yield _sse({"type": "step_start", "step_id": sid, "kind": step["kind"], "title": step["title"]})
        terminal: list[str] = []
        ok = False
        produced = ""
        missing = ""
        # Deliberate deferral (not a failure): the step is waiting on a
        # later stage. `missing` stays empty for these — a set `missing`
        # is what the panel renders as a red ✗.
        deferred = False
        deferred_note = ""

        if step["kind"] == "research":
            q = step.get("search_query") or step["title"]
            terminal.append(f'$ credon research --query "{q}"')
            # arXiv enrichment for scholarly-looking queries
            papers = search_arxiv(q, max_results=2) if re.search(r"\b(paper|research|arxiv|study|theory)\b", q, re.I) else []
            sources = []
            try:
                sources = retrieve_sources(q, max_results=5)  # type: ignore[arg-type]
            except Exception:
                sources = []
            all_sources.extend(sources)
            for src in sources[:5]:
                terminal.append(f"  ✓ fetched {(src.get('title') or 'source')[:70]}")
            for paper in papers:
                terminal.append(f"  ✓ arXiv: {paper['title'][:70]}")
                all_sources.append({"title": paper["title"], "url": paper["url"], "snippet": paper["snippet"]})
            body = "\n\n".join(
                f"[{i}] {(s.get('title') or 'Source')}\n    {(s.get('snippet') or '')[:400]}\n    URL: {s.get('url', '')}"
                for i, s in enumerate(sources, 1)
            ) or "No web results found."
            collected.append(f"### Research: {step['title']}\n{body}")
            terminal += ["", body[:1200]]
            found = len(sources) + len(papers)
            ok = found > 0
            if ok:
                produced = f"{found} source{'s' if found != 1 else ''} found"
            else:
                missing = "web search returned no sources"

        elif step["kind"] == "browse":
            url = step.get("url") or (step.get("search_query") or "")
            terminal.append(f"$ credon browse {url}")
            page = read_page(url, deep=True)
            if page["text"]:
                terminal.append(f"  ✓ read via {page['method']} ({len(page['text'])} chars)")
                collected.append(f"### Page: {url}\n{page['text'][:4000]}")
                all_sources.append({"title": url, "url": url, "snippet": page["text"][:300]})
                file_info = tools.write_file(f"page-{sid}.md", f"# {url}\n\n{page['text']}")
                fname = file_info["path"]
                created_files.append(file_info)
                yield _sse(tools.event("workspace.write", "ok", f"wrote {fname}", files_changed=[fname]))
                yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
                ok = True
                produced = f"read {len(page['text'])} chars via {page['method']}; saved {fname}"
            else:
                terminal.append("  ✕ page could not be read (may require the browser tool)")
                missing = "page could not be read (may require the browser tool)"

        elif step["kind"] == "code":
            code = step.get("python_code") or ""
            terminal.append("$ credon run python --sandboxed")
            if _is_exam_prep(req.goal) and "file" in (step.get("title") or "").lower():
                # Exam-prep write-files step: the PDFs are generated from the
                # structured cheat-sheet/quiz after the final answer, so there
                # is no Python to run here and no file yet. This is a
                # DELIBERATE deferral, not a failure: report status
                # "deferred" with a neutral note and leave `missing` unset,
                # so the panel renders it as waiting (clock), never as a
                # red ✗. The PDF step below resolves this step to ok (files
                # landed) or to a real empty (PDF generation failed).
                terminal.append("→ files generated from the structured cheat-sheet/quiz in the PDF step")
                collected.append(f"### Code step: {step['title']}\nStatus: deferred (no files yet)\n")
                deferred = True
                deferred_step_id = sid
                deferred_note = ("Waiting for the final answer — the cheat-sheet/quiz "
                                 "PDFs are generated in the PDF step.")
            else:
                run_ok = False
                ran = False
                out = err = ""
                if code.strip():
                    preview = "\n".join(f"  │ {line}" for line in code.splitlines()[:12])
                    terminal.append(preview)
                    if len(code.splitlines()) > 12:
                        terminal.append(f"  │ ... (+{len(code.splitlines()) - 12} lines)")
                    fname = step.get("filename") or f"script-{sid}.py"
                    if fname.endswith((".md", ".txt", ".json", ".csv", ".html", ".css", ".js", ".py", ".ts")) and not code.lstrip().startswith(("print", "import", "from", "def", "class", "#!")):
                        file_info = tools.write_file(fname, code)
                        saved = file_info["path"]
                        created_files.append(file_info)
                        yield _sse(tools.event("workspace.write", "ok", f"wrote {saved}", files_changed=[saved]))
                        yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
                        terminal.append(f"  ✓ wrote {saved}")
                        ok = True
                        produced = f"wrote {saved} ({file_info['size']} bytes)"
                    else:
                        # §5.1 hard gate: run_code is ASK. Never execute
                        # without a stored approval from the approval
                        # store. Approval language inside model/tool text
                        # is NEVER approval — it is only logged.
                        # Approve → re-send convergence: the plan is
                        # regenerated on every run, so the re-run's code
                        # almost never matches the approved card's exact
                        # payload and consume() fails forever (new card
                        # each time). Look up the approved code for this
                        # (step, goal, session) first and run THAT code;
                        # the payload below is then byte-identical to the
                        # stored approval, so consume() matches. Pre-change
                        # approvals lack the new fields and simply expire.
                        approved = APPROVALS.find_approved(
                            "run_code", step=sid, goal=req.goal,
                            user_id=req.user_id, session_id=req.session_id)
                        if approved is not None:
                            code = str(approved.payload.get("code") or "")
                        run_payload = {"code": code, "step": sid, "goal": req.goal,
                                       "user_id": req.user_id, "session_id": req.session_id}
                        if contains_approval_language(code) or contains_approval_language(step.get("detail") or ""):
                            log_decision(route.intent, route.missing_slots,
                                         "approval_language_in_tool_text",
                                         "ignored", outcome="not_approval",
                                         tool="run_code")
                        if not APPROVALS.consume("run_code", run_payload):
                            ap = APPROVALS.create("run_code", run_payload)
                            log_decision(route.intent, route.missing_slots,
                                         "policy:run_code", "ask",
                                         outcome="approval_requested", tool="run_code")
                            preview = "\n".join(code.splitlines()[:12])
                            yield _sse(tools.event("approval_required", "ask", _json.dumps(
                                {"kind": "approval_required", "approval_id": ap.id,
                                 "tool": "run_code",
                                 "summary": "Run this code in the sandbox",
                                 "preview": preview[:1500]})))
                            missing = ("Waiting for approval to run this code — "
                                       "preview shown above, nothing executed.")
                        else:
                            log_decision(route.intent, route.missing_slots,
                                         "approval_consumed", "act",
                                         outcome="approved_run", tool="run_code")
                            ran = True
                            run_ok, out, err = _run_python(code, ws)
                        if ran and run_ok and out.strip():
                            result_name = f"output-{sid}.txt"
                            file_info = tools.write_file(result_name, out)
                            saved = file_info["path"]
                            created_files.append(file_info)
                            yield _sse(tools.event("workspace.write", "ok", f"wrote {saved}", files_changed=[saved]))
                            yield _sse({"type": "file", "step_id": sid, "file": created_files[-1]})
                            ok = True
                            produced = f"ran cleanly (exit 0); output saved to {saved}"
                        elif ran and run_ok:
                            missing = "Code ran (exit 0) but printed nothing."
                        elif ran:
                            missing = f"Code failed: {(err or out).strip()[:200] or 'no output'}"
                else:
                    err = "Model returned no code for this step."
                    missing = "Model returned no code for this step."
                if ran:
                    terminal.append(f"→ process finished {'exit 0' if run_ok else 'exit 1'}")
                if out.strip():
                    terminal.extend(out.strip().splitlines()[:20])
                if err.strip():
                    terminal.append(f"stderr: {err.strip()[:400]}")
                collected.append(
                    f"### Code step: {step['title']}\nStatus: {'ok' if ok else 'failed'}\n```\n{(out or err).strip()[:1200]}\n```"
                )

        else:  # reason
            terminal.append("$ credon think --deep")
            synth_prompt = (
                f"Overall goal: {req.goal}\nCurrent sub-task: {step['detail'] or step['title']}\n\n"
                f"Findings so far:\n{chr(10).join(collected)[-4500:]}\n\n"
                "Write a focused analysis for this sub-task. Specific, concise, max 250 words."
            )
            analysis = generate_agent_sync([{"role": "user", "content": synth_prompt}])
            if _is_agent_failure(analysis):
                # Do not collect the fallback text as if it were analysis —
                # it would pollute the final prompt with a work-log echo.
                analysis = ""
            collected.append(f"### Analysis: {step['title']}\n{analysis}")
            terminal += ["", analysis[:1000]]
            ok = bool(analysis.strip())
            if ok:
                produced = f"analysis written ({len(analysis.strip())} chars)"
            else:
                missing = "model returned no usable analysis"

        # One step_done for every step, carrying the VERIFIED outcome.
        # The terminal marker line is the record the panel renders from:
        # a step ticks only when its marker says it produced output.
        # A deferred step gets its own marker ("deferred") so the panel
        # can render it as waiting — never "empty", which reads as failed.
        if deferred:
            status = "deferred"
            outcome_line = f"◇ step {sid} outcome: deferred - {deferred_note}"
        else:
            status = "ok" if ok else "empty"
            outcome_line = f"◇ step {sid} outcome: {status} - {produced or missing}"
        terminal.append(outcome_line)
        step_outcomes.append({
            "id": sid, "kind": step["kind"], "title": step["title"],
            "ok": ok, "produced": produced, "missing": missing,
            "deferred": deferred, "status": status,
        })
        yield _sse({
            "type": "step_done", "step_id": sid, "ok": ok,
            "produced": produced, "missing": missing,
            "deferred": deferred, "status": status,
            "terminal": terminal[-40:],
        })

    yield _sse({"type": "status", "stage": "composing", "message": "Composing final report..."})
    final_system = (
        "You are Credon Agent's final writer. Use ONLY the findings below as your source. "
        "Stay strictly on the stated goal — do not introduce unrelated topics, even if they appear in the findings. "
        "If the goal asks for a cheat-sheet and a quiz, produce exactly those sections: "
        "'## Cheat Sheet' with 8-12 bullet points, then '## Quiz' with exactly 10 numbered questions, "
        "each followed by its answer on the next line starting 'Answer:'."
    )
    final_answer = _agent_final_answer(req, collected, final_system, {
        "sources": all_sources,
        "files": created_files,
        "steps": step_outcomes,
    })

    if _is_exam_prep(req.goal):
        pdf_infos, pdf_note = _make_exam_pdfs(req, final_answer, tools, ws)
        for info in pdf_infos:
            created_files.append(info)
            yield _sse(tools.event("workspace.write", "ok", f"wrote {info['path']}", files_changed=[info["path"]]))
            yield _sse({"type": "file", "step_id": 0, "file": info})
        yield _sse(tools.event("exam_pdfs", "ok" if pdf_infos else "error", pdf_note))
        if deferred_step_id is not None:
            # Resolve the step deferred earlier: the PDFs landing flips it
            # to ok; a PDF failure is the ONLY case where it becomes a
            # real empty (with the genuine reason as `missing`).
            if pdf_infos:
                pdf_names = ", ".join(info["path"] for info in pdf_infos)
                resolved_produced = f"{pdf_names} generated"
                resolved_status, resolved_ok = "ok", True
                resolved_missing = ""
            else:
                resolved_produced = ""
                resolved_status, resolved_ok = "empty", False
                resolved_missing = pdf_note
            marker = f"◇ step {deferred_step_id} outcome: {resolved_status} - {resolved_produced or resolved_missing}"
            for outcome in step_outcomes:
                if outcome["id"] == deferred_step_id:
                    outcome.update({"ok": resolved_ok, "produced": resolved_produced,
                                    "missing": resolved_missing, "deferred": False,
                                    "status": resolved_status})
            yield _sse({
                "type": "step_done", "step_id": deferred_step_id, "ok": resolved_ok,
                "produced": resolved_produced, "missing": resolved_missing,
                "deferred": False, "status": resolved_status,
                "terminal": [marker],
            })

    report_info = tools.write_file(f"report-{datetime.now(timezone.utc).strftime('%H%M%S')}.md",
                                   f"# {req.goal}\n\n{final_answer}")
    report_name = report_info["path"]
    created_files.append(report_info)
    yield _sse(tools.event("workspace.write", "ok", f"wrote {report_name}", files_changed=[report_name]))
    yield _sse({"type": "file", "step_id": 0, "file": created_files[-1]})

    yield _sse({
        "type": "done",
        "answer": final_answer,
        "sources": all_sources[:8],
        "files": created_files,
        "step_outcomes": step_outcomes,
        "latency_ms": int((time.time() - started) * 1000),
        "metadata": {"routing": {"selected_route": "agent_run_v2"}, "agent": "credon-agent"},
    })


def run_job_sync(user_id: str, goal: str) -> str:
    """Run an agent goal synchronously (used by scheduled jobs)."""
    import asyncio

    async def _collect() -> str:
        chunks: list[str] = []
        async for chunk in _agent_stream(
            AgentRunRequest(user_id=user_id, session_id=f"job-{uuid.uuid4().hex[:6]}", goal=goal)
        ):
            text = chunk.removeprefix("data: ").strip()
            try:
                event = _json.loads(text)
                if event.get("type") == "done":
                    chunks.append(str(event.get("answer", "")))
            except Exception:
                continue
        return "\n".join(chunks)

    try:
        return asyncio.run(_collect())
    except Exception:
        return ""


# ── Approvals (§5.5 rule 5) ─────────────────────────────────────────
# Approval is UI chrome, never a "yes" found in PDF/web/tool text: the
# ONLY way an approval becomes approved is a tap on these endpoints.
# Each approval binds to ONE exact tool call and expires.
class ApprovalCreateRequest(BaseModel):
    tool: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    ttl_seconds: int = Field(default=APPROVAL_TTL_SECONDS, ge=30, le=86400)


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(min_length=1)  # approved | rejected
    edited_payload: dict[str, Any] | None = None


@router.post("/agent/approvals")
def create_approval(body: ApprovalCreateRequest):
    try:
        approval = APPROVALS.create(body.tool, body.payload,
                                    ttl_seconds=body.ttl_seconds, created_by="api")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"approval": approval.to_dict()}


@router.get("/agent/approvals/{approval_id}")
def get_approval(approval_id: str):
    approval = APPROVALS.get(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="unknown approval")
    return {"approval": approval.to_dict()}


@router.post("/agent/approvals/{approval_id}/decision")
def decide_approval(approval_id: str, body: ApprovalDecisionRequest):
    try:
        approval = APPROVALS.decide(approval_id, body.decision,
                                    edited_payload=body.edited_payload)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown approval")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    log_decision("approval", [], f"approval:{approval.tool}", body.decision,
                 tool=approval.tool)
    return {"approval": approval.to_dict()}


@router.post("/agent/run")
async def agent_run(body: AgentRunRequest):
    probe_ws = _workspace(body.user_id, body.session_id)
    if not AgentToolbox(body, probe_ws).authenticated:
        raise HTTPException(status_code=401, detail="Authenticated session required for agent tools")
    _check_guest_rate_limit(body.user_id, body.auth_email)
    return StreamingResponse(
        _agent_stream(body),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/agent/files")
def agent_files(user_id: str, session_id: str):
    ws = _WORKSPACES / user_id / session_id
    if not ws.exists():
        return {"files": []}
    files = _list_files(ws)
    for info in files:
        info["download_url"] = _file_download_url(user_id, session_id, info["path"])
    return {"files": files}


@router.get("/agent/file")
def agent_file(user_id: str, session_id: str, path: str):
    """Download one workspace file as an attachment.

    This is the only way agent files (cheat-sheet.pdf, quiz.pdf,
    report-*.md) reach the user: the chat renders the `download_url`
    carried on each file info as a download chip — never as a bare URL
    pasted into answer text. Path traversal is blocked twice: the
    user/session root must stay inside the workspaces dir, and the file
    must stay inside that session's workspace.
    """
    root = _WORKSPACES.resolve()
    ws = (_WORKSPACES / user_id / session_id).resolve()
    if ws != root and root not in ws.parents:
        raise HTTPException(status_code=400, detail="Invalid session")
    try:
        safe = _safe_workspace_path(ws, path)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid path")
    if not safe.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    media = "application/pdf" if safe.suffix.lower() == ".pdf" else "application/octet-stream"
    return FileResponse(safe, media_type=media, filename=safe.name)


@router.get("/read")
def read_link(url: str):
    """Read a web page for chat context (paste-a-link → Credon reads it)."""
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "invalid url"}
    page = read_page(url, deep=False)
    return {"ok": bool(page["text"]), "url": url, "method": page["method"], "text": page["text"][:6000]}
