import { NextRequest, NextResponse } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function GET(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const encodedId = encodeURIComponent(id);
  const tenantId = request.headers.get("x-tenant-id");
  try {
    const response = await ragFetch(
      `/rag/documents/${encodedId}`,
      tenantId ? { headers: { "x-tenant-id": tenantId } } : undefined,
    );
    if (!response.ok) {
      const errorPayload = await response.json().catch(() => ({ detail: "无法读取文档详情" }));
      return NextResponse.json(errorPayload, { status: response.status });
    }
    const payload = await response.json().catch(() => null);
    if (payload === null) {
      return NextResponse.json({ detail: "文档详情服务返回了无效响应" }, { status: 502 });
    }
    return NextResponse.json(
      typeof payload === "object"
        ? { ...payload, original_url: `/api/documents/${encodedId}/original` }
        : payload,
      { status: response.status },
    );
  } catch {
    return NextResponse.json({ detail: "无法连接本地 RAG 文档详情服务" }, { status: 503 });
  }
}

export async function PATCH(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const tenantId = request.headers.get("x-tenant-id");
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (tenantId) headers["x-tenant-id"] = tenantId;
  return ragFetch(`/rag/documents/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers,
    body: JSON.stringify(await request.json().catch(() => ({}))),
  });
}

export async function DELETE(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const tenantId = request.headers.get("x-tenant-id");
  return ragFetch(`/rag/documents/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers: tenantId ? { "x-tenant-id": tenantId } : undefined,
  });
}
