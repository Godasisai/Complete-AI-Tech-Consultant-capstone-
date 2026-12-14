import { DatabaseSync } from "node:sqlite";
import fs from "node:fs";
import path from "node:path";

const DEFAULT_DATA_DIR = path.resolve(process.cwd(), "data");

export function getDbPath(): string {
  const dir = process.env.DATA_DIR || DEFAULT_DATA_DIR;
  fs.mkdirSync(dir, { recursive: true });
  return path.join(dir, "task2.db");
}

let _db: DatabaseSync | null = null;
let _initializedPath: string | null = null;

export function getDb(customPath?: string): DatabaseSync {
  const targetPath = customPath || getDbPath();
  if (_db && _initializedPath === targetPath) {
    return _db;
  }
  if (_db) {
    _db.close();
  }
  const db = new DatabaseSync(targetPath);
  db.exec("PRAGMA journal_mode = WAL;");
  db.exec("PRAGMA foreign_keys = ON;");
  initSchema(db);
  _db = db;
  _initializedPath = targetPath;
  return db;
}

export function initSchema(db: DatabaseSync): void {
  db.exec(`
    CREATE TABLE IF NOT EXISTS emails (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      sender TEXT NOT NULL,
      subject TEXT NOT NULL,
      body TEXT NOT NULL,
      expected_category TEXT DEFAULT '',
      expected_risk TEXT DEFAULT '',
      is_holdout INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'pending',
      created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS drafts (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      email_id INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
      category TEXT NOT NULL,
      urgency TEXT NOT NULL,
      risk_level TEXT NOT NULL,
      summary TEXT NOT NULL,
      suggested_reply TEXT NOT NULL,
      evidence_json TEXT NOT NULL DEFAULT '[]',
      requires_human_approval INTEGER NOT NULL DEFAULT 1,
      next_action TEXT DEFAULT '',
      kb_available INTEGER NOT NULL DEFAULT 1,
      needs_escalation INTEGER NOT NULL DEFAULT 0,
      prompt_version TEXT NOT NULL,
      model_used TEXT NOT NULL,
      provider TEXT NOT NULL,
      latency_ms REAL NOT NULL DEFAULT 0,
      estimated_cost_usd REAL NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS feedback_logs (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      email_id INTEGER NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
      draft_id INTEGER NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
      category TEXT NOT NULL,
      original_draft TEXT NOT NULL,
      human_edited_reply TEXT DEFAULT '',
      final_sent_reply TEXT NOT NULL,
      is_exact_match INTEGER NOT NULL DEFAULT 0,
      outcome TEXT NOT NULL,
      edit_reason TEXT DEFAULT '',
      reviewer TEXT DEFAULT 'support-agent',
      prompt_version TEXT NOT NULL,
      created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS autonomy_state (
      category TEXT PRIMARY KEY,
      consecutive_unedited_count INTEGER NOT NULL DEFAULT 0,
      autonomy_eligible INTEGER NOT NULL DEFAULT 0,
      autonomy_enabled INTEGER NOT NULL DEFAULT 0,
      safety_locked INTEGER NOT NULL DEFAULT 0,
      last_reset_reason TEXT DEFAULT '',
      updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS prompt_versions (
      version TEXT PRIMARY KEY,
      instructions_text TEXT NOT NULL,
      change_reason TEXT DEFAULT '',
      eval_score REAL DEFAULT NULL,
      is_active INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS llm_telemetry (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      task_name TEXT NOT NULL,
      provider TEXT NOT NULL,
      model TEXT NOT NULL,
      prompt_tokens INTEGER NOT NULL DEFAULT 0,
      completion_tokens INTEGER NOT NULL DEFAULT 0,
      latency_ms REAL NOT NULL DEFAULT 0,
      estimated_cost_usd REAL NOT NULL DEFAULT 0,
      retries INTEGER NOT NULL DEFAULT 0,
      success INTEGER NOT NULL DEFAULT 1,
      error_message TEXT DEFAULT '',
      created_at TEXT NOT NULL
    );
  `);

  const now = new Date().toISOString();
  const categories: Array<[string, number]> = [
    ["how_to", 0],
    ["troubleshooting", 0],
    ["project_request", 1],
    ["refund_cancellation", 1],
    ["complaint", 1],
    ["quote_request", 1],
    ["follow_up", 0],
  ];

  const insertCat = db.prepare(
    `INSERT OR IGNORE INTO autonomy_state (category, consecutive_unedited_count, autonomy_eligible, autonomy_enabled, safety_locked, last_reset_reason, updated_at)
     VALUES (?, 0, 0, 0, ?, '', ?)`
  );
  for (const [cat, locked] of categories) {
    insertCat.run(cat, locked, now);
  }

  db.prepare(
    `INSERT OR IGNORE INTO prompt_versions (version, instructions_text, change_reason, is_active, created_at)
     VALUES (?, ?, ?, 1, ?)`
  ).run(
    "v1.0",
    "Write clear, empathetic, concise customer support replies grounded ONLY in verified Knowledge Brain evidence. Never promise unauthorized refunds, custom development dates, or pricing quotes. If product evidence is unavailable, acknowledge the question and route to a specialist.",
    "Initial baseline prompt",
    now
  );
}
