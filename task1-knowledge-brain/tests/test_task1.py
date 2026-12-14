"""Unit and integration tests for Task 1: Knowledge Brain (offline-safe with deterministic test embedder)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.database import get_conn, init_db
from app.llm_adapter import LLMResult
from ingestion.crawler import run_ingestion
from ingestion.parser import parse_article_html
from ingestion.sitemap import SitemapEntry, compute_manifest_diff, parse_sitemap_xml
from retrieval.chunker import chunk_article
from retrieval.rag import answer_question
from retrieval.vector_store import HybridVectorStore


class DummyEmbedder:
    """Deterministic bag-of-words style fixed 32-dim embedder for fast offline tests."""

    def embed(self, texts: list[str]):
        import math

        out = []
        for text in texts:
            vec = [0.0] * 32
            for tok in text.lower().split():
                idx = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % 32
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


SAMPLE_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://support.brilliantdirectories.com/support/solutions</loc>
    <lastmod>2026-12-01T00:00:00+00:00</lastmod>
  </url>
  <url>
    <loc>https://support.brilliantdirectories.com/support/solutions/articles/1001-social-media</loc>
    <lastmod>2026-12-10T00:00:00+00:00</lastmod>
  </url>
  <url>
    <loc>https://support.brilliantdirectories.com/support/solutions/articles/1001-social-media</loc>
    <lastmod>2026-12-10T00:00:00+00:00</lastmod>
  </url>
  <url>
    <loc>https://support.brilliantdirectories.com/support/solutions/articles/1002-stripe-setup</loc>
    <lastmod>2026-12-11T00:00:00+00:00</lastmod>
  </url>
</urlset>
"""

SAMPLE_HTML = """
<html><body>
  <div class="breadcrumb">
    <a href="/support/solutions">Solution home</a>
    <a href="/support/solutions/1">Section: Settings</a>
    <a href="/support/solutions/folders/2">General Settings</a>
  </div>
  <article class="article-body" id="article-body">
    <h1 class="post-title heading">Social Media Tab</h1>
    <p>Open Settings &gt; General Settings &gt; Social Media tab.</p>
    <h2>Brand Links</h2>
    <p>Add your URLs here: <img src="https://cdn.example.com/screen1.png" alt="Social Settings" /></p>
    <table>
      <tr><th>Field</th><th>Purpose</th></tr>
      <tr><td>Facebook URL</td><td>Links footer icon</td></tr>
    </table>
  </article>
  <footer>Ignore this footer link</footer>
</body></html>
"""


def test_sitemap_parsing_and_manifest_diff(tmp_path: Path) -> None:
    db = tmp_path / "t1.db"
    init_db(db)

    entries = parse_sitemap_xml(SAMPLE_SITEMAP)
    assert len(entries) == 2  # Deduplicated & filtered to /articles/

    diff1 = compute_manifest_diff(entries, db_path=db)
    assert len(diff1.new_entries) == 2
    assert len(diff1.removed_urls) == 0

    # Mark one processed, update lastmod on one, remove the other
    with get_conn(db) as conn:
        conn.execute("UPDATE crawl_manifest SET status = 'processed'")

    updated_entries = [
        SitemapEntry(url=entries[0].url, lastmod="2026-12-12T00:00:00+00:00"),
    ]
    diff2 = compute_manifest_diff(updated_entries, db_path=db)
    assert len(diff2.changed_entries) == 1
    assert diff2.removed_urls == [entries[1].url]


def test_html_parser_and_semantic_chunking() -> None:
    parsed = parse_article_html(SAMPLE_HTML, "https://support.brilliantdirectories.com/support/solutions/articles/1001-social-media")
    assert parsed.title == "Social Media Tab"
    assert parsed.category == "Settings"
    assert parsed.folder == "General Settings"
    assert "Ignore this footer link" not in parsed.markdown_body
    assert len(parsed.images) == 1
    assert "Add your URLs here" in parsed.images[0].nearby_text

    chunks = chunk_article(
        article_id=1,
        article_title=parsed.title,
        url=parsed.url,
        markdown_body=parsed.markdown_body,
        images=[{"position_index": 0, "image_url": parsed.images[0].image_url, "vision_description": "Shows Facebook URL toggle"}],
    )
    assert len(chunks) >= 2
    brand_chunks = [c for c in chunks if c.section_heading == "Brand Links"]
    assert len(brand_chunks) == 1
    assert "Facebook URL" in brand_chunks[0].content
    assert "Shows Facebook URL toggle" in brand_chunks[0].to_embedding_text()


@pytest.mark.asyncio
async def test_hybrid_search_rag_and_abstention(tmp_path: Path) -> None:
    db = tmp_path / "t1.db"
    qdrant = tmp_path / "qdrant"
    init_db(db)
    store = HybridVectorStore(db_path=db, qdrant_path=qdrant, embedder=DummyEmbedder())

    parsed = parse_article_html(SAMPLE_HTML, "https://support.brilliantdirectories.com/support/solutions/articles/1001-social-media")
    with get_conn(db) as conn:
        cur = conn.execute(
            "INSERT INTO articles (url, title, category, folder, markdown_body, content_hash, lastmod, is_active, ingested_at) VALUES (?, ?, ?, ?, ?, ?, '', 1, 'now')",
            (parsed.url, parsed.title, parsed.category, parsed.folder, parsed.markdown_body, parsed.content_hash),
        )
        art_id = int(cur.lastrowid)

    chunks = chunk_article(art_id, parsed.title, parsed.url, parsed.markdown_body)
    store.index_article_chunks(art_id, chunks)

    mock_llm = LLMResult(
        text="Go to Settings > General Settings > Social Media tab and enter your Facebook URL [1].",
        provider="groq",
        model="llama-3.3-70b-versatile",
        prompt_tokens=100,
        completion_tokens=20,
        latency_ms=120.0,
        estimated_cost_usd=0.0,
        retries=0,
    )

    with patch("retrieval.rag.chat_completion", new=AsyncMock(return_value=mock_llm)):
        ans = await answer_question("Where do I add my Facebook URL?", store=store, db_path=db)
        assert ans.status == "answered"
        assert ans.needs_human is False
        assert len(ans.sources) == 1
        assert ans.sources[0].url == parsed.url

    # Unrelated question should abstain and create escalation
    mock_insufficient = LLMResult(
        text="INSUFFICIENT_EVIDENCE: No documentation found about cryptocurrency mining.",
        provider="groq",
        model="llama-3.3-70b-versatile",
        prompt_tokens=80,
        completion_tokens=15,
        latency_ms=90.0,
        estimated_cost_usd=0.0,
        retries=0,
    )
    with patch("retrieval.rag.chat_completion", new=AsyncMock(return_value=mock_insufficient)):
        ans2 = await answer_question("Does BD support Bitcoin mining?", store=store, min_relevance=0.99, db_path=db)
        assert ans2.status == "insufficient_evidence"
        assert ans2.needs_human is True
        assert ans2.escalation_id is not None


@pytest.mark.asyncio
async def test_crawler_removal_deactivates_article(tmp_path: Path) -> None:
    db = tmp_path / "t1.db"
    qdrant = tmp_path / "qdrant"
    init_db(db)
    store = HybridVectorStore(db_path=db, qdrant_path=qdrant, embedder=DummyEmbedder())

    url = "https://support.brilliantdirectories.com/support/solutions/articles/1001-social-media"
    with patch("ingestion.crawler._fetch_with_retries", new=AsyncMock(return_value=SAMPLE_HTML)):
        summary1 = await run_ingestion(
            sitemap_entries=[SitemapEntry(url=url, lastmod="2026-12-10")],
            process_images=False,
            db_path=db,
            qdrant_path=qdrant,
            store=store,
        )
        assert summary1.added == 1

    # Now simulate article removed from sitemap
    summary2 = await run_ingestion(
        sitemap_entries=[],
        process_images=False,
        db_path=db,
        qdrant_path=qdrant,
        store=store,
    )
    assert summary2.removed == 1
    assert store.search("Facebook URL", top_k=3) == []
