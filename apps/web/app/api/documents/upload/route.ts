import { NextRequest, NextResponse } from "next/server";
import { processPdf } from "@firecrawl/pdf-inspector";
import { ragFetch } from "@/lib/rag-api";

export const runtime = "nodejs";

const MAX_UPLOAD_MB = 50;
const MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024;
const MAX_REQUEST_BYTES = (MAX_UPLOAD_MB + 2) * 1024 * 1024;

export async function POST(request: NextRequest) {
  const contentLengthHeader = request.headers.get("content-length");
  if (contentLengthHeader) {
    const contentLength = Number(contentLengthHeader);
    if (Number.isFinite(contentLength) && contentLength > MAX_REQUEST_BYTES) {
      return NextResponse.json({ detail: `文件不能超过 ${MAX_UPLOAD_MB} MB` }, { status: 413 });
    }
  }

  let form: FormData;
  try {
    form = await request.formData();
  } catch {
    return NextResponse.json({ detail: "请求不是有效的表单数据" }, { status: 400 });
  }

  const file = form.get("file");
  if (!(file instanceof File)) {
    return NextResponse.json({ detail: "请选择文件" }, { status: 400 });
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return NextResponse.json({ detail: `文件不能超过 ${MAX_UPLOAD_MB} MB` }, { status: 413 });
  }

  let inspection: {
    pdf_type: string;
    page_count: number;
    confidence: number;
    pages_needing_ocr: number[];
  } | null = null;
  let extractedMarkdown: string | null = null;
  if (file.name.toLowerCase().endsWith(".pdf")) {
    try {
      const result = processPdf(Buffer.from(await file.arrayBuffer()));
      inspection = {
        pdf_type: result.pdfType,
        page_count: result.pageCount,
        confidence: result.confidence,
        // The package returns zero-based page indexes; expose human page numbers to the UI.
        pages_needing_ocr: result.pagesNeedingOcr.map(page => page + 1),
      };
      // Text PDFs do not need OCR. Pass locally extracted Markdown to the
      // RAG API so upload remains available even when MinerU is offline.
      if (result.pdfType === "TextBased" && result.markdown?.trim()) {
        extractedMarkdown = result.markdown;
      }
    } catch {
      return NextResponse.json(
        { detail: "PDF Inspector 无法识别该文件，请确认它是未损坏的 PDF" },
        { status: 422 },
      );
    }
  }

  const upstreamForm = new FormData();
  upstreamForm.append("file", file, file.name);
  const knowledgeBaseId = form.get("knowledge_base_id");
  if (typeof knowledgeBaseId === "string" && knowledgeBaseId) {
    upstreamForm.append("knowledge_base_id", knowledgeBaseId);
  }
  const relativePath = form.get("relative_path");
  if (typeof relativePath === "string" && relativePath) {
    upstreamForm.append("relative_path", relativePath);
  }
  const visibility = form.get("visibility");
  if (typeof visibility === "string" && visibility) {
    upstreamForm.append("visibility", visibility);
  }
  const allowedDepartmentIds = form.get("allowed_department_ids");
  if (typeof allowedDepartmentIds === "string" && allowedDepartmentIds) {
    upstreamForm.append("allowed_department_ids", allowedDepartmentIds);
  }
  if (extractedMarkdown) {
    upstreamForm.append("extracted_markdown", extractedMarkdown);
    upstreamForm.append("parser", "pdf-inspector");
  }
  if (inspection) {
    upstreamForm.append("page_count", String(inspection.page_count));
    upstreamForm.append("pdf_type", inspection.pdf_type);
  }

  const tenantId = request.headers.get("x-tenant-id");
  try {
    const response = await ragFetch("/rag/upload", {
      method: "POST",
      headers: tenantId ? { "x-tenant-id": tenantId } : undefined,
      body: upstreamForm,
      signal: request.signal,
      timeoutMs: 900_000,
    });
    const payload = await response.json().catch(() => ({ detail: "上传服务返回了无效响应" }));
    return NextResponse.json(
      response.ok && inspection && typeof payload === "object" && payload !== null
        ? { ...payload, inspection }
        : payload,
      { status: response.status },
    );
  } catch {
    return NextResponse.json({ detail: "无法连接本地 RAG 上传服务" }, { status: 503 });
  }
}
