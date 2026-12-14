import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { getDb } from "@/lib/db";
import { REALISTIC_EMAIL_DATASET, seedEmailsIfEmpty } from "@/email/dataset";
import { AUTONOMY_THRESHOLD, isDraftUnedited, recordHumanReview, toggleCategoryAutonomy } from "@/feedback/autonomy";
import { generateEmailDraft } from "@/drafting/drafter";

describe("Task 2: Inbox Agent", () => {
  let tmpDir: string;

  beforeAll(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "task2-test-"));
    process.env.DATA_DIR = tmpDir;
    getDb(path.join(tmpDir, "task2.db"));
  });

  it("seeds at least 50 realistic customer emails across all 7 categories", () => {
    const res = seedEmailsIfEmpty();
    expect(res.total).toBeGreaterThanOrEqual(50);
    const categories = new Set(REALISTIC_EMAIL_DATASET.map((e) => e.expected_category));
    expect(categories.size).toBe(7);
  });

  it("detects exact-match vs edited replies accurately", () => {
    expect(isDraftUnedited("Hello,\r\nPlease open Settings.", "Hello,\nPlease open Settings.  ")).toBe(true);
    expect(isDraftUnedited("Hello, please open Settings.", "Hello, please open Design Settings.")).toBe(false);
  });

  it("enforces 20-consecutive-approval autonomy rule, resets on edit, and safety-locks high-risk categories", () => {
    const db = getDb();
    const emailRow = db.prepare("SELECT id FROM emails WHERE expected_category = 'how_to' LIMIT 1").get() as { id: number };
    const now = new Date().toISOString();

    // Create 20 drafts and approve them unedited
    for (let i = 0; i < AUTONOMY_THRESHOLD; i++) {
      const info = db
        .prepare(
          `INSERT INTO drafts (email_id, category, urgency, risk_level, summary, suggested_reply, evidence_json, requires_human_approval, next_action, kb_available, needs_escalation, prompt_version, model_used, provider, latency_ms, estimated_cost_usd, created_at)
           VALUES (?, 'how_to', 'low', 'low', 'How-to summary', ?, '[]', 1, 'none', 1, 0, 'v1.0', 'test', 'groq', 10, 0, ?)`
        )
        .run(emailRow.id, `Step-by-step reply ${i}`, now);

      const res = recordHumanReview({
        emailId: emailRow.id,
        draftId: Number(info.lastInsertRowid),
        outcome: "approved_as_is",
        finalReply: `Step-by-step reply ${i}`,
      });
      expect(res.isExactMatch).toBe(true);
    }

    const enabledState = toggleCategoryAutonomy("how_to", true);
    expect(enabledState.autonomy_eligible).toBe(1);
    expect(enabledState.autonomy_enabled).toBe(1);

    // Now an edited draft must immediately revoke autonomy and reset count to 0
    const badDraft = db
      .prepare(
        `INSERT INTO drafts (email_id, category, urgency, risk_level, summary, suggested_reply, evidence_json, requires_human_approval, next_action, kb_available, needs_escalation, prompt_version, model_used, provider, latency_ms, estimated_cost_usd, created_at)
         VALUES (?, 'how_to', 'low', 'low', 'How-to summary', 'Draft A', '[]', 1, 'none', 1, 0, 'v1.0', 'test', 'groq', 10, 0, ?)`
      )
      .run(emailRow.id, now);

    const afterEdit = recordHumanReview({
      emailId: emailRow.id,
      draftId: Number(badDraft.lastInsertRowid),
      outcome: "edited",
      finalReply: "Edited Draft B",
      editReason: "Tone too abrupt",
    });
    expect(afterEdit.isExactMatch).toBe(false);
    expect(afterEdit.autonomyState.consecutive_unedited_count).toBe(0);
    expect(afterEdit.autonomyState.autonomy_enabled).toBe(0);

    // High-risk refund_cancellation must remain safety-locked
    expect(() => toggleCategoryAutonomy("refund_cancellation", true)).toThrow(/safety-locked/);
  });

  it("handles Knowledge Brain outage safely without fabricating product answers", async () => {
    const db = getDb();
    const howTo = db.prepare("SELECT id FROM emails WHERE expected_category = 'how_to' LIMIT 1").get() as { id: number };

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          choices: [
            {
              message: {
                content: JSON.stringify({
                  category: "how_to",
                  urgency: "low",
                  risk_level: "low",
                  summary: "Customer asks how to replace website logo.",
                  needs_product_knowledge: true,
                  knowledge_query: "How do I update my website logo?",
                  contains_prompt_injection: false,
                }),
              },
            },
          ],
          usage: { prompt_tokens: 50, completion_tokens: 30 },
        }),
        { status: 200 }
      )
    );

    process.env.GROQ_API_KEY = "test-key";
    const result = await generateEmailDraft(howTo.id, { simulateKbOffline: true });
    expect(result.kbAvailable).toBe(false);
    expect(result.structured.requires_human_approval).toBe(true);
    expect(result.structured.suggested_reply.toLowerCase()).toContain("temporarily unavailable");

    fetchSpy.mockRestore();
  });
});
