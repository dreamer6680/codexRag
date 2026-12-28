import { NextRequest, NextResponse } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function POST(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "请求体不是有效的 JSON" }, { status: 400 });
  }
  const headers: Record<string, string> = { "content-type": "application/json" };
  const tenantId = request.headers.get("x-tenant-id");
  if (tenantId) {
    headers["x-tenant-id"] = tenantId;
  }
  return ragFetch(`/rag/conversations/${encodeURIComponent(id)}/messages`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
}
