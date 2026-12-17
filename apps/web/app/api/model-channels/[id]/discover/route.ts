import { NextRequest } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function POST(_request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  return ragFetch(`/rag/model-channels/${encodeURIComponent(id)}/discover`, { method: "POST" });
}
