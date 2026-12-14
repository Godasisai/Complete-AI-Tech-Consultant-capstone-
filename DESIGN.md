# System Design — AI Tech Consultant

## 1. The Business Problem

Small software and SaaS agencies face a 90% price compression: work that previously billed at \$2,000 now sells near \$200. Coding with AI is fast; the real bottleneck is everything around coding:
1. **Product knowledge is scattered:** Answers live across hundreds of help articles and UI screenshots that change frequently.
2. **Inbox work is repetitive and risky:** Support staff repeatedly search documentation to write replies, while financial/commercial requests (refunds, quotes, complaints) carry high risk if answered carelessly.
3. **Scoping takes days:** Clients speak vaguely (*"make search better, maybe add AI"*). Consultants spend hours checking whether built-in settings already solve a request, writing developer estimates, and tracking scope creep across follow-up calls.

Instead of building three isolated chatbots, this project builds **one shared Knowledge Brain API** consumed by two specialized downstream apps (**Inbox Agent** and **Meeting-to-Scope**). Updating or resolving an escalation in Task 1 immediately improves both Task 2 and Task 3 without duplicating ingestion or RAG logic.

---

## 2. Implemented Architecture

```mermaid
flowchart LR
    UI["Unified Web UI (Next.js TS :3000)"]
    T1["Task 1: Knowledge Brain (Python FastAPI :8001)"]
    T2["Task 2: Inbox Agent (TypeScript Next.js :3000/api)"]
    T3["Task 3: Meeting-to-Scope (Python FastAPI :8003)"]

    KB_DB[("SQLite + FTS5 + Qdrant")]
    IN_DB[("SQLite task2.db")]
    SC_DB[("SQLite task3.db")]
    LLM["Provider-Agnostic LLM Adapter (Groq Free / Claude)"]

    UI --> T1
    UI --> T2
    UI --> T3
    T2 -->|"HTTP POST /query, /escalations"| T1
    T3 -->|"HTTP POST /query (Feasibility)"| T1
    T1 --> KB_DB
    T2 --> IN_DB
    T3 --> SC_DB
    T1 --> LLM
    T2 --> LLM
    T3 --> LLM
```

---

## 3. Key Design Choices & Why

### Shared Knowledge Brain API (Task 1 — Python)
- **Polite, resumable sitemap crawler:** Parses `support.brilliantdirectories.com/support/sitemap.xml` (1,719 total entries; 1,560 `/support/solutions/articles/` URLs). A persistent `crawl_manifest` table tracks `pending`, `processed`, `failed`, and `removed` states with SHA-256 `content_hash` + `lastmod` comparison. Interrupted crawls resume without restarting, failed pages are isolated, and removed articles are deactivated (`is_active = 0`) and purged from both Qdrant and FTS5.
- **Screenshot-aware HTML parser:** Live HTML inspection showed promotional banners sit outside `<article id="article-body">`. Our BeautifulSoup parser extracts only `<article id="article-body">` + `.breadcrumb` metadata, inserts `[SCREENSHOT #N]` markers inline, captures surrounding paragraph text (`nearby_text`), downloads valid images, and extracts visible UI labels/buttons via a multimodal vision model (explicitly flagging `Unclear:` text rather than guessing).
- **Hybrid RAG (Qdrant + SQLite FTS5 + RRF):** Dense vectors (`BAAI/bge-small-en-v1.5` via `fastembed`) handle semantic phrasing, while SQLite FTS5 BM25 catches exact setting names like `Brand Social Links`. Results merge via Reciprocal Rank Fusion (`1 / (60 + rank)`).
- **Escalation feedback loop:** Low-relevance queries or LLM `INSUFFICIENT_EVIDENCE` responses create open tasks in `escalations`. When an expert approves an answer, it is stored as versioned `expert_knowledge` (with optional `expires_at`) and indexed into Qdrant.

### Inbox Agent (Task 2 — Strict TypeScript)
- **Two-stage typed pipeline:** A fast classifier (`EmailClassificationSchema` via Zod) triages into 7 categories (`how_to`, `troubleshooting`, `project_request`, `refund_cancellation`, `complaint`, `quote_request`, `follow_up`). For product questions, `knowledge-client/client.ts` calls Task 1 `POST /query`.
- **Safe failure on KB outage:** If Task 1 is unreachable, product-knowledge emails never hallucinate instructions—they return a safe holding draft flagged `requires_human_approval = true`.
- **20-consecutive-approval autonomy with safety locks:** Autonomy eligibility checks exact character-level equality (`isDraftUnedited`) between generated draft and final sent reply across 20 consecutive approvals. Any edit/rejection immediately resets the streak to 0 and revokes autonomy. Financial/reputation categories (`refund_cancellation`, `complaint`, `quote_request`, `project_request`) are permanently `safety_locked = 1`.
- **Versioned prompt learning:** Prompts are stored in `prompt_versions` with instant rollback (`activatePromptVersion`).

### Meeting-to-Scope (Task 3 — Python Multi-Agent)
- **5 single-responsibility agents:**
  1. *Transcript Analyst:* Chunks long transcripts along speaker turns (~750 words with 2-turn overlap), extracts `REQ-001..N` with verbatim `source_quote` and `speaker`, and separates explicit requests from inferred details (`is_inferred`).
  2. *Product Feasibility Agent:* Calls Task 1 `POST /query` per requirement to classify `existing_config`, `partial_feature`, `custom_dev`, or `needs_clarification`—preventing unnecessary custom-code quotes when a built-in setting exists.
  3. *Scope Agent:* Builds deliverables, exclusions, client responsibilities, and testable acceptance criteria without converting unclear items into commitments.
  4. *Estimation Agent:* Breaks each requirement into tasks with `low_hours`, `likely_hours`, and `high_hours` plus assumptions.
  5. *Proposal & Review Agent:* Synthesizes a consistent Markdown proposal with configurable `hourly_rate` and `currency`.
- **Baseline diff & human gate:** Follow-up Meeting C compares against `projects.approved_baseline_version` (never unapproved drafts), flagging `added` (out-of-scope), `modified`, `removed`, and `hours_delta`. `POST /projects/{id}/send` returns HTTP `403` unless `status == 'approved'`.

---

## 4. Model & Storage Choices (Free-Tier + Claude-Ready)

- **Why SQLite + local Qdrant + `fastembed`:** Zero external database servers, single-file persistence per task, full ACID transactions, and free local embeddings without API rate limits.
- **Why Groq free tier + Anthropic adapter:** Paid `ANTHROPIC_API_KEY` credits were unavailable during development, so all three tasks default to **Groq's free API** (`llama-3.3-70b-versatile` for reasoning/drafting/scoping, `llama-3.1-8b-instant` for fast triage/classification, and `meta-llama/llama-4-scout-17b-16e-instruct` for screenshot vision). All LLM calls route through `llm_adapter` (`LLM_PROVIDER=groq|anthropic`), enabling instant switching to Claude (`claude-haiku-4-5` / `claude-sonnet-4-5`) with zero code changes.

---

## 5. Features Intentionally Dropped & Known Limitations

| Dropped / Deferred Feature | Reason |
| :--- | :--- |
| Live Gmail / IMAP OAuth integration | Simulated via 52-email SQLite inbox + review UI to focus time on RAG grounding, safety locks, and evals. |
| Audio speech-to-text transcription | Stored 3 clean role-played multi-speaker transcripts directly; Whisper upload can be added as an input adapter. |
| Automatic prompt rewriting without human sign-off | Rejected unsafe self-modifying prompts in favor of human-audited `prompt_versions` + regression checks. |

### What Breaks / Edge Cases
1. **Free-tier ephemeral storage on Render:** Without a paid persistent disk, redeploying or sleeping containers reset SQLite/Qdrant state, requiring a batch crawl trigger on startup.
2. **Groq free-tier RPM/TPM limits:** Full 1,560-article ingestion with vision extraction on every screenshot must run in polite batches (`max_pages=20`–`50`) to avoid rate throttling.
3. **LLM ambiguity on un-indexed features:** When a Brilliant Directories setting hasn't been crawled yet, Task 3 rightly marks it `needs_clarification` rather than guessing `custom_dev`.

---

## 6. Next Steps

1. Run full 1,560-article ingestion batch overnight with scheduled `APScheduler` delta sync.
2. Add Anthropic Claude benchmark runs in `EVALS.md` alongside Groq numbers when `ANTHROPIC_API_KEY` credits are available.
3. Connect OAuth email webhook + PDF/Docx proposal export for production agency deployment.
