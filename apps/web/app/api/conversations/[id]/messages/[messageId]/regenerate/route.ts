import { NextRequest, NextResponse } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ id: string; messageId: string }> },
) {
  const { id, messageId } = await context.params;
  const rawBody = await request.text();
  const headers: Record<string, string> = {
    accept: "text/event-stream",
  };
  const tenantId = request.headers.get("x-tenant-id");
  if (tenantId) {
    headers["x-tenant-id"] = tenantId;
  }
  let body: string | undefined;
  if (rawBody.trim()) {
    try {
      body = JSON.stringify(JSON.parse(rawBody));
    } catch {
      return NextResponse.json({ detail: "请求体不是有效的 JSON" }, { status: 400 });
    }
    headers["content-type"] = "application/json";
  }

  const upstream = await ragFetch(
    `/rag/conversations/${encodeURIComponent(id)}/messages/${encodeURIComponent(messageId)}/regenerate`,
    {
      method: "POST",
      headers,
      body,
      signal: request.signal,
      timeoutMs: 0,
    },
  );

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
