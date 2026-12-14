import { getDb } from "./db";

export interface PromptVersionRow {
  version: string;
  instructions_text: string;
  change_reason: string;
  eval_score: number | null;
  is_active: number;
  created_at: string;
}

export function listPromptVersions(): PromptVersionRow[] {
  const db = getDb();
  return db
    .prepare("SELECT * FROM prompt_versions ORDER BY created_at DESC")
    .all() as unknown as PromptVersionRow[];
}

export function createPromptVersion(params: {
  version: string;
  instructionsText: string;
  changeReason: string;
  evalScore?: number | null;
  activate?: boolean;
}): PromptVersionRow {
  const db = getDb();
  const now = new Date().toISOString();
  if (params.activate ?? true) {
    db.prepare("UPDATE prompt_versions SET is_active = 0").run();
  }
  db.prepare(
    `INSERT INTO prompt_versions (version, instructions_text, change_reason, eval_score, is_active, created_at)
     VALUES (?, ?, ?, ?, ?, ?)`
  ).run(
    params.version,
    params.instructionsText,
    params.changeReason,
    params.evalScore ?? null,
    (params.activate ?? true) ? 1 : 0,
    now
  );
  return db.prepare("SELECT * FROM prompt_versions WHERE version = ?").get(params.version) as unknown as PromptVersionRow;
}

export function activatePromptVersion(version: string): PromptVersionRow {
  const db = getDb();
  const exists = db.prepare("SELECT * FROM prompt_versions WHERE version = ?").get(version) as PromptVersionRow | undefined;
  if (!exists) {
    throw new Error(`Prompt version '${version}' does not exist`);
  }
  db.prepare("UPDATE prompt_versions SET is_active = 0").run();
  db.prepare("UPDATE prompt_versions SET is_active = 1 WHERE version = ?").run(version);
  return db.prepare("SELECT * FROM prompt_versions WHERE version = ?").get(version) as unknown as PromptVersionRow;
}
