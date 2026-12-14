import { z } from "zod";

export const KBSourceSchema = z.object({
  title: z.string(),
  url: z.string(),
  section: z.string(),
  relevance: z.number(),
});

export const KBImageSchema = z.object({
  image_url: z.string(),
  article_title: z.string(),
  article_url: z.string(),
  vision_description: z.string(),
});

export const KBQueryResponseSchema = z.object({
  answer: z.string(),
  status: z.enum(["answered", "insufficient_evidence"]),
  sources: z.array(KBSourceSchema),
  images: z.array(KBImageSchema),
  confidence: z.number(),
  needs_human: z.boolean(),
  escalation_id: z.number().nullable().optional(),
  model: z.string(),
  provider: z.string(),
  latency_ms: z.number(),
  estimated_cost_usd: z.number(),
});

export type KBQueryResponse = z.infer<typeof KBQueryResponseSchema>;

export interface KBClientResult {
  ok: boolean;
  data?: KBQueryResponse;
  error?: string;
}

export function getTask1BaseUrl(): string {
  const raw = (process.env.TASK1_URL || process.env.NEXT_PUBLIC_TASK1_URL || "http://localhost:8001").trim().replace(/\/$/, "");
  if (/^https?:\/\//i.test(raw)) return raw;
  return raw.includes(".onrender.com") ? `https://${raw}` : `http://${raw}`;
}

export async function queryKnowledgeBrain(
  question: string,
  options?: { topK?: number; autoEscalate?: boolean; timeoutMs?: number }
): Promise<KBClientResult> {
  const baseUrl = getTask1BaseUrl().replace(/\/$/, "");
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (process.env.KB_API_KEY) {
    headers["X-API-Key"] = process.env.KB_API_KEY;
  }

  try {
    const resp = await fetch(`${baseUrl}/query`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        question,
        top_k: options?.topK ?? 5,
        retrieval_mode: "hybrid",
        auto_escalate: options?.autoEscalate ?? false,
      }),
      signal: AbortSignal.timeout(options?.timeoutMs ?? 45_000),
    });

    if (!resp.ok) {
      const text = await resp.text();
      return { ok: false, error: `Knowledge Brain returned HTTP ${resp.status}: ${text.slice(0, 200)}` };
    }

    const json = await resp.json();
    const parsed = KBQueryResponseSchema.safeParse(json);
    if (!parsed.success) {
      return { ok: false, error: `Invalid Knowledge Brain response shape: ${parsed.error.message}` };
    }

    return { ok: true, data: parsed.data };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return { ok: false, error: `Knowledge Brain unavailable: ${message}` };
  }
}

export async function createKnowledgeEscalation(question: string, reason: string): Promise<number | null> {
  const baseUrl = getTask1BaseUrl().replace(/\/$/, "");
  try {
    const resp = await fetch(`${baseUrl}/escalations`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(process.env.KB_API_KEY ? { "X-API-Key": process.env.KB_API_KEY } : {}),
      },
      body: JSON.stringify({ question, reason }),
      signal: AbortSignal.timeout(10_000),
    });
    if (!resp.ok) return null;
    const data = (await resp.json()) as { id?: number };
    return data.id ?? null;
  } catch {
    return null;
  }
}
