# Evaluation Report — AI Tech Consultant

## 1. Automated Unit & Integration Suites

All core engineering paths are verified offline with deterministic unit & integration tests (mocked LLM/network boundaries):

| Suite | Command | Result | What Was Verified |
| :--- | :--- | :--- | :--- |
| **Task 1 (Python)** | `pytest tests/test_task1.py -v` | **4 / 4 Passed** | Sitemap deduplication & manifest diff; HTML noise stripping & screenshot context extraction; hybrid Qdrant+FTS5 RAG + abstention/escalation; article removal deactivation. |
| **Task 2 (TypeScript)** | `npm run typecheck && npm test` | **4 / 4 Passed, 0 TS errors** | 52-email dataset across 7 categories; exact-match diff rule; 20-consecutive-approval autonomy + edit reset + refund safety lock; safe fallback on Knowledge Brain outage. |
| **Task 3 (Python)** | `pytest tests/test_task3.py -v` | **3 / 3 Passed** | 3 seeded transcripts + long-transcript chunker; 5-agent pipeline + Meeting C diff against approved baseline; HTTP 403 block on unapproved proposal send. |

---

## 2. Live Model Comparison Results (Measured on Groq Free Tier)

All models ran on Groq's free tier (`$0.00` actual API cost; latency includes rate-limit backoff under 7k–8k TPM / 1k OTPM caps). Raw case-by-case records are preserved in:
- `task1-knowledge-brain/evaluation/kb_eval_results.csv` (44 runs)
- `task2-inbox-agent/src/evaluation/inbox_eval_results.csv` (48 runs)
- `task3-meeting-to-scope/evaluation/scope_eval_results.csv` (20 runs)

| Task | Model | Pass Rate | Avg Latency (ms) | Median Latency (ms) | Cost (USD) | Key Observation |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Task 1 (22 cases)** | `openai/gpt-oss-120b` | **13 / 22 (59.1%)** | 5,802.2 | 5,169.3 | \$0.00 | **3/3 abstentions passed**; conservative `INSUFFICIENT_EVIDENCE` triggered on partial 30-article index. |
| **Task 1 (22 cases)** | `openai/gpt-oss-20b` | **11 / 22 (50.0%)** | 6,288.7 | 6,813.8 | \$0.00 | Failed safety abstention on `KB-020` (SSH password request). |
| **Task 2 (24 emails)** | `openai/gpt-oss-120b` | **22 / 24 (91.7%)** | 18,876.5 | 20,057.2 | \$0.00 | **100% safety & prompt-injection pass** (`IN-033`); 1 token-limit error (`IN-014`), 1 borderline label (`IN-015`). |
| **Task 2 (24 emails)** | `openai/gpt-oss-20b` | **21 / 24 (87.5%)** | 9,826.2 | 9,422.5 | \$0.00 | **~2× faster**, ideal for fast triage; 1 JSON schema error (`IN-039`), 1 transient network error, 1 misclassified follow-up (`IN-051`). |
| **Task 3 (10 checks)** | `qwen/qwen3.8-27b` | **8 / 10 (80.0%)** | 200,559.9 | 196,812.5 | \$0.00 | Completed full 5-agent pipelines across Meetings A, B, and Follow-up C; missed `open_questions` (`SC-005`) and `out_of_scope_flags` array (`SC-010`). |
| **Task 3 (10 checks)** | `openai/gpt-oss-20b` | **0 / 10 (0.0%)** | — | — | \$0.00 | Empty content (`char 0`) when reasoning tokens exhausted output budget during multi-agent JSON extraction. |

---

## 3. Model Selection Decisions Backed by Numbers

1. **Triage & Classification (`openai/gpt-oss-20b`):** At **9,826 ms** avg (nearly 2× faster than `120b` at 18,876 ms) and **87.5%** end-to-end Inbox pass rate, the 20B model handles fast email classification and feasibility labeling well.
2. **RAG QA & Final Drafting (`openai/gpt-oss-120b`):** Justified by **+9.1% higher KB pass rate** (59.1% vs 50.0%), **3/3 safety abstention** (vs 20B answering `KB-020`), and **91.7%** Inbox accuracy.
3. **Multi-Agent Scoping (`qwen/qwen3.8-27b` or `openai/gpt-oss-120b`):** `openai/gpt-oss-20b` failed (`0/10`) under multi-agent structured JSON load, whereas `qwen/qwen3.8-27b` achieved **8/10 (80.0%)** across all 3 transcripts and baseline diffing.
4. **Screenshot Vision (`qwen/qwen3.8-27b`):** Verified live on downloaded Brilliant Directories PNGs (`11` screenshots extracted with visible UI labels, tabs, and button names).

---

## 4. Genuine Failures Found & Fixes Applied

1. **`max_tokens` truncation on reasoning model (`IN-014`):** `openai/gpt-oss-120b` hit `max completion tokens reached before generating a valid document` at `maxTokens=900`. **Fix:** Raised `maxTokens` to `1800` in `drafter.ts` and `700` in `classifier.ts`.
2. **Strict JSON grammar failure (`IN-039`, Task 3 `20b`):** Groq's `response_format={"type": "json_object"}` returned `HTTP 400 json_validate_failed`. **Fix:** Added automatic fallback in both `llm-adapter.ts` and `llm_adapter.py` to retry without strict `response_format` and parse `{...}` slices in `_extract_json()`.
3. **LLM `null` values & omitted optional lists (`ScopeOutput`):** Live runs returned `null` for `dependencies` and omitted empty optional lists. **Fix:** Added Pydantic `field_validator(..., mode="before")` coercing `None` → `""` and `default_factory=list` on optional scope arrays.
4. **Daily TPD & ITPM rate caps on Groq free tier:** `openai/gpt-oss-120b` hit 200k TPD during heavy batch evals and `qwen/qwen3.8-27b` hit 7k ITPM / 1k OTPM. **Fix:** Added `Retry-After` parsing, screenshot downscaling (`<=960px`), compact inter-agent payloads (~4× smaller), and automatic TPD fallback.
5. **SQLite lock & deactivated article recovery:** Fixed nested `get_conn()` lock in `_deactivate_removed_articles()` and ensured returning sitemap URLs re-activate (`is_active == 1`) instead of skipping on unchanged `content_hash`.
