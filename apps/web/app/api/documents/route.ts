import { NextRequest } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function GET(request: NextRequest) {
  const knowledgeBaseId = request.nextUrl.searchParams.get("knowledge_base_id");
  const tenantId = request.headers.get("x-tenant-id");
  return ragFetch(
    knowledgeBaseId
      ? `/rag/documents?knowledge_base_id=${encodeURIComponent(knowledgeBaseId)}`
      : "/rag/documents",
    tenantId ? { headers: { "x-tenant-id": tenantId } } : undefined,
  );
}
