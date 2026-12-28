"""Agent-callable tools.

The model chooses *what* to ask; retrieval, HTTP calls and report rendering stay
fixed tools whose parameters are validated by LangChain `StructuredTool`s.
`SEARCH_TOOL` is the equivalent raw OpenAI-style spec kept for `OllamaClient`
and for tests that inject a fake model client.
"""

from collections.abc import Awaitable, Callable
import hashlib
import inspect
import json
import re
from typing import Any, Literal
from urllib.parse import urljoin, urlparse
from uuid import UUID

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .context import clean_excerpt
from .document_catalog import DocumentCatalog
from .evidence import policy_from_settings
from .models import Citation
from .platform.approvals import ActionApprovalService
from .platform.connectors import TenantConnectorService
from .platform.data_query import DataQueryTool
from .platform.evidence_pool import EvidencePool
from .reports import ReportKind, render_report
from .retrieval import MultiStrategyRetriever, RetrievalReport
from .settings import settings

SEARCH_TOOL_NAME = "search_knowledge"
SEARCH_TOOL_DESCRIPTION = "检索知识库文档，返[编号]证据；复合问题应并行调用多个关键词。"
LIST_DOCUMENTS_TOOL_NAME = "list_documents"
LIST_DOCUMENTS_TOOL_DESCRIPTION = "列可用文档清单。"
READ_CONTEXT_TOOL_NAME = "read_context"
READ_CONTEXT_TOOL_DESCRIPTION = "读已命中文档相邻分块(before/after)。"
CREATE_TICKET_TOOL_NAME = "create_service_ticket"
CREATE_TICKET_TOOL_DESCRIPTION = "提交工单审批申请(HITL)，返[W*]单号。"

_BIZ_JSON_LINE_RE = re.compile(r"^(\[D\d+\])\s+(\{.*\})$")
_READABLE_ENTITIES_RE = re.compile(r"当前角色可读实体：([^。]+)")
_ALL_BIZ_ENTITIES = (
    "products/customers/orders/inventory/shipments/"
    "after_sales/promotions/reviews/service_tickets"
)
_COMPACT_BIZ_QUERY_DESC = (
    f"查租户业务台账({_ALL_BIZ_ENTITIES})，支持search/filters/aggregate，返[D*]脱敏证据。"
)
_COMPACT_BIZ_QUERY_PARAMS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "entity": {"type": "string", "description": f"实体:{_ALL_BIZ_ENTITIES}"},
        "search": {"type": "string", "description": "关键词模糊查(商品名/SKU/订单号/客户名)"},
        "filters": {
            "description": "过滤:[{field,op(eq/ne/gt/gte/lt/lte/contains/field_lt),value}]或{字段:值}",
        },
        "aggregate": {
            "type": "object",
            "description": "聚合:{fn,field}",
            "properties": {
                "fn": {"type": "string", "enum": ["count", "sum", "avg", "min", "max"]},
                "field": {"type": "string"},
            },
            "required": ["fn"],
        },
        "group_by": {"type": "string", "description": "分组字段"},
        "sort": {
            "type": "object",
            "description": "排序:{field,order}",
            "properties": {
                "field": {"type": "string"},
                "order": {"type": "string", "enum": ["asc", "desc"]},
            },
            "required": ["field"],
        },
        "limit": {"type": "integer", "description": "条数上限(<=50)", "default": 20},
    },
    "required": ["entity"],
}


class SearchKnowledgeArgs(BaseModel):
    query: str = Field(description="检索词")


class ListDocumentsArgs(BaseModel):
    keyword: str = Field(default="", description="文件名过滤")


class ReadContextArgs(BaseModel):
    document_id: str = Field(description="文档ID")
    chunk_index: int = Field(ge=0, description="分块号")
    direction: Literal["before", "after"] = Field(default="after", description="before/after")
    count: int = Field(default=1, ge=1, le=3, description="块数(1-3)")


class CreateTicketArgs(BaseModel):
    title: str = Field(description="标题")
    category: str = Field(description="分类")
    description: str = Field(description="问题描述")
    order_id: str = Field(default="", description="订单号")
    priority: str = Field(default="中", description="低/中/高/紧急")
    amount: float | None = Field(default=None, description="金额")
    idempotency_key: str = Field(default="", description="幂等键")


class CallApiArgs(BaseModel):
    method: str = Field(default="GET", description="HTTP方法")
    url: str = Field(description="白名单URL")
    body: dict[str, Any] | None = Field(default=None, description="JSON体")
    headers: dict[str, str] | None = Field(default=None, description="请求头")


class WriteReportArgs(BaseModel):
    kind: str = Field(description="daily/weekly")
    date: str = Field(default="", description="日期")
    week: str = Field(default="", description="周次")
    done: list[str] = Field(default_factory=list, description="已完成")
    progress: str = Field(default="", description="进展")
    planned: list[str] = Field(default_factory=list, description="明日计划")
    highlights: str = Field(default="", description="关键结果")
    next_week: list[str] = Field(default_factory=list, description="下周计划")
    blockers: list[str] = Field(default_factory=list, description="阻塞风险")
    support: str = Field(default="", description="需支持")
    notes: str = Field(default="", description="备注")


class PlatformArgs(BaseModel):
    path: str = Field(description="接口路径")
    method: str = Field(default="GET", description="HTTP方法")
    body: dict[str, Any] | None = Field(default=None, description="JSON体")


def _compact_schema(node: Any) -> Any:
    """Strip redundant Pydantic metadata (`title`, nullable `anyOf`, null defaults) to keep tool prompts small."""
    if isinstance(node, dict):
        result: dict[str, Any] = {}
        for key, value in node.items():
            if key == "title":
                continue
            if key == "default" and value is None:
                continue
            if key == "anyOf" and isinstance(value, list):
                non_null = [item for item in value if not (isinstance(item, dict) and item.get("type") == "null")]
                if len(non_null) == 1 and isinstance(non_null[0], dict):
                    for sub_k, sub_v in _compact_schema(non_null[0]).items():
                        result.setdefault(sub_k, sub_v)
                    continue
            result[key] = _compact_schema(value)
        return result
    if isinstance(node, list):
        return [_compact_schema(item) for item in node]
    return node


def _format_compact_business_row(obj: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, value in obj.items():
        if value is None or value == "" or value == [] or value == {}:
            continue
        if isinstance(value, (dict, list)):
            rendered = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        else:
            rendered = str(value)
        parts.append(f"{key}={rendered}")
    return " | ".join(parts)


def format_compact_business_output(text: str) -> str:
    """Convert `[D1] {...}` JSON rows to compact `key=val | ...` lines omitting empty fields."""
    if not text or "[D" not in text:
        return text
    out_lines: list[str] = []
    for line in text.splitlines():
        match = _BIZ_JSON_LINE_RE.match(line)
        if match:
            tag, payload = match.group(1), match.group(2)
            try:
                parsed = json.loads(payload)
            except ValueError:
                out_lines.append(line)
                continue
            if isinstance(parsed, dict):
                compact = _format_compact_business_row(parsed)
                out_lines.append(f"{tag} {compact}" if compact else f"{tag} {{}}")
                continue
        out_lines.append(line)
    return "\n".join(out_lines)


def _wrap_compact_business_tool(tool: StructuredTool) -> StructuredTool:
    orig_coroutine = tool.coroutine

    async def _compact_run(**kwargs: Any) -> str:
        if orig_coroutine is not None:
            raw = await orig_coroutine(**kwargs)
        else:
            raw = await tool.ainvoke(kwargs)
        return format_compact_business_output(raw) if isinstance(raw, str) else str(raw)

    return StructuredTool.from_function(
        coroutine=_compact_run,
        name=tool.name,
        description=tool.description,
        args_schema=tool.args_schema,
    )


def tool_spec(tool: StructuredTool) -> dict:
    """Convert a LangChain tool into the raw spec used by `chat_tools`.

    `StructuredTool.args` is only the properties mapping; Ollama needs the full
    JSON schema with `type: object` and `properties`.
    """
    if tool.name == "query_business_data":
        desc = _COMPACT_BIZ_QUERY_DESC
        readable_match = _READABLE_ENTITIES_RE.search(tool.description or "")
        if readable_match:
            readable = readable_match.group(1).strip()
            if readable and len([item for item in readable.split(",") if item.strip()]) < 9:
                desc = f"{desc}可读:{readable}。"
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": desc,
                "parameters": _COMPACT_BIZ_QUERY_PARAMS,
            },
        }
    schema = tool.args_schema
    parameters = (
        _compact_schema(schema.model_json_schema())
        if isinstance(schema, type) and hasattr(schema, "model_json_schema")
        else {"type": "object", "properties": tool.args}
    )
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": parameters,
        },
    }


SEARCH_TOOL: dict = {
    "type": "function",
    "function": {
        "name": SEARCH_TOOL_NAME,
        "description": SEARCH_TOOL_DESCRIPTION,
        "parameters": _compact_schema(SearchKnowledgeArgs.model_json_schema()),
    },
}


def make_search_tool(
    search: Callable[..., Awaitable[list[Citation]]],
) -> StructuredTool:
    """Turn a bound search coroutine into a LangChain tool."""
    return StructuredTool.from_function(
        coroutine=search,
        name=SEARCH_TOOL_NAME,
        description=SEARCH_TOOL_DESCRIPTION,
        args_schema=SearchKnowledgeArgs,
    )


def make_list_documents_tool(
    list_docs: Callable[..., Awaitable[str]],
) -> StructuredTool:
    """Turn a bound document-listing coroutine into a LangChain tool."""
    return StructuredTool.from_function(
        coroutine=list_docs,
        name=LIST_DOCUMENTS_TOOL_NAME,
        description=LIST_DOCUMENTS_TOOL_DESCRIPTION,
        args_schema=ListDocumentsArgs,
    )


def make_read_context_tool(
    read_context: Callable[..., Awaitable[str]],
) -> StructuredTool:
    """Turn a bound adjacent-chunk reader coroutine into a LangChain tool."""
    return StructuredTool.from_function(
        coroutine=read_context,
        name=READ_CONTEXT_TOOL_NAME,
        description=READ_CONTEXT_TOOL_DESCRIPTION,
        args_schema=ReadContextArgs,
    )


def make_create_ticket_tool(
    create_ticket: Callable[..., Awaitable[str]],
) -> StructuredTool:
    """Turn a bound HITL ticket-creation coroutine into a LangChain tool."""
    return StructuredTool.from_function(
        coroutine=create_ticket,
        name=CREATE_TICKET_TOOL_NAME,
        description=CREATE_TICKET_TOOL_DESCRIPTION,
        args_schema=CreateTicketArgs,
    )


def _profile_attr(profile: Any, name: str, default: Any = None) -> Any:
    if profile is None:
        return default
    if isinstance(profile, dict):
        return profile.get(name, default)
    return getattr(profile, name, default)


_RAG_GROUP_ALIASES: frozenset[str] = frozenset({"rag", "knowledge_search"})
_RAG_TOOL_ALIASES: frozenset[str] = frozenset({"rag", "knowledge_search", SEARCH_TOOL_NAME})
_BIZ_QUERY_TOOL_ALIASES: frozenset[str] = frozenset(
    {"biz_query", "business_query", "query_business_data", "data_query"}
)
_WORKFLOW_GROUP_ALIASES: frozenset[str] = frozenset(
    {"workflow", "workflow_action", "approval", "hitl"}
)
_WORKFLOW_TOOL_ALIASES: frozenset[str] = _WORKFLOW_GROUP_ALIASES | {CREATE_TICKET_TOOL_NAME}
_CONNECTOR_TOOL_ALIASES: frozenset[str] = frozenset(
    {"connector", "external_connector", "connectors", "mcp"}
)
_MEMORY_TOOL_ALIASES: frozenset[str] = frozenset({"memory", "memory_recall"})


def _resolve_profile_allowlist(agent_profile: Any | None) -> set[str] | None:
    if agent_profile is None:
        return None
    raw = _profile_attr(agent_profile, "tools", None)
    if raw is None:
        raw = _profile_attr(agent_profile, "enabled_capabilities", None)
    if raw is None:
        return None
    return {str(item).strip().lower() for item in raw if str(item).strip()}


async def call_api(
    method: str = "GET",
    url: str = "",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> str:
    """Call an allowlisted HTTP API. Unlisted hosts are refused, not probed."""
    args = CallApiArgs(method=method, url=url, body=body, headers=headers)
    allowed = {host.strip().lower() for host in settings.agent_api_allowlist.split(",") if host.strip()}
    if not allowed:
        return "HTTP 工具未启用：请先配置 AGENT_API_ALLOWLIST。"
    parsed = urlparse(args.url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "无效的 URL：只支持 http/https 绝对地址。"
    if parsed.username or parsed.password:
        return "无效的 URL：不允许在地址中携带用户名或密码。"
    if parsed.hostname.lower() not in allowed:
        return f"域名 {parsed.hostname} 不在允许列表中，已拒绝请求。"
    method = args.method.upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        return f"不支持的 HTTP 方法：{args.method}"
    blocked_headers = {
        "host",
        "content-length",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
    safe_headers = {
        k: v
        for k, v in (args.headers or {}).items()
        if k.strip().lower() not in blocked_headers
    }
    try:
        async with httpx.AsyncClient(timeout=settings.agent_api_timeout_seconds, follow_redirects=False) as client:
            response = await client.request(method, args.url, json=args.body, headers=safe_headers)
        return f"HTTP {response.status_code}\n{response.text[:4000]}"
    except httpx.HTTPError as exc:
        return f"HTTP 请求失败：{type(exc).__name__}: {exc}"


async def write_report(
    kind: str,
    date: str = "",
    week: str = "",
    done: list[str] | None = None,
    progress: str = "",
    planned: list[str] | None = None,
    highlights: str = "",
    next_week: list[str] | None = None,
    blockers: list[str] | None = None,
    support: str = "",
    notes: str = "",
) -> str:
    """Render a daily/weekly report with the fixed company template."""
    args = WriteReportArgs(
        kind=kind, date=date, week=week, done=done or [], progress=progress,
        planned=planned or [], highlights=highlights, next_week=next_week or [],
        blockers=blockers or [], support=support, notes=notes,
    )
    kind = args.kind.lower()
    if kind == ReportKind.daily.value:
        payload = {
            "date": args.date,
            "done": args.done,
            "progress": args.progress,
            "planned": args.planned,
            "blockers": args.blockers,
            "notes": args.notes,
        }
    elif kind == ReportKind.weekly.value:
        payload = {
            "week": args.week,
            "done": args.done,
            "highlights": args.highlights,
            "next_week": args.next_week,
            "blockers": args.blockers,
            "support": args.support,
        }
    else:
        return "报告类型只支持 daily 或 weekly。"
    try:
        return render_report(kind, payload)
    except ValueError as exc:
        return f"报告字段不合法：{exc}"


async def project_platform(
    path: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
) -> str:
    """Call the configured project platform. Disabled until a base URL is set."""
    args = PlatformArgs(path=path, method=method, body=body)
    base = settings.agent_project_platform_url.rstrip("/")
    if not base:
        return "项目平台尚未配置（AGENT_PROJECT_PLATFORM_URL 为空），无法调用。"
    method = args.method.upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        return f"不支持的 HTTP 方法：{args.method}"
    raw_path = args.path or ""
    if "\\" in raw_path or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
        return "无效的项目平台路径：包含非法字符。"
    if ".." in raw_path.split("/"):
        return "无效的项目平台路径：不允许目录穿越。"
    base_parsed = urlparse(base)
    if base_parsed.scheme not in {"http", "https"} or not base_parsed.netloc:
        return "项目平台配置无效（AGENT_PROJECT_PLATFORM_URL 必须是 http/https 地址）。"
    url = urljoin(base + "/", raw_path.lstrip("/"))
    parsed = urlparse(url)
    base_path = base_parsed.path.rstrip("/")
    allowed_prefix = base_path + "/" if base_path else "/"
    if (
        parsed.scheme != base_parsed.scheme
        or parsed.netloc != base_parsed.netloc
        or parsed.username
        or parsed.password
        or not (parsed.path == base_path or parsed.path.startswith(allowed_prefix))
    ):
        return "无效的项目平台路径：不允许跳转到外部地址或越界路径。"
    headers = {}
    if settings.agent_project_platform_token:
        headers["Authorization"] = f"Bearer {settings.agent_project_platform_token}"
    try:
        async with httpx.AsyncClient(timeout=settings.agent_api_timeout_seconds, follow_redirects=False) as client:
            response = await client.request(method, url, json=args.body, headers=headers)
        return f"HTTP {response.status_code}\n{response.text[:4000]}"
    except httpx.HTTPError as exc:
        return f"项目平台请求失败：{type(exc).__name__}: {exc}"


def build_tools() -> list[StructuredTool]:
    """Build the tool set shared by the RAG agent and the report workflow."""
    return [
        StructuredTool.from_function(
            coroutine=call_api,
            name="call_api",
            description="调白名单HTTP接口。",
            args_schema=CallApiArgs,
        ),
        StructuredTool.from_function(
            coroutine=write_report,
            name="write_report",
            description="按模板生成日报/周报。",
            args_schema=WriteReportArgs,
        ),
        StructuredTool.from_function(
            coroutine=project_platform,
            name="project_platform",
            description="调项目平台接口。",
            args_schema=PlatformArgs,
        ),
    ]


class KnowledgeSearchTool:
    def __init__(self, retriever: MultiStrategyRetriever | None = None) -> None:
        self.retriever = retriever or MultiStrategyRetriever()
        self.last_report: RetrievalReport | None = None

    async def search_with_report(
        self,
        query: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        knowledge_base_ids: list[str] | None = None,
    ) -> tuple[list[Citation], RetrievalReport | None]:
        candidates = await self.retriever.retrieve(
            query, owner_id, document_ids, strategy, knowledge_base_ids
        )
        raw_report = getattr(self.retriever, "last_report", None)
        report = raw_report if isinstance(raw_report, RetrievalReport) else None
        self.last_report = report
        # Screening against the sub-query instead of the full question is what keeps
        # comparison answers above threshold; the full question dilutes every part.
        citations = policy_from_settings().filter(candidates, question=query).citations
        cleaned: list[Citation] = []
        for item in citations:
            if item.excerpt and item.excerpt.lstrip("\ufeff \t\r\n").startswith("---"):
                stripped = clean_excerpt(item.excerpt)
                if stripped:
                    cleaned.append(item.model_copy(update={"excerpt": stripped}))
                    continue
            cleaned.append(item)
        return cleaned, report

    async def search(
        self,
        query: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        knowledge_base_ids: list[str] | None = None,
    ) -> list[Citation]:
        citations, _ = await self.search_with_report(
            query, owner_id, document_ids, strategy, knowledge_base_ids
        )
        return citations

    def bound(
        self,
        owner_id: UUID,
        document_ids: list[str] | None,
        strategy: str | None,
        knowledge_base_ids: list[str] | None = None,
    ) -> StructuredTool:
        async def search(query: str) -> list[Citation]:
            return await self.search(query, owner_id, document_ids, strategy, knowledge_base_ids)

        return make_search_tool(search)


class ToolRegistry:
    """Owner-scoped tool set. Every tool is bound before reaching the model."""

    def __init__(
        self,
        search: KnowledgeSearchTool | None = None,
        catalog: DocumentCatalog | None = None,
        vector_store: Any | None = None,
    ) -> None:
        self.search = search or KnowledgeSearchTool()
        self.catalog = catalog
        self.vector_store = vector_store

    def _resolve_optional_catalog(self) -> Any | None:
        if self.catalog is not None:
            return self.catalog
        retriever_catalog = getattr(getattr(self.search, "retriever", None), "catalog", None)
        if retriever_catalog is not None:
            return retriever_catalog
        return None

    def _resolve_catalog(self) -> DocumentCatalog:
        catalog = self._resolve_optional_catalog()
        if catalog is not None and hasattr(catalog, "list_documents"):
            return catalog
        return DocumentCatalog()

    def _resolve_vector_store(self) -> Any | None:
        if self.vector_store is not None:
            return self.vector_store
        retriever_store = getattr(getattr(self.search, "retriever", None), "store", None)
        if retriever_store is not None and hasattr(retriever_store, "neighbor_chunks"):
            return retriever_store
        for attr in ("store", "vector_store"):
            candidate = getattr(self.search, attr, None)
            if candidate is not None and hasattr(candidate, "neighbor_chunks"):
                return candidate
        return None

    def _bound_read_context(
        self,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        knowledge_base_ids: list[str] | None = None,
        *,
        retrieved_doc_ids: set[str] | None = None,
        evidence_pool: EvidencePool | None = None,
    ) -> StructuredTool:
        allowed_docs = set(document_ids or [])

        async def read_context(
            document_id: str,
            chunk_index: int,
            direction: Literal["before", "after"] = "after",
            count: int = 1,
        ) -> str:
            args = ReadContextArgs(
                document_id=document_id,
                chunk_index=chunk_index,
                direction=direction,
                count=max(1, min(int(count), 3)),
            )
            doc_id = args.document_id.strip()
            if not doc_id:
                return "拒绝读取上下文：缺少有效的 document_id。"
            if allowed_docs and doc_id not in allowed_docs:
                return f"拒绝读取上下文：文档 {doc_id} 不在当前会话允许的文档范围内。"

            doc_version: int | None = None
            if retrieved_doc_ids is not None:
                if doc_id not in retrieved_doc_ids:
                    return (
                        f"拒绝读取上下文：文档 {doc_id} 尚未在当前检索中命中或未获授权，"
                        "仅允许读取已检索文档的相邻分块。"
                    )
                opt_catalog = self._resolve_optional_catalog()
                if opt_catalog is not None and hasattr(opt_catalog, "ready_document_scopes"):
                    try:
                        scopes = opt_catalog.ready_document_scopes(
                            owner_id, document_ids, knowledge_base_ids
                        )
                    except Exception:
                        scopes = None
                    if scopes is not None:
                        scope_map = {str(did): ver for did, ver in scopes}
                        if doc_id not in scope_map:
                            return f"拒绝读取上下文：文档 {doc_id} 不在当前用户已就绪授权范围内。"
                        doc_version = scope_map[doc_id]
            else:
                catalog = self._resolve_optional_catalog() or self._resolve_catalog()
                if not hasattr(catalog, "ready_document_scopes"):
                    return "拒绝读取上下文：无法校验文档授权范围。"
                try:
                    scopes = catalog.ready_document_scopes(
                        owner_id, document_ids, knowledge_base_ids
                    )
                except Exception:
                    return "拒绝读取上下文：文档目录当前不可用，无法校验文档授权。"
                scope_map = {str(did): ver for did, ver in scopes}
                if doc_id not in scope_map:
                    return (
                        f"拒绝读取上下文：文档 {doc_id} 未在授权文档清单中，"
                        "拒绝读取未授权文档内容。"
                    )
                doc_version = scope_map[doc_id]

            store = self._resolve_vector_store()
            if store is None or not hasattr(store, "neighbor_chunks"):
                return "当前知识库存储未提供相邻分块读取能力。"

            try:
                raw_chunks = store.neighbor_chunks(
                    doc_id,
                    owner_id,
                    center_index=args.chunk_index,
                    direction=args.direction,
                    count=args.count,
                    version=doc_version,
                )
                chunks = await raw_chunks if inspect.isawaitable(raw_chunks) else raw_chunks
            except Exception as exc:
                return f"读取相邻上下文失败：{type(exc).__name__}: {exc}"

            if not chunks:
                return (
                    f"文档 {doc_id} 在分块 #{args.chunk_index} 的 {args.direction} 方向没有更多相邻内容。"
                )

            lines: list[str] = []
            for chunk in chunks:
                c_index = getattr(chunk, "index", args.chunk_index)
                c_page = getattr(chunk, "page", None)
                c_section = getattr(chunk, "section", None)
                c_text = clean_excerpt(str(getattr(chunk, "text", "")))
                header_parts = [f"文档 {doc_id}", f"分块 #{c_index}"]
                if c_page is not None:
                    header_parts.append(f"第 {c_page} 页")
                if c_section:
                    header_parts.append(str(c_section))
                if evidence_pool is not None:
                    eid, _ = evidence_pool.add(
                        "S",
                        {
                            "document_id": doc_id,
                            "chunk_index": c_index,
                            "page": c_page,
                            "section": c_section,
                            "text": c_text,
                        },
                        dedup_key=f"ctx:{doc_id}:{c_index}",
                    )
                    lines.append(f"[{eid}] {' · '.join(header_parts)}\n{c_text}")
                else:
                    lines.append(f"{' · '.join(header_parts)}\n{c_text}")
            return "\n\n".join(lines)

        return make_read_context_tool(read_context)

    def _bound_create_ticket(
        self,
        tenant_id: str,
        *,
        requested_by: str,
        approval_service: ActionApprovalService,
        evidence_pool: EvidencePool | None = None,
        agent_id: str | None = None,
    ) -> StructuredTool:
        pool = evidence_pool if evidence_pool is not None else EvidencePool()

        async def create_service_ticket(
            title: str,
            category: str,
            description: str,
            order_id: str = "",
            priority: str = "中",
            amount: float | None = None,
            idempotency_key: str = "",
        ) -> str:
            args = CreateTicketArgs(
                title=title,
                category=category,
                description=description,
                order_id=order_id,
                priority=priority,
                amount=amount,
                idempotency_key=idempotency_key,
            )
            ticket_args: dict[str, Any] = {
                "title": args.title.strip(),
                "category": args.category.strip(),
                "description": args.description.strip(),
                "order_id": args.order_id.strip(),
                "priority": args.priority.strip() or "中",
                "amount": args.amount,
            }
            idem = args.idempotency_key.strip()
            if not idem:
                digest = hashlib.sha256(
                    json.dumps(ticket_args, sort_keys=True, ensure_ascii=False).encode("utf-8")
                ).hexdigest()[:16]
                idem = f"ticket:{tenant_id}:{digest}"

            summary_parts = [f"创建服务工单：{ticket_args['title']}", f"分类：{ticket_args['category']}", f"优先级：{ticket_args['priority']}"]
            if ticket_args["order_id"]:
                summary_parts.append(f"关联订单：{ticket_args['order_id']}")
            if ticket_args["amount"] is not None:
                summary_parts.append(f"金额：{ticket_args['amount']}")
            summary = "（".join([summary_parts[0], "，".join(summary_parts[1:]) + "）"])

            risk_level = (
                "high"
                if (ticket_args["amount"] is not None and ticket_args["amount"] > 0)
                or ticket_args["priority"].lower() in {"高", "紧急", "high", "urgent"}
                else "medium"
            )

            approval = approval_service.request_approval(
                tenant_id,
                tool_name=CREATE_TICKET_TOOL_NAME,
                arguments=ticket_args,
                summary=summary,
                requested_by=requested_by,
                idempotency_key=idem,
                agent_id=agent_id,
                risk_level=risk_level,
            )
            eid, _ = pool.add(
                "W",
                {
                    "approval_id": approval.id,
                    "tool_name": CREATE_TICKET_TOOL_NAME,
                    "status": approval.status,
                    "idempotency_key": approval.idempotency_key,
                    "summary": approval.summary,
                    "arguments": approval.arguments,
                },
                dedup_key=f"approval:{approval.id}",
            )
            return (
                f"[{eid}] 已创建待人工审批的服务工单请求（未直接写入业务表，需人工审批确认）。\n"
                f"- approval_id: {approval.id}\n"
                f"- idempotency_key: {approval.idempotency_key}\n"
                f"- status: {approval.status}\n"
                f"- summary: {approval.summary}\n"
                "请告知用户审批单号并等待管理员审批，勿重复提交。"
            )

        return make_create_ticket_tool(create_service_ticket)

    def _bound_list_documents(
        self,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        knowledge_base_ids: list[str] | None = None,
    ) -> StructuredTool:
        allowed_docs = set(document_ids or [])
        allowed_kbs = {str(kb) for kb in (knowledge_base_ids or [])}

        async def list_documents(keyword: str = "") -> str:
            try:
                records = self._resolve_catalog().list_documents(owner_id)
            except Exception:
                return "文档目录暂时不可用，无法列出文档。"
            term = keyword.strip().lower()
            matched = []
            for record in records:
                if getattr(record, "status", "ready") != "ready":
                    continue
                if allowed_docs and record.document_id not in allowed_docs:
                    continue
                kb_id = str(record.knowledge_base_id) if record.knowledge_base_id else ""
                if allowed_kbs and kb_id not in allowed_kbs:
                    continue
                if term:
                    haystack = f"{record.document_name} {record.knowledge_base_name or ''}".lower()
                    if term not in haystack:
                        continue
                matched.append(record)
            if not matched:
                if term:
                    return f"未找到名称或知识库包含“{keyword.strip()}”的可用文档。"
                return "当前范围内暂无已就绪的知识库文档。"
            lines = [f"当前范围内共有 {len(matched)} 份可用文档："]
            for record in matched[:50]:
                meta: list[str] = []
                if record.knowledge_base_name:
                    meta.append(f"知识库：{record.knowledge_base_name}")
                if record.page_count:
                    meta.append(f"{record.page_count} 页")
                if record.chunk_count:
                    meta.append(f"{record.chunk_count} 个分块")
                suffix = f"（{' · '.join(meta)}）" if meta else ""
                lines.append(f"- {record.document_name}{suffix}")
            if len(matched) > 50:
                lines.append(f"…另有 {len(matched) - 50} 份文档未展开。")
            return "\n".join(lines)

        return make_list_documents_tool(list_documents)

    def build(
        self,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        knowledge_base_ids: list[str] | None = None,
        *,
        include_search: bool = True,
        include_list_documents: bool = True,
        include_report: bool = True,
        tenant_context: Any | None = None,
        agent_profile: Any | None = None,
        evidence_pool: EvidencePool | None = None,
        data_query_tool: DataQueryTool | None = None,
        approval_service: ActionApprovalService | None = None,
        connector_service: TenantConnectorService | None = None,
        retrieved_doc_ids: set[str] | None = None,
    ) -> list[StructuredTool]:
        tokens = _resolve_profile_allowlist(agent_profile)
        if tokens is None:
            allow_search_knowledge = True
            allow_list_documents = True
            allow_read_context = True
            allow_business_query = True
            allow_create_ticket = True
            allow_write_report = True
            allow_connectors = True
            explicit_tokens: set[str] = set()
        else:
            allow_knowledge_group = bool(tokens & _RAG_GROUP_ALIASES)
            allow_search_knowledge = bool(tokens & _RAG_TOOL_ALIASES)
            allow_list_documents = allow_knowledge_group or (LIST_DOCUMENTS_TOOL_NAME in tokens)
            allow_read_context = allow_knowledge_group or (READ_CONTEXT_TOOL_NAME in tokens)
            allow_business_query = bool(tokens & _BIZ_QUERY_TOOL_ALIASES)
            allow_workflow_group = bool(tokens & _WORKFLOW_GROUP_ALIASES)
            allow_create_ticket = bool(tokens & _WORKFLOW_TOOL_ALIASES)
            allow_write_report = allow_workflow_group or ("write_report" in tokens)
            allow_connectors = bool(tokens & _CONNECTOR_TOOL_ALIASES)
            explicit_tokens = tokens

        pool = evidence_pool if evidence_pool is not None else EvidencePool()
        tools: list[StructuredTool] = []

        if include_search and allow_search_knowledge:
            if hasattr(self.search, "bound"):
                tools.append(self.search.bound(owner_id, document_ids, strategy, knowledge_base_ids))
            else:
                async def _search(query: str) -> list[Citation]:
                    return await self.search.search(query, owner_id, document_ids, strategy, knowledge_base_ids)

                tools.append(make_search_tool(_search))

        if include_list_documents and allow_list_documents:
            tools.append(self._bound_list_documents(owner_id, document_ids, knowledge_base_ids))

        if include_search and allow_read_context and (
            retrieved_doc_ids is not None
            or tenant_context is not None
            or agent_profile is not None
            or self._resolve_vector_store() is not None
        ):
            tools.append(
                self._bound_read_context(
                    owner_id,
                    document_ids,
                    knowledge_base_ids,
                    retrieved_doc_ids=retrieved_doc_ids,
                    evidence_pool=pool,
                )
            )

        if tenant_context is not None:
            tenant_id_str = str(getattr(tenant_context, "tenant_id", "") or "")
            raw_user_id = getattr(tenant_context, "user_id", None)
            user_id_str = str(raw_user_id) if raw_user_id is not None else str(owner_id)
            role_str = str(getattr(tenant_context, "role", "member") or "member")
            dept_codes = tuple(getattr(tenant_context, "department_codes", ()) or ())
            raw_profile_id = _profile_attr(agent_profile, "id", None)
            agent_id_str = str(raw_profile_id) if raw_profile_id is not None else None

            if tenant_id_str and data_query_tool is not None and allow_business_query:
                raw_biz_tool = data_query_tool.as_structured_tool(
                    tenant_id_str,
                    role_str,
                    dept_codes,
                    evidence_pool=pool,
                )
                tools.append(_wrap_compact_business_tool(raw_biz_tool))

            if tenant_id_str and approval_service is not None and allow_create_ticket:
                tools.append(
                    self._bound_create_ticket(
                        tenant_id_str,
                        requested_by=user_id_str,
                        approval_service=approval_service,
                        evidence_pool=pool,
                        agent_id=agent_id_str,
                    )
                )

            if tenant_id_str and connector_service is not None and (
                allow_connectors or any(tok.startswith("connector_") for tok in explicit_tokens)
            ):
                raw_allowed_conns = _profile_attr(agent_profile, "allowed_connector_ids", None)
                allowed_connector_ids = list(raw_allowed_conns) if raw_allowed_conns else None
                connector_tools = connector_service.build_tools(
                    tenant_id_str,
                    approval_service=approval_service,
                    evidence_pool=pool,
                    actor=user_id_str,
                    agent_id=agent_id_str,
                    allowed_connector_ids=allowed_connector_ids,
                )
                if allow_connectors:
                    tools.extend(connector_tools)
                else:
                    tools.extend(t for t in connector_tools if t.name.lower() in explicit_tokens)

        available = {tool.name: tool for tool in build_tools()}
        if settings.agent_api_allowlist.strip() and (
            tokens is None or allow_connectors or "call_api" in explicit_tokens
        ):
            tools.append(available["call_api"])
        if include_report and allow_write_report:
            tools.append(available["write_report"])
        if settings.agent_project_platform_url.strip() and (
            tokens is None or allow_connectors or "project_platform" in explicit_tokens
        ):
            tools.append(available["project_platform"])
        return tools

    @staticmethod
    def specs(tools: list[StructuredTool]) -> list[dict]:
        return [tool_spec(tool) for tool in tools]
