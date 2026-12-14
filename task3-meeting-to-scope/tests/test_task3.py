"""Unit and integration tests for Task 3: Meeting to Scope of Work."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from agents.pipeline import chunk_transcript, run_full_project_pipeline
from app.database import get_conn, init_db
from app.kb_client import KBCheckResult
from app.llm_adapter import LLMResult
from app.main import app
from scope_diff.comparator import compare_against_approved_baseline
from transcripts.seed_transcripts import seed_default_projects


def test_seed_three_transcripts_and_chunk_long_transcript(tmp_path: Path) -> None:
    db = tmp_path / "t3.db"
    init_db(db)
    res = seed_default_projects(db_path=db)
    assert res["total_transcripts"] == 3

    long_text = "\n".join(f"[00:{i:02d}] Speaker: Requirement detail number {i} with enough words to test chunking boundaries cleanly." for i in range(90))
    chunks = chunk_transcript(long_text, max_words=200)
    assert len(chunks) >= 3


@pytest.mark.asyncio
async def test_multi_agent_pipeline_baseline_approval_and_followup_diff(tmp_path: Path) -> None:
    db = tmp_path / "t3.db"
    init_db(db)
    seed_default_projects(db_path=db)

    with get_conn(db) as conn:
        t_rows = conn.execute("SELECT id, project_id, meeting_label FROM transcripts WHERE project_id = 1 ORDER BY id ASC").fetchall()
        tr_a_id = int(t_rows[0]["id"])
        tr_c_id = int(t_rows[1]["id"])

    analyst_json_a = json.dumps({
        "requirements": [
            {
                "req_code": "REQ-001",
                "description": "Configure social media links in footer",
                "source_quote": "Make sure our Facebook, Instagram, and LinkedIn links are configured",
                "speaker": "Client (Marcus)",
                "status": "confirmed",
                "priority": "must-have",
                "is_inferred": False,
                "dependencies": "Client provides URLs",
                "acceptance_criteria": "Social icons appear in footer and link correctly",
            },
            {
                "req_code": "REQ-002",
                "description": "Add admin CSV export button for weekly leads",
                "source_quote": "include a CSV export button on the admin dashboard",
                "speaker": "Client (Marcus)",
                "status": "confirmed",
                "priority": "must-have",
                "is_inferred": False,
                "dependencies": "",
                "acceptance_criteria": "Admin downloads CSV of weekly leads",
            },
        ],
        "open_questions": ["Which 6 certifications are needed?"],
        "timeline_constraints": ["Launch before November 15th"],
    })
    feasibility_json = json.dumps({"feasibility_class": "existing_config", "feasibility_notes": "Built-in Social Media tab in General Settings."})
    scope_json = json.dumps({
        "project_objective": "Improve search and footer social links.",
        "current_problem": "Search and mobile UX need improvement.",
        "agreed_requirements": ["REQ-001", "REQ-002"],
        "proposed_solution": "Use built-in settings plus targeted widget updates.",
        "deliverables": [{"req_code": "REQ-001", "deliverable": "Social links", "feasibility_class": "existing_config", "acceptance_criteria": "Links visible"}],
        "exclusions": ["Native mobile app"],
        "assumptions_and_dependencies": ["Client supplies URLs"],
        "client_responsibilities": ["Provide social URLs"],
        "open_questions_and_risks": ["Confirm 6 certifications"],
    })
    est_json = json.dumps({
        "tasks": [
            {"req_code": "REQ-001", "task_name": "Configure social links", "category": "config", "low_hours": 1.0, "likely_hours": 1.5, "high_hours": 2.0, "reasoning": "Built-in setting"},
            {"req_code": "REQ-002", "task_name": "Build CSV export", "category": "backend", "low_hours": 4.0, "likely_hours": 6.0, "high_hours": 8.0, "reasoning": "Custom query"},
        ]
    })

    seq_responses = [
        LLMResult(analyst_json_a, "groq", "llama-3.3-70b-versatile", 100, 100, 50.0, 0.0, 0),
        LLMResult(feasibility_json, "groq", "llama-3.1-8b-instant", 50, 30, 20.0, 0.0, 0),
        LLMResult(feasibility_json, "groq", "llama-3.1-8b-instant", 50, 30, 20.0, 0.0, 0),
        LLMResult(scope_json, "groq", "llama-3.3-70b-versatile", 120, 120, 60.0, 0.0, 0),
        LLMResult(est_json, "groq", "llama-3.3-70b-versatile", 120, 100, 60.0, 0.0, 0),
        LLMResult("# Proposal\n\nEstimated likely hours: 7.5h", "groq", "llama-3.3-70b-versatile", 150, 150, 70.0, 0.0, 0),
    ]

    kb_mock = KBCheckResult(ok=True, status="answered", answer="Built-in via Settings > General Settings > Social Media", sources=[{"title": "Social Media", "url": "https://support.brilliantdirectories.com/x"}])

    with patch("agents.pipeline.check_knowledge_brain", new=AsyncMock(return_value=kb_mock)), \
         patch("agents.pipeline.chat_completion", new=AsyncMock(side_effect=seq_responses)):
        out1 = await run_full_project_pipeline(1, tr_a_id, db_path=db)

    assert out1.version == 1
    assert out1.likely_hours == 7.5

    # Approve v1 as baseline
    with get_conn(db) as conn:
        conn.execute("UPDATE scope_documents SET status = 'approved', approved_by = 'lead', approved_at = 'now' WHERE id = ?", (out1.scope_doc_id,))
        conn.execute("UPDATE projects SET approved_baseline_version = 1 WHERE id = 1")

    # Follow-up Meeting C removes CSV export and adds Instant Quote calculator
    analyst_json_c = json.dumps({
        "requirements": [
            {
                "req_code": "REQ-001",
                "description": "Add Verified Instant Quote calculator popup with SMS alert",
                "source_quote": "brand new Verified Instant Quote popup form",
                "speaker": "Client (Marcus)",
                "status": "confirmed",
                "priority": "must-have",
                "is_inferred": False,
                "dependencies": "Twilio SMS",
                "acceptance_criteria": "Calculates price and sends SMS",
            }
        ],
        "open_questions": [],
        "timeline_constraints": ["Phase 1 live by November 5th"],
    })
    diff_json = json.dumps({
        "added": [{"req_code": "REQ-001", "summary": "Instant Quote popup + SMS", "out_of_scope": True, "impact": "+10h"}],
        "modified": [{"baseline_req": "Timeline", "new_req": "Nov 5th", "change_summary": "10 days earlier", "impact": "High schedule risk"}],
        "removed": [{"baseline_req": "REQ-002", "summary": "Admin CSV export removed"}],
        "out_of_scope_flags": ["Instant Quote calculator + SMS requires extra change-order quote"],
        "recommendation": "Issue Change Order #1 and confirm Nov 5 timeline feasibility.",
    })

    seq_c = [
        LLMResult(analyst_json_c, "groq", "llama-3.3-70b-versatile", 100, 100, 50.0, 0.0, 0),
        LLMResult(feasibility_json, "groq", "llama-3.1-8b-instant", 50, 30, 20.0, 0.0, 0),
        LLMResult(scope_json, "groq", "llama-3.3-70b-versatile", 100, 100, 50.0, 0.0, 0),
        LLMResult(est_json, "groq", "llama-3.3-70b-versatile", 100, 100, 50.0, 0.0, 0),
        LLMResult("# Revised Proposal", "groq", "llama-3.3-70b-versatile", 100, 100, 50.0, 0.0, 0),
    ]
    with patch("agents.pipeline.check_knowledge_brain", new=AsyncMock(return_value=kb_mock)), \
         patch("agents.pipeline.chat_completion", new=AsyncMock(side_effect=seq_c)):
        out2 = await run_full_project_pipeline(1, tr_c_id, db_path=db)

    with patch("scope_diff.comparator.chat_completion", new=AsyncMock(return_value=LLMResult(diff_json, "groq", "llama-3.3-70b-versatile", 90, 90, 40.0, 0.0, 0))):
        report = await compare_against_approved_baseline(1, out2.version, db_path=db)

    assert report["baseline_version"] == 1
    assert len(report["added"]) == 1
    assert len(report["removed"]) == 1
    assert len(report["out_of_scope_flags"]) == 1


def test_human_approval_gate_blocks_unapproved_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "t3_api.db"
    from app import config as cfg

    monkeypatch.setattr(cfg.settings, "db_path", db)
    init_db(db)
    seed_default_projects(db_path=db)

    with get_conn(db) as conn:
        cur = conn.execute(
            "INSERT INTO scope_documents (project_id, transcript_id, version, scope_json, tasks_json, proposal_markdown, status, created_at) VALUES (1, 1, 1, '{}', '[]', '# Draft', 'draft', 'now')"
        )
        doc_id = int(cur.lastrowid)

    client = TestClient(app)
    resp = client.post("/projects/1/send", json={"scope_doc_id": doc_id})
    assert resp.status_code == 403

    approve_resp = client.post("/projects/1/approve", json={"scope_doc_id": doc_id, "reviewer": "Tech Lead"})
    assert approve_resp.status_code == 200

    send_ok = client.post("/projects/1/send", json={"scope_doc_id": doc_id})
    assert send_ok.status_code == 200
