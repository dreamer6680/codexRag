import { NextRequest } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

export async function GET(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  try {
    const response = await ragFetch(`/rag/documents/${encodeURIComponent(id)}/original`, {
      signal: request.signal,
    });
    const headers = new Headers();
    for (const name of [
      "content-type",
      "content-length",
      "content-disposition",
      "x-content-type-options",
      "cache-control",
    ]) {
      const value = response.headers.get(name);
      if (value) headers.set(name, value);
    }
    if (!headers.has("content-type") && response.status !== 204 && response.status !== 304) {
      headers.set("content-type", "application/octet-stream");
    }
    headers.set("x-content-type-options", "nosniff");
    headers.set("content-security-policy", "sandbox");
    const mediaType = (headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
    if (response.status !== 204 && response.status !== 304 && mediaType !== "application/pdf") {
      const disposition = headers.get("content-disposition") ?? "";
      if (!/^attachment\b/i.test(disposition.trim())) {
        headers.set("content-disposition", "attachment");
      }
    }
    const body = response.status === 204 || response.status === 304 ? null : response.body;
    return new Response(body, {
      status: response.status,
      headers,
    });
  } catch {
    return Response.json({ detail: "无法读取原始文件" }, { status: 503 });
  }
}
