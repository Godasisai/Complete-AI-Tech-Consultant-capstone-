import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { getDb } from "@/lib/db";
import { EmailCategoryEnum } from "@/email/classifier";
import { toggleCategoryAutonomy } from "@/feedback/autonomy";

const ToggleSchema = z.object({
  category: EmailCategoryEnum,
  enabled: z.boolean(),
});

export async function GET() {
  const db = getDb();
  const categories = db.prepare("SELECT * FROM autonomy_state ORDER BY category ASC").all();
  const feedback = db.prepare("SELECT * FROM feedback_logs ORDER BY id DESC LIMIT 30").all();
  return NextResponse.json({ categories, recent_feedback: feedback });
}

export async function POST(req: NextRequest) {
  try {
    const body = ToggleSchema.parse(await req.json());
    const updated = toggleCategoryAutonomy(body.category, body.enabled);
    return NextResponse.json({ updated });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
