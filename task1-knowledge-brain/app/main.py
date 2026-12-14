"""FastAPI entrypoint for Task 1: Knowledge Brain."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_conn, init_db
from ingestion.crawler import run_ingestion
from retrieval.rag import answer_question, create_escalation
from retrieval.vector_store import HybridVectorStore

store = HybridVectorStore()
scheduler = AsyncIOScheduler()


async def _daily_sync_job() -> None:
    await run_ingestion(max_pages=None, force_reindex=False, process_images=True, store=store)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    settings.images_dir.mkdir(parents=True, exist_ok=True)
    scheduler.add_job(_daily_sync_job, "cron", hour=settings.kb_daily_sync_hour, minute=0, id="daily_kb_sync", replace_existing=True)
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(
    title="AI Tech Consultant — Task 1: Knowledge Brain API",
    version="1.0.0",
    description="Multimodal, incrementally updated RAG knowledge service for Brilliant Directories documentation.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

settings.images_dir.mkdir(parents=True, exist_ok=True)
app.mount("/images", StaticFiles(directory=str(settings.images_dir)), name="images")


def verify_api_key(x_api_key: str | None = Header(default=None)) -> None:
    if settings.kb_require_auth and x_api_key != settings.kb_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header")


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=15)
    retrieval_mode: Literal["hybrid", "semantic", "keyword"] = "hybrid"
    provider: str | None = None
    model_override: str | None = None
    auto_escalate: bool = True


class SourceOut(BaseModel):
    title: str
    url: str
    section: str
    relevance: float


class ImageOut(BaseModel):
    image_url: str
    article_title: str
    article_url: str
    vision_description: str


class QueryResponse(BaseModel):
    answer: str
    status: Literal["answered", "insufficient_evidence"]
    sources: list[SourceOut]
    images: list[ImageOut]
    confidence: float
    needs_human: bool
    escalation_id: int | None = None
    model: str
    provider: str
    latency_ms: float
    estimated_cost_usd: float


class IngestionRequest(BaseModel):
    max_pages: int | None = Field(default=20, ge=1, le=2000)
    force_reindex: bool = False
    process_images: bool = True


class EscalationCreateRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    reason: str = Field(default="Requested by downstream client")


class EscalationResolveRequest(BaseModel):
    approved_answer: str = Field(..., min_length=5, max_length=4000)
    supporting_urls: list[str] = Field(default_factory=list)
    expert_notes: str = ""
    expires_at: str = ""


@app.get("/health")
def health() -> dict:
    with get_conn() as conn:
        active_articles = conn.execute("SELECT COUNT(*) FROM articles WHERE is_active = 1").fetchone()[0]
        active_chunks = conn.execute("SELECT COUNT(*) FROM chunks WHERE is_active = 1").fetchone()[0]
        open_esc = conn.execute("SELECT COUNT(*) FROM escalations WHERE status = 'open'").fetchone()[0]
    return {
        "status": "ok",
        "service": "knowledge-brain",
        "llm_provider": settings.llm_provider,
        "active_articles": active_articles,
        "active_chunks": active_chunks,
        "open_escalations": open_esc,
    }


@app.post("/query", response_model=QueryResponse, dependencies=[Depends(verify_api_key)])
async def query_knowledge(req: QueryRequest) -> QueryResponse:
    res = await answer_question(
        req.question,
        store=store,
        top_k=req.top_k,
        retrieval_mode=req.retrieval_mode,
        provider=req.provider,
        model_override=req.model_override,
        auto_escalate=req.auto_escalate,
    )
    return QueryResponse(
        answer=res.answer,
        status=res.status,
        sources=[SourceOut(**s.__dict__) for s in res.sources],
        images=[ImageOut(**i.__dict__) for i in res.images],
        confidence=res.confidence,
        needs_human=res.needs_human,
        escalation_id=res.escalation_id,
        model=res.model,
        provider=res.provider,
        latency_ms=res.latency_ms,
        estimated_cost_usd=res.estimated_cost_usd,
    )


@app.post("/ingestion/run", dependencies=[Depends(verify_api_key)])
async def start_ingestion(req: IngestionRequest, background_tasks: BackgroundTasks) -> dict:
    background_tasks.add_task(
        run_ingestion,
        max_pages=req.max_pages,
        force_reindex=req.force_reindex,
        process_images=req.process_images,
        store=store,
    )
    return {"status": "started", "max_pages": req.max_pages, "force_reindex": req.force_reindex}


@app.get("/ingestion/status", dependencies=[Depends(verify_api_key)])
def ingestion_status() -> dict:
    with get_conn() as conn:
        manifest_counts = {
            r["status"]: r["cnt"]
            for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM crawl_manifest GROUP BY status").fetchall()
        }
        runs = [
            dict(r)
            for r in conn.execute("SELECT * FROM ingestion_runs ORDER BY id DESC LIMIT 5").fetchall()
        ]
        image_count = conn.execute("SELECT COUNT(*) FROM article_images WHERE vision_description != ''").fetchone()[0]
    return {
        "manifest": manifest_counts,
        "analyzed_images": image_count,
        "recent_runs": runs,
    }


@app.get("/articles", dependencies=[Depends(verify_api_key)])
def list_articles(limit: int = 50, offset: int = 0) -> dict:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, url, title, category, folder, lastmod, is_active, ingested_at
            FROM articles ORDER BY id DESC LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    return {"total": total, "items": [dict(r) for r in rows]}


@app.get("/articles/{article_id}", dependencies=[Depends(verify_api_key)])
def get_article(article_id: int) -> dict:
    with get_conn() as conn:
        art = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
        if not art:
            raise HTTPException(status_code=404, detail="Article not found")
        imgs = [
            dict(r)
            for r in conn.execute("SELECT * FROM article_images WHERE article_id = ? ORDER BY position_index", (article_id,)).fetchall()
        ]
    return {"article": dict(art), "images": imgs}


@app.get("/escalations", dependencies=[Depends(verify_api_key)])
def list_escalations(status: str | None = None) -> dict:
    with get_conn() as conn:
        if status:
            rows = conn.execute("SELECT * FROM escalations WHERE status = ? ORDER BY id DESC", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM escalations ORDER BY id DESC").fetchall()
        expert = conn.execute("SELECT * FROM expert_knowledge WHERE is_active = 1 ORDER BY id DESC").fetchall()
    return {
        "escalations": [dict(r) for r in rows],
        "expert_knowledge": [dict(r) for r in expert],
    }


@app.post("/escalations", dependencies=[Depends(verify_api_key)])
def create_manual_escalation(req: EscalationCreateRequest) -> dict:
    esc_id = create_escalation(req.question, req.reason, [])
    return {"id": esc_id, "status": "open"}


@app.post("/escalations/{escalation_id}/resolve", dependencies=[Depends(verify_api_key)])
def resolve_escalation(escalation_id: int, req: EscalationResolveRequest) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        esc = conn.execute("SELECT * FROM escalations WHERE id = ?", (escalation_id,)).fetchone()
        if not esc:
            raise HTTPException(status_code=404, detail="Escalation not found")

        conn.execute(
            "UPDATE escalations SET status = 'resolved', resolved_at = ? WHERE id = ?",
            (now, escalation_id),
        )
        cur = conn.execute(
            """
            INSERT INTO expert_knowledge (
                escalation_id, question, approved_answer, supporting_urls_json,
                expert_notes, version, expires_at, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, 1, ?, 1, ?)
            """,
            (
                escalation_id,
                esc["question"],
                req.approved_answer,
                json.dumps(req.supporting_urls),
                req.expert_notes,
                req.expires_at,
                now,
            ),
        )
        record_id = int(cur.lastrowid)

    store.index_expert_knowledge(record_id, esc["question"], req.approved_answer, req.supporting_urls)
    return {"escalation_id": escalation_id, "expert_knowledge_id": record_id, "status": "resolved"}


@app.get("/telemetry", dependencies=[Depends(verify_api_key)])
def get_telemetry() -> dict:
    with get_conn() as conn:
        summary = [
            dict(r)
            for r in conn.execute(
                """
                SELECT model, provider, COUNT(*) AS calls,
                       ROUND(AVG(latency_ms), 2) AS avg_latency_ms,
                       SUM(prompt_tokens) AS total_prompt_tokens,
                       SUM(completion_tokens) AS total_completion_tokens,
                       ROUND(SUM(estimated_cost_usd), 6) AS total_cost_usd,
                       SUM(retries) AS total_retries,
                       SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS failures
                FROM llm_telemetry
                GROUP BY model, provider
                """
            ).fetchall()
        ]
    return {"summary": summary}
