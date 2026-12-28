import asyncio
import inspect
import json
import re
import sys
from typing import Any
from uuid import uuid4
from uuid import UUID
from pathlib import Path

_DOCUMENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SUFFIX_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


def _sanitize_filename(raw: str | None) -> str:
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127).strip()
    if name in {"", ".", ".."}:
        return ""
    return name

import httpx
import uvicorn
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse

# Support both `python main.py` from this folder and `uvicorn app.main:app`
# from the python-rag service root.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.graph import run_query
    from app.document_processor import DocumentProcessor
    from app.document_catalog import DocumentCatalog
    from app.models import DocumentDetailResponse, DocumentListResponse, DocumentRecord, IndexRequest, QueryRequest, QueryResponse, ServiceHealth, UploadResponse
    from app.object_storage import ObjectStorage
    from app.vector_store import VectorStore
    from app.ollama import OllamaClient
    from app.settings import settings
    from app.auth import AuthenticatedUser, require_admin, require_user
    from app.chat_catalog import ChatCatalog
    from app.chat_context import ChatContextBuilder
    from app.models import ConversationDetail, ConversationListResponse, ConversationSummary, CreateConversationRequest, ForkConversationRequest, RegenerateMessageRequest, SendMessageRequest, SendMessageResponse, UpdateConversationRequest
    from app.models import StartWorkflowRequest, WorkflowStartResponse, ResumeWorkflowRequest, WorkflowResultResponse
    from app.models import CreateKnowledgeBaseRequest, KnowledgeBase, KnowledgeBaseListResponse, MoveDocumentRequest, UpdateKnowledgeBaseRequest
    from app.models import CatalogModel, CatalogModelListResponse, ChannelDiscoveryResponse, CreateCatalogModelRequest, CreateModelChannelRequest, ModelChannel, ModelChannelListResponse, ModelSettings, TestModelChannelRequest, UpdateCatalogModelRequest, UpdateModelChannelRequest, UpdateModelSettingsRequest
    from app.workflow import ReportWorkflow
    from app.knowledge_base_catalog import KnowledgeBaseCatalog, KnowledgeBaseInUse, KnowledgeBaseNotFound
    from app.model_catalog import ModelCatalog
    from app.platform.data_query import DataQueryTool
    from app.routers.platform import get_platform_runtime, router as platform_router
else:
    from .graph import run_query
    from .document_processor import DocumentProcessor
    from .document_catalog import DocumentCatalog
    from .models import DocumentDetailResponse, DocumentListResponse, DocumentRecord, IndexRequest, QueryRequest, QueryResponse, ServiceHealth, UploadResponse
    from .object_storage import ObjectStorage
    from .vector_store import VectorStore
    from .ollama import OllamaClient
    from .settings import settings
    from .auth import AuthenticatedUser, require_admin, require_user
    from .chat_catalog import ChatCatalog
    from .chat_context import ChatContextBuilder
    from .models import ConversationDetail, ConversationListResponse, ConversationSummary, CreateConversationRequest, ForkConversationRequest, RegenerateMessageRequest, SendMessageRequest, SendMessageResponse, UpdateConversationRequest
    from .models import StartWorkflowRequest, WorkflowStartResponse, ResumeWorkflowRequest, WorkflowResultResponse
    from .models import CreateKnowledgeBaseRequest, KnowledgeBase, KnowledgeBaseListResponse, MoveDocumentRequest, UpdateKnowledgeBaseRequest
    from .models import CatalogModel, CatalogModelListResponse, ChannelDiscoveryResponse, CreateCatalogModelRequest, CreateModelChannelRequest, ModelChannel, ModelChannelListResponse, ModelSettings, TestModelChannelRequest, UpdateCatalogModelRequest, UpdateModelChannelRequest, UpdateModelSettingsRequest
    from .workflow import ReportWorkflow
    from .knowledge_base_catalog import KnowledgeBaseCatalog, KnowledgeBaseInUse, KnowledgeBaseNotFound
    from .model_catalog import ModelCatalog
    from .platform.data_query import DataQueryTool
    from .routers.platform import get_platform_runtime, router as platform_router

app = FastAPI(title="Local RAG AI service", version="0.1.0")
app.include_router(platform_router)
object_storage = ObjectStorage()
document_catalog = DocumentCatalog()
chat_catalog = ChatCatalog()
knowledge_base_catalog = KnowledgeBaseCatalog()
report_workflow = ReportWorkflow()
model_catalog = ModelCatalog()


def _resolve_knowledge_base(owner_id: UUID, knowledge_base_id: str | None) -> str | None:
    """Resolve a requested base, falling back to the owner's default.

    Uses `getattr` so lightweight test catalogs that predate knowledge bases keep
    working; production always has the full `DocumentCatalog`.
    """
    if not knowledge_base_id:
        ensure_default = getattr(document_catalog, "ensure_default_knowledge_base", None)
        return str(ensure_default(owner_id)) if ensure_default else None
    exists = getattr(document_catalog, "knowledge_base_exists", None)
    if exists is not None and not exists(knowledge_base_id, owner_id):
        raise HTTPException(404, "知识库不存在")
    return knowledge_base_id


def _granted_knowledge_bases(owner_id: UUID, requested: list[str]) -> list[str]:
    """Validate explicit grants and return canonical string ids."""
    if not requested:
        return []
    return [str(item) for item in knowledge_base_catalog.ensure_owned(owner_id, requested)]


def _filter_supported_kwargs(fn: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Pass only kwargs accepted by ``fn`` (keeps legacy monkeypatched test stubs compatible)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return kwargs
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {key: value for key, value in kwargs.items() if key in params}


def _resolve_chat_platform_bindings(
    user: AuthenticatedUser,
    x_tenant_id: str | None,
    agent_id: str | None,
) -> dict[str, Any]:
    """Resolve active tenant context, selected agent profile, and platform services for chat."""
    requested_tenant = x_tenant_id.strip() if x_tenant_id and x_tenant_id.strip() else None
    requested_agent = agent_id.strip() if agent_id and agent_id.strip() else None
    explicit_request = requested_tenant is not None or requested_agent is not None

    try:
        runtime = get_platform_runtime()
        tenant_context = runtime.tenant_catalog.resolve_context(user, requested_tenant)
    except HTTPException:
        if explicit_request:
            raise
        return {}
    except Exception:
        if explicit_request:
            raise HTTPException(503, "平台租户服务当前不可用")
        return {}

    tenant_id_str = str(tenant_context.tenant_id)
    try:
        profiles = runtime.agent_service.list_profiles(tenant_id_str)
        if not profiles:
            profiles = runtime.agent_service.ensure_defaults(tenant_id_str)
    except Exception:
        if explicit_request:
            raise HTTPException(503, "智能体配置服务当前不可用")
        return {}

    agent_profile = None
    if requested_agent is not None:
        agent_profile = runtime.agent_service.get_profile(tenant_id_str, requested_agent)
        if agent_profile is None or agent_profile.status != "active":
            raise HTTPException(404, "指定的智能体不存在或不属于当前租户")
    else:
        active_profiles = [profile for profile in profiles if profile.status == "active"]
        agent_profile = next((profile for profile in active_profiles if profile.is_default), None)
        if agent_profile is None and active_profiles:
            agent_profile = active_profiles[0]

    if agent_profile is not None:
        resolved_mode = runtime.agent_modes.get(agent_profile.id)
        if resolved_mode is None:
            caps = {
                str(cap).strip().lower()
                for cap in agent_profile.enabled_capabilities
                if str(cap).strip()
            }
            resolved_mode = "pipeline" if (caps and caps <= {"rag"}) else "agentic"
        agent_profile = agent_profile.model_copy(update={"mode": resolved_mode})

    data_query_tool = runtime.data_query or DataQueryTool(runtime.business_service)
    return {
        "tenant_context": tenant_context,
        "agent_profile": agent_profile,
        "data_query_tool": data_query_tool,
        "approval_service": runtime.approval_service,
        "connector_service": runtime.connector_service,
        "memory_service": runtime.memory_service,
    }


def _resolve_document_tenant_context(
    user: AuthenticatedUser,
    x_tenant_id: str | None,
) -> Any | None:
    """Resolve optional tenant context for document endpoints without breaking legacy owner-only calls."""
    requested_tenant = x_tenant_id.strip() if x_tenant_id and x_tenant_id.strip() else None
    if requested_tenant is None:
        return None
    try:
        runtime = get_platform_runtime()
        return runtime.tenant_catalog.resolve_context(user, requested_tenant)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "平台租户服务当前不可用") from exc


def _normalize_visibility(raw: str | None) -> str:
    value = (raw or "private").strip().lower() or "private"
    if value not in ("private", "department", "tenant"):
        raise HTTPException(400, "visibility 必须是 private、department 或 tenant")
    return value


def _parse_allowed_department_ids(raw: str | list[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        items = [str(item).strip() for item in raw if str(item).strip()]
    else:
        text = raw.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except ValueError as exc:
                raise HTTPException(400, "allowed_department_ids JSON 格式无效") from exc
            if not isinstance(parsed, list):
                raise HTTPException(400, "allowed_department_ids 必须是列表")
            items = [str(item).strip() for item in parsed if str(item).strip()]
        else:
            items = [part.strip() for part in text.split(",") if part.strip()]
    normalized: list[str] = []
    seen: set[str] = set()
    for item in items:
        try:
            canonical = str(UUID(item))
        except ValueError as exc:
            raise HTTPException(400, f"无效的部门 ID: {item}") from exc
        if canonical not in seen:
            seen.add(canonical)
            normalized.append(canonical)
    return normalized


def _display_name(relative_path: str | None, fallback: str) -> str:
    """Readable name for a folder upload, with traversal segments removed."""
    if not relative_path:
        return fallback
    parts = [
        part
        for part in relative_path.replace("\\", "/").split("/")
        if part and part not in {".", ".."}
    ]
    return ("/".join(parts) or fallback)[:255]


@app.get("/health", response_model=list[ServiceHealth])
async def health():
    async def check(name: str, url: str) -> ServiceHealth:
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                response = await client.get(url)
                response.raise_for_status()
            return ServiceHealth(name=name, healthy=True)
        except httpx.HTTPError:
            return ServiceHealth(name=name, healthy=False, detail="服务不可达")
    ollama = OllamaClient()
    model, detail = await ollama.choose_chat_model()
    checks = await asyncio.gather(check("qdrant", f"{settings.qdrant_url}/healthz"), check("mineru", f"{settings.mineru_url}/health"))
    checks.insert(0, ServiceHealth(name="ollama", healthy=model is not None, detail=detail))
    return checks


@app.post("/rag/query", response_model=QueryResponse)
async def query(
    payload: QueryRequest,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    question = payload.question.strip()
    if not question:
        raise HTTPException(400, "问题不能为空")
    tenant_context = _resolve_document_tenant_context(user, x_tenant_id)
    try:
        document_catalog.upsert_user(user)
        scope_kwargs = (
            _filter_supported_kwargs(
                document_catalog.ready_document_scopes,
                {"tenant_context": tenant_context},
            )
            if tenant_context is not None
            else {}
        )
        get_kwargs = (
            _filter_supported_kwargs(
                document_catalog.get,
                {"tenant_context": tenant_context},
            )
            if tenant_context is not None
            else {}
        )
        ready_scopes = document_catalog.ready_document_scopes(
            user.id, payload.document_ids, **scope_kwargs
        )
        ready_ids = {doc_id for doc_id, _ in ready_scopes}
        missing_document = any(
            doc_id not in ready_ids and not document_catalog.get(doc_id, user.id, **get_kwargs)
            for doc_id in payload.document_ids
        )
        knowledge_base_ids = _granted_knowledge_bases(user.id, payload.knowledge_base_ids)
    except KnowledgeBaseNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception:
        return QueryResponse(
            status="unavailable",
            answer="文档目录当前不可用。",
            confidence="none",
            reason="catalog_unavailable",
        )
    if missing_document:
        raise HTTPException(404, "Document not found")
    platform_bindings = _resolve_chat_platform_bindings(user, x_tenant_id, payload.agent_id)
    explicit_platform = bool(
        (x_tenant_id and x_tenant_id.strip()) or (payload.agent_id and payload.agent_id.strip())
    )
    effective_mode = payload.mode
    if (
        effective_mode is None
        and not explicit_platform
        and (settings.rag_default_mode or "").strip().lower() == "pipeline"
    ):
        effective_mode = "pipeline"
    query_kwargs: dict[str, Any] = dict(platform_bindings)
    if payload.thinking is not None:
        query_kwargs["thinking"] = payload.thinking
    query_kwargs = _filter_supported_kwargs(run_query, query_kwargs)
    return await run_query(
        question,
        user.id,
        payload.document_ids,
        payload.strategy,
        mode=effective_mode,
        knowledge_base_ids=knowledge_base_ids,
        **query_kwargs,
    )


@app.post("/rag/index")
async def index(payload: IndexRequest, user: AuthenticatedUser = Depends(require_user)):
    if not _DOCUMENT_ID_RE.match(payload.document_id) or ".." in payload.document_id:
        raise HTTPException(400, "无效的 document_id")
    safe_name = _sanitize_filename(payload.document_name) or "document.md"
    document_catalog.upsert_user(user)
    knowledge_base_id = _resolve_knowledge_base(user.id, payload.knowledge_base_id)
    payload = payload.model_copy(
        update={"owner_id": user.id, "knowledge_base_id": knowledge_base_id}
    )
    reserved = document_catalog.reserve_index_version(
        user.id, payload.document_id, payload.document_name, payload.version
    )
    if not reserved:
        raise HTTPException(409, "文档版本必须严格递增")
    try:
        count = await VectorStore().index(payload)
        content = "\n\n".join(chunk.text for chunk in payload.chunks)
        original_key = f"users/{user.id}/documents/{payload.document_id}/v{payload.version}/original/{safe_name}"
        markdown_key = f"users/{user.id}/documents/{payload.document_id}/v{payload.version}/parsed.md"
        encoded = content.encode("utf-8")
        object_storage.put_bytes(original_key, encoded, "text/markdown; charset=utf-8")
        if markdown_key != original_key:
            object_storage.put_bytes(markdown_key, encoded, "text/markdown; charset=utf-8")
        pages = {chunk.page for chunk in payload.chunks if chunk.page is not None}
        record = DocumentRecord(
            owner_id=user.id,
            document_id=payload.document_id,
            document_name=payload.document_name,
            version=payload.version,
            content_type="text/markdown",
            parser="api-index",
            knowledge_base_id=knowledge_base_id,
            page_count=len(pages) or None,
            chunk_count=count,
            original_object_key=original_key,
            markdown_object_key=markdown_key,
        )
        if not document_catalog.finalize_index(record, user.id):
            raise HTTPException(409, "文档版本已被更新的索引请求取代")
    except Exception:
        document_catalog.mark_index_failed(user.id, payload.document_id, payload.version)
        raise
    return {"document_id": payload.document_id, "version": payload.version, "indexed_chunks": count}


@app.post("/rag/upload", response_model=UploadResponse)
async def upload(
    file: UploadFile = File(...),
    extracted_markdown: str | None = Form(default=None),
    parser: str | None = Form(default=None),
    page_count: int | None = Form(default=None),
    pdf_type: str | None = Form(default=None),
    knowledge_base_id: str | None = Form(default=None),
    relative_path: str | None = Form(default=None),
    visibility: str = Form(default="private"),
    allowed_department_ids: str = Form(default=""),
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    """Parse, chunk, embed and index one user-uploaded document."""
    filename = _sanitize_filename(file.filename)
    suffix = Path(filename).suffix.lower()
    content_type = _SUFFIX_CONTENT_TYPES.get(suffix)
    if not filename or content_type is None:
        raise HTTPException(415, "当前仅支持 PDF、TXT 和 Markdown 文件")
    document_name = _display_name(relative_path, filename)
    normalized_visibility = _normalize_visibility(visibility)
    normalized_dept_ids = (
        _parse_allowed_department_ids(allowed_department_ids)
        if normalized_visibility == "department"
        else []
    )
    tenant_context = _resolve_document_tenant_context(user, x_tenant_id)
    tenant_id_str = str(tenant_context.tenant_id) if tenant_context is not None else None

    max_bytes = settings.max_upload_mb * 1024 * 1024
    raw = await file.read(max_bytes + 1)
    if not raw:
        raise HTTPException(400, "上传文件为空")
    if len(raw) > max_bytes:
        raise HTTPException(413, f"文件不能超过 {settings.max_upload_mb} MB")

    parser_used = "plain-text"
    if suffix == ".pdf" and extracted_markdown and extracted_markdown.strip():
        content = extracted_markdown
        parser_used = parser or "pdf-inspector"
    elif suffix == ".pdf":
        try:
            async with httpx.AsyncClient(timeout=900) as client:
                response = await client.post(
                    f"{settings.mineru_url.rstrip('/')}/parse",
                    files={"file": (filename, raw, content_type)},
                )
                response.raise_for_status()
                content = response.json()["markdown"]
                parser_used = "mineru"
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[-1000:]
            raise HTTPException(422, f"MinerU 解析失败：{detail}") from exc
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise HTTPException(503, f"MinerU 服务不可用或返回无效结果：{exc}") from exc
    else:
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(415, "TXT/Markdown 文件必须使用 UTF-8 编码") from exc

    document_id = str(uuid4())
    version = 1
    document_catalog.upsert_user(user)
    knowledge_base_id = _resolve_knowledge_base(user.id, knowledge_base_id)
    original_key = f"users/{user.id}/documents/{document_id}/v{version}/original/{filename}"
    markdown_key = f"users/{user.id}/documents/{document_id}/v{version}/parsed.md"
    processor = DocumentProcessor()
    document = processor.from_text(document_id, document_name, content)
    request = processor.to_index_request(document).model_copy(
        update={
            "owner_id": user.id,
            "knowledge_base_id": knowledge_base_id,
            "tenant_id": tenant_id_str,
            "visibility": normalized_visibility,
            "allowed_department_ids": normalized_dept_ids,
        }
    )
    try:
        object_storage.put_bytes(original_key, raw, content_type)
        object_storage.put_bytes(markdown_key, content.encode("utf-8"), "text/markdown; charset=utf-8")
        count = await VectorStore().index(request)
    except Exception as exc:
        raise HTTPException(503, f"向量索引失败，请检查 Ollama 和 Qdrant：{exc}") from exc
    document_catalog.upsert(
        DocumentRecord(
            owner_id=user.id,
            document_id=document_id,
            document_name=document_name,
            version=version,
            content_type=file.content_type or "application/octet-stream",
            parser=parser_used,
            knowledge_base_id=knowledge_base_id,
            tenant_id=tenant_id_str,
            visibility=normalized_visibility,
            allowed_department_ids=normalized_dept_ids,
            page_count=page_count,
            pdf_type=pdf_type,
            chunk_count=count,
            original_object_key=original_key,
            markdown_object_key=markdown_key,
        ),
        user.id,
    )
    return UploadResponse(
        document_id=document_id,
        document_name=document_name,
        version=version,
        indexed_chunks=count,
        parser=parser_used,
    )


@app.get("/rag/documents", response_model=DocumentListResponse)
async def documents(
    knowledge_base_id: str | None = None,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    document_catalog.upsert_user(user)
    tenant_context = _resolve_document_tenant_context(user, x_tenant_id)
    if tenant_context is not None:
        list_kwargs = _filter_supported_kwargs(
            document_catalog.list_documents,
            {"tenant_context": tenant_context},
        )
        records = document_catalog.list_documents(user.id, knowledge_base_id, **list_kwargs)
    else:
        records = document_catalog.list_documents(user.id, knowledge_base_id)
    return DocumentListResponse(documents=records)


@app.patch("/rag/documents/{document_id}", response_model=DocumentRecord)
async def move_document(
    document_id: str,
    payload: MoveDocumentRequest,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    """Move a document across knowledge bases and/or update its visibility & department access."""
    if (
        payload.knowledge_base_id is None
        and payload.visibility is None
        and payload.allowed_department_ids is None
    ):
        raise HTTPException(400, "至少需要提供一个更新字段")

    tenant_context = _resolve_document_tenant_context(user, x_tenant_id)
    normalized_dept_ids = (
        _parse_allowed_department_ids(payload.allowed_department_ids)
        if payload.allowed_department_ids is not None
        else None
    )

    record: DocumentRecord | None = None
    if payload.knowledge_base_id is not None:
        try:
            move_kwargs = (
                _filter_supported_kwargs(
                    document_catalog.move_document,
                    {"tenant_context": tenant_context},
                )
                if tenant_context is not None
                else {}
            )
            record = document_catalog.move_document(
                document_id, user.id, payload.knowledge_base_id, **move_kwargs
            )
        except (LookupError, ValueError) as exc:
            raise HTTPException(404, str(exc)) from exc
        if not record:
            raise HTTPException(404, "Document not found")

    if payload.visibility is not None or normalized_dept_ids is not None:
        try:
            access_kwargs = (
                _filter_supported_kwargs(
                    document_catalog.update_document_access,
                    {"tenant_context": tenant_context},
                )
                if tenant_context is not None
                else {}
            )
            record = document_catalog.update_document_access(
                document_id,
                user.id,
                visibility=payload.visibility,
                allowed_department_ids=normalized_dept_ids,
                **access_kwargs,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not record:
            raise HTTPException(404, "Document not found")
        VectorStore().update_document_visibility_payload(
            document_id,
            record.owner_id or user.id,
            tenant_id=record.tenant_id
            or (str(tenant_context.tenant_id) if tenant_context is not None else None),
            visibility=record.visibility,
            allowed_department_ids=record.allowed_department_ids,
        )

    if not record:
        raise HTTPException(404, "Document not found")
    return record


@app.get("/rag/knowledge-bases", response_model=KnowledgeBaseListResponse)
async def knowledge_bases(user: AuthenticatedUser = Depends(require_user)):
    document_catalog.upsert_user(user)
    knowledge_base_catalog.ensure_default(user.id)
    return KnowledgeBaseListResponse(
        knowledge_bases=knowledge_base_catalog.list(user.id)
    )


@app.post("/rag/knowledge-bases", response_model=KnowledgeBase, status_code=201)
async def create_knowledge_base(
    payload: CreateKnowledgeBaseRequest,
    user: AuthenticatedUser = Depends(require_user),
):
    document_catalog.upsert_user(user)
    try:
        return knowledge_base_catalog.create(user.id, payload.name, payload.description)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.patch("/rag/knowledge-bases/{knowledge_base_id}", response_model=KnowledgeBase)
async def update_knowledge_base(
    knowledge_base_id: str,
    payload: UpdateKnowledgeBaseRequest,
    user: AuthenticatedUser = Depends(require_user),
):
    try:
        base = knowledge_base_catalog.update(
            knowledge_base_id, user.id, payload.name, payload.description
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not base:
        raise HTTPException(404, "知识库不存在")
    return base


@app.delete("/rag/knowledge-bases/{knowledge_base_id}", status_code=204)
async def delete_knowledge_base(
    knowledge_base_id: str,
    user: AuthenticatedUser = Depends(require_user),
):
    try:
        deleted = knowledge_base_catalog.delete(knowledge_base_id, user.id)
    except KnowledgeBaseInUse as exc:
        raise HTTPException(409, str(exc)) from exc
    if not deleted:
        raise HTTPException(404, "知识库不存在")
    return Response(status_code=204)


# -- Model channels, model catalog and runtime selection -------------------


@app.get("/rag/model-channels", response_model=ModelChannelListResponse)
async def model_channels(user: AuthenticatedUser = Depends(require_admin)):
    return ModelChannelListResponse(channels=model_catalog.list_channels())


@app.post("/rag/model-channels", response_model=ModelChannel, status_code=201)
async def create_model_channel(
    payload: CreateModelChannelRequest,
    user: AuthenticatedUser = Depends(require_admin),
):
    return model_catalog.create_channel(payload)


@app.patch("/rag/model-channels/{channel_id}", response_model=ModelChannel)
async def update_model_channel(
    channel_id: UUID,
    payload: UpdateModelChannelRequest,
    user: AuthenticatedUser = Depends(require_admin),
):
    channel = model_catalog.update_channel(channel_id, payload)
    if not channel:
        raise HTTPException(404, "渠道不存在")
    return channel


@app.delete("/rag/model-channels/{channel_id}", status_code=204)
async def delete_model_channel(
    channel_id: UUID,
    user: AuthenticatedUser = Depends(require_admin),
):
    if not model_catalog.delete_channel(channel_id):
        raise HTTPException(404, "渠道不存在")
    return Response(status_code=204)


@app.post("/rag/model-channels/test", response_model=ChannelDiscoveryResponse)
async def test_model_channel(
    payload: TestModelChannelRequest,
    user: AuthenticatedUser = Depends(require_admin),
):
    try:
        result = await model_catalog.probe_target(payload)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ChannelDiscoveryResponse(**result.model_dump())


@app.post("/rag/model-channels/{channel_id}/discover", response_model=ChannelDiscoveryResponse)
async def discover_models(
    channel_id: UUID,
    user: AuthenticatedUser = Depends(require_admin),
):
    try:
        result = await model_catalog.probe_channel_by_id(channel_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return ChannelDiscoveryResponse(**result.model_dump())


@app.post("/rag/model-channels/{channel_id}/sync", response_model=CatalogModelListResponse)
async def sync_models(
    channel_id: UUID,
    user: AuthenticatedUser = Depends(require_admin),
):
    try:
        models = await model_catalog.sync_models(channel_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    return CatalogModelListResponse(models=models)


@app.get("/rag/models", response_model=CatalogModelListResponse)
async def catalog_models(
    channel_id: UUID | None = None,
    user: AuthenticatedUser = Depends(require_user),
):
    return CatalogModelListResponse(models=model_catalog.list_models(channel_id))


@app.post("/rag/models", response_model=CatalogModel, status_code=201)
async def create_catalog_model(
    payload: CreateCatalogModelRequest,
    user: AuthenticatedUser = Depends(require_admin),
):
    if not model_catalog.get_channel(payload.channel_id):
        raise HTTPException(404, "渠道不存在")
    try:
        return model_catalog.create_model(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.patch("/rag/models/{model_id}", response_model=CatalogModel)
async def update_catalog_model(
    model_id: UUID,
    payload: UpdateCatalogModelRequest,
    user: AuthenticatedUser = Depends(require_admin),
):
    model = model_catalog.update_model(model_id, payload)
    if not model:
        raise HTTPException(404, "模型不存在")
    return model


@app.delete("/rag/models/{model_id}", status_code=204)
async def delete_catalog_model(
    model_id: UUID,
    user: AuthenticatedUser = Depends(require_admin),
):
    if not model_catalog.delete_model(model_id):
        raise HTTPException(404, "模型不存在")
    return Response(status_code=204)


@app.get("/rag/model-settings", response_model=ModelSettings)
async def get_model_settings(user: AuthenticatedUser = Depends(require_user)):
    return ModelSettings(**model_catalog.settings_payload())


@app.patch("/rag/model-settings", response_model=ModelSettings)
async def update_model_settings(
    payload: UpdateModelSettingsRequest,
    user: AuthenticatedUser = Depends(require_admin),
):
    try:
        return ModelSettings(**model_catalog.save_settings(payload))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/rag/model-settings/bootstrap", response_model=ModelSettings)
async def bootstrap_model_settings(user: AuthenticatedUser = Depends(require_admin)):
    """Import the current .env model values into editable database rows once."""
    return ModelSettings(**model_catalog.bootstrap_from_env())


@app.get("/rag/documents/{document_id}", response_model=DocumentDetailResponse)
async def document_detail(
    document_id: str,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    tenant_context = _resolve_document_tenant_context(user, x_tenant_id)
    get_kwargs = (
        _filter_supported_kwargs(document_catalog.get, {"tenant_context": tenant_context})
        if tenant_context is not None
        else {}
    )
    record = document_catalog.get(document_id, user.id, **get_kwargs)
    if not record:
        raise HTTPException(404, "Document not found")
    markdown = object_storage.get_bytes(record.markdown_object_key).decode("utf-8")
    chunks = VectorStore().chunks_for_document(document_id, record.owner_id or user.id, record.version)
    return DocumentDetailResponse(
        **record.model_dump(),
        original_url=f"/rag/documents/{document_id}/original",
        markdown=markdown,
        chunks=chunks,
    )


@app.get("/rag/documents/{document_id}/original")
async def document_original(
    document_id: str,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    tenant_context = _resolve_document_tenant_context(user, x_tenant_id)
    get_kwargs = (
        _filter_supported_kwargs(document_catalog.get, {"tenant_context": tenant_context})
        if tenant_context is not None
        else {}
    )
    record = document_catalog.get(document_id, user.id, **get_kwargs)
    if not record:
        raise HTTPException(404, "Document not found")
    data, content_type = object_storage.stream(record.original_object_key)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    }
    media_type = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if media_type != "application/pdf":
        headers["Content-Disposition"] = "attachment"
    return Response(content=data, media_type=content_type, headers=headers)


@app.get("/rag/conversations", response_model=ConversationListResponse)
async def conversations(user: AuthenticatedUser = Depends(require_user)):
    chat_catalog.upsert_user(user)
    return ConversationListResponse(conversations=chat_catalog.list_conversations(user.id))


@app.post("/rag/conversations", response_model=ConversationSummary, status_code=201)
async def create_conversation(payload: CreateConversationRequest, user: AuthenticatedUser = Depends(require_user)):
    chat_catalog.upsert_user(user)
    return chat_catalog.create_conversation(user.id, payload.title)


@app.get("/rag/conversations/{conversation_id}", response_model=ConversationDetail)
async def conversation_detail(conversation_id: UUID, user: AuthenticatedUser = Depends(require_user)):
    conversation = chat_catalog.get_conversation(conversation_id, user.id)
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    return conversation


@app.patch("/rag/conversations/{conversation_id}", response_model=ConversationDetail)
async def update_conversation(
    conversation_id: UUID,
    payload: UpdateConversationRequest,
    user: AuthenticatedUser = Depends(require_user),
):
    try:
        conversation = chat_catalog.update_conversation(
            conversation_id,
            user.id,
            payload.title,
            payload.document_ids,
            payload.knowledge_base_ids,
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    return conversation


@app.delete("/rag/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: UUID,
    user: AuthenticatedUser = Depends(require_user),
):
    if not chat_catalog.delete_conversation(conversation_id, user.id):
        raise HTTPException(404, "Conversation not found")
    return Response(status_code=204)


@app.post("/rag/conversations/{conversation_id}/fork", response_model=ConversationDetail, status_code=201)
async def fork_conversation(
    conversation_id: UUID,
    payload: ForkConversationRequest,
    user: AuthenticatedUser = Depends(require_user),
):
    try:
        forked = chat_catalog.fork_conversation(
            conversation_id,
            user.id,
            up_to_message_id=payload.up_to_message_id,
            title=payload.title,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not forked:
        raise HTTPException(404, "Conversation not found")
    return forked


@app.post("/rag/conversations/{conversation_id}/messages", response_model=SendMessageResponse)
async def send_message(
    conversation_id: UUID,
    payload: SendMessageRequest,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    before = chat_catalog.get_conversation(conversation_id, user.id)
    if not before:
        raise HTTPException(404, "Conversation not found")
    question = payload.question.strip()
    if not question:
        raise HTTPException(400, "问题不能为空")
    platform_bindings = _resolve_chat_platform_bindings(user, x_tenant_id, payload.agent_id)
    explicit_platform = bool(
        (x_tenant_id and x_tenant_id.strip()) or (payload.agent_id and payload.agent_id.strip())
    )
    should_generate_title = before.title == "新聊天"
    context = ChatContextBuilder(max_chars=max(1000, settings.context_max_chars // 5)).build(
        before.summary,
        before.messages,
        question,
        before.summarized_through_message_id,
    )
    started = chat_catalog.start_turn(conversation_id, user.id, question)
    if not started:
        raise HTTPException(404, "Conversation not found")
    conversation, user_message, pending_assistant = started
    query_kwargs: dict[str, Any] = dict(platform_bindings)
    if payload.thinking is not None:
        query_kwargs["thinking"] = payload.thinking
    if not explicit_platform and (settings.rag_default_mode or "").strip().lower() == "pipeline":
        query_kwargs["mode"] = "pipeline"
    query_kwargs = _filter_supported_kwargs(run_query, query_kwargs)
    try:
        result = await run_query(
            payload.question.strip(),
            user.id,
            before.selected_document_ids,
            retrieval_query=context.retrieval_query,
            prompt_history=context.prompt_history,
            knowledge_base_ids=before.knowledge_base_ids,
            **query_kwargs,
        )
        if result.status == "unavailable":
            assistant_message = chat_catalog.fail_turn(
                pending_assistant.id,
                user.id,
                result.answer,
            )
        else:
            assistant_message = chat_catalog.finish_turn(
                pending_assistant.id,
                user.id,
                result.answer,
                result.citations,
                result.confidence,
                [step.model_dump() for step in result.trace],
            )
            if assistant_message is None:
                raise HTTPException(404, "会话已删除")
            if should_generate_title and hasattr(chat_catalog, "update_title"):
                try:
                    ai_title = await OllamaClient().summarize_title(payload.question.strip(), result.answer)
                    if ai_title:
                        updated_conv = chat_catalog.update_title(conversation_id, user.id, ai_title)
                        if updated_conv:
                            conversation = updated_conv
                except Exception:
                    pass
        if context.messages_to_summarize:
            transcript = "\n".join(
                f"{'用户' if item.role == 'user' else '助手'}：{item.content}"
                for item in context.messages_to_summarize
            )
            try:
                summary = await OllamaClient().summarize_conversation(before.summary, transcript)
                if summary:
                    chat_catalog.update_summary(
                        conversation_id,
                        user.id,
                        summary,
                        context.messages_to_summarize[-1].id,
                    )
            except Exception:
                pass
    except Exception as exc:
        assistant_message = chat_catalog.fail_turn(
            pending_assistant.id,
            user.id,
            "回答生成失败，请稍后重试",
        )
    return SendMessageResponse(
        conversation=conversation,
        user_message=user_message,
        assistant_message=assistant_message,
    )


_background_tasks: set[asyncio.Task] = set()


def _schedule_background_task(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _post_turn_background(
    *,
    conversation_id: UUID,
    owner_id: UUID,
    question: str,
    answer: str,
    should_generate_title: bool,
    existing_summary: str,
    messages_to_summarize: list,
) -> None:
    if should_generate_title and hasattr(chat_catalog, "update_title"):
        try:
            ai_title = await OllamaClient().summarize_title(question, answer)
            if ai_title:
                chat_catalog.update_title(conversation_id, owner_id, ai_title)
        except Exception:
            pass
    if messages_to_summarize:
        transcript = "\n".join(
            f"{'用户' if item.role == 'user' else '助手'}：{item.content}"
            for item in messages_to_summarize
        )
        try:
            summary = await OllamaClient().summarize_conversation(existing_summary, transcript)
            if summary:
                chat_catalog.update_summary(
                    conversation_id,
                    owner_id,
                    summary,
                    messages_to_summarize[-1].id,
                )
        except Exception:
            pass


def _sse_event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _stream_conversation_turn(
    *,
    conversation_id: UUID,
    user: AuthenticatedUser,
    question: str,
    before: ConversationDetail,
    conversation: ConversationSummary,
    user_message,
    pending_assistant,
    should_generate_title: bool,
    thinking: bool | None = None,
    platform_bindings: dict[str, Any] | None = None,
    explicit_platform: bool = False,
) -> StreamingResponse:
    context = ChatContextBuilder(max_chars=max(1000, settings.context_max_chars // 5)).build(
        before.summary,
        before.messages,
        question,
        before.summarized_through_message_id,
    )

    async def event_stream():
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        streamed_chunks: list[str] = []

        async def on_event(event: dict) -> None:
            event_type = event.get("type")
            if event_type == "delta" and isinstance(event.get("delta"), str):
                streamed_chunks.append(event["delta"])
            elif event_type == "clear_delta":
                streamed_chunks.clear()
            await queue.put(event)

        async def run_turn() -> None:
            nonlocal conversation
            try:
                query_kwargs: dict[str, Any] = dict(platform_bindings or {})
                if thinking is not None:
                    query_kwargs["thinking"] = thinking
                if not explicit_platform and (settings.rag_default_mode or "").strip().lower() == "pipeline":
                    query_kwargs["mode"] = "pipeline"
                query_kwargs = _filter_supported_kwargs(run_query, query_kwargs)
                result = await run_query(
                    question,
                    user.id,
                    before.selected_document_ids,
                    retrieval_query=context.retrieval_query,
                    prompt_history=context.prompt_history,
                    knowledge_base_ids=before.knowledge_base_ids,
                    on_event=on_event,
                    **query_kwargs,
                )
                if result.status == "unavailable":
                    assistant_message = chat_catalog.fail_turn(
                        pending_assistant.id,
                        user.id,
                        result.answer,
                    )
                    if assistant_message is None:
                        await queue.put({"type": "error", "error": "会话已删除"})
                        return
                    await queue.put({
                        "type": "error",
                        "error": result.answer,
                        "conversation": conversation.model_dump(mode="json"),
                        "user_message": user_message.model_dump(mode="json"),
                        "assistant_message": assistant_message.model_dump(mode="json"),
                    })
                else:
                    assistant_message = chat_catalog.finish_turn(
                        pending_assistant.id,
                        user.id,
                        result.answer,
                        result.citations,
                        result.confidence,
                        [step.model_dump() for step in result.trace],
                    )
                    if assistant_message is None:
                        await queue.put({"type": "error", "error": "会话已删除"})
                        return
                    await queue.put({
                        "type": "done",
                        "conversation": conversation.model_dump(mode="json"),
                        "user_message": user_message.model_dump(mode="json"),
                        "assistant_message": assistant_message.model_dump(mode="json"),
                    })
                    if (should_generate_title and hasattr(chat_catalog, "update_title")) or context.messages_to_summarize:
                        _schedule_background_task(
                            _post_turn_background(
                                conversation_id=conversation_id,
                                owner_id=user.id,
                                question=question,
                                answer=result.answer,
                                should_generate_title=should_generate_title,
                                existing_summary=before.summary,
                                messages_to_summarize=list(context.messages_to_summarize),
                            )
                        )
            except asyncio.CancelledError:
                try:
                    chat_catalog.fail_turn(pending_assistant.id, user.id, "已停止生成")
                except Exception:
                    pass
                raise
            except Exception:
                assistant_message = chat_catalog.fail_turn(
                    pending_assistant.id,
                    user.id,
                    "回答生成失败，请稍后重试",
                )
                await queue.put({
                    "type": "error",
                    "error": "回答生成失败，请稍后重试",
                    "conversation": conversation.model_dump(mode="json"),
                    "user_message": user_message.model_dump(mode="json"),
                    "assistant_message": assistant_message.model_dump(mode="json"),
                })
            finally:
                await queue.put(None)

        yield _sse_event({
            "type": "turn_started",
            "conversation": conversation.model_dump(mode="json"),
            "user_message": user_message.model_dump(mode="json"),
            "assistant_message": pending_assistant.model_dump(mode="json"),
        })

        task = asyncio.create_task(run_turn())
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield _sse_event(event)
        except asyncio.CancelledError:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            raise
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/rag/conversations/{conversation_id}/messages/stream")
async def stream_message(
    conversation_id: UUID,
    payload: SendMessageRequest,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    before = chat_catalog.get_conversation(conversation_id, user.id)
    if not before:
        raise HTTPException(404, "Conversation not found")
    question = payload.question.strip()
    if not question:
        raise HTTPException(400, "问题不能为空")
    platform_bindings = _resolve_chat_platform_bindings(user, x_tenant_id, payload.agent_id)
    explicit_platform = bool(
        (x_tenant_id and x_tenant_id.strip()) or (payload.agent_id and payload.agent_id.strip())
    )
    should_generate_title = before.title == "新聊天"
    started = chat_catalog.start_turn(conversation_id, user.id, question)
    if not started:
        raise HTTPException(404, "Conversation not found")
    conversation, user_message, pending_assistant = started
    return _stream_conversation_turn(
        conversation_id=conversation_id,
        user=user,
        question=question,
        before=before,
        conversation=conversation,
        user_message=user_message,
        pending_assistant=pending_assistant,
        should_generate_title=should_generate_title,
        thinking=payload.thinking,
        platform_bindings=platform_bindings,
        explicit_platform=explicit_platform,
    )


@app.post("/rag/conversations/{conversation_id}/messages/{message_id}/regenerate")
async def regenerate_message(
    conversation_id: UUID,
    message_id: UUID,
    payload: RegenerateMessageRequest | None = None,
    user: AuthenticatedUser = Depends(require_user),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
):
    agent_id = payload.agent_id if payload is not None else None
    platform_bindings = _resolve_chat_platform_bindings(user, x_tenant_id, agent_id)
    explicit_platform = bool(
        (x_tenant_id and x_tenant_id.strip()) or (agent_id and agent_id.strip())
    )
    try:
        prepared = chat_catalog.prepare_regenerate(conversation_id, message_id, user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not prepared:
        raise HTTPException(404, "Message not found")
    before, conversation, user_message, pending_assistant = prepared
    question = user_message.content.strip()
    should_generate_title = (
        len(before.messages) == 0
        and (conversation.title == "新聊天" or conversation.title == question[:36])
    )
    return _stream_conversation_turn(
        conversation_id=conversation_id,
        user=user,
        question=question,
        before=before,
        conversation=conversation,
        user_message=user_message,
        pending_assistant=pending_assistant,
        should_generate_title=should_generate_title,
        thinking=payload.thinking if payload is not None else None,
        platform_bindings=platform_bindings,
        explicit_platform=explicit_platform,
    )


@app.post("/rag/workflows/report", response_model=WorkflowStartResponse)
async def start_report_workflow(payload: StartWorkflowRequest, user: AuthenticatedUser = Depends(require_user)):
    """Draft a daily/weekly report, then pause for human feedback."""
    conversation_id = payload.conversation_id or str(uuid4())
    thread_id = ReportWorkflow.thread_id(user.id, conversation_id)
    result = await report_workflow.start(
        user.id, payload.kind, payload.period, payload.question, thread_id
    )
    return WorkflowStartResponse(**result)


@app.post("/rag/workflows/{thread_id}/resume", response_model=WorkflowResultResponse)
async def resume_report_workflow(
    thread_id: str,
    payload: ResumeWorkflowRequest,
    user: AuthenticatedUser = Depends(require_user),
):
    """Resume a paused report workflow. Thread ids are owner-scoped."""
    if not thread_id.startswith(f"{user.id}:"):
        raise HTTPException(status_code=404, detail="工作流不存在")
    try:
        result = await report_workflow.resume(thread_id, payload.feedback)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="工作流不存在或已结束") from exc
    return WorkflowResultResponse(**result)


if __name__ == "__main__":
    uvicorn.run(app, host=settings.rag_host, port=settings.rag_port)
