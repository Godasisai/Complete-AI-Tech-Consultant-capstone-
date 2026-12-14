import { NextRequest, NextResponse } from "next/server";

async function proxyToTask1(req: NextRequest, pathParts: string[]) {
  const rawBase = (process.env.TASK1_URL || process.env.NEXT_PUBLIC_TASK1_URL || "http://localhost:8001").trim().replace(/\/$/, "");
  const baseUrl = /^https?:\/\//i.test(rawBase)
    ? rawBase
    : rawBase.includes(".onrender.com")
    ? `https://${rawBase}`
    : `http://${rawBase}`;
  const search = req.nextUrl.search || "";
  const targetUrl = `${baseUrl}/${pathParts.join("/")}${search}`;

  try {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    if (process.env.KB_API_KEY) {
      headers["X-API-Key"] = process.env.KB_API_KEY;
    }
    const init: RequestInit = {
      method: req.method,
      headers,
      signal: AbortSignal.timeout(45_000),
    };
    if (req.method !== "GET" && req.method !== "HEAD") {
      init.body = await req.text();
    }

    const resp = await fetch(targetUrl, init);
    const body = await resp.text();
    return new NextResponse(body, {
      status: resp.status,
      headers: { "Content-Type": resp.headers.get("content-type") || "application/json" },
    });
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return NextResponse.json(
      { error: `Knowledge Brain service unavailable (${msg})` },
      { status: 503 }
    );
  }
}

export async function GET(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return proxyToTask1(req, path);
}

export async function POST(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return proxyToTask1(req, path);
}
