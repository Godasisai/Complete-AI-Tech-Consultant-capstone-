# AI Tech Consultant

One connected system for a software/SaaS agency built on three decoupled services sharing a single Knowledge Brain API:

1. **Task 1 — Knowledge Brain (`task1-knowledge-brain/`, Python FastAPI `:8001`):** Politely crawls `support.brilliantdirectories.com/support/sitemap.xml`, downloads and analyzes screenshots with a vision model, indexes text + image context into Qdrant (dense vectors) + SQLite FTS5 (BM25) hybrid RAG, syncs daily, and logs unanswered questions to human experts.
2. **Task 2 — Inbox Agent (`task2-inbox-agent/`, TypeScript strict mode, Next.js `:3000`):** Classifies customer emails across 7 categories (52 realistic emails seeded), queries Task 1 over HTTP, drafts Zod-validated replies, records human edits/approvals, and enforces the 20-consecutive-unedited-approval autonomy rule with safety locks on refunds, complaints, quotes, and custom projects.
3. **Task 3 — Meeting to Scope (`task3-meeting-to-scope/`, Python FastAPI `:8003`):** Orchestrates 5 specialized agents over long transcripts (3 role-played transcripts seeded, including a follow-up), checks product feasibility via Task 1 API, generates Low/Likely/High hour estimates and proposals, detects scope diff vs. the approved baseline, and enforces human approval before sending.

---

## Prerequisites

- **Python 3.12+**
- **Node.js 22+ / 24+** (`npm`)
- **Free Groq API Key** from [console.groq.com](https://console.groq.com) *(or an `ANTHROPIC_API_KEY` if switching `LLM_PROVIDER=anthropic`)*

---

## Configuration

Copy `.env.example` to `.env` in the repository root and set your key:

```powershell
Copy-Item .env.example .env
# Edit .env and set GROQ_API_KEY=gsk_...
```

---

## One-Command Run (Local)

```powershell
./start.ps1
```

This launches Task 1 (`http://localhost:8001`), Task 3 (`http://localhost:8003`), and Task 2 + the unified 3-tab Web UI (`http://localhost:3000`).

---

## Reproducible Tests & Evaluations

Run all automated unit & integration tests across all 3 tasks:

```powershell
./test_all.ps1
```

Run live model-comparison benchmarks (requires `GROQ_API_KEY` in `.env` and Task 1 running for Tasks 2 & 3):

```powershell
# Task 1 (22 cases)
.\task1-knowledge-brain\.venv\Scripts\python.exe .\task1-knowledge-brain\evaluation\run_evals.py

# Task 2 (24 cases across dev + holdout)
npm --prefix .\task2-inbox-agent run eval

# Task 3 (20 checks across Meetings A, B, and C)
.\task3-meeting-to-scope\.venv\Scripts\python.exe .\task3-meeting-to-scope\evaluation\run_evals.py
```

---

## Free Cloud Publishing (Submission 1)

This repository includes `render.yaml` (Render Blueprint on free Docker web services) and `docker-compose.yml`:
1. Push this repo to GitHub.
2. In **Render.com** (no credit card required for free web services), click **New → Blueprint** and select your GitHub repo.
3. Enter your `GROQ_API_KEY` when prompted; Render builds all 3 containers (`ai-tech-consultant-kb`, `ai-tech-consultant-scope`, `ai-tech-consultant-ui`) and gives you a live public URL for `ai-tech-consultant-ui`.
4. Open the published URL, click **Crawl Batch (20 Pages)** on Tab 1 to populate the Knowledge Brain from the live sitemap, and demo all 3 workflows.
