import { getDb } from "@/lib/db";
import { HIGH_RISK_CATEGORIES, type EmailCategory } from "@/email/classifier";

export const AUTONOMY_THRESHOLD = 20;

export type ReviewOutcome = "approved_as_is" | "edited" | "rejected" | "escalated";

export interface AutonomyRow {
  category: string;
  consecutive_unedited_count: number;
  autonomy_eligible: number;
  autonomy_enabled: number;
  safety_locked: number;
  last_reset_reason: string;
  updated_at: string;
}

/**
 * Exact comparison rule for "sent without changing":
 * normalizes CRLF to LF and trims outer whitespace, requiring character-for-character equality.
 */
export function isDraftUnedited(originalDraft: string, finalSentReply: string): boolean {
  const normA = originalDraft.replace(/\r\n/g, "\n").trim();
  const normB = finalSentReply.replace(/\r\n/g, "\n").trim();
  return normA.length > 0 && normA === normB;
}

export function isAutonomyActiveForCategory(category: EmailCategory): boolean {
  if (HIGH_RISK_CATEGORIES.has(category)) {
    return false;
  }
  const db = getDb();
  const row = db.prepare("SELECT * FROM autonomy_state WHERE category = ?").get(category) as AutonomyRow | undefined;
  if (!row) return false;
  return row.safety_locked === 0 && row.autonomy_eligible === 1 && row.autonomy_enabled === 1;
}

export function recordHumanReview(params: {
  emailId: number;
  draftId: number;
  outcome: ReviewOutcome;
  finalReply: string;
  editReason?: string;
  reviewer?: string;
}): {
  isExactMatch: boolean;
  autonomyState: AutonomyRow;
} {
  const db = getDb();
  const draft = db
    .prepare("SELECT id, email_id, category, suggested_reply, prompt_version FROM drafts WHERE id = ? AND email_id = ?")
    .get(params.draftId, params.emailId) as
    | { id: number; email_id: number; category: EmailCategory; suggested_reply: string; prompt_version: string }
    | undefined;

  if (!draft) {
    throw new Error(`Draft ${params.draftId} for email ${params.emailId} not found`);
  }

  const now = new Date().toISOString();
  const exactMatch = params.outcome === "approved_as_is" && isDraftUnedited(draft.suggested_reply, params.finalReply);

  // Prevent duplicate feedback logs for the same draft if retried
  const existingFeedback = db.prepare("SELECT id FROM feedback_logs WHERE draft_id = ?").get(params.draftId) as
    | { id: number }
    | undefined;
  if (existingFeedback) {
    const state = db.prepare("SELECT * FROM autonomy_state WHERE category = ?").get(draft.category) as unknown as AutonomyRow;
    return { isExactMatch: exactMatch, autonomyState: state };
  }

  db.prepare(
    `INSERT INTO feedback_logs (
      email_id, draft_id, category, original_draft, human_edited_reply, final_sent_reply,
      is_exact_match, outcome, edit_reason, reviewer, prompt_version, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
  ).run(
    params.emailId,
    params.draftId,
    draft.category,
    draft.suggested_reply,
    exactMatch ? "" : params.finalReply,
    params.finalReply,
    exactMatch ? 1 : 0,
    params.outcome,
    params.editReason || "",
    params.reviewer || "support-lead",
    draft.prompt_version,
    now
  );

  const newEmailStatus = params.outcome === "escalated" ? "escalated" : params.outcome === "rejected" ? "pending" : "sent";
  db.prepare("UPDATE emails SET status = ? WHERE id = ?").run(newEmailStatus, params.emailId);

  const current = db.prepare("SELECT * FROM autonomy_state WHERE category = ?").get(draft.category) as unknown as AutonomyRow;
  const safetyLocked = HIGH_RISK_CATEGORIES.has(draft.category) ? 1 : current.safety_locked;

  if (exactMatch) {
    const nextCount = current.consecutive_unedited_count + 1;
    const eligible = safetyLocked === 0 && nextCount >= AUTONOMY_THRESHOLD ? 1 : 0;
    db.prepare(
      `UPDATE autonomy_state
       SET consecutive_unedited_count = ?, autonomy_eligible = ?, safety_locked = ?, updated_at = ?
       WHERE category = ?`
    ).run(nextCount, eligible, safetyLocked, now, draft.category);
  } else {
    // Quality drop / human edit / rejection immediately revokes autonomy and resets streak to 0
    const reason = `Reset by ${params.outcome}${params.editReason ? `: ${params.editReason}` : ""}`;
    db.prepare(
      `UPDATE autonomy_state
       SET consecutive_unedited_count = 0, autonomy_eligible = 0, autonomy_enabled = 0,
           safety_locked = ?, last_reset_reason = ?, updated_at = ?
       WHERE category = ?`
    ).run(safetyLocked, reason, now, draft.category);
  }

  const updated = db.prepare("SELECT * FROM autonomy_state WHERE category = ?").get(draft.category) as unknown as AutonomyRow;
  return { isExactMatch: exactMatch, autonomyState: updated };
}

export function toggleCategoryAutonomy(category: EmailCategory, enabled: boolean): AutonomyRow {
  const db = getDb();
  const row = db.prepare("SELECT * FROM autonomy_state WHERE category = ?").get(category) as unknown as AutonomyRow | undefined;
  if (!row) {
    throw new Error(`Unknown category: ${category}`);
  }
  if (enabled && (row.safety_locked === 1 || HIGH_RISK_CATEGORIES.has(category))) {
    throw new Error(`Category '${category}' is safety-locked and always requires human review.`);
  }
  if (enabled && row.autonomy_eligible === 0) {
    throw new Error(
      `Category '${category}' needs ${AUTONOMY_THRESHOLD} consecutive unedited approvals first (current: ${row.consecutive_unedited_count}).`
    );
  }
  db.prepare("UPDATE autonomy_state SET autonomy_enabled = ?, updated_at = ? WHERE category = ?").run(
    enabled ? 1 : 0,
    new Date().toISOString(),
    category
  );
  return db.prepare("SELECT * FROM autonomy_state WHERE category = ?").get(category) as unknown as AutonomyRow;
}
