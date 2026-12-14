"""Provider-agnostic async LLM client for Task 3 supporting Groq (free) and Anthropic Claude."""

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

MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-20b": (0.0, 0.0),
    "openai/gpt-oss-120b": (0.0, 0.0),
    "qwen/qwen3.8-27b": (0.0, 0.0),
    "claude-haiku-4-5": (0.80, 4.00),
    "claude-sonnet-4-5": (3.00, 15.00),
}


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    estimated_cost_usd: float
    retries: int


def resolve_model(tier: str = "smart", model_override: str | None = None) -> tuple[str, str]:
    provider = settings.llm_provider.lower()
    if model_override:
        return provider, model_override
    if provider == "anthropic":
        return "anthropic", settings.anthropic_fast_model if tier == "fast" else settings.anthropic_smart_model
    return "groq", settings.groq_fast_model if tier == "fast" else settings.groq_smart_model


def estimate_cost(model: str, in_tok: int, out_tok: int) -> float:
    r_in, r_out = MODEL_PRICING_PER_1M.get(model, (0.0, 0.0))
    return round((in_tok * r_in + out_tok * r_out) / 1_000_000, 6)


def _log_telemetry(
    task_name: str,
    provider: str,
    model: str,
    in_tok: int,
    out_tok: int,
    latency_ms: float,
    cost: float,
    retries: int,
    success: bool,
    err: str = "",
    db_path: Path | None = None,
) -> None:
    try:
        with get_conn(db_path) as conn:
            conn.execute(
                """
                INSERT INTO llm_telemetry (task_name, provider, model, prompt_tokens, completion_tokens, latency_ms, estimated_cost_usd, retries, success, error_message, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (task_name, provider, model, in_tok, out_tok, round(latency_ms, 2), cost, retries, 1 if success else 0, err[:400], datetime.now(timezone.utc).isoformat()),
            )
    except Exception:
        pass


async def chat_completion(
    system_prompt: str,
    user_prompt: str,
    *,
    tier: str = "smart",
    model_override: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 1600,
    json_mode: bool = False,
    task_name: str = "scope_agent",
    max_retries: int = 3,
    db_path: Path | None = None,
) -> LLMResult:
    provider, model = resolve_model(tier=tier, model_override=model_override)
    t0 = time.perf_counter()
    last_err = ""

    import re

    use_json_mode = json_mode and "gpt-oss-20b" not in model
    if "qwen" in model:
        max_tokens = min(max_tokens, 900)
    for attempt in range(max_retries + 2):
        try:
            if provider == "anthropic":
                res = await _call_anthropic(system_prompt, user_prompt, model, temperature, max_tokens)
            else:
                res = await _call_groq(system_prompt, user_prompt, model, temperature, max_tokens, use_json_mode)

            latency_ms = (time.perf_counter() - t0) * 1000
            cost = estimate_cost(model, res["prompt_tokens"], res["completion_tokens"])
            _log_telemetry(task_name, provider, model, res["prompt_tokens"], res["completion_tokens"], latency_ms, cost, attempt, True, db_path=db_path)
            return LLMResult(
                text=res["text"],
                provider=provider,
                model=model,
                prompt_tokens=res["prompt_tokens"],
                completion_tokens=res["completion_tokens"],
                latency_ms=round(latency_ms, 2),
                estimated_cost_usd=cost,
                retries=attempt,
            )
        except httpx.HTTPStatusError as exc:
            last_err = f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
            err_lower = exc.response.text.lower()
            if exc.response.status_code == 400 and use_json_mode and "json_validate_failed" in err_lower and attempt < max_retries + 1:
                use_json_mode = False
                continue
            if exc.response.status_code in (400, 401, 403, 404):
                break
            if exc.response.status_code == 429 and attempt < max_retries + 1:
                if "tokens per day" in err_lower or "tpd" in err_lower:
                    fallback = settings.groq_fast_model if model != settings.groq_fast_model else "qwen/qwen3.8-27b"
                    if fallback and fallback != model:
                        model = fallback
                        if "qwen" in model:
                            max_tokens = min(max_tokens, 900)
                        use_json_mode = False
                        continue
                m_wait = re.search(r"try again in\s+([0-9.]+)s", err_lower)
                wait_sec = float(m_wait.group(1)) if m_wait else float(exc.response.headers.get("retry-after") or 8.0)
                await asyncio.sleep(min(48.0, max(5.0, wait_sec + 1.5)))
                continue
        except Exception as exc:
            last_err = str(exc)

        if attempt < max_retries:
            await asyncio.sleep(min(8.0, 1.5 * (2**attempt)))

    latency_ms = (time.perf_counter() - t0) * 1000
    _log_telemetry(task_name, provider, model, 0, 0, latency_ms, 0.0, max_retries, False, last_err, db_path=db_path)
    raise RuntimeError(f"LLM call failed ({provider}/{model}): {last_err}")


async def _call_groq(
    system_prompt: str,
    user_prompt: str,
    model: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
) -> dict[str, Any]:
    if not settings.groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not configured in environment/.env")
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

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
    user_prompt: str,
    model: str,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not configured in environment/.env")
    payload = {
        "model": model,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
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
    text = "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    return {
        "text": text,
        "prompt_tokens": int(usage.get("input_tokens", 0)),
        "completion_tokens": int(usage.get("output_tokens", 0)),
    }
