"""Polite, resumable, idempotent crawler for Brilliant Directories Solution Center."""

from __future__ import annotations

import asyncio
import gc
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import settings
from app.database import get_conn
from ingestion.parser import parse_article_html
from ingestion.sitemap import SitemapEntry, compute_manifest_diff, fetch_sitemap
from multimodal.vision import describe_screenshot, download_image, now_iso
from retrieval.chunker import chunk_article
from retrieval.vector_store import HybridVectorStore


@dataclass
class CrawlSummary:
    """Result metrics from a single ingestion run."""

    run_id: int
    total_sitemap_urls: int
    added: int
    updated: int
    unchanged: int
    removed: int
    failed: int
    status: str


async def _fetch_with_retries(client: httpx.AsyncClient, url: str, max_retries: int = 3) -> str:
    headers = {"User-Agent": "AI-Tech-Consultant-KnowledgeBrain/1.0 (+polite-crawler)"}
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code in (404, 410, 403):
                resp.raise_for_status()
            if resp.status_code in (429, 500, 502, 503, 504):
                raise httpx.HTTPStatusError(
                    f"Retryable status {resp.status_code}", request=resp.request, response=resp
                )
            resp.raise_for_status()
            return resp.text
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response.status_code in (400, 401, 403, 404, 410):
                raise
        except Exception as exc:
            last_exc = exc

        if attempt < max_retries:
            await asyncio.sleep(min(10.0, 1.5 * (2**attempt)))

    assert last_exc is not None
    raise last_exc


def _deactivate_removed_articles(removed_urls: list[str], store: HybridVectorStore, db_path: Path | None = None) -> int:
    if not removed_urls:
        return 0
    art_ids: list[int] = []
    with get_conn(db_path) as conn:
        for url in removed_urls:
            row = conn.execute("SELECT id FROM articles WHERE url = ? AND is_active = 1", (url,)).fetchone()
            if row:
                art_id = int(row["id"])
                conn.execute("UPDATE articles SET is_active = 0 WHERE id = ?", (art_id,))
                art_ids.append(art_id)
    for art_id in art_ids:
        store.delete_article_chunks(art_id)
    return len(art_ids)


async def run_ingestion(
    *,
    max_pages: int | None = None,
    force_reindex: bool = False,
    process_images: bool = True,
    sitemap_entries: list[SitemapEntry] | None = None,
    db_path: Path | None = None,
    qdrant_path: Path | None = None,
    images_dir: Path | None = None,
    store: HybridVectorStore | None = None,
) -> CrawlSummary:
    """Execute a polite, resumable incremental crawl and indexing run."""
    target_db = db_path or settings.db_path
    vector_store = store or HybridVectorStore(db_path=target_db, qdrant_path=qdrant_path or settings.qdrant_path)
    started_at = now_iso()

    with get_conn(target_db) as conn:
        cur = conn.execute(
            "INSERT INTO ingestion_runs (started_at, status) VALUES (?, 'running')",
            (started_at,),
        )
        run_id = int(cur.lastrowid)

    entries = sitemap_entries if sitemap_entries is not None else await fetch_sitemap()
    diff = compute_manifest_diff(entries, db_path=target_db)

    removed_deactivated = _deactivate_removed_articles(diff.removed_urls, vector_store, db_path=target_db)

    # Determine queue: new + changed (or all if force_reindex)
    with get_conn(target_db) as conn:
        if force_reindex:
            queue_rows = conn.execute(
                "SELECT url, lastmod FROM crawl_manifest WHERE status != 'removed' ORDER BY updated_at ASC"
            ).fetchall()
        else:
            queue_rows = conn.execute(
                "SELECT url, lastmod FROM crawl_manifest WHERE status = 'pending' ORDER BY updated_at ASC"
            ).fetchall()

    queue = [(r["url"], r["lastmod"]) for r in queue_rows]
    if max_pages is not None and max_pages > 0:
        queue = queue[:max_pages]

    new_set = {e.url for e in diff.new_entries}
    concurrency = 1 if os.environ.get("RENDER") else max(1, settings.kb_max_concurrency)
    sem = asyncio.Semaphore(concurrency)
    max_imgs = 2 if os.environ.get("RENDER") else 5

    added_count = 0
    updated_count = 0
    failed_count = 0

    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:

        async def process_one(url: str, lastmod: str) -> None:
            nonlocal added_count, updated_count, failed_count
            async with sem:
                await asyncio.sleep(max(0.0, settings.kb_crawl_delay_sec))
                try:
                    html = await _fetch_with_retries(client, url)
                    parsed = parse_article_html(html, url)

                    with get_conn(target_db) as conn:
                        existing = conn.execute(
                            "SELECT id, content_hash, is_active FROM articles WHERE url = ?",
                            (url,),
                        ).fetchone()

                        if existing and existing["content_hash"] == parsed.content_hash and existing["is_active"] == 1 and not force_reindex:
                            conn.execute(
                                "UPDATE crawl_manifest SET status = 'processed', title = ?, category = ?, folder = ?, lastmod = ?, content_hash = ?, updated_at = ? WHERE url = ?",
                                (parsed.title, parsed.category, parsed.folder, lastmod, parsed.content_hash, now_iso(), url),
                            )
                            return

                        if existing:
                            article_id = int(existing["id"])
                            conn.execute(
                                """
                                UPDATE articles
                                SET title = ?, category = ?, folder = ?, markdown_body = ?,
                                    content_hash = ?, lastmod = ?, is_active = 1, ingested_at = ?
                                WHERE id = ?
                                """,
                                (
                                    parsed.title,
                                    parsed.category,
                                    parsed.folder,
                                    parsed.markdown_body,
                                    parsed.content_hash,
                                    lastmod,
                                    now_iso(),
                                    article_id,
                                ),
                            )
                            conn.execute("DELETE FROM article_images WHERE article_id = ?", (article_id,))
                            is_new = False
                        else:
                            cur = conn.execute(
                                """
                                INSERT INTO articles (url, title, category, folder, markdown_body, content_hash, lastmod, is_active, ingested_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                                """,
                                (
                                    url,
                                    parsed.title,
                                    parsed.category,
                                    parsed.folder,
                                    parsed.markdown_body,
                                    parsed.content_hash,
                                    lastmod,
                                    now_iso(),
                                ),
                            )
                            article_id = int(cur.lastrowid)
                            is_new = url in new_set

                    # Download and analyze screenshots (capped to keep free-tier RAM under 512MB)
                    image_records: list[dict] = []
                    for img in parsed.images[:max_imgs]:
                        local_path_str = ""
                        vision_desc = ""
                        uncertainty = ""
                        if process_images:
                            local_path, mime = await download_image(
                                img.image_url, article_id, img.position_index, images_dir=images_dir
                            )
                            if local_path is not None:
                                local_path_str = str(local_path)
                                if settings.groq_api_key or settings.anthropic_api_key:
                                    vision_desc, uncertainty = await describe_screenshot(
                                        local_path,
                                        mime,
                                        parsed.title,
                                        img.nearby_text,
                                        img.alt_text,
                                        db_path=target_db,
                                    )

                        with get_conn(target_db) as conn:
                            cur_img = conn.execute(
                                """
                                INSERT INTO article_images (
                                    article_id, image_url, local_path, alt_text, nearby_text,
                                    vision_description, uncertainty_note, position_index, analyzed_at
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    article_id,
                                    img.image_url,
                                    local_path_str,
                                    img.alt_text,
                                    img.nearby_text,
                                    vision_desc,
                                    uncertainty,
                                    img.position_index,
                                    now_iso() if vision_desc else "",
                                ),
                            )
                            img_id = int(cur_img.lastrowid)

                        image_records.append(
                            {
                                "id": img_id,
                                "image_url": img.image_url,
                                "local_path": local_path_str,
                                "alt_text": img.alt_text,
                                "vision_description": vision_desc,
                                "uncertainty_note": uncertainty,
                                "position_index": img.position_index,
                            }
                        )

                    chunks = chunk_article(
                        article_id=article_id,
                        article_title=parsed.title,
                        url=url,
                        markdown_body=parsed.markdown_body,
                        images=image_records,
                    )
                    await asyncio.to_thread(vector_store.index_article_chunks, article_id, chunks)
                    gc.collect()

                    with get_conn(target_db) as conn:
                        conn.execute(
                            """
                            UPDATE crawl_manifest
                            SET category = ?, folder = ?, title = ?, lastmod = ?, content_hash = ?,
                                status = 'processed', attempts = attempts + 1, last_error = '', updated_at = ?
                            WHERE url = ?
                            """,
                            (parsed.category, parsed.folder, parsed.title, lastmod, parsed.content_hash, now_iso(), url),
                        )

                    if is_new:
                        added_count += 1
                    else:
                        updated_count += 1

                except Exception as exc:
                    failed_count += 1
                    with get_conn(target_db) as conn:
                        conn.execute(
                            """
                            UPDATE crawl_manifest
                            SET status = 'failed', attempts = attempts + 1, last_error = ?, updated_at = ?
                            WHERE url = ?
                            """,
                            (str(exc)[:400], now_iso(), url),
                        )

        await asyncio.gather(*(process_one(u, lm) for u, lm in queue))

    final_status = "completed_with_errors" if failed_count > 0 else "completed"
    finished_at = now_iso()
    with get_conn(target_db) as conn:
        conn.execute(
            """
            UPDATE ingestion_runs
            SET finished_at = ?, total_sitemap_urls = ?, added_count = ?, updated_count = ?,
                unchanged_count = ?, removed_count = ?, failed_count = ?, status = ?
            WHERE id = ?
            """,
            (
                finished_at,
                diff.total_urls,
                added_count,
                updated_count,
                len(diff.unchanged_urls),
                removed_deactivated,
                failed_count,
                final_status,
                run_id,
            ),
        )

    return CrawlSummary(
        run_id=run_id,
        total_sitemap_urls=diff.total_urls,
        added=added_count,
        updated=updated_count,
        unchanged=len(diff.unchanged_urls),
        removed=removed_deactivated,
        failed=failed_count,
        status=final_status,
    )
