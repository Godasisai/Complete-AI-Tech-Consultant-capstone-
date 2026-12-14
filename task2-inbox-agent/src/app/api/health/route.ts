import { NextResponse } from "next/server";
import { getDb } from "@/lib/db";
import { seedEmailsIfEmpty } from "@/email/dataset";

export async function GET() {
  const db = getDb();
  const seedInfo = seedEmailsIfEmpty();
  const drafted = (db.prepare("SELECT COUNT(*) AS c FROM drafts").get() as { c: number }).c;
  const feedback = (db.prepare("SELECT COUNT(*) AS c FROM feedback_logs").get() as { c: number }).c;

  const raw1 = (process.env.TASK1_URL || "http://localhost:8001").trim().replace(/\/$/, "");
  const raw3 = (process.env.TASK3_URL || "http://localhost:8003").trim().replace(/\/$/, "");
  const task1Url = /^https?:\/\//i.test(raw1) ? raw1 : raw1.includes(".onrender.com") ? `https://${raw1}` : `http://${raw1}`;
  const task3Url = /^https?:\/\//i.test(raw3) ? raw3 : raw3.includes(".onrender.com") ? `https://${raw3}` : `http://${raw3}`;

  let task1Ok = false;
  let task3Ok = false;
  try {
    const r1 = await fetch(`${task1Url}/health`, { signal: AbortSignal.timeout(15_000) });
    task1Ok = r1.ok;
  } catch {
    task1Ok = false;
  }
  try {
    const r3 = await fetch(`${task3Url}/health`, { signal: AbortSignal.timeout(15_000) });
    task3Ok = r3.ok;
  } catch {
    task3Ok = false;
  }

  return NextResponse.json({
    status: "ok",
    service: "inbox-agent",
    llm_provider: process.env.LLM_PROVIDER || "groq",
    total_emails: seedInfo.total,
    total_drafts: drafted,
    total_feedback: feedback,
    dependencies: {
      task1_knowledge_brain: task1Ok ? "online" : "offline",
      task3_meeting_to_scope: task3Ok ? "online" : "offline",
    },
  });
}
