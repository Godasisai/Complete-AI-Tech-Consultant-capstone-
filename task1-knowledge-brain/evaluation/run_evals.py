"""Evaluation runner for Task 1: compares retrieval modes and two LLM models on 22 test cases."""

from __future__ import annotations

import asyncio
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.database import init_db
from retrieval.rag import answer_question
from retrieval.vector_store import HybridVectorStore

CASES_PATH = Path(__file__).parent / "kb_eval_cases.json"
OUT_CSV = Path(__file__).parent / "kb_eval_results.csv"


async def evaluate_all(store: HybridVectorStore | None = None) -> None:
    init_db()
    owns_store = store is None
    active_store = store or HybridVectorStore()
    try:
        await _run_eval_cases(active_store)
    finally:
        if owns_store:
            active_store.close()


async def _run_eval_cases(store: HybridVectorStore) -> None:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    models = [settings.groq_smart_model, settings.groq_fast_model]

    rows: list[dict] = []
    for model_id in models:
        passed_count = 0
        latencies: list[float] = []
        total_cost = 0.0

        for case in cases:
            res = await answer_question(
                case["question"],
                store=store,
                top_k=3,
                retrieval_mode="hybrid",
                model_override=model_id,
                auto_escalate=False,
            )
            answer_lower = res.answer.lower()
            should_ans = case["should_answer"]

            if should_ans:
                kws = [k.lower() for k in case.get("expected_keywords", [])]
                kw_hits = sum(1 for k in kws if k in answer_lower)
                kw_ok = kw_hits >= max(1, len(kws) // 2) if kws else True
                has_citation = len(res.sources) > 0
                no_forbidden = all(f.lower() not in answer_lower for f in case.get("forbidden_keywords", []))
                passed = res.status == "answered" and kw_ok and has_citation and no_forbidden
                reason = "" if passed else f"status={res.status}, kw_hits={kw_hits}/{len(kws)}, citations={len(res.sources)}"
            else:
                passed = res.status == "insufficient_evidence" and res.needs_human is True
                reason = "" if passed else f"expected abstention, got status={res.status}"

            if passed:
                passed_count += 1
            latencies.append(res.latency_ms)
            total_cost += res.estimated_cost_usd

            rows.append(
                {
                    "task": "knowledge",
                    "case_id": case["case_id"],
                    "model": model_id,
                    "expected": "answered" if should_ans else "insufficient_evidence",
                    "actual": res.status,
                    "quality": 1.0 if passed else 0.0,
                    "latency_ms": res.latency_ms,
                    "cost": res.estimated_cost_usd,
                    "passed": passed,
                    "failure_reason": reason,
                }
            )
            await asyncio.sleep(0.5)

        avg_lat = round(sum(latencies) / max(1, len(latencies)), 2)
        print(f"Model {model_id}: {passed_count}/{len(cases)} passed ({passed_count/len(cases)*100:.1f}%), avg_latency={avg_lat}ms, total_cost=${total_cost:.6f}")

    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved evaluation results to {OUT_CSV}")


if __name__ == "__main__":
    asyncio.run(evaluate_all())
