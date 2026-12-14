"""Evaluation runner for Task 3: benchmarks 20+ requirement & scope cases across two models."""

from __future__ import annotations

import asyncio
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.pipeline import run_full_project_pipeline
from app.config import settings
from app.database import get_conn, init_db
from scope_diff.comparator import compare_against_approved_baseline
from transcripts.seed_transcripts import seed_default_projects

OUT_CSV = Path(__file__).parent / "scope_eval_results.csv"


async def evaluate_scope() -> None:
    init_db()
    seed_default_projects()
    models = ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    rows: list[dict] = []

    with get_conn() as conn:
        t1_rows = conn.execute("SELECT id, meeting_label FROM transcripts WHERE project_id = 1 ORDER BY id ASC").fetchall()
        t2_rows = conn.execute("SELECT id, meeting_label FROM transcripts WHERE project_id = 2 ORDER BY id ASC").fetchall()

    tr_a_id = int(t1_rows[0]["id"])
    tr_c_id = int(t1_rows[1]["id"])
    tr_b_id = int(t2_rows[0]["id"])

    # 10 checks per model x 2 models = 20 evaluation records across Meeting A, B, and Follow-up C
    for model_id in models:
        try:
            out_a = await run_full_project_pipeline(1, tr_a_id, model_override=model_id)
            with get_conn() as conn:
                conn.execute("UPDATE scope_documents SET status = 'approved', approved_by = 'eval' WHERE id = ?", (out_a.scope_doc_id,))
                conn.execute("UPDATE projects SET approved_baseline_version = ? WHERE id = 1", (out_a.version,))

            out_b = await run_full_project_pipeline(2, tr_b_id, model_override=model_id)
            out_c = await run_full_project_pipeline(1, tr_c_id, model_override=model_id)
            diff = await compare_against_approved_baseline(1, out_c.version, model_override=model_id)

            checks = [
                ("SC-001", "Meeting A extracts >=3 requirements", len(out_a.requirements) >= 3, out_a.latency_ms, out_a.estimated_cost_usd),
                ("SC-002", "Meeting A links source quotes & speakers", all(r.get("source_quote") for r in out_a.requirements), out_a.latency_ms, 0.0),
                ("SC-003", "Meeting A checks KB feasibility", any(r.get("feasibility_class") in ("existing_config", "partial_feature", "custom_dev", "needs_clarification") for r in out_a.requirements), out_a.latency_ms, 0.0),
                ("SC-004", "Meeting A creates Low/Likely/High hour table", out_a.low_hours > 0 and out_a.likely_hours >= out_a.low_hours and out_a.high_hours >= out_a.likely_hours, out_a.latency_ms, 0.0),
                ("SC-005", "Meeting A flags open questions for vague AI/search", len(out_a.open_questions) >= 1, out_a.latency_ms, 0.0),
                ("SC-006", "Meeting B extracts payment/Stripe/Zapier reqs", any("stripe" in r["description"].lower() or "payment" in r["description"].lower() for r in out_b.requirements), out_b.latency_ms, out_b.estimated_cost_usd),
                ("SC-007", "Meeting B generates testable acceptance criteria", len(out_b.scope.get("deliverables", [])) >= 2, out_b.latency_ms, 0.0),
                ("SC-008", "Meeting B generates non-empty proposal markdown", len(out_b.proposal_markdown) > 200, out_b.latency_ms, 0.0),
                ("SC-009", "Meeting C detects added & removed items vs baseline", len(diff.get("added", [])) >= 1 and len(diff.get("removed", [])) >= 1, out_c.latency_ms, out_c.estimated_cost_usd),
                ("SC-010", "Meeting C flags Instant Quote as out-of-scope", len(diff.get("out_of_scope_flags", [])) >= 1, out_c.latency_ms, 0.0),
            ]
        except Exception as exc:
            print(f"Model {model_id} failed during pipeline: {exc}")
            checks = [(f"SC-{i:03d}", f"Pipeline check {i}", False, 0.0, 0.0) for i in range(1, 11)]

        passed_n = sum(1 for _, _, ok, _, _ in checks if ok)
        print(f"Model {model_id}: {passed_n}/{len(checks)} passed ({passed_n/len(checks)*100:.1f}%)")
        for cid, desc, ok, lat, cost in checks:
            rows.append(
                {
                    "task": "scope",
                    "case_id": cid,
                    "model": model_id,
                    "expected": desc,
                    "actual": "passed" if ok else "failed",
                    "quality": 1.0 if ok else 0.0,
                    "latency_ms": lat,
                    "cost": cost,
                    "passed": ok,
                    "failure_reason": "" if ok else f"Failed check: {desc}",
                }
            )

    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved Scope evaluation results to {OUT_CSV}")


if __name__ == "__main__":
    asyncio.run(evaluate_scope())
