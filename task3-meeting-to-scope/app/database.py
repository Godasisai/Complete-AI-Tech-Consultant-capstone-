"""SQLite database schema and connection helper for Task 3: Meeting-to-Scope."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.config import settings


def init_db(db_path: Path | None = None) -> None:
    target = db_path or settings.db_path
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_name TEXT NOT NULL,
                project_name TEXT NOT NULL,
                approved_baseline_version INTEGER DEFAULT NULL,
                hourly_rate REAL NOT NULL DEFAULT 75.0,
                currency TEXT NOT NULL DEFAULT 'USD',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS transcripts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                meeting_label TEXT NOT NULL,
                meeting_date TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                chunk_count INTEGER NOT NULL DEFAULT 1,
                is_followup INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS requirements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                transcript_id INTEGER NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
                req_code TEXT NOT NULL,
                description TEXT NOT NULL,
                source_quote TEXT DEFAULT '',
                speaker TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'unclear',
                priority TEXT NOT NULL DEFAULT 'should-have',
                is_inferred INTEGER NOT NULL DEFAULT 0,
                feasibility_class TEXT DEFAULT 'needs_clarification',
                feasibility_notes TEXT DEFAULT '',
                kb_citations_json TEXT NOT NULL DEFAULT '[]',
                acceptance_criteria TEXT DEFAULT '',
                dependencies TEXT DEFAULT '',
                estimate_status TEXT NOT NULL DEFAULT 'not_estimated',
                version INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scope_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                transcript_id INTEGER NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
                version INTEGER NOT NULL,
                scope_json TEXT NOT NULL,
                tasks_json TEXT NOT NULL,
                low_hours REAL NOT NULL DEFAULT 0,
                likely_hours REAL NOT NULL DEFAULT 0,
                high_hours REAL NOT NULL DEFAULT 0,
                proposal_markdown TEXT NOT NULL,
                change_report_json TEXT NOT NULL DEFAULT '{}',
                open_questions_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'draft',
                approved_by TEXT DEFAULT '',
                approved_at TEXT DEFAULT '',
                model_used TEXT DEFAULT '',
                latency_ms REAL NOT NULL DEFAULT 0,
                estimated_cost_usd REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                action TEXT NOT NULL,
                actor TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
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
