"""Sitemap XML downloader, parser, and manifest diff calculator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import httpx

from app.config import settings
from app.database import get_conn


@dataclass
class SitemapEntry:
    """Single validated article entry from sitemap XML."""

    url: str
    lastmod: str


@dataclass
class SitemapDiff:
    """Comparison of live sitemap against saved crawl_manifest."""

    total_urls: int
    new_entries: list[SitemapEntry]
    changed_entries: list[SitemapEntry]
    unchanged_urls: list[str]
    removed_urls: list[str]


def parse_sitemap_xml(xml_text: str, article_only: bool = True) -> list[SitemapEntry]:
    """Parse sitemap XML, validate URLs, optionally filter to article pages, and deduplicate."""
    root = ET.fromstring(xml_text)
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    seen: set[str] = set()
    entries: list[SitemapEntry] = []

    url_nodes = root.findall("sm:url", ns)
    if not url_nodes:
        url_nodes = root.findall(".//url")

    for node in url_nodes:
        loc_el = node.find("sm:loc", ns)
        if loc_el is None:
            loc_el = node.find("loc")
        if loc_el is None or not loc_el.text:
            continue

        url = loc_el.text.strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        if article_only and "/support/solutions/articles/" not in parsed.path:
            continue
        if url in seen:
            continue
        seen.add(url)

        lastmod_el = node.find("sm:lastmod", ns)
        if lastmod_el is None:
            lastmod_el = node.find("lastmod")
        lastmod = lastmod_el.text.strip() if lastmod_el is not None and lastmod_el.text else ""
        entries.append(SitemapEntry(url=url, lastmod=lastmod))

    return entries


async def fetch_sitemap(sitemap_url: str | None = None) -> list[SitemapEntry]:
    """Download and parse the remote sitemap XML."""
    target = sitemap_url or settings.kb_sitemap_url
    headers = {"User-Agent": "AI-Tech-Consultant-KnowledgeBrain/1.0 (+polite-crawler)"}
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        resp = await client.get(target, headers=headers)
        resp.raise_for_status()
        return parse_sitemap_xml(resp.text)


def compute_manifest_diff(entries: list[SitemapEntry], db_path: Path | None = None) -> SitemapDiff:
    """Compare sitemap entries against crawl_manifest to classify new, changed, unchanged, removed."""
    now = datetime.now(timezone.utc).isoformat()
    incoming_map = {e.url: e for e in entries}

    with get_conn(db_path) as conn:
        rows = conn.execute(
            """
            SELECT m.url, m.lastmod, m.status, COALESCE(a.is_active, 0) AS article_active
            FROM crawl_manifest m
            LEFT JOIN articles a ON a.url = m.url
            """
        ).fetchall()
        existing = {row["url"]: dict(row) for row in rows}

        new_entries: list[SitemapEntry] = []
        changed_entries: list[SitemapEntry] = []
        unchanged_urls: list[str] = []

        for url, entry in incoming_map.items():
            prev = existing.get(url)
            if prev is None:
                new_entries.append(entry)
                conn.execute(
                    """
                    INSERT INTO crawl_manifest (url, lastmod, status, attempts, updated_at)
                    VALUES (?, ?, 'pending', 0, ?)
                    """,
                    (url, entry.lastmod, now),
                )
            elif prev["status"] in ("pending", "failed", "removed") or prev["article_active"] == 0:
                changed_entries.append(entry)
                conn.execute(
                    "UPDATE crawl_manifest SET lastmod = ?, status = 'pending', updated_at = ? WHERE url = ?",
                    (entry.lastmod, now, url),
                )
            elif entry.lastmod and prev["lastmod"] and entry.lastmod != prev["lastmod"]:
                changed_entries.append(entry)
                conn.execute(
                    "UPDATE crawl_manifest SET lastmod = ?, status = 'pending', updated_at = ? WHERE url = ?",
                    (entry.lastmod, now, url),
                )
            else:
                unchanged_urls.append(url)

        removed_urls = [
            url for url, prev in existing.items() if url not in incoming_map and prev["status"] != "removed"
        ]
        for url in removed_urls:
            conn.execute(
                "UPDATE crawl_manifest SET status = 'removed', updated_at = ? WHERE url = ?",
                (now, url),
            )

    return SitemapDiff(
        total_urls=len(entries),
        new_entries=new_entries,
        changed_entries=changed_entries,
        unchanged_urls=unchanged_urls,
        removed_urls=removed_urls,
    )
