"""Worker 15 (final-sweep audit A) regressions: Refinery claim keys,
scheduled-job validation + failure marking, document round-trips.

Probed live 3 Dec 2026 before fixing:
- Paris-vs-Lyon in the SUBJECT-first shape ("Paris is the capital of
  France ... and the seat of government") was never flagged: the
  trailing clause polluted the thing key, so the synthesis asserted
  BOTH capitals as the "best answer".
- POST /api/v1/schedule accepted an unparseable run_at with 200, and
  run_due_jobs marked the agent's honest no-model reply ("I couldn't
  generate a final answer ... no working AI model is available") as
  "done" with an empty last_error.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routes import platform as platform_mod
from app.services.doc_formats import read_document_bytes, write_pptx, write_xlsx

client = TestClient(app, raise_server_exceptions=False)

_JOBS_FILE = Path(platform_mod.__file__).resolve().parents[2] / "data" / "scheduled_jobs.json"


@pytest.fixture()
def _isolated_jobs_file():
    """Back up the jobs file; tests must not leak probe jobs into it."""
    existed = _JOBS_FILE.exists()
    backup = _JOBS_FILE.read_bytes() if existed else None
    _JOBS_FILE.write_text("[]", encoding="utf-8")
    try:
        yield
    finally:
        if backup is None:
            _JOBS_FILE.unlink(missing_ok=True)
        else:
            _JOBS_FILE.write_bytes(backup)


# ── Refinery ─────────────────────────────────────────────────────

def _refine(answers):
    return client.post(
        "/api/v1/refinery/run",
        json={
            "user_id": "test",
            "question": "What is the capital of France?",
            "intent": "Give the name of the capital city, nothing else",
            "answers": answers,
        },
    )


def test_refinery_subject_first_contradiction_detected():
    """Same claim, subject-first wording, trailing clause: must flag."""
    r = _refine([
        {
            "source": "ChatGPT",
            "text": (
                "The capital of France is Paris. Paris is the capital city of France, "
                "located in the north of the country on the river Seine. It is the "
                "largest city and the political centre."
            ),
        },
        {
            "source": "Claude",
            "text": (
                "The capital of France is Lyon. Lyon is the capital city of France and "
                "the seat of government, a major city in the east of France with a long "
                "history as a centre of trade."
            ),
        },
    ])
    assert r.status_code == 200
    data = r.json()
    assert data["judging_mode"] == "rules"
    named = [c for c in data["contradictions"] if c["kind"] == "named_value"]
    assert named, "Paris-vs-Lyon contradiction was not detected"
    assert {v["value"] for v in named[0]["values"]} == {"Paris", "Lyon"}
    # Tie on support: BOTH disputed claim sentences stay out of the
    # best answer — it must not assert two capitals at once.
    synth = data["synthesis"]["text"]
    assert "Paris is the capital" not in synth
    assert "Lyon is the capital" not in synth
    assert "disagree" in data["synthesis"]["verdict"]


def test_refinery_rules_note_says_score_is_not_correctness():
    r = _refine([
        {"source": "A", "text": "The capital of France is Paris. Paris is a large city in France with many museums and a famous tower."},
        {"source": "B", "text": "The capital of France is Lyon. Lyon is a large city in France known for its food and old town."},
    ])
    assert r.status_code == 200
    note = r.json()["judging_note"]
    assert "NOT a correctness verdict" in note
    assert "wrong answer" in note


def test_refinery_wrong_answer_can_score_like_right_one():
    """Documents the heuristic's limit: identical wording, opposite fact."""
    r = _refine([
        {"source": "A", "text": "The capital of France is Paris. Paris is the capital city of France, located in the north of the country on the river Seine. It is the largest city and the political centre."},
        {"source": "B", "text": "The capital of France is Lyon. Lyon is the capital city of France, located in the east of the country on the river Rhone. It is the largest city and the political centre."},
    ])
    assert r.status_code == 200
    scores = {res["source"]: res["score"] for res in r.json()["results"]}
    assert scores["A"] == scores["B"], "same wording must score the same — wording, not truth"


# ── Scheduled jobs ───────────────────────────────────────────────

def test_schedule_rejects_unparseable_run_at(_isolated_jobs_file):
    r = client.post(
        "/api/v1/schedule",
        json={"user_id": "t-user", "goal": "valid goal here", "run_at": "not-a-date", "repeat": "once"},
    )
    assert r.status_code == 400
    assert "run_at" in r.json()["detail"]


def test_schedule_create_list_delete_round_trip(_isolated_jobs_file):
    r = client.post(
        "/api/v1/schedule",
        json={"user_id": "t-user", "goal": "remind me to revise", "run_at": "2999-01-01T00:00:00Z", "repeat": "once"},
    )
    assert r.status_code == 200
    job_id = r.json()["id"]
    listed = client.get("/api/v1/schedule/t-user").json()["jobs"]
    assert [j["id"] for j in listed] == [job_id]
    assert client.delete(f"/api/v1/schedule/{job_id}").status_code == 200
    assert client.delete(f"/api/v1/schedule/{job_id}").status_code == 404


def test_run_due_jobs_marks_no_model_reply_as_error(_isolated_jobs_file, monkeypatch):
    """The agent's honest failure reply is not a finished job."""
    import app.routes.agent as agent_mod

    monkeypatch.setattr(
        agent_mod,
        "run_job_sync",
        lambda user_id, goal: (
            "I couldn't generate a final answer for \"say hello\" — no working AI model "
            "is available right now.\nWhy: DeepSeek: no key configured."
        ),
    )
    r = client.post(
        "/api/v1/schedule",
        json={"user_id": "t-user", "goal": "say hello test", "run_at": "2020-01-01T00:00:00Z", "repeat": "once"},
    )
    assert r.status_code == 200
    assert platform_mod.run_due_jobs() == 1
    jobs = client.get("/api/v1/schedule/t-user").json()["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["status"] == "error"
    assert "no working AI model" in jobs[0]["last_error"]
    assert "couldn't generate" in jobs[0]["result_preview"]


def test_run_due_jobs_marks_real_answer_done(_isolated_jobs_file, monkeypatch):
    import app.routes.agent as agent_mod

    monkeypatch.setattr(agent_mod, "run_job_sync", lambda user_id, goal: "Here is your revision plan for today.")
    r = client.post(
        "/api/v1/schedule",
        json={"user_id": "t-user", "goal": "make a plan", "run_at": "2020-01-01T00:00:00Z", "repeat": "once"},
    )
    assert r.status_code == 200
    assert platform_mod.run_due_jobs() == 1
    jobs = client.get("/api/v1/schedule/t-user").json()["jobs"]
    assert jobs[0]["status"] == "done"
    assert jobs[0]["last_error"] == ""


# ── Documents round-trip ─────────────────────────────────────────

def test_xlsx_object_rows_round_trip():
    data = write_xlsx("T", [{"Name": "Asha", "Marks": 90}, {"Name": "Ravi", "Marks": 80}])
    out = read_document_bytes(data, "t.xlsx")
    assert out["sheets"][0]["rows"] == [["Name", "Marks"], ["Asha", "90"], ["Ravi", "80"]]
    assert "Asha | 90" in out["text"]


def test_pptx_markdown_string_round_trip():
    data = write_pptx("P", "## Slide One\n- a\n- b\n## Slide Two\n- c")
    out = read_document_bytes(data, "t.pptx")
    assert len(out["slides"]) == 2
    assert "Slide One" in out["text"] and "Slide Two" in out["text"]


def test_documents_api_rejects_bogus_docx():
    r = client.post(
        "/api/v1/documents/read",
        files={"file": ("t.docx", b"not a zip", "application/octet-stream")},
    )
    assert r.status_code == 400
