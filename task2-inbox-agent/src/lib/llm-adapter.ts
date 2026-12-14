import { getDb } from "./db";

export interface LLMCallOptions {
  systemPrompt: string;
  userPrompt: string;
  tier?: "fast" | "smart";
  providerOverride?: "groq" | "anthropic";
  modelOverride?: string;
  temperature?: number;
  maxTokens?: number;
  taskName?: string;
  jsonMode?: boolean;
}

export interface LLMResponse {
  text: string;
  provider: string;
  model: string;
  promptTokens: number;
  completionTokens: number;
  latencyMs: number;
  estimatedCostUsd: number;
  retries: number;
}

const PRICING_PER_1M: Record<string, [number, number]> = {
  "openai/gpt-oss-20b": [0, 0],
  "openai/gpt-oss-120b": [0, 0],
  "qwen/qwen3.8-27b": [0, 0],
  "claude-haiku-4-5": [0.8, 4.0],
  "claude-sonnet-4-5": [3.0, 15.0],
};

function estimateCost(model: string, inTok: number, outTok: number): number {
  const rates = PRICING_PER_1M[model] ?? [0, 0];
  return Number((((inTok * rates[0]) + (outTok * rates[1])) / 1_000_000).toFixed(6));
}

export function resolveModel(
  tier: "fast" | "smart" = "smart",
  providerOverride?: "groq" | "anthropic",
  modelOverride?: string
): { provider: "groq" | "anthropic"; model: string } {
  const provider =
    providerOverride ??
    ((process.env.LLM_PROVIDER || "groq").toLowerCase() === "anthropic" ? "anthropic" : "groq");

  if (modelOverride) {
    return { provider, model: modelOverride };
  }
  if (provider === "anthropic") {
    return {
      provider,
      model:
        tier === "fast"
          ? process.env.ANTHROPIC_FAST_MODEL || "claude-haiku-4-5"
          : process.env.ANTHROPIC_SMART_MODEL || "claude-sonnet-4-5",
    };
  }
  return {
    provider,
    model:
      tier === "fast"
        ? process.env.GROQ_FAST_MODEL || "openai/gpt-oss-20b"
        : process.env.GROQ_SMART_MODEL || "openai/gpt-oss-120b",
  };
}

function logTelemetry(
  taskName: string,
  provider: string,
  model: string,
  inTok: number,
  outTok: number,
  latencyMs: number,
  cost: number,
  retries: number,
  success: boolean,
  errMsg = ""
): void {
  try {
    const db = getDb();
    db.prepare(
      `INSERT INTO llm_telemetry (task_name, provider, model, prompt_tokens, completion_tokens, latency_ms, estimated_cost_usd, retries, success, error_message, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
    ).run(
      taskName,
      provider,
      model,
      inTok,
      outTok,
      Number(latencyMs.toFixed(2)),
      cost,
      retries,
      success ? 1 : 0,
      errMsg.slice(0, 400),
      new Date().toISOString()
    );
  } catch {
    // Telemetry errors must never break request handling
  }
}

export async function runLLM(opts: LLMCallOptions): Promise<LLMResponse> {
  const { provider, model } = resolveModel(opts.tier ?? "smart", opts.providerOverride, opts.modelOverride);
  const maxRetries = 3;
  const start = performance.now();
  let lastError = "";

  let effectiveJsonMode = opts.jsonMode;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      const res =
        provider === "anthropic"
          ? await callAnthropic(opts, model)
          : await callGroq({ ...opts, jsonMode: effectiveJsonMode }, model);

      const latencyMs = performance.now() - start;
      const cost = estimateCost(model, res.promptTokens, res.completionTokens);
      logTelemetry(
        opts.taskName || "inbox",
        provider,
        model,
        res.promptTokens,
        res.completionTokens,
        latencyMs,
        cost,
        attempt,
        true
      );
      return {
        text: res.text,
        provider,
        model,
        promptTokens: res.promptTokens,
        completionTokens: res.completionTokens,
        latencyMs: Number(latencyMs.toFixed(2)),
        estimatedCostUsd: cost,
        retries: attempt,
      };
    } catch (err) {
      lastError = err instanceof Error ? err.message : String(err);
      if (lastError.includes("HTTP 400") && effectiveJsonMode && lastError.includes("json_validate_failed") && attempt < maxRetries) {
        effectiveJsonMode = false;
        continue;
      }
      if (lastError.includes("HTTP 400") || lastError.includes("HTTP 401") || lastError.includes("HTTP 403")) {
        break;
      }
      if (attempt < maxRetries) {
        const is429 = lastError.includes("HTTP 429");
        const delayMs = is429 ? 6500 : Math.min(8000, 1200 * Math.pow(2, attempt));
        await new Promise((r) => setTimeout(r, delayMs));
      }
    }
  }

  const latencyMs = performance.now() - start;
  logTelemetry(opts.taskName || "inbox", provider, model, 0, 0, latencyMs, 0, maxRetries, false, lastError);
  throw new Error(`LLM call failed (${provider}/${model}): ${lastError}`);
}

async function callGroq(
  opts: LLMCallOptions,
  model: string
): Promise<{ text: string; promptTokens: number; completionTokens: number }> {
  const apiKey = process.env.GROQ_API_KEY;
  if (!apiKey) {
    throw new Error("GROQ_API_KEY is not configured in environment/.env");
  }
  const body: Record<string, unknown> = {
    model,
    messages: [
      { role: "system", content: opts.systemPrompt },
      { role: "user", content: opts.userPrompt },
    ],
    temperature: opts.temperature ?? 0.1,
    max_tokens: opts.maxTokens ?? 900,
  };
  if (opts.jsonMode) {
    body.response_format = { type: "json_object" };
  }

  const resp = await fetch("https://api.groq.com/openai/v1/chat/completions", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(35_000),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${errText.slice(0, 300)}`);
  }

  const data = (await resp.json()) as {
    choices?: Array<{ message?: { content?: string } }>;
    usage?: { prompt_tokens?: number; completion_tokens?: number };
  };
  const text = data.choices?.[0]?.message?.content ?? "";
  return {
    text,
    promptTokens: data.usage?.prompt_tokens ?? 0,
    completionTokens: data.usage?.completion_tokens ?? 0,
  };
}

async function callAnthropic(
  opts: LLMCallOptions,
  model: string
): Promise<{ text: string; promptTokens: number; completionTokens: number }> {
  const apiKey = process.env.ANTHROPIC_API_KEY;
  if (!apiKey) {
    throw new Error("ANTHROPIC_API_KEY is not configured in environment/.env");
  }
  const resp = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": apiKey,
      "anthropic-version": "2023-06-01",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      model,
      system: opts.systemPrompt,
      messages: [{ role: "user", content: opts.userPrompt }],
      temperature: opts.temperature ?? 0.1,
      max_tokens: opts.maxTokens ?? 900,
    }),
    signal: AbortSignal.timeout(35_000),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${errText.slice(0, 300)}`);
  }
  const data = (await resp.json()) as {
    content?: Array<{ type?: string; text?: string }>;
    usage?: { input_tokens?: number; output_tokens?: number };
  };
  const text = (data.content ?? [])
    .filter((c) => c.type === "text")
    .map((c) => c.text ?? "")
    .join("\n");
  return {
    text,
    promptTokens: data.usage?.input_tokens ?? 0,
    completionTokens: data.usage?.output_tokens ?? 0,
  };
}
