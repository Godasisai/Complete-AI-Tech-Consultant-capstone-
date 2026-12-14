"""Screenshot download and vision-model description extraction."""

from __future__ import annotations

import base64
import hashlib
import mimetypes
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import settings
from app.llm_adapter import chat_completion

VISION_SYSTEM_PROMPT = (
    "You are analyzing a screenshot from a software help-center article. "
    "Extract ONLY what is clearly visible: page/tab names, UI buttons, field labels, "
    "toggle/dropdown values, error messages, and numbered steps shown in the image. "
    "If any text or label is blurry, cropped, or unreadable, explicitly state 'Unclear: ...' "
    "instead of guessing. Keep the description concise and factual (max 150 words)."
)


async def download_image(image_url: str, article_id: int, pos_idx: int, images_dir: Path | None = None) -> tuple[Path | None, str]:
    """Download an article screenshot locally and return (local_path, mime_type)."""
    target_root = images_dir or settings.images_dir
    article_dir = target_root / str(article_id)
    article_dir.mkdir(parents=True, exist_ok=True)

    url_hash = hashlib.sha256(image_url.encode("utf-8")).hexdigest()[:10]
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            resp = await client.get(
                image_url,
                headers={"User-Agent": "AI-Tech-Consultant-KnowledgeBrain/1.0"},
            )
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if not content_type.startswith("image/"):
                return None, ""
            if len(resp.content) > 5 * 1024 * 1024:
                return None, ""

            ext = mimetypes.guess_extension(content_type) or ".png"
            if ext == ".jpe":
                ext = ".jpg"
            local_path = article_dir / f"img_{pos_idx}_{url_hash}{ext}"
            local_path.write_bytes(resp.content)
            return local_path, content_type
    except Exception:
        return None, ""


async def describe_screenshot(
    image_path: Path,
    mime_type: str,
    article_title: str,
    nearby_text: str,
    alt_text: str = "",
    db_path: Path | None = None,
) -> tuple[str, str]:
    """Use the configured vision LLM to describe UI elements visible in a screenshot."""
    from io import BytesIO
    from PIL import Image

    raw = image_path.read_bytes()
    try:
        with Image.open(BytesIO(raw)) as im:
            w, h = im.size
            if w < 32 or h < 32:
                return "", f"Skipped tiny icon ({w}x{h}px)."
            # Downscale oversized screenshots to max 960px width to reduce vision token usage on free tiers
            if w > 960:
                new_h = max(32, int(h * (960 / w)))
                resized = im.convert("RGB").resize((960, new_h), Image.Resampling.LANCZOS)
                out_buf = BytesIO()
                resized.save(out_buf, format="JPEG", quality=82)
                raw = out_buf.getvalue()
                mime_type = "image/jpeg"
    except Exception:
        pass

    b64 = base64.b64encode(raw).decode("ascii")
    data_uri = f"data:{mime_type or 'image/png'};base64,{b64}"

    user_content = [
        {
            "type": "text",
            "text": (
                f"Article title: {article_title}\n"
                f"Alt text: {alt_text or 'none'}\n"
                f"Surrounding article text: {nearby_text or 'none'}\n\n"
                "Describe the visible interface labels, settings, buttons, and steps in this screenshot."
            ),
        },
        {"type": "image_url", "image_url": {"url": data_uri}},
    ]

    try:
        res = await chat_completion(
            system_prompt=VISION_SYSTEM_PROMPT,
            user_content=user_content,
            tier="vision",
            max_tokens=300,
            task_name="vision_extract",
            db_path=db_path,
        )
        desc = res.text.strip()
        uncertainty = ""
        if "unclear:" in desc.lower() or "unreadable" in desc.lower() or "blurry" in desc.lower():
            uncertainty = "Model flagged part of screenshot as unclear."
        return desc, uncertainty
    except Exception as exc:
        return "", f"Vision analysis skipped/failed: {exc}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
