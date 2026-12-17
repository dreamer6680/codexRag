import { NextRequest } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function GET(request: NextRequest) {
  const channelId = request.nextUrl.searchParams.get("channel_id");
  return ragFetch(
    channelId ? `/rag/models?channel_id=${encodeURIComponent(channelId)}` : "/rag/models",
  );
}

export async function POST(request: NextRequest) {
  return ragFetch("/rag/models", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(await request.json().catch(() => ({}))),
  });
}
