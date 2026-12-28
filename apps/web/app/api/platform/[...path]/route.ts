import { NextRequest } from "next/server";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

type RouteContext = {
  params: Promise<{ path: string[] }>;
};

function hasPathTraversal(segments: string[]): boolean {
  return segments.some((seg) => {
    let decoded = seg;
    try {
      decoded = decodeURIComponent(seg);
    } catch {
      return true;
    }
    return (
      !decoded ||
      decoded === "." ||
      decoded === ".." ||
      decoded.includes("..") ||
      decoded.includes("/") ||
      decoded.includes("\\") ||
      decoded.includes("\0")
    );
  });
}

async function proxyPlatformRequest(
  request: NextRequest,
  context: RouteContext,
): Promise<Response> {
  const { path } = await context.params;
  if (!Array.isArray(path) || path.length === 0 || hasPathTraversal(path)) {
    return Response.json({ detail: "非法的路径参数" }, { status: 400 });
  }

  const encodedPath = path.map((segment) => encodeURIComponent(segment)).join("/");
  const search = request.nextUrl.search || "";
  const targetPath = `/api/v1/${encodedPath}${search}`;

  const headers = new Headers();
  const tenantId = request.headers.get("x-tenant-id");
  if (tenantId) {
    headers.set("x-tenant-id", tenantId);
  }
  const contentType = request.headers.get("content-type");
  if (contentType) {
    headers.set("content-type", contentType);
  }

  const init: RequestInit = {
    method: request.method,
    headers,
  };

  if (request.method !== "GET" && request.method !== "HEAD") {
    const bodyText = await request.text();
    if (bodyText.length > 0) {
      init.body = bodyText;
      if (!headers.has("content-type")) {
        headers.set("content-type", "application/json");
      }
    }
  }

  return ragFetch(targetPath, init);
}

export async function GET(request: NextRequest, context: RouteContext) {
  return proxyPlatformRequest(request, context);
}

export async function POST(request: NextRequest, context: RouteContext) {
  return proxyPlatformRequest(request, context);
}

export async function PATCH(request: NextRequest, context: RouteContext) {
  return proxyPlatformRequest(request, context);
}

export async function PUT(request: NextRequest, context: RouteContext) {
  return proxyPlatformRequest(request, context);
}

export async function DELETE(request: NextRequest, context: RouteContext) {
  return proxyPlatformRequest(request, context);
}
