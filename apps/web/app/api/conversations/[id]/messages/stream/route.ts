import { NextRequest, NextResponse } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "请求体不是有效的 JSON" }, { status: 400 });
  }
  const headers: Record<string, string> = {
    "content-type": "application/json",
    accept: "text/event-stream",
  };
  const tenantId = request.headers.get("x-tenant-id");
  if (tenantId) {
    headers["x-tenant-id"] = tenantId;
  }
  const upstream = await ragFetch(`/rag/conversations/${encodeURIComponent(id)}/messages/stream`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal: request.signal,
    timeoutMs: 0,
  });

  if (!upstream.ok || !upstream.body) {
    return upstream;
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "content-type": "text/event-stream; charset=utf-8",
      "cache-control": "no-cache, no-transform",
      connection: "keep-alive",
      "x-accel-buffering": "no",
    },
  });
}
