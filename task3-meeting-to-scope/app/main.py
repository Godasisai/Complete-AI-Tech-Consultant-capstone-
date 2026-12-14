"""FastAPI entrypoint for Task 3: Meeting to Scope of Work."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agents.pipeline import run_full_project_pipeline
from app.config import settings
from app.database import get_conn, init_db
from scope_diff.comparator import compare_against_approved_baseline
from transcripts.seed_transcripts import seed_default_projects


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_default_projects()
    yield


app = FastAPI(
    title="AI Tech Consultant — Task 3: Meeting to Scope of Work",
    version="1.0.0",
    description="Multi-agent pipeline turning client transcripts into feasibility-checked scopes, hour estimates, proposals, and baseline diffs.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreateProjectRequest(BaseModel):
    client_name: str = Field(..., min_length=2, max_length=200)
    project_name: str = Field(..., min_length=2, max_length=200)
    hourly_rate: float = Field(default=settings.default_hourly_rate, gt=0)
    currency: str = Field(default=settings.default_currency, min_length=3, max_length=6)


class AddTranscriptRequest(BaseModel):
    meeting_label: str = Field(..., min_length=2, max_length=200)
    meeting_date: str = Field(..., min_length=4, max_length=40)
    raw_text: str = Field(..., min_length=20)
    is_followup: bool = False


class AnalyzeRequest(BaseModel):
    transcript_id: int
    model_override: str | None = None
    simulate_kb_offline: bool = False


class CompareRequest(BaseModel):
    new_version: int
    model_override: str | None = None


class ApproveRequest(BaseModel):
    scope_doc_id: int
    reviewer: str = Field(..., min_length=2, max_length=120)


class SendProposalRequest(BaseModel):
    scope_doc_id: int


@app.get("/health")
def health() -> dict:
    with get_conn() as conn:
        projects = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        transcripts = conn.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0]
        scopes = conn.execute("SELECT COUNT(*) FROM scope_documents").fetchone()[0]
    return {
        "status": "ok",
        "service": "meeting-to-scope",
        "llm_provider": settings.llm_provider,
        "projects": projects,
        "transcripts": transcripts,
        "scope_documents": scopes,
    }


@app.get("/projects")
def list_projects() -> dict:
    with get_conn() as conn:
        projs = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id ASC").fetchall()]
        for p in projs:
            p["transcripts"] = [
                dict(t)
                for t in conn.execute(
                    "SELECT id, meeting_label, meeting_date, chunk_count, is_followup, created_at FROM transcripts WHERE project_id = ? ORDER BY id ASC",
                    (p["id"],),
                ).fetchall()
            ]
            p["scope_versions"] = [
                dict(s)
                for s in conn.execute(
                    "SELECT id, version, status, low_hours, likely_hours, high_hours, approved_by, approved_at, created_at FROM scope_documents WHERE project_id = ? ORDER BY version DESC",
                    (p["id"],),
                ).fetchall()
            ]
    return {"projects": projs}


@app.get("/projects/{project_id}")
def get_project_detail(project_id: int) -> dict:
    with get_conn() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        transcripts = [
            dict(t)
            for t in conn.execute("SELECT * FROM transcripts WHERE project_id = ? ORDER BY id ASC", (project_id,)).fetchall()
        ]
        requirements = [
            dict(r)
            for r in conn.execute("SELECT * FROM requirements WHERE project_id = ? ORDER BY version DESC, id ASC", (project_id,)).fetchall()
        ]
        scopes = [
            dict(s)
            for s in conn.execute("SELECT * FROM scope_documents WHERE project_id = ? ORDER BY version DESC", (project_id,)).fetchall()
        ]
        audits = [
            dict(a)
            for a in conn.execute("SELECT * FROM audit_logs WHERE project_id = ? ORDER BY id DESC LIMIT 20", (project_id,)).fetchall()
        ]
    return {
        "project": dict(proj),
        "transcripts": transcripts,
        "requirements": requirements,
        "scope_documents": scopes,
        "audit_logs": audits,
    }


@app.post("/projects", status_code=201)
def create_project(req: CreateProjectRequest) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO projects (client_name, project_name, hourly_rate, currency, created_at) VALUES (?, ?, ?, ?, ?)",
            (req.client_name, req.project_name, req.hourly_rate, req.currency, now),
        )
        pid = int(cur.lastrowid)
    return {"id": pid, "status": "created"}


@app.post("/projects/{project_id}/transcripts", status_code=201)
def add_transcript(project_id: int, req: AddTranscriptRequest) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        if not conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Project not found")
        cur = conn.execute(
            "INSERT INTO transcripts (project_id, meeting_label, meeting_date, raw_text, is_followup, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (project_id, req.meeting_label, req.meeting_date, req.raw_text, 1 if req.is_followup else 0, now),
        )
        tid = int(cur.lastrowid)
    return {"id": tid, "project_id": project_id}


@app.post("/projects/{project_id}/analyze")
async def analyze_transcript(project_id: int, req: AnalyzeRequest) -> dict:
    try:
        out = await run_full_project_pipeline(
            project_id,
            req.transcript_id,
            model_override=req.model_override,
            simulate_kb_offline=req.simulate_kb_offline,
        )
        return {
            "scope_doc_id": out.scope_doc_id,
            "version": out.version,
            "requirements": out.requirements,
            "scope": out.scope,
            "tasks": out.tasks,
            "low_hours": out.low_hours,
            "likely_hours": out.likely_hours,
            "high_hours": out.high_hours,
            "proposal_markdown": out.proposal_markdown,
            "open_questions": out.open_questions,
            "model_used": out.model_used,
            "latency_ms": out.latency_ms,
            "estimated_cost_usd": out.estimated_cost_usd,
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/projects/{project_id}/compare")
async def compare_scope(project_id: int, req: CompareRequest) -> dict:
    try:
        report = await compare_against_approved_baseline(
            project_id, req.new_version, model_override=req.model_override
        )
        return {"change_report": report}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/projects/{project_id}/approve")
def approve_scope(project_id: int, req: ApproveRequest) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        doc = conn.execute(
            "SELECT * FROM scope_documents WHERE id = ? AND project_id = ?",
            (req.scope_doc_id, project_id),
        ).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Scope document not found")

        conn.execute(
            "UPDATE scope_documents SET status = 'superseded' WHERE project_id = ? AND status = 'approved' AND id != ?",
            (project_id, req.scope_doc_id),
        )
        conn.execute(
            "UPDATE scope_documents SET status = 'approved', approved_by = ?, approved_at = ? WHERE id = ?",
            (req.reviewer, now, req.scope_doc_id),
        )
        conn.execute(
            "UPDATE projects SET approved_baseline_version = ? WHERE id = ?",
            (int(doc["version"]), project_id),
        )
        conn.execute(
            "INSERT INTO audit_logs (project_id, action, actor, details_json, created_at) VALUES (?, 'approve_scope', ?, ?, ?)",
            (project_id, req.reviewer, json.dumps({"scope_doc_id": req.scope_doc_id, "version": doc["version"]}), now),
        )
    return {
        "status": "approved",
        "approved_baseline_version": int(doc["version"]),
        "approved_by": req.reviewer,
        "approved_at": now,
    }


@app.post("/projects/{project_id}/send")
def send_proposal_to_client(project_id: int, req: SendProposalRequest) -> dict:
    """Enforce human approval gate: unapproved drafts cannot be sent."""
    with get_conn() as conn:
        doc = conn.execute(
            "SELECT * FROM scope_documents WHERE id = ? AND project_id = ?",
            (req.scope_doc_id, project_id),
        ).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Scope document not found")
        if doc["status"] != "approved":
            conn.execute(
                "INSERT INTO audit_logs (project_id, action, actor, details_json, created_at) VALUES (?, 'blocked_unapproved_send', 'approval-gate', ?, ?)",
                (project_id, json.dumps({"scope_doc_id": req.scope_doc_id, "status": doc["status"]}), datetime.now(timezone.utc).isoformat()),
            )
            raise HTTPException(
                status_code=403,
                detail="Human approval required: unapproved scope/proposal versions cannot be sent to clients.",
            )
    return {"status": "sent_simulated", "scope_doc_id": req.scope_doc_id, "version": int(doc["version"])}
