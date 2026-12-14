import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { generateEmailDraft } from "@/drafting/drafter";

const DraftBodySchema = z
  .object({
    modelOverride: z.string().optional(),
    simulateKbOffline: z.boolean().optional(),
  })
  .optional();

export async function POST(
  req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  try {
    const { id } = await context.params;
    const emailId = Number(id);
    if (!Number.isInteger(emailId) || emailId <= 0) {
      return NextResponse.json({ error: "Invalid email id" }, { status: 400 });
    }
    const rawBody = await req.json().catch(() => ({}));
    const opts = DraftBodySchema.parse(rawBody);
    const result = await generateEmailDraft(emailId, opts);
    return NextResponse.json(result);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: message }, { status: 500 });
  }
}
