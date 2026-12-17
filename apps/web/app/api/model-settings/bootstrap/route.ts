import { NextRequest } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function POST(_request: NextRequest) {
  return ragFetch("/rag/model-settings/bootstrap", { method: "POST" });
}
