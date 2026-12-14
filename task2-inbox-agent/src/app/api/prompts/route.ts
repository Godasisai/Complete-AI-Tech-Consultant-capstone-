import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { activatePromptVersion, createPromptVersion, listPromptVersions } from "@/lib/prompts";

const CreatePromptSchema = z.object({
  action: z.enum(["create", "activate"]),
  version: z.string().min(2).max(40),
  instructionsText: z.string().optional(),
  changeReason: z.string().optional().default(""),
  evalScore: z.number().nullable().optional(),
});

export async function GET() {
  return NextResponse.json({ versions: listPromptVersions() });
}

export async function POST(req: NextRequest) {
  try {
    const body = CreatePromptSchema.parse(await req.json());
    if (body.action === "activate") {
      const active = activatePromptVersion(body.version);
      return NextResponse.json({ active });
    }
    if (!body.instructionsText || body.instructionsText.length < 10) {
      return NextResponse.json({ error: "instructionsText is required for new prompt version" }, { status: 400 });
    }
    const created = createPromptVersion({
      version: body.version,
      instructionsText: body.instructionsText,
      changeReason: body.changeReason,
      evalScore: body.evalScore ?? null,
      activate: true,
    });
    return NextResponse.json({ created }, { status: 201 });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
