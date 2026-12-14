"""Multi-agent staged pipeline for Task 3: Transcript Analyst -> Feasibility -> Scope -> Estimation -> Proposal."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.config import settings
from app.database import get_conn
from app.kb_client import check_knowledge_brain
from app.llm_adapter import chat_completion


def _coerce_none_str(v: Any) -> str:
    return "" if v is None else str(v)


class ExtractedRequirement(BaseModel):
    req_code: str
    description: str
    source_quote: str = ""
    speaker: str = ""
    status: str = "unclear"  # confirmed | unclear | disputed | removed
    priority: str = "should-have"  # must-have | should-have | optional
    is_inferred: bool = False
    dependencies: str = ""
    acceptance_criteria: str = ""

    @field_validator("source_quote", "speaker", "status", "priority", "dependencies", "acceptance_criteria", mode="before")
    @classmethod
    def _str_or_empty(cls, v: Any) -> str:
        return _coerce_none_str(v)


class TranscriptExtractionResult(BaseModel):
    requirements: list[ExtractedRequirement] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    timeline_constraints: list[str] = Field(default_factory=list)


class TaskEstimate(BaseModel):
    req_code: str
    task_name: str
    category: str  # clarification | config | backend | frontend | integration | testing | deployment
    low_hours: float
    likely_hours: float
    high_hours: float
    reasoning: str
    assumptions: str = ""
    dependencies: str = ""

    @field_validator("reasoning", "assumptions", "dependencies", mode="before")
    @classmethod
    def _est_str_or_empty(cls, v: Any) -> str:
        return _coerce_none_str(v)


class ScopeDeliverable(BaseModel):
    req_code: str = ""
    deliverable: str
    feasibility_class: str = "needs_clarification"
    acceptance_criteria: str = "Needs client confirmation"


class ScopeOutput(BaseModel):
    project_objective: str = ""
    current_problem: str = ""
    agreed_requirements: list[str] = Field(default_factory=list)
    proposed_solution: str = ""
    deliverables: list[ScopeDeliverable] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    assumptions_and_dependencies: list[str] = Field(default_factory=list)
    client_responsibilities: list[str] = Field(default_factory=list)
    open_questions_and_risks: list[str] = Field(default_factory=list)


@dataclass
class PipelineOutput:
    scope_doc_id: int
    version: int
    requirements: list[dict[str, Any]]
    scope: dict[str, Any]
    tasks: list[dict[str, Any]]
    low_hours: float
    likely_hours: float
    high_hours: float
    proposal_markdown: str
    open_questions: list[str]
    model_used: str
    latency_ms: float
    estimated_cost_usd: float


def chunk_transcript(raw_text: str, max_words: int = 750, overlap_words: int = 80) -> list[str]:
    """Split long transcripts cleanly along speaker turns or word windows with overlap."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    chunks: list[str] = []
    buf: list[str] = []
    words = 0

    for ln in lines:
        w = len(ln.split())
        if buf and words + w > max_words:
            chunks.append("\n".join(buf))
            # Keep last 2 turns as overlap context
            buf = buf[-2:]
            words = sum(len(x.split()) for x in buf)
        buf.append(ln)
        words += w

    if buf:
        chunks.append("\n".join(buf))
    return chunks or [raw_text]


def _extract_json(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned.rsplit("```", 1)[0]
    cleaned = cleaned.strip()
    first = cleaned.find("{")
    last = cleaned.rfind("}")
    if first != -1 and last != -1 and last > first:
        cleaned = cleaned[first : last + 1]
    return json.loads(cleaned)


async def run_transcript_analyst(
    raw_text: str,
    meeting_label: str,
    *,
    model_override: str | None = None,
    db_path: Path | None = None,
) -> tuple[TranscriptExtractionResult, list[str], float, float, str]:
    """Agent 1: Staged chunked extraction of requirements, quotes, and open questions."""
    chunks = chunk_transcript(raw_text)
    all_reqs: list[ExtractedRequirement] = []
    all_questions: list[str] = []
    all_timelines: list[str] = []
    total_cost = 0.0
    total_lat = 0.0
    model_used = ""

    system_prompt = """You are the Transcript Analyst agent for a software consulting team.
Extract structured requirements from the transcript chunk below.

RULES:
1. Distinguish explicit client statements (is_inferred=false) from consultant clarifications/inferences (is_inferred=true).
2. Always include an exact short source_quote and speaker name.
3. Mark vague statements like 'make search better' or 'add AI' as status='unclear' and list specific clarifying questions in open_questions.
4. Assign sequential codes starting from REQ-001 (or continue).
5. Return ONLY valid JSON matching:
{
  "requirements": [
    {
      "req_code": "REQ-001",
      "description": "clear requirement statement",
      "source_quote": "verbatim quote from transcript",
      "speaker": "Speaker Name",
      "status": "confirmed" | "unclear" | "disputed" | "removed",
      "priority": "must-have" | "should-have" | "optional",
      "is_inferred": false,
      "dependencies": "external API or client input if any",
      "acceptance_criteria": "verifiable criteria or 'Needs client confirmation'"
    }
  ],
  "open_questions": ["question 1"],
  "timeline_constraints": ["deadline or milestone mentioned"]
}"""

    for idx, chunk in enumerate(chunks, start=1):
        res = await chat_completion(
            system_prompt=system_prompt,
            user_prompt=f"Meeting: {meeting_label} (Chunk {idx}/{len(chunks)})\n\n{chunk}",
            tier="smart",
            model_override=model_override,
            temperature=0.0,
            max_tokens=1600,
            json_mode=True,
            task_name="transcript_analyst",
            db_path=db_path,
        )
        total_cost += res.estimated_cost_usd
        total_lat += res.latency_ms
        model_used = res.model
        parsed = TranscriptExtractionResult.model_validate(_extract_json(res.text))
        all_reqs.extend(parsed.requirements)
        all_questions.extend(parsed.open_questions)
        all_timelines.extend(parsed.timeline_constraints)

    # Deduplicate and normalize REQ-001..REQ-NNN across chunks
    deduped: list[ExtractedRequirement] = []
    seen_desc: set[str] = set()
    for req in all_reqs:
        key = req.description.strip().lower()[:80]
        if key in seen_desc:
            continue
        seen_desc.add(key)
        req.req_code = f"REQ-{len(deduped) + 1:03d}"
        deduped.append(req)

    unique_questions = list(dict.fromkeys(q.strip() for q in all_questions if q.strip()))
    unique_timelines = list(dict.fromkeys(t.strip() for t in all_timelines if t.strip()))
    return (
        TranscriptExtractionResult(requirements=deduped, open_questions=unique_questions, timeline_constraints=unique_timelines),
        chunks,
        total_lat,
        total_cost,
        model_used,
    )


async def run_feasibility_agent(
    requirements: list[ExtractedRequirement],
    *,
    model_override: str | None = None,
    simulate_kb_offline: bool = False,
    db_path: Path | None = None,
) -> tuple[list[dict[str, Any]], float, float]:
    """Agent 2: Calls Task 1 Knowledge Brain API to classify existing product features vs custom dev."""
    enriched: list[dict[str, Any]] = []
    total_lat = 0.0
    total_cost = 0.0

    classify_sys = """You are the Product Feasibility Agent.
Given a client requirement and the Knowledge Brain answer from Brilliant Directories documentation, classify feasibility into ONE of:
- existing_config: Product already supports this via built-in settings/widgets.
- partial_feature: Product has part of this feature, with documented limitations.
- custom_dev: No suitable built-in capability found; likely requires custom development.
- needs_clarification: Knowledge Brain evidence is insufficient or service was unavailable (do NOT claim a feature does not exist without evidence!).

Return ONLY valid JSON:
{
  "feasibility_class": "existing_config" | "partial_feature" | "custom_dev" | "needs_clarification",
  "feasibility_notes": "concise technical explanation citing built-in settings or gaps"
}"""

    for req in requirements:
        if simulate_kb_offline:
            kb_res = None
            kb_err = "Knowledge Brain unavailable (simulated)"
        else:
            kb_res = await check_knowledge_brain(f"Does Brilliant Directories support: {req.description}?")
            kb_err = kb_res.error

        if kb_res is None or not kb_res.ok:
            enriched.append(
                {
                    **req.model_dump(),
                    "feasibility_class": "needs_clarification",
                    "feasibility_notes": f"Requires manual verification ({kb_err}).",
                    "kb_citations": [],
                }
            )
            continue

        if kb_res.status == "insufficient_evidence":
            enriched.append(
                {
                    **req.model_dump(),
                    "feasibility_class": "needs_clarification",
                    "feasibility_notes": "Knowledge Brain lacked sufficient evidence; do not assume impossible or built-in without expert check.",
                    "kb_citations": kb_res.sources,
                }
            )
            continue

        llm_res = await chat_completion(
            system_prompt=classify_sys,
            user_prompt=(
                f"Requirement ({req.req_code}): {req.description}\n\n"
                f"Knowledge Brain Answer:\n{kb_res.answer}\n\n"
                f"Sources: {json.dumps(kb_res.sources)}"
            ),
            tier="fast",
            model_override=model_override,
            temperature=0.0,
            max_tokens=300,
            json_mode=True,
            task_name="feasibility_agent",
            db_path=db_path,
        )
        total_lat += llm_res.latency_ms
        total_cost += llm_res.estimated_cost_usd
        cls_json = _extract_json(llm_res.text)
        enriched.append(
            {
                **req.model_dump(),
                "feasibility_class": cls_json.get("feasibility_class", "needs_clarification"),
                "feasibility_notes": cls_json.get("feasibility_notes", ""),
                "kb_citations": kb_res.sources,
            }
        )

    return enriched, total_lat, total_cost


async def run_scope_and_estimation_agents(
    client_name: str,
    project_name: str,
    enriched_reqs: list[dict[str, Any]],
    open_questions: list[str],
    timelines: list[str],
    hourly_rate: float,
    currency: str,
    *,
    model_override: str | None = None,
    db_path: Path | None = None,
) -> tuple[ScopeOutput, list[TaskEstimate], str, float, float]:
    """Agents 3, 4 & 5: Scope Agent -> Estimation Agent -> Proposal & Review Agent."""
    # Agent 3: Scope Agent
    scope_sys = """You are the Scope Agent. Convert requirements and feasibility findings into a structured Scope of Work.
RULES:
- Never silently turn 'unclear' requirements into confirmed commitments; list them in open_questions_and_risks.
- Every deliverable must have a testable acceptance criterion.
- Clearly distinguish existing configuration from custom work.
Return ONLY valid JSON matching:
{
  "project_objective": "...",
  "current_problem": "...",
  "agreed_requirements": ["REQ-001: ..."],
  "proposed_solution": "...",
  "deliverables": [{"req_code": "REQ-001", "deliverable": "...", "feasibility_class": "...", "acceptance_criteria": "..."}],
  "exclusions": ["explicitly out of scope items"],
  "assumptions_and_dependencies": ["..."],
  "client_responsibilities": ["..."],
  "open_questions_and_risks": ["..."]
}"""
    compact_reqs = [
        {
            "req_code": r.get("req_code"),
            "description": r.get("description"),
            "status": r.get("status"),
            "priority": r.get("priority"),
            "feasibility_class": r.get("feasibility_class"),
            "feasibility_notes": str(r.get("feasibility_notes", ""))[:180],
        }
        for r in enriched_reqs
    ]
    scope_res = await chat_completion(
        system_prompt=scope_sys,
        user_prompt=(
            f"Client: {client_name}\nProject: {project_name}\n"
            f"Timelines: {json.dumps(timelines)}\n"
            f"Open Questions: {json.dumps(open_questions)}\n"
            f"Requirements + Feasibility:\n{json.dumps(compact_reqs)}"
        ),
        tier="smart",
        model_override=model_override,
        temperature=0.1,
        max_tokens=1100,
        json_mode=True,
        task_name="scope_agent",
        db_path=db_path,
    )
    scope_obj = ScopeOutput.model_validate(_extract_json(scope_res.text))

    # Agent 4: Estimation Agent
    est_sys = """You are the Engineering Estimation Agent.
Break each requirement/deliverable into realistic engineering tasks (clarification, config, backend, frontend, integration, testing, deployment).
RULES:
- Requirements classified as 'existing_config' should have small configuration/testing hours (typically 1-4h), NOT inflated custom dev hours.
- Provide Low, Likely, and High hour estimates with honest reasoning and assumptions.
Return ONLY valid JSON:
{
  "tasks": [
    {
      "req_code": "REQ-001",
      "task_name": "...",
      "category": "config" | "backend" | "frontend" | "integration" | "testing" | "clarification" | "deployment",
      "low_hours": 1.0,
      "likely_hours": 2.0,
      "high_hours": 4.0,
      "reasoning": "...",
      "assumptions": "...",
      "dependencies": "..."
    }
  ]
}"""
    est_res = await chat_completion(
        system_prompt=est_sys,
        user_prompt=f"Requirements & Feasibility:\n{json.dumps(compact_reqs)}\n\nDeliverables:\n{json.dumps([d.model_dump() for d in scope_obj.deliverables])}",
        tier="smart",
        model_override=model_override,
        temperature=0.1,
        max_tokens=1100,
        json_mode=True,
        task_name="estimation_agent",
        db_path=db_path,
    )
    tasks_raw = _extract_json(est_res.text).get("tasks", [])
    tasks = [TaskEstimate.model_validate(t) for t in tasks_raw]

    low_total = round(sum(t.low_hours for t in tasks), 1)
    likely_total = round(sum(t.likely_hours for t in tasks), 1)
    high_total = round(sum(t.high_hours for t in tasks), 1)

    # Agent 5: Proposal & Review Agent
    prop_sys = """You are the Proposal & Review Agent.
Combine the Scope of Work and Hour Estimates into a clear, client-ready Markdown proposal.
RULES:
1. Consistency check: NEVER promise a feature or integration whose feasibility_class is 'needs_clarification' without explicitly flagging it as pending verification.
2. Clearly state that pricing is an estimate based on the configurable hourly rate and subject to open questions.
3. Include sections: Executive Summary, Client Problem & Proposed Solution, Scope & Deliverables, Estimated Effort & Pricing Assumptions, Client Responsibilities, Exclusions & Dependencies, Risks & Open Questions, Approval & Next Steps."""
    prop_res = await chat_completion(
        system_prompt=prop_sys,
        user_prompt=(
            f"Client: {client_name} | Project: {project_name}\n"
            f"Hourly Rate: {hourly_rate} {currency} (Estimated Range: {low_total}h - {high_total}h, Likely: {likely_total}h = {round(likely_total * hourly_rate, 2)} {currency})\n\n"
            f"Scope:\n{scope_obj.model_dump_json()}\n\n"
            f"Tasks:\n{json.dumps([t.model_dump() for t in tasks])}"
        ),
        tier="smart",
        model_override=model_override,
        temperature=0.2,
        max_tokens=1200,
        json_mode=False,
        task_name="proposal_agent",
        db_path=db_path,
    )

    total_lat = scope_res.latency_ms + est_res.latency_ms + prop_res.latency_ms
    total_cost = scope_res.estimated_cost_usd + est_res.estimated_cost_usd + prop_res.estimated_cost_usd
    return scope_obj, tasks, prop_res.text.strip(), total_lat, total_cost


async def run_full_project_pipeline(
    project_id: int,
    transcript_id: int,
    *,
    model_override: str | None = None,
    simulate_kb_offline: bool = False,
    db_path: Path | None = None,
) -> PipelineOutput:
    """Orchestrate all 5 agents end-to-end and persist requirements, estimates, and draft proposal."""
    t0 = time.perf_counter()
    with get_conn(db_path) as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        tr = conn.execute("SELECT * FROM transcripts WHERE id = ? AND project_id = ?", (transcript_id, project_id)).fetchone()
        if not proj or not tr:
            raise ValueError("Project or transcript not found")

        latest_ver_row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM scope_documents WHERE project_id = ?", (project_id,)
        ).fetchone()
        next_ver = int(latest_ver_row["v"]) + 1

    extraction, chunks, lat1, cost1, model_used = await run_transcript_analyst(
        tr["raw_text"], tr["meeting_label"], model_override=model_override, db_path=db_path
    )
    enriched, lat2, cost2 = await run_feasibility_agent(
        extraction.requirements,
        model_override=model_override,
        simulate_kb_offline=simulate_kb_offline,
        db_path=db_path,
    )
    scope_obj, tasks, proposal_md, lat3, cost3 = await run_scope_and_estimation_agents(
        proj["client_name"],
        proj["project_name"],
        enriched,
        extraction.open_questions,
        extraction.timeline_constraints,
        float(proj["hourly_rate"]),
        proj["currency"],
        model_override=model_override,
        db_path=db_path,
    )

    low_h = round(sum(t.low_hours for t in tasks), 1)
    likely_h = round(sum(t.likely_hours for t in tasks), 1)
    high_h = round(sum(t.high_hours for t in tasks), 1)
    total_lat = round((time.perf_counter() - t0) * 1000, 2)
    total_cost = round(cost1 + cost2 + cost3, 6)
    now = datetime.now(timezone.utc).isoformat()

    with get_conn(db_path) as conn:
        conn.execute("UPDATE transcripts SET chunk_count = ? WHERE id = ?", (len(chunks), transcript_id))
        for req in enriched:
            conn.execute(
                """
                INSERT INTO requirements (
                    project_id, transcript_id, req_code, description, source_quote, speaker,
                    status, priority, is_inferred, feasibility_class, feasibility_notes,
                    kb_citations_json, acceptance_criteria, dependencies, estimate_status, version, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'estimated', ?, ?)
                """,
                (
                    project_id,
                    transcript_id,
                    req["req_code"],
                    req["description"],
                    req.get("source_quote", ""),
                    req.get("speaker", ""),
                    req.get("status", "unclear"),
                    req.get("priority", "should-have"),
                    1 if req.get("is_inferred") else 0,
                    req.get("feasibility_class", "needs_clarification"),
                    req.get("feasibility_notes", ""),
                    json.dumps(req.get("kb_citations", [])),
                    req.get("acceptance_criteria", ""),
                    req.get("dependencies", ""),
                    next_ver,
                    now,
                ),
            )

        cur = conn.execute(
            """
            INSERT INTO scope_documents (
                project_id, transcript_id, version, scope_json, tasks_json,
                low_hours, likely_hours, high_hours, proposal_markdown,
                open_questions_json, status, model_used, latency_ms, estimated_cost_usd, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?)
            """,
            (
                project_id,
                transcript_id,
                next_ver,
                scope_obj.model_dump_json(),
                json.dumps([t.model_dump() for t in tasks]),
                low_h,
                likely_h,
                high_h,
                proposal_md,
                json.dumps(extraction.open_questions),
                model_used,
                total_lat,
                total_cost,
                now,
            ),
        )
        scope_doc_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO audit_logs (project_id, action, actor, details_json, created_at) VALUES (?, 'generate_scope', 'multi-agent-pipeline', ?, ?)",
            (project_id, json.dumps({"version": next_ver, "transcript_id": transcript_id, "chunks": len(chunks)}), now),
        )

    return PipelineOutput(
        scope_doc_id=scope_doc_id,
        version=next_ver,
        requirements=enriched,
        scope=scope_obj.model_dump(),
        tasks=[t.model_dump() for t in tasks],
        low_hours=low_h,
        likely_hours=likely_h,
        high_hours=high_h,
        proposal_markdown=proposal_md,
        open_questions=extraction.open_questions,
        model_used=model_used,
        latency_ms=total_lat,
        estimated_cost_usd=total_cost,
    )
