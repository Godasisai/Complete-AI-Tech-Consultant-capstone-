"""Provider-agnostic async LLM client supporting Groq (free tier) and Anthropic Claude."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.database import get_conn

# Reference USD pricing per 1M tokens (Groq free tier is $0.00; paid/Anthropic rates recorded for cost comparison)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-20b": (0.0, 0.0),
    "openai/gpt-oss-120b": (0.0, 0.0),
    "qwen/qwen3.8-27b": (0.0, 0.0),
    "claude-haiku-4-5": (0.80, 4.00),
    "claude-sonnet-4-5": (3.00, 15.00),
}


@dataclass
class LLMResult:
    """Standardized response returned by the LLM adapter."""

    text: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    estimated_cost_usd: float
    retries: int


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Compute estimated USD cost from token counts using reference rates."""
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (0.0, 0.0))
    return round((prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000, 6)


def resolve_model(tier: str = "smart", provider: str | None = None, model_override: str | None = None) -> tuple[str, str]:
    """Resolve (provider, model_id) from tier ('fast'|'smart'|'vision') or explicit override."""
    active_provider = (provider or settings.llm_provider).lower()
    if model_override:
        return active_provider, model_override

    if active_provider == "anthropic":
        mapping = {
            "fast": settings.anthropic_fast_model,
            "smart": settings.anthropic_smart_model,
            "vision": settings.anthropic_vision_model,
        }
        return "anthropic", mapping.get(tier, settings.anthropic_smart_model)

    mapping = {
        "fast": settings.groq_fast_model,
        "smart": settings.groq_smart_model,
        "vision": settings.groq_vision_model,
    }
    return "groq", mapping.get(tier, settings.groq_smart_model)


def _record_telemetry(
    task_name: str,
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    latency_ms: float,
    cost: float,
    retries: int,
    success: bool,
    error_message: str = "",
    db_path: Path | None = None,
) -> None:
    try:
        with get_conn(db_path) as conn:
            conn.execute(
                """
                INSERT INTO llm_telemetry (
                    task_name, provider, model, prompt_tokens, completion_tokens,
                    latency_ms, estimated_cost_usd, retries, success, error_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_name,
                    provider,
                    model,
                    prompt_tokens,
                    completion_tokens,
                    round(latency_ms, 2),
                    cost,
                    retries,
                    1 if success else 0,
                    error_message[:500],
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    except Exception:
        pass


async def chat_completion(
    system_prompt: str,
    user_content: str | list[dict[str, Any]],
    *,
    tier: str = "smart",
    provider: str | None = None,
    model_override: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 1024,
    task_name: str = "rag_qa",
    max_retries: int = 3,
    db_path: Path | None = None,
) -> LLMResult:
    """Execute a text or multimodal completion against Groq or Anthropic with exponential backoff."""
    active_provider, model = resolve_model(tier=tier, provider=provider, model_override=model_override)
    start = time.perf_counter()
    last_err = ""

    for attempt in range(max_retries + 1):
        try:
            if active_provider == "anthropic":
                result = await _call_anthropic(system_prompt, user_content, model, temperature, max_tokens)
            else:
                result = await _call_groq(system_prompt, user_content, model, temperature, max_tokens)

            latency_ms = (time.perf_counter() - start) * 1000
            cost = estimate_cost(model, result["prompt_tokens"], result["completion_tokens"])
            _record_telemetry(
                task_name, active_provider, model, result["prompt_tokens"], result["completion_tokens"],
                latency_ms, cost, attempt, True, db_path=db_path
            )
            return LLMResult(
                text=result["text"],
                provider=active_provider,
                model=model,
                prompt_tokens=result["prompt_tokens"],
                completion_tokens=result["completion_tokens"],
                latency_ms=round(latency_ms, 2),
                estimated_cost_usd=cost,
                retries=attempt,
            )
        except httpx.HTTPStatusError as exc:
            last_err = f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
            if exc.response.status_code in (400, 401, 403, 404):
                break
            if exc.response.status_code == 429 and attempt < max_retries:
                err_body = exc.response.text.lower()
                if "tokens per day" in err_body or "tpd" in err_body:
                    fallback = settings.groq_fast_model if model != settings.groq_fast_model else settings.groq_vision_model
                    if fallback and fallback != model:
                        model = fallback
                        continue
                retry_after = float(exc.response.headers.get("retry-after") or 6.0)
                await asyncio.sleep(min(22.0, max(5.0, retry_after + 0.5)))
                continue
        except Exception as exc:
            last_err = str(exc)

        if attempt < max_retries:
            await asyncio.sleep(min(8.0, 1.5 * (2**attempt)))

    latency_ms = (time.perf_counter() - start) * 1000
    _record_telemetry(task_name, active_provider, model, 0, 0, latency_ms, 0.0, max_retries, False, last_err, db_path=db_path)
    raise RuntimeError(f"LLM call failed ({active_provider}/{model}): {last_err}")


async def _call_groq(
    system_prompt: str,
    user_content: str | list[dict[str, Any]],
    model: str,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    if not settings.groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not configured in environment/.env")

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()

    usage = data.get("usage", {})
    return {
        "text": data["choices"][0]["message"]["content"],
        "prompt_tokens": int(usage.get("prompt_tokens", 0)),
        "completion_tokens": int(usage.get("completion_tokens", 0)),
    }


async def _call_anthropic(
    system_prompt: str,
    user_content: str | list[dict[str, Any]],
    model: str,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not configured in environment/.env")

    formatted_content: str | list[dict[str, Any]] = user_content
    if isinstance(user_content, list):
        converted: list[dict[str, Any]] = []
        for item in user_content:
            if item.get("type") == "image_url":
                url_val = item["image_url"]["url"]
                if url_val.startswith("data:") and ";base64," in url_val:
                    header, b64 = url_val.split(";base64,", 1)
                    media_type = header.replace("data:", "")
                    converted.append(
                        {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}}
                    )
            else:
                converted.append(item)
        formatted_content = converted

    payload = {
        "model": model,
        "system": system_prompt,
        "messages": [{"role": "user", "content": formatted_content}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": settings.anthropic_api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()

    usage = data.get("usage", {})
    text_parts = [blk.get("text", "") for blk in data.get("content", []) if blk.get("type") == "text"]
    return {
        "text": "\n".join(text_parts).strip(),
        "prompt_tokens": int(usage.get("input_tokens", 0)),
        "completion_tokens": int(usage.get("output_tokens", 0)),
    }
