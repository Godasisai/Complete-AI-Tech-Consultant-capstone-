"""Compares follow-up meeting requirements against the approved baseline scope."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.database import get_conn
from app.llm_adapter import chat_completion


async def compare_against_approved_baseline(
    project_id: int,
    new_version: int,
    *,
    model_override: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Compare a newly extracted scope version against the project's approved baseline."""
    with get_conn(db_path) as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise ValueError("Project not found")
        baseline_ver = proj["approved_baseline_version"]
        if baseline_ver is None:
            raise ValueError(
                "No approved baseline exists yet. Approve the initial scope version before comparing follow-up changes."
            )

        base_reqs = [
            dict(r)
            for r in conn.execute(
                "SELECT req_code, description, status, priority, feasibility_class FROM requirements WHERE project_id = ? AND version = ?",
                (project_id, baseline_ver),
            ).fetchall()
        ]
        new_reqs = [
            dict(r)
            for r in conn.execute(
                "SELECT req_code, description, status, priority, feasibility_class FROM requirements WHERE project_id = ? AND version = ?",
                (project_id, new_version),
            ).fetchall()
        ]
        base_doc = conn.execute(
            "SELECT low_hours, likely_hours, high_hours FROM scope_documents WHERE project_id = ? AND version = ?",
            (project_id, baseline_ver),
        ).fetchone()
        new_doc = conn.execute(
            "SELECT id, low_hours, likely_hours, high_hours FROM scope_documents WHERE project_id = ? AND version = ?",
            (project_id, new_version),
        ).fetchone()

    if not base_doc or not new_doc:
        raise ValueError("Baseline or target scope document not found")

    diff_sys = """You are a Scope Diff & Change Control Reviewer.
Compare the NEW meeting requirements against the APPROVED BASELINE requirements.
Classify changes accurately into:
- added: New requirements not in the approved baseline (flag as potentially out-of-scope for extra quote).
- modified: Existing baseline requirements whose behavior, constraints, or deadline changed.
- removed: Baseline requirements dropped or cancelled in the follow-up meeting.
- out_of_scope_flags: Commercial items requiring a change order / extra budget.

Return ONLY valid JSON:
{
  "added": [{"req_code": "...", "summary": "...", "out_of_scope": true, "impact": "..."}],
  "modified": [{"baseline_req": "...", "new_req": "...", "change_summary": "...", "impact": "..."}],
  "removed": [{"baseline_req": "...", "summary": "..."}],
  "out_of_scope_flags": ["explicit warning for extra quotation"],
  "recommendation": "concise executive summary of scope and timeline impact"
}"""

    res = await chat_completion(
        system_prompt=diff_sys,
        user_prompt=(
            f"APPROVED BASELINE (v{baseline_ver}, {base_doc['likely_hours']} likely hrs):\n{json.dumps(base_reqs, indent=2)}\n\n"
            f"NEW FOLLOW-UP EXTRACTION (v{new_version}, {new_doc['likely_hours']} likely hrs):\n{json.dumps(new_reqs, indent=2)}"
        ),
        tier="smart",
        model_override=model_override,
        temperature=0.0,
        max_tokens=1200,
        json_mode=True,
        task_name="scope_diff",
        db_path=db_path,
    )

    cleaned = res.text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0]
    first = cleaned.find("{")
    last = cleaned.rfind("}")
    if first != -1 and last != -1 and last > first:
        cleaned = cleaned[first : last + 1]
    report = json.loads(cleaned.strip())

    report["baseline_version"] = baseline_ver
    report["compared_version"] = new_version
    report["hours_delta"] = {
        "baseline_likely": float(base_doc["likely_hours"]),
        "new_likely": float(new_doc["likely_hours"]),
        "delta_likely": round(float(new_doc["likely_hours"]) - float(base_doc["likely_hours"]), 1),
    }

    now = datetime.now(timezone.utc).isoformat()
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE scope_documents SET change_report_json = ? WHERE id = ?",
            (json.dumps(report), int(new_doc["id"])),
        )
        conn.execute(
            "INSERT INTO audit_logs (project_id, action, actor, details_json, created_at) VALUES (?, 'compare_baseline', 'scope-diff', ?, ?)",
            (project_id, json.dumps({"baseline_version": baseline_ver, "compared_version": new_version}), now),
        )

    return report
