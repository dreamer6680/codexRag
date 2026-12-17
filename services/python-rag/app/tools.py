"""Agent-callable tools.

The model chooses *what* to ask; retrieval, HTTP calls and report rendering stay
fixed tools whose parameters are validated by LangChain `StructuredTool`s.
`SEARCH_TOOL` is the equivalent raw OpenAI-style spec kept for `OllamaClient`
and for tests that inject a fake model client.
"""

from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urljoin, urlparse
from uuid import UUID

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .evidence import policy_from_settings
from .models import Citation
from .reports import ReportKind, render_report
from .retrieval import MultiStrategyRetriever, RetrievalReport
from .settings import settings

SEARCH_TOOL_NAME = "search_knowledge"
SEARCH_TOOL_DESCRIPTION = (
    "在用户的知识库中检索资料。一次只查一件事，复杂的比较或多跳问题请拆成多次调用。"
    "返回带编号的证据片段，编号可直接用于回答中的引用。"
)


class SearchKnowledgeArgs(BaseModel):
    query: str = Field(
        description="检索查询。写资料中可能出现的实体名和关键词，而不是整段用户问题。"
    )


class CallApiArgs(BaseModel):
    method: str = Field(default="GET", description="HTTP 方法：GET / POST / PUT / PATCH / DELETE")
    url: str = Field(description="完整 URL，域名必须在 AGENT_API_ALLOWLIST 中")
    body: dict[str, Any] | None = Field(default=None, description="JSON 请求体")
    headers: dict[str, str] | None = Field(default=None, description="额外请求头")


class WriteReportArgs(BaseModel):
    kind: str = Field(description="daily（日报）或 weekly（周报）")
    date: str = Field(default="", description="日报日期，例如 2026-11-20")
    week: str = Field(default="", description="周报周次，例如 2026-W47")
    done: list[str] = Field(default_factory=list, description="已完成事项")
    progress: str = Field(default="", description="进展与数据（日报）")
    planned: list[str] = Field(default_factory=list, description="明日计划（日报）")
    highlights: str = Field(default="", description="关键结果与数据（周报）")
    next_week: list[str] = Field(default_factory=list, description="下周计划（周报）")
    blockers: list[str] = Field(default_factory=list, description="风险与阻塞")
    support: str = Field(default="", description="需要的支持（周报）")
    notes: str = Field(default="", description="备注（日报）")


class PlatformArgs(BaseModel):
    path: str = Field(description="项目平台接口路径，例如 /api/tasks")
    method: str = Field(default="GET", description="HTTP 方法")
    body: dict[str, Any] | None = Field(default=None, description="JSON 请求体")


def tool_spec(tool: StructuredTool) -> dict:
    """Convert a LangChain tool into the raw spec used by `chat_tools`.

    `StructuredTool.args` is only the properties mapping; Ollama needs the full
    JSON schema with `type: object` and `properties`.
    """
    schema = tool.args_schema
    parameters = (
        schema.model_json_schema()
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
        "parameters": SearchKnowledgeArgs.model_json_schema(),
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
    try:
        async with httpx.AsyncClient(timeout=settings.agent_api_timeout_seconds) as client:
            response = await client.request(method, args.url, json=args.body, headers=args.headers or {})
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
    url = urljoin(base + "/", args.path.lstrip("/"))
    headers = {}
    if settings.agent_project_platform_token:
        headers["Authorization"] = f"Bearer {settings.agent_project_platform_token}"
    try:
        async with httpx.AsyncClient(timeout=settings.agent_api_timeout_seconds) as client:
            response = await client.request(args.method.upper(), url, json=args.body, headers=headers)
        return f"HTTP {response.status_code}\n{response.text[:4000]}"
    except httpx.HTTPError as exc:
        return f"项目平台请求失败：{type(exc).__name__}: {exc}"


def build_tools() -> list[StructuredTool]:
    """Build the tool set shared by the RAG agent and the report workflow."""
    return [
        StructuredTool.from_function(
            coroutine=call_api,
            name="call_api",
            description="调用允许列表中的 HTTP 接口。url 必须是完整地址且域名已在 AGENT_API_ALLOWLIST 中。",
            args_schema=CallApiArgs,
        ),
        StructuredTool.from_function(
            coroutine=write_report,
            name="write_report",
            description="把整理好的字段按固定格式渲染成日报或周报 Markdown。",
            args_schema=WriteReportArgs,
        ),
        StructuredTool.from_function(
            coroutine=project_platform,
            name="project_platform",
            description="调用已配置的项目平台接口，传入相对于平台根路径的 path。",
            args_schema=PlatformArgs,
        ),
    ]


class KnowledgeSearchTool:
    def __init__(self, retriever: MultiStrategyRetriever | None = None) -> None:
        self.retriever = retriever or MultiStrategyRetriever()
        self.last_report: RetrievalReport | None = None

    async def search(
        self,
        query: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        knowledge_base_ids: list[str] | None = None,
    ) -> list[Citation]:
        candidates = await self.retriever.retrieve(
            query, owner_id, document_ids, strategy, knowledge_base_ids
        )
        report = getattr(self.retriever, "last_report", None)
        self.last_report = report if isinstance(report, RetrievalReport) else None
        # Screening against the sub-query instead of the full question is what keeps
        # comparison answers above threshold; the full question dilutes every part.
        return policy_from_settings().filter(candidates, question=query).citations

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

    def __init__(self, search: KnowledgeSearchTool | None = None) -> None:
        self.search = search or KnowledgeSearchTool()

    def build(
        self,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        knowledge_base_ids: list[str] | None = None,
    ) -> list[StructuredTool]:
        tools = [self.search.bound(owner_id, document_ids, strategy, knowledge_base_ids)]
        available = {tool.name: tool for tool in build_tools()}
        if settings.agent_api_allowlist.strip():
            tools.append(available["call_api"])
        tools.append(available["write_report"])
        if settings.agent_project_platform_url.strip():
            tools.append(available["project_platform"])
        return tools

    @staticmethod
    def specs(tools: list[StructuredTool]) -> list[dict]:
        return [tool_spec(tool) for tool in tools]
