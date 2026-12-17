import { NextRequest } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function GET() {
  return ragFetch("/rag/model-settings");
}

export async function PATCH(request: NextRequest) {
  return ragFetch("/rag/model-settings", {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(await request.json().catch(() => ({}))),
  });
}
