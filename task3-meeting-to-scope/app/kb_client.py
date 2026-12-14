"""Typed async client calling Task 1 Knowledge Brain API (never duplicating RAG logic)."""

from __future__ import annotations

from dataclasses import dataclass, field
import httpx

from app.config import settings


@dataclass
class KBCheckResult:
    ok: bool
    status: str  # "answered" | "insufficient_evidence" | "unavailable"
    answer: str = ""
    sources: list[dict] = field(default_factory=list)
    error: str = ""


async def check_knowledge_brain(question: str, timeout_sec: float = 45.0) -> KBCheckResult:
    """Query Task 1 POST /query to check existing product capabilities."""
    raw_url = settings.task1_url.strip().rstrip("/")
    if raw_url.startswith(("http://", "https://")):
        base_url = raw_url
    elif ".onrender.com" in raw_url:
        base_url = f"https://{raw_url}"
    else:
        base_url = f"http://{raw_url}"
    headers = {"Content-Type": "application/json"}
    if settings.kb_api_key:
        headers["X-API-Key"] = settings.kb_api_key

    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.post(
                f"{base_url}/query",
                headers=headers,
                json={"question": question, "top_k": 5, "retrieval_mode": "hybrid", "auto_escalate": False},
            )
            resp.raise_for_status()
            data = resp.json()
            return KBCheckResult(
                ok=True,
                status=data.get("status", "insufficient_evidence"),
                answer=data.get("answer", ""),
                sources=data.get("sources", []),
            )
    except Exception as exc:
        return KBCheckResult(
            ok=False,
            status="unavailable",
            error=f"Knowledge Brain unavailable: {exc}",
        )
