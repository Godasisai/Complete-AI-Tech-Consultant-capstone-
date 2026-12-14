import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { recordHumanReview } from "@/feedback/autonomy";

const ReviewSchema = z.object({
  draftId: z.number().int().positive(),
  outcome: z.enum(["approved_as_is", "edited", "rejected", "escalated"]),
  finalReply: z.string().min(1),
  editReason: z.string().optional().default(""),
  reviewer: z.string().optional().default("support-lead"),
});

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
    const body = ReviewSchema.parse(await req.json());
    const result = recordHumanReview({
      emailId,
      draftId: body.draftId,
      outcome: body.outcome,
      finalReply: body.finalReply,
      editReason: body.editReason,
      reviewer: body.reviewer,
    });
    return NextResponse.json(result);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
