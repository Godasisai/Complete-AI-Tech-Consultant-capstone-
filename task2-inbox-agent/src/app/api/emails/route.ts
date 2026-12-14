import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { getDb } from "@/lib/db";
import { seedEmailsIfEmpty } from "@/email/dataset";

const CreateEmailSchema = z.object({
  sender: z.string().email(),
  subject: z.string().min(3).max(300),
  body: z.string().min(5).max(8000),
  expected_category: z.string().optional().default(""),
  is_holdout: z.boolean().optional().default(false),
});

export async function GET() {
  const db = getDb();
  seedEmailsIfEmpty();

  const emails = db
    .prepare(
      `SELECT e.*,
              d.id AS latest_draft_id,
              d.category AS draft_category,
              d.urgency AS draft_urgency,
              d.risk_level AS draft_risk_level,
              d.summary AS draft_summary,
              d.suggested_reply AS draft_reply,
              d.evidence_json AS draft_evidence_json,
              d.requires_human_approval AS draft_requires_approval,
              d.next_action AS draft_next_action,
              d.kb_available AS draft_kb_available,
              d.needs_escalation AS draft_needs_escalation,
              d.prompt_version AS draft_prompt_version,
              d.model_used AS draft_model_used,
              d.latency_ms AS draft_latency_ms
       FROM emails e
       LEFT JOIN drafts d ON d.id = (
         SELECT id FROM drafts WHERE email_id = e.id ORDER BY id DESC LIMIT 1
       )
       ORDER BY e.id ASC`
    )
    .all();

  return NextResponse.json({ emails });
}

export async function POST(req: NextRequest) {
  try {
    const json = await req.json();
    if (json?.action === "seed") {
      const res = seedEmailsIfEmpty();
      return NextResponse.json(res);
    }

    const parsed = CreateEmailSchema.parse(json);
    const db = getDb();
    const info = db
      .prepare(
        `INSERT INTO emails (sender, subject, body, expected_category, is_holdout, status, created_at)
         VALUES (?, ?, ?, ?, ?, 'pending', ?)`
      )
      .run(
        parsed.sender,
        parsed.subject,
        parsed.body,
        parsed.expected_category,
        parsed.is_holdout ? 1 : 0,
        new Date().toISOString()
      );
    return NextResponse.json({ id: Number(info.lastInsertRowid), status: "pending" }, { status: 201 });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
