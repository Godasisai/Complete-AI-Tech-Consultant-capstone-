import { NextRequest, NextResponse } from "next/server";

async function proxyToTask3(req: NextRequest, pathParts: string[]) {
  const rawBase = (process.env.TASK3_URL || process.env.NEXT_PUBLIC_TASK3_URL || "http://localhost:8003").trim().replace(/\/$/, "");
  const baseUrl = /^https?:\/\//i.test(rawBase)
    ? rawBase
    : rawBase.includes(".onrender.com")
    ? `https://${rawBase}`
    : `http://${rawBase}`;
  const search = req.nextUrl.search || "";
  const targetUrl = `${baseUrl}/${pathParts.join("/")}${search}`;

  try {
    const init: RequestInit = {
      method: req.method,
      headers: { "Content-Type": "application/json" },
      signal: AbortSignal.timeout(90_000),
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
      { error: `Meeting-to-Scope service unavailable (${msg})` },
      { status: 503 }
    );
  }
}

export async function GET(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return proxyToTask3(req, path);
}

export async function POST(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return proxyToTask3(req, path);
}
