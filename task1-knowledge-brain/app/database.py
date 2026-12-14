"""SQLite database schema and connection helpers for Task 1."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.config import settings


def init_db(db_path: Path | None = None) -> None:
    """Create all SQLite tables and FTS5 indexes if they do not exist."""
    target = db_path or settings.db_path
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS crawl_manifest (
                url TEXT PRIMARY KEY,
                category TEXT DEFAULT '',
                folder TEXT DEFAULT '',
                title TEXT DEFAULT '',
                lastmod TEXT DEFAULT '',
                content_hash TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                category TEXT DEFAULT '',
                folder TEXT DEFAULT '',
                markdown_body TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                lastmod TEXT DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                ingested_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS article_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
                image_url TEXT NOT NULL,
                local_path TEXT DEFAULT '',
                alt_text TEXT DEFAULT '',
                nearby_text TEXT DEFAULT '',
                vision_description TEXT DEFAULT '',
                uncertainty_note TEXT DEFAULT '',
                position_index INTEGER NOT NULL DEFAULT 0,
                analyzed_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS chunks (
                id TEXT PRIMARY KEY,
                article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
                section_heading TEXT DEFAULT '',
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                image_refs_json TEXT NOT NULL DEFAULT '[]',
                token_count INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                chunk_id UNINDEXED,
                article_title,
                section_heading,
                content
            );

            CREATE TABLE IF NOT EXISTS escalations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL,
                retrieved_context_json TEXT NOT NULL DEFAULT '[]',
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                resolved_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS expert_knowledge (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                escalation_id INTEGER REFERENCES escalations(id) ON DELETE SET NULL,
                question TEXT NOT NULL,
                approved_answer TEXT NOT NULL,
                supporting_urls_json TEXT NOT NULL DEFAULT '[]',
                expert_notes TEXT DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1,
                expires_at TEXT DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ingestion_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT DEFAULT '',
                total_sitemap_urls INTEGER NOT NULL DEFAULT 0,
                added_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                unchanged_count INTEGER NOT NULL DEFAULT 0,
                removed_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'running'
            );

            CREATE TABLE IF NOT EXISTS llm_telemetry (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_name TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                latency_ms REAL NOT NULL DEFAULT 0.0,
                estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                retries INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 1,
                error_message TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            """
        )


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with Row factory enabled."""
    target = db_path or settings.db_path
    conn = sqlite3.connect(target, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
