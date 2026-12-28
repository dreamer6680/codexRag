"""General-purpose ReAct Agent with RAG as an on-demand tool.

The model chooses whether to answer directly, search the local knowledge base,
inspect uploaded documents, render structured reports, or call allowlisted APIs.
Loop limits and anti-hallucination gates for knowledge-base queries are enforced
by graph edges and finish checks rather than prompt wording alone.
"""

import asyncio
import inspect
import json
import re
import time
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from .context import ContextBuilder, clean_excerpt, has_near_duplicate_in_doc
from .evidence import policy_from_settings
from .models import AgentStep, Citation, QueryResponse, TokenUsage, ToolInvocation
from .ollama import OllamaClient
from .platform.evidence_pool import EvidencePool
from .retrieval import (
    CatalogUnavailableError,
    RetrievalReport,
    citation_key,
    format_retrieval_summary,
)
from .settings import settings
from .stream_events import emit_stream_event, get_stream_callback
from .tools import (
    SEARCH_TOOL,
    SEARCH_TOOL_NAME,
    KnowledgeSearchTool,
    ToolRegistry,
    _profile_attr,
)

MAX_TOOL_RESULT_TRACE_CHARS = 4000
MAX_RENDER_EXCERPT_CHARS = 650
OLD_TOOL_MESSAGE_MAX_CHARS = 500
DUPLICATE_QUERY_NOTE = "该查询已执行过，请直接基于已有证据汇总作答。"

SYSTEM_PROMPT = """你是通用 AI 助手，按需调用工具。
- 闲聊/常识/写作/编程：直接回答，不调 search_knowledge。
- 查文档/制度/SOP：调 search_knowledge，严格依证据作答并标 [编号]，不编造。
- 复合/多条件问题（如同时问时效、赔付、VIP系数、券额度）：第1轮必须一次性并行调用 2–4 个不同关键词的 search_knowledge/query_business_data，严禁一轮只查一个词！
- 证据充分时立即给出简洁结构化结论并标 [1]/[D1]，不再重复调工具。问文档清单调 list_documents。"""

EMPTY_KB_SYSTEM_PROMPT = """通用 AI 助手。当前无可用知识库文档：通用问题直接答；问本地文档时提醒先上传或选择知识库。"""

EMPTY_KB_PLATFORM_SYSTEM_PROMPT = """通用 AI 助手。当前无知识库文档，但已连接业务台账：
- 查商品/价格/库存/订单/客户/物流/售后/促销/评价/工单：必须调 query_business_data 获取真实数据作答并标 [D*]，勿说无证据。
- 通用问题直接答；仅问本地文档原文时提醒上传。"""

PLATFORM_GROUNDING_RULES = """证据与安全规则：
- 查具体业务记录（订单号/SKU价格/库存/客户明细/物流单/促销列表）调 query_business_data，保留 [D*]，不猜脱敏字段。
- 查通用规则/政策/标准/SOP（报损时效/赔付比例/VIP上浮系数/无门槛券额度/审批红线等）全部调 search_knowledge，不要误调 query_business_data；相邻上下文可调 read_context；保留 [编号]，不编造。
- 复合/多条件问题第1轮必须按每个子条件一次性并行发出 2–4 个不同关键词的 search_knowledge（跨源问题可同时并行调 query_business_data）；证据充分即刻给出完整简洁结论并标 [1]/[D1]，不再重复查。
- 建工单/写入类动作调 create_service_ticket 提交审批并说明 [W*] 单号，不声称已直接修改。"""

_REPORT_HINTS = ("日报", "周报", "报告", "汇报", "weekly", "daily", "report")

FINAL_PROMPT = (
    "检索结束。只依据以上证据直接给出简洁、完整、无废话的结构化结论"
    "（逐项列明关键数字/时效/比例/条件并标 [编号]），不要重复题目或客套，不再调工具。"
)
FINAL_GENERAL_PROMPT = "工具调用结束。只依据以上结果直接给出简洁结论，不要客套或冗余铺垫，不再调工具。"


class _DuplicateQueryHit:
    """Sentinel returned when a search query was already executed in this turn."""


_DUPLICATE_QUERY_SENTINEL = _DuplicateQueryHit()


def _raw_arguments(call: dict) -> dict[str, Any]:
    function = call.get("function") or {}
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {"query": arguments}
    return dict(arguments) if isinstance(arguments, dict) else {}


def _parse_query(call: dict, fallback: str) -> str:
    query = _raw_arguments(call).get("query")
    return " ".join(str(query or "").split())[:400] or fallback


def _parse_arguments(call: dict, query: str) -> dict[str, Any]:
    parsed = _raw_arguments(call)
    parsed["query"] = query
    return parsed


def _parse_tool_name(call: dict) -> str:
    function = call.get("function") or {}
    name = function.get("name")
    return str(name).strip() if name else SEARCH_TOOL_NAME


def _parse_usage(raw: Any) -> TokenUsage | None:
    if isinstance(raw, TokenUsage):
        return raw
    if isinstance(raw, dict):
        try:
            return TokenUsage.model_validate(raw)
        except Exception:
            return None
    return None


def _parse_duration_ms(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return 0
    return max(0, int(raw))


def _truncate_trace(text: str, limit: int = MAX_TOOL_RESULT_TRACE_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _normalize_query(query: str) -> str:
    return " ".join(query.strip().lower().split())


_ENUM_SEGMENT_SPLIT_RE = re.compile(r"[，,；;。？！?!\n]+")
_ENUM_LEAD_FILLER_RE = re.compile(
    r"^(?:请问|请说明|请列出|帮我查一下|帮我查|查一下|查询|说明一下|说明|列出|包括|涵盖|涉及|关于|针对|对于|如果|若|当|假如|假设)+"
)
_ENUM_TAIL_FILLER_RE = re.compile(
    r"(?:(?:等|这(?:几|两|三|四|五|六|\d+)?(?:项|个|种|条|类|方面|维度)?|以上|上述)(?:的)?"
    r"(?:完整|具体|详细|相关|全部)?(?:处理标准|标准|规定|要求|流程|政策|规则|条款|内容|差异|要点|说明|方案|条件)?"
    r"(?:分别)?(?:是|有|为)(?:什么|哪些|多少|如何|怎样).*|"
    r"(?:分别)?(?:是|有|为)(?:什么|哪些|多少|如何|怎样).*|"
    r"(?:分别)?(?:怎么算|如何处理|怎么处理).*|"
    r"(?:分别|等)+)$"
)
_TOPIC_PIVOT_RE = re.compile(r"(?:发现|出现|导致|遇到|发生|并且|且|但是|但)")
_FROM_TO_ENUM_RE = re.compile(r"^(.*?)从([^、]+、.+?到.+)$")
_QUESTION_FILLER_RE = re.compile(
    r"(?:请问|帮我查一下|帮我查|查一下|查询|告诉我|说明一下|完整处理标准|处理标准|具体规定|"
    r"是什么|有哪些|是多少|是几天|有几天|什么时候|何时|如何|怎么|怎样|为什么|是否|能否|可否|"
    r"可以吗|需要哪些|怎么算|开始计算|计算|分别|的|了|吗|呢|吧|啊|从|在|对|于|把|被|与|和|及|或)"
)
_RECORD_ID_RE = re.compile(r"\b[A-Za-z]{1,4}[-]?\d{3,}\b")
_BUSINESS_DATA_HINTS = ("订单", "库存", "售价", "价格", "物流单", "运单", "客户明细", "手机号", "sku")
_WORKFLOW_ACTION_HINTS = ("工单", "创建", "新建", "提交审批", "发起审批", "报备")


def _extract_distinctive_tokens(text: str) -> set[str]:
    cleaned = _QUESTION_FILLER_RE.sub(" ", text)
    tokens: set[str] = set()
    for match in re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]{1,}", cleaned):
        tokens.add(match.lower())
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        if len(run) == 2:
            tokens.add(run)
        else:
            for idx in range(len(run) - 1):
                tokens.add(run[idx : idx + 2])
    return tokens


def _condense_topic_prefix(raw_prefix: str) -> str:
    cleaned = _ENUM_LEAD_FILLER_RE.sub("", " ".join(raw_prefix.split())).strip(" ：:，,；;。的之中")
    if not cleaned:
        return ""
    if len(cleaned) <= 18:
        return cleaned
    head = _TOPIC_PIVOT_RE.split(cleaned, maxsplit=1)[0].strip(" ：:，,；;。的时后中")
    if 4 <= len(head) <= 20:
        return head
    return cleaned[:18].rstrip(" 的时后中")


def _clean_clause_text(clause: str) -> str:
    text = _ENUM_LEAD_FILLER_RE.sub("", clause.strip(" \"'“”‘’()（）[]【】"))
    text = _ENUM_TAIL_FILLER_RE.sub("", text).strip(" \"'“”‘’()（）[]【】的等")
    return " ".join(text.split())


def _extract_multiclause_clauses(question: str) -> tuple[str, list[str]]:
    """Parse a Chinese enumerated multi-clause question into `(topic_prefix, clauses)`."""
    q = " ".join(str(question or "").split())
    if not q or "、" not in q:
        return "", []

    segments = [seg.strip() for seg in _ENUM_SEGMENT_SPLIT_RE.split(q) if seg.strip()]
    best_idx = -1
    best_score = -1
    for idx, seg in enumerate(segments):
        sep_count = seg.count("、")
        if sep_count == 0:
            continue
        has_from_to = bool(_FROM_TO_ENUM_RE.match(seg))
        has_join_hint = sep_count >= 1 and ("以及" in seg or "分别" in q)
        if sep_count >= 2 or has_from_to or has_join_hint:
            score = sep_count * 2 + (1 if has_from_to else 0)
            if score > best_score:
                best_score = score
                best_idx = idx
    if best_idx < 0:
        return "", []

    enum_seg = segments[best_idx]
    raw_prefix = " ".join(segments[:best_idx]).strip()

    has_from_to = False
    work = enum_seg
    from_match = _FROM_TO_ENUM_RE.match(enum_seg)
    if from_match:
        has_from_to = True
        inline_prefix = from_match.group(1).strip()
        if inline_prefix:
            raw_prefix = f"{raw_prefix} {inline_prefix}".strip() if raw_prefix else inline_prefix
        work = from_match.group(2).strip()
    elif work.startswith("从"):
        has_from_to = True
        work = work[1:].strip()

    work = _ENUM_TAIL_FILLER_RE.sub("", work).strip()
    raw_parts = [part.strip() for part in work.split("、") if part.strip()]
    if len(raw_parts) < 2:
        return "", []

    # Strip leading discourse filler from the first clause and pull out an inline topic
    # if no leading context segment preceded the enumeration (e.g. "医疗器械的A、B、C").
    first = _ENUM_LEAD_FILLER_RE.sub("", raw_parts[0]).strip()
    if not raw_prefix:
        for splitter in ("在", "的"):
            if splitter in first:
                head, tail = first.rsplit(splitter, 1)
                head = _ENUM_LEAD_FILLER_RE.sub("", head).strip()
                tail = tail.strip()
                if len(head) >= 2 and len(tail) >= 2:
                    raw_prefix = head
                    first = tail
                    break
    raw_parts[0] = first

    # Expand the trailing segment on `到` (when paired with `从`) or `以及`/`和`/`与`.
    expanded: list[str] = list(raw_parts[:-1])
    last = raw_parts[-1]
    if has_from_to and "到" in last:
        left, right = last.split("到", 1)
        if len(_clean_clause_text(left)) >= 2 and len(_clean_clause_text(right)) >= 2:
            expanded.extend([left, right])
        else:
            expanded.append(last)
    elif "以及" in last:
        left, right = last.split("以及", 1)
        if len(_clean_clause_text(left)) >= 2 and len(_clean_clause_text(right)) >= 2:
            expanded.extend([left, right])
        else:
            expanded.append(last)
    elif any(conj in last for conj in ("和", "与")):
        split_done = False
        for conj in ("和", "与"):
            if conj in last:
                left, right = last.split(conj, 1)
                cl, cr = _clean_clause_text(left), _clean_clause_text(right)
                min_side = 2 if (len(raw_parts) == 2 and "分别" in q) else 3
                if len(cl) >= min_side and len(cr) >= min_side:
                    expanded.extend([left, right])
                    split_done = True
                    break
        if not split_done:
            expanded.append(last)
    else:
        expanded.append(last)

    clauses: list[str] = []
    seen_clauses: set[str] = set()
    for part in expanded:
        cleaned = _clean_clause_text(part)
        norm = _normalize_query(cleaned)
        if len(cleaned) >= 2 and norm not in seen_clauses:
            seen_clauses.add(norm)
            clauses.append(cleaned)

    if len(clauses) < 3:
        return "", []
    return _condense_topic_prefix(raw_prefix), clauses


def _is_multiclause_question(question: str) -> bool:
    _, clauses = _extract_multiclause_clauses(question)
    return len(clauses) >= 3


def _clause_overlap_ratio(clause: str, query_norm: str) -> float:
    norm_c = _normalize_query(clause)
    if not norm_c or not query_norm:
        return 0.0
    if norm_c in query_norm:
        return 1.0
    tokens = _extract_distinctive_tokens(clause)
    if not tokens:
        return 0.0
    hits = sum(1 for tok in tokens if tok in query_norm)
    return hits / len(tokens)


def _extract_multiclause_subqueries(
    question: str,
    existing_queries: list[str],
    *,
    max_extra: int = 3,
) -> list[str]:
    """Extract focused sub-queries for uncovered clauses of a multi-clause question."""
    if max_extra <= 0:
        return []
    topic, clauses = _extract_multiclause_clauses(question)
    if len(clauses) < 3:
        return []

    norm_existing = [_normalize_query(q) for q in existing_queries if str(q or "").strip()]
    # Only treat an existing query as covering a clause when it is focused on at most
    # one clause; a single omnibus query mentioning multiple clauses still needs
    # dedicated per-clause retrieval to avoid missing hops.
    focused_existing: list[str] = []
    for eq in norm_existing:
        matched_count = sum(1 for clause in clauses if _clause_overlap_ratio(clause, eq) >= 0.75)
        if matched_count <= 1:
            focused_existing.append(eq)

    candidates: list[tuple[float, int, str]] = []
    seen_queries = set(norm_existing)
    for idx, clause in enumerate(clauses):
        if any(_clause_overlap_ratio(clause, eq) >= 0.75 for eq in focused_existing):
            continue
        if topic and len(clause) < 12 and _normalize_query(clause) not in _normalize_query(topic):
            sub_query = f"{topic} {clause}"
        else:
            sub_query = clause
        norm_sub = _normalize_query(sub_query)
        if not norm_sub or norm_sub in seen_queries:
            continue
        seen_queries.add(norm_sub)
        max_overlap = max((_clause_overlap_ratio(clause, eq) for eq in norm_existing), default=0.0)
        candidates.append((max_overlap, idx, sub_query))

    if len(candidates) > max_extra:
        # Prioritize the least-covered clauses while preserving original order among ties.
        picked = sorted(candidates, key=lambda item: (item[0], item[1]))[:max_extra]
        picked.sort(key=lambda item: item[1])
        return [item[2] for item in picked]
    return [item[2] for item in candidates]


def _needs_other_tool_followup(question: str, active_tool_names: set[str]) -> bool:
    lowered = question.lower()
    if "query_business_data" in active_tool_names:
        if any(hint in lowered for hint in _BUSINESS_DATA_HINTS) or _RECORD_ID_RE.search(question):
            return True
    if "create_service_ticket" in active_tool_names:
        if any(hint in lowered for hint in _WORKFLOW_ACTION_HINTS):
            return True
    if "write_report" in active_tool_names:
        if any(hint in lowered for hint in _REPORT_HINTS):
            return True
    return False


def _question_evidence_coverage(question: str, citations: list[Citation]) -> float:
    q_tokens = _extract_distinctive_tokens(question)
    if not q_tokens:
        return 0.0
    haystack = " ".join(
        f"{c.document_name} {c.section or ''} {c.excerpt}"
        for c in citations[:2]
    ).lower()
    if not haystack.strip():
        return 0.0
    hits = sum(1 for tok in q_tokens if tok in haystack)
    return hits / len(q_tokens)


def _should_converge_early(
    question: str,
    *,
    round_number: int,
    order: list[Citation],
    new_evidence: int,
    had_search_success: bool,
    had_non_search_ok: bool,
    executed_search_count_in_round: int,
    used_multiclause_fanout: bool,
    active_tool_names: set[str] | None = None,
) -> bool:
    """Return True when Round 1 retrieval already collected high-confidence evidence."""
    if (
        round_number != 1
        or not had_search_success
        or had_non_search_ok
        or new_evidence < 1
        or not order
    ):
        return False
    if _needs_other_tool_followup(question, active_tool_names or set()):
        return False

    max_conf = max(c.confidence for c in order)
    distinct_docs = len({c.document_id for c in order})

    # Case B: Multi-clause parallel retrieval (LLM or deterministic fan-out) collected
    # broad, high-confidence evidence across multiple documents or sections.
    if executed_search_count_in_round >= 3 and len(order) >= 4 and max_conf >= 0.65:
        if distinct_docs >= 2:
            return True
        distinct_sections = len({(c.document_id, c.section or c.page) for c in order})
        if used_multiclause_fanout and max_conf >= 0.68 and distinct_sections >= 3:
            return True

    # Case A: Concrete single-clause factual question whose top retrieved chunks
    # already cover the question's distinctive tokens with high confidence.
    if (
        not _is_multiclause_question(question)
        and len(question.strip()) >= 12
        and len(order) >= 2
        and max_conf >= 0.68
    ):
        coverage = _question_evidence_coverage(question, order)
        if coverage >= 0.45 or (len(order) >= 3 and max_conf >= 0.80 and coverage >= 0.30):
            return True

    return False


def _render(index: int, citation: Citation, *, max_excerpt_chars: int = MAX_RENDER_EXCERPT_CHARS) -> str:
    meta: list[str] = []
    if citation.section:
        meta.append(citation.section)
    if citation.page is not None:
        meta.append(f"P{citation.page}")
    header = f"{citation.document_name} ({'/'.join(meta)})" if meta else citation.document_name
    body = clean_excerpt(citation.excerpt)
    if max_excerpt_chars > 1 and len(body) > max_excerpt_chars:
        body = body[: max_excerpt_chars - 1] + "…"
    return f"[{index}] {header}: {body}"


def _compact_old_tool_content(content: str, limit: int = OLD_TOOL_MESSAGE_MAX_CHARS) -> str:
    if len(content) <= limit:
        return content
    raw_blocks = [b.strip() for b in content.split("\n\n") if b.strip()]
    blocks = [b for b in raw_blocks if not (b.startswith("（累计证据") and b.endswith("）"))]
    if not blocks:
        return content[: max(0, limit - 1)] + "…"
    if len(blocks) == 1 and "\n" in blocks[0]:
        lines = [ln.strip() for ln in blocks[0].splitlines() if ln.strip()]
        if len(lines) > 1:
            per_line = max(60, (limit - len(lines)) // len(lines))
            compacted_lines = [
                ln if len(ln) <= per_line else ln[: per_line - 1] + "…"
                for ln in lines
            ]
            joined = "\n".join(compacted_lines)
            return joined if len(joined) <= limit else joined[: max(0, limit - 1)] + "…"
    per_block = max(72, (limit - 2 * len(blocks)) // len(blocks))
    compacted_blocks = [
        b if len(b) <= per_block else b[: per_block - 1] + "…"
        for b in blocks
    ]
    joined = "\n\n".join(compacted_blocks)
    return joined if len(joined) <= limit else joined[: max(0, limit - 1)] + "…"


def _compact_messages_for_llm(
    messages: list[dict],
    *,
    max_old_tool_chars: int = OLD_TOOL_MESSAGE_MAX_CHARS,
) -> list[dict]:
    """Keep the most recent tool-call round intact while compacting earlier tool outputs."""
    tool_assistant_indices = [
        idx
        for idx, msg in enumerate(messages)
        if msg.get("role") == "assistant" and msg.get("tool_calls")
    ]
    if len(tool_assistant_indices) < 2:
        return messages
    cutoff = tool_assistant_indices[-1]
    compacted: list[dict] = []
    for idx, msg in enumerate(messages):
        if idx < cutoff and msg.get("role") == "tool":
            content = str(msg.get("content") or "")
            if len(content) > max_old_tool_chars:
                compacted.append({**msg, "content": _compact_old_tool_content(content, max_old_tool_chars)})
                continue
        compacted.append(msg)
    return compacted


def _combine_thought(reasoning: str | None, text: str | None) -> str | None:
    parts = [part.strip() for part in (reasoning or "", text or "") if part and part.strip()]
    if not parts:
        return None
    if len(parts) == 2 and parts[0] == parts[1]:
        return parts[0]
    return "\n\n".join(parts)


def _supports_kwarg(fn: Any, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


class AgentState(TypedDict, total=False):
    question: str
    owner_id: UUID
    document_ids: list[str]
    knowledge_base_ids: list[str]
    strategy: str
    prompt_history: str
    thinking: bool | None
    model: str
    model_error: str | None
    messages: list[dict]
    tool_specs: list[dict]
    evidence: dict
    order: list[Citation]
    steps: list[AgentStep]
    used: int
    max_tool_calls: int
    empty_streak: int
    searched_knowledge: bool
    streamed_final: bool
    content: str
    answer: str
    queries: list[str]
    executed_search_queries: list[str]
    tool_calls: list[dict]
    last_thinking: str
    last_usage: TokenUsage | None
    last_duration_ms: int
    note: str | None
    response: QueryResponse


class AgentRunner:
    def __init__(
        self,
        client: OllamaClient | None = None,
        tool: KnowledgeSearchTool | None = None,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.client = client or OllamaClient()
        if registry is not None:
            self.registry = registry
            self.tool = tool or registry.search
        else:
            self.tool = tool or KnowledgeSearchTool()
            self.registry = ToolRegistry(search=self.tool)

    def _has_ready_documents(
        self,
        owner_id: UUID,
        document_ids: list[str] | None,
        knowledge_base_ids: list[str] | None,
    ) -> bool | None:
        catalog = getattr(getattr(self.tool, "retriever", None), "catalog", None)
        if catalog is None or not hasattr(catalog, "ready_document_scopes"):
            return None
        try:
            scopes = catalog.ready_document_scopes(owner_id, document_ids, knowledge_base_ids)
            return bool(scopes)
        except Exception:
            return None

    async def _invoke_llm(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict],
        *,
        thinking: bool | None = None,
        on_delta=None,
        on_thinking=None,
        on_promote_thinking=None,
    ) -> dict:
        callback = get_stream_callback()
        if callback is not None and hasattr(self.client, "chat_tools_stream"):
            fn = self.client.chat_tools_stream
            kwargs: dict[str, Any] = {}
            if on_delta is not None and _supports_kwarg(fn, "on_delta"):
                kwargs["on_delta"] = on_delta
            if on_thinking is not None and _supports_kwarg(fn, "on_thinking"):
                kwargs["on_thinking"] = on_thinking
            if on_promote_thinking is not None and _supports_kwarg(fn, "on_promote_thinking"):
                kwargs["on_promote_thinking"] = on_promote_thinking
            if thinking is not None and _supports_kwarg(fn, "thinking"):
                kwargs["thinking"] = thinking
            return await fn(model, messages, tools, **kwargs)
        fn = self.client.chat_tools
        kwargs = {}
        if thinking is not None and _supports_kwarg(fn, "thinking"):
            kwargs["thinking"] = thinking
        return await fn(model, messages, tools, **kwargs)

    async def run(
        self,
        question: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        prompt_history: str = "",
        knowledge_base_ids: list[str] | None = None,
        *,
        thinking: bool | None = None,
        tenant_context: Any | None = None,
        agent_profile: Any | None = None,
        data_query_tool: Any | None = None,
        approval_service: Any | None = None,
        connector_service: Any | None = None,
        memory_service: Any | None = None,
    ) -> QueryResponse:
        model, model_error = await self.client.choose_chat_model()
        if not model:
            return QueryResponse(
                status="unavailable",
                answer="本地模型当前不可用。",
                confidence="none",
                reason=model_error or "ollama_unavailable",
                mode="agent",
            )

        effective_kb_ids = knowledge_base_ids
        profile_kb_ids = _profile_attr(agent_profile, "allowed_kb_ids", None)
        if profile_kb_ids:
            allowed_kb_set = {str(kb) for kb in profile_kb_ids}
            if effective_kb_ids:
                effective_kb_ids = [kb for kb in effective_kb_ids if str(kb) in allowed_kb_set]
            else:
                effective_kb_ids = list(profile_kb_ids)

        has_documents = self._has_ready_documents(owner_id, document_ids, effective_kb_ids)
        include_search = has_documents is not False
        include_report = (
            True
            if agent_profile is not None
            else any(hint in question.lower() for hint in _REPORT_HINTS)
        )

        evidence_pool = EvidencePool()
        retrieved_doc_ids: set[str] = set()
        bound_tools = self.registry.build(
            owner_id,
            document_ids,
            strategy,
            effective_kb_ids,
            include_search=include_search,
            include_report=include_report,
            tenant_context=tenant_context,
            agent_profile=agent_profile,
            evidence_pool=evidence_pool,
            data_query_tool=data_query_tool,
            approval_service=approval_service,
            connector_service=connector_service,
            retrieved_doc_ids=retrieved_doc_ids,
        )
        tools_by_name = {tool.name: tool for tool in bound_tools}
        tool_specs = ToolRegistry.specs(bound_tools)

        # Keep the system message static so local runners (Ollama/MLX) can reuse
        # the KV prefix cache across turns instead of re-prefilling tool schemas.
        has_data_query_tool = "query_business_data" in tools_by_name
        if has_documents is False:
            base_system = (
                EMPTY_KB_PLATFORM_SYSTEM_PROMPT if has_data_query_tool else EMPTY_KB_SYSTEM_PROMPT
            )
        else:
            base_system = SYSTEM_PROMPT
        custom_prompt = str(_profile_attr(agent_profile, "system_prompt", "") or "").strip()
        has_platform_services = any(
            svc is not None
            for svc in (tenant_context, data_query_tool, approval_service, connector_service)
        )
        if custom_prompt:
            system = f"{custom_prompt}\n\n{PLATFORM_GROUNDING_RULES}"
        elif has_platform_services:
            system = f"{base_system}\n\n{PLATFORM_GROUNDING_RULES}"
        else:
            system = base_system

        memory_context = ""
        if memory_service is not None and tenant_context is not None:
            raw_tenant_id = str(getattr(tenant_context, "tenant_id", "") or "")
            raw_user_id = getattr(tenant_context, "user_id", None)
            user_id_str = str(raw_user_id) if raw_user_id is not None else str(owner_id)
            if raw_tenant_id:
                memory_context = (
                    memory_service.format_prompt_context(raw_tenant_id, user_id_str) or ""
                ).strip()

        user_parts: list[str] = []
        if memory_context:
            user_parts.append(f"记忆上下文：\n{memory_context}")
        if prompt_history.strip():
            user_parts.append(f"对话上下文：\n{prompt_history.strip()}")
        if user_parts:
            user_parts.append(f"当前问题：{question}")
            user_content = "\n\n".join(user_parts)
        else:
            user_content = question

        profile_max_calls = _profile_attr(agent_profile, "max_tool_calls", None)
        if isinstance(profile_max_calls, int) and not isinstance(profile_max_calls, bool) and profile_max_calls >= 1:
            max_tool_calls = profile_max_calls
        else:
            max_tool_calls = settings.agent_max_tool_calls

        initial: AgentState = {
            "question": question,
            "owner_id": owner_id,
            "document_ids": document_ids or [],
            "knowledge_base_ids": effective_kb_ids or [],
            "strategy": strategy or "",
            "prompt_history": prompt_history,
            "thinking": thinking,
            "model": model,
            "model_error": model_error,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "tool_specs": tool_specs,
            "evidence": {},
            "order": [],
            "steps": [],
            "used": 0,
            "max_tool_calls": max_tool_calls,
            "empty_streak": 0,
            "searched_knowledge": False,
            "streamed_final": False,
            "content": "",
            "answer": "",
            "queries": [],
            "executed_search_queries": [],
            "tool_calls": [],
            "last_thinking": "",
            "last_usage": None,
            "last_duration_ms": 0,
            "note": None,
        }
        result = await self._graph(
            tools_by_name,
            evidence_pool=evidence_pool,
            retrieved_doc_ids=retrieved_doc_ids,
        ).ainvoke(initial)
        return result["response"]

    def _graph(
        self,
        tools_by_name: dict[str, Any] | None = None,
        *,
        evidence_pool: EvidencePool | None = None,
        retrieved_doc_ids: set[str] | None = None,
    ):
        graph = StateGraph(AgentState)
        active_tools = tools_by_name or {}
        pool = evidence_pool if evidence_pool is not None else EvidencePool()
        doc_allowlist = retrieved_doc_ids if retrieved_doc_ids is not None else set()

        async def call_model(state: AgentState) -> dict:
            budget = state.get("max_tool_calls", settings.agent_max_tool_calls)
            allowed = state["used"] < budget
            round_num = len(state["steps"]) + 1
            await emit_stream_event({
                "type": "status",
                "stage": "thinking",
                "message": "正在思考…" if round_num == 1 else f"第 {round_num} 轮思考中…",
            })
            specs = state.get("tool_specs")
            if specs is None:
                specs = [SEARCH_TOOL]
            emitted_any = False
            emitted_thinking = False

            async def _on_delta(delta: str) -> None:
                nonlocal emitted_any
                emitted_any = True
                await emit_stream_event({"type": "delta", "delta": delta})

            async def _on_thinking(delta: str) -> None:
                nonlocal emitted_thinking
                if not emitted_thinking:
                    emitted_thinking = True
                    await emit_stream_event({
                        "type": "status",
                        "stage": "thinking",
                        "message": "深度思考中…" if round_num == 1 else f"第 {round_num} 轮深度思考中…",
                    })
                await emit_stream_event({
                    "type": "thinking_delta",
                    "round": round_num,
                    "delta": delta,
                })

            async def _on_promote_thinking(promoted: str) -> None:
                nonlocal emitted_any, emitted_thinking
                emitted_any = False
                emitted_thinking = True
                await emit_stream_event({"type": "clear_delta"})
                await emit_stream_event({
                    "type": "thinking_delta",
                    "round": round_num,
                    "delta": promoted,
                })

            effective_thinking = True if state.get("thinking") is True else False
            prompt_messages = (
                _compact_messages_for_llm(state["messages"])
                if round_num >= 2
                else state["messages"]
            )
            message = await self._invoke_llm(
                state["model"],
                prompt_messages,
                specs if allowed else [],
                thinking=effective_thinking,
                on_delta=_on_delta,
                on_thinking=_on_thinking,
                on_promote_thinking=_on_promote_thinking,
            )
            content = (message.get("content") or "").strip()
            thinking_text = (message.get("thinking") or "").strip()
            calls = (message.get("tool_calls") or [])[: max(0, budget - state["used"])]
            if calls and emitted_any:
                await emit_stream_event({"type": "clear_delta"})
            queries = [
                _parse_query(call, state["question"])
                for call in calls
                if _parse_tool_name(call) == SEARCH_TOOL_NAME
            ]
            return {
                **state,
                "content": content,
                "answer": "" if calls else content,
                "streamed_final": bool(not calls and emitted_any and content),
                "queries": queries,
                "tool_calls": calls,
                "last_thinking": thinking_text,
                "last_usage": _parse_usage(message.get("usage")),
                "last_duration_ms": _parse_duration_ms(message.get("duration_ms")),
                "used": state["used"] + len(calls),
                "note": None,
            }

        async def run_tools(state: AgentState) -> dict:
            raw_calls = state.get("tool_calls") or []
            search_queries = list(state.get("queries") or [])
            round_number = len(state["steps"]) + 1
            budget = state.get("max_tool_calls", settings.agent_max_tool_calls)
            tool_names = [_parse_tool_name(call) for call in raw_calls]

            prior_queries = set(state.get("executed_search_queries") or [])
            batch_seen_queries: set[str] = set()
            dup_search_indices: set[int] = set()
            search_call_count = 0
            for idx, call in enumerate(raw_calls):
                if _parse_tool_name(call) == SEARCH_TOOL_NAME:
                    search_call_count += 1
                    norm_q = _normalize_query(_parse_query(call, state["question"]))
                    if norm_q in prior_queries or norm_q in batch_seen_queries:
                        dup_search_indices.add(idx)
                    else:
                        batch_seen_queries.add(norm_q)

            # On Round 1, if the model emitted only a single search_knowledge call for an
            # enumerated multi-clause question, fan out the uncovered clauses in parallel
            # inside the same asyncio.gather without spending extra LLM rounds.
            fanout_queries: list[str] = []
            if (
                round_number == 1
                and len(raw_calls) == 1
                and _parse_tool_name(raw_calls[0]) == SEARCH_TOOL_NAME
                and 0 not in dup_search_indices
            ):
                remaining_budget = max(0, budget - state["used"])
                if remaining_budget >= 2:
                    primary_query = _parse_query(raw_calls[0], state["question"])
                    candidates = _extract_multiclause_subqueries(
                        state["question"],
                        [primary_query],
                        max_extra=min(4, remaining_budget),
                    )
                    deduped_fanout: list[str] = []
                    local_seen = set(batch_seen_queries)
                    for fq in candidates:
                        norm_fq = _normalize_query(fq)
                        if norm_fq and norm_fq not in prior_queries and norm_fq not in local_seen:
                            local_seen.add(norm_fq)
                            deduped_fanout.append(fq)
                    if len(deduped_fanout) >= 2:
                        fanout_queries = deduped_fanout
                        batch_seen_queries = local_seen

            effective_search_queries = search_queries + fanout_queries
            if SEARCH_TOOL_NAME in tool_names:
                preview = "；".join(effective_search_queries[:3])
                status_message = f"正在检索：{preview}" if preview else "正在检索知识库…"
                stage = "retrieving"
            else:
                unique_names = list(dict.fromkeys(tool_names))
                status_message = f"正在调用工具：{'、'.join(unique_names)}" if unique_names else "正在执行工具…"
                stage = "tooling"
            await emit_stream_event({
                "type": "status",
                "stage": stage,
                "message": status_message,
            })

            async def _run_single_search(
                query: str, *, allow_last_report: bool
            ) -> tuple[Any, int, RetrievalReport | None]:
                started = time.perf_counter()
                report: RetrievalReport | None = None
                try:
                    if hasattr(self.tool, "search_with_report"):
                        outcome, raw_report = await self.tool.search_with_report(
                            query,
                            state["owner_id"],
                            state["document_ids"] or None,
                            state["strategy"] or None,
                            state["knowledge_base_ids"] or None,
                        )
                        if isinstance(raw_report, RetrievalReport):
                            report = raw_report
                    else:
                        outcome = await self.tool.search(
                            query,
                            state["owner_id"],
                            state["document_ids"] or None,
                            state["strategy"] or None,
                            state["knowledge_base_ids"] or None,
                        )
                        if allow_last_report:
                            raw_report = getattr(self.tool, "last_report", None)
                            if isinstance(raw_report, RetrievalReport):
                                report = raw_report
                except BaseException as exc:
                    outcome = exc
                elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
                return outcome, elapsed_ms, report

            async def _execute_call(index: int, call: dict) -> tuple[str, dict[str, Any], Any, int, RetrievalReport | None]:
                tool_name = _parse_tool_name(call)
                call_id = f"call_{round_number}_{index}"
                invocation_id = str(call.get("id") or call_id)
                started = time.perf_counter()
                report: RetrievalReport | None = None
                if tool_name == SEARCH_TOOL_NAME:
                    query = _parse_query(call, state["question"])
                    tool_args = _parse_arguments(call, query)
                    await emit_stream_event({
                        "type": "tool_start",
                        "round": round_number,
                        "id": invocation_id,
                        "name": tool_name,
                        "arguments": dict(tool_args),
                    })
                    if index in dup_search_indices:
                        return tool_name, tool_args, _DUPLICATE_QUERY_SENTINEL, 0, None
                    outcome, elapsed_ms, report = await _run_single_search(
                        query,
                        allow_last_report=(len(raw_calls) == 1 and not fanout_queries),
                    )
                    return tool_name, tool_args, outcome, elapsed_ms, report

                tool_args = _raw_arguments(call)
                await emit_stream_event({
                    "type": "tool_start",
                    "round": round_number,
                    "id": invocation_id,
                    "name": tool_name,
                    "arguments": dict(tool_args),
                })
                bound_tool = active_tools.get(tool_name)
                if bound_tool is None:
                    outcome = ValueError(f"未知工具：{tool_name}")
                else:
                    try:
                        outcome = await bound_tool.ainvoke(tool_args)
                    except BaseException as exc:
                        outcome = exc
                elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
                return tool_name, tool_args, outcome, elapsed_ms, report

            tools_started = time.perf_counter()
            primary_coros = [_execute_call(index, call) for index, call in enumerate(raw_calls)]
            fanout_coros = [_run_single_search(fq, allow_last_report=False) for fq in fanout_queries]
            gathered = await asyncio.gather(*primary_coros, *fanout_coros)
            timed_outcomes = gathered[: len(raw_calls)]
            fanout_outcomes = gathered[len(raw_calls) :]
            tools_ms = max(0, int((time.perf_counter() - tools_started) * 1000))

            # The catalog being down is an outage, not "no results". Never let the
            # model paper over it with an answer of its own.
            for _, _, outcome, _, _ in timed_outcomes:
                if isinstance(outcome, CatalogUnavailableError):
                    raise outcome
            for outcome, _, _ in fanout_outcomes:
                if isinstance(outcome, CatalogUnavailableError):
                    raise outcome

            evidence = dict(state["evidence"])
            order = list(state["order"])
            selected_by_doc: dict[tuple[str, int], list[tuple[int | None, str | None, str]]] = {}
            for existing_cit in order:
                norm_existing = clean_excerpt(existing_cit.excerpt)
                if norm_existing:
                    selected_by_doc.setdefault(
                        (existing_cit.document_id, existing_cit.version), []
                    ).append((existing_cit.page, existing_cit.section, norm_existing))
            executed_search_queries = list(state.get("executed_search_queries") or [])
            messages = list(state["messages"])
            tool_messages: list[dict] = []
            invocations: list[ToolInvocation] = []
            assistant_tool_calls: list[dict] = []
            new = 0
            had_search = False
            had_search_success = False
            had_non_search_ok = False
            executed_search_count_in_round = 0
            active_search_calls = max(1, search_call_count - len(dup_search_indices))
            total_parallel_searches = active_search_calls + len(fanout_queries)
            if total_parallel_searches == 1:
                round_search_budget = settings.agent_tool_result_chars
            elif fanout_queries:
                round_search_budget = min(
                    settings.agent_tool_result_chars * total_parallel_searches,
                    int(settings.agent_tool_result_chars * 2.4),
                )
            else:
                round_search_budget = min(
                    settings.agent_tool_result_chars * active_search_calls,
                    int(settings.agent_tool_result_chars * 2.2),
                )
            remaining_active_searches = active_search_calls
            for index, (tool_name, tool_args, outcome, tool_duration_ms, report) in enumerate(timed_outcomes):
                raw_call = raw_calls[index] if index < len(raw_calls) else {}
                call_id = f"call_{round_number}_{index}"
                invocation_id = str(raw_call.get("id") or call_id)
                is_error = isinstance(outcome, BaseException)
                if tool_name == SEARCH_TOOL_NAME:
                    had_search = True
                    lines: list[str] = []
                    found = 0
                    if outcome is _DUPLICATE_QUERY_SENTINEL:
                        had_search_success = True
                        tool_content = DUPLICATE_QUERY_NOTE
                    else:
                        use_fanout_merge = bool(fanout_queries and index == 0)
                        if use_fanout_merge:
                            call_budget = round_search_budget
                            remaining_active_searches = max(1, remaining_active_searches - 1)
                            chunk_cap = min(
                                MAX_RENDER_EXCERPT_CHARS,
                                max(360, round_search_budget // max(4, total_parallel_searches * 2)),
                            )
                            tool_args["fanout_queries"] = list(fanout_queries)
                            tool_duration_ms = max(
                                tool_duration_ms,
                                *(f_ms for _, f_ms, _ in fanout_outcomes),
                            )
                            batch_entries = [(str(tool_args.get("query") or ""), outcome)] + [
                                (fq, f_outcome)
                                for fq, (f_outcome, _, _) in zip(fanout_queries, fanout_outcomes)
                            ]
                            citation_lists: list[list[Citation]] = []
                            any_ok = False
                            for bq, bout in batch_entries:
                                if isinstance(bout, BaseException):
                                    continue
                                any_ok = True
                                executed_search_count_in_round += 1
                                norm_bq = _normalize_query(bq)
                                if norm_bq and norm_bq not in prior_queries:
                                    prior_queries.add(norm_bq)
                                    executed_search_queries.append(norm_bq)
                                citation_lists.append(list(bout))
                            is_error = not any_ok
                            if any_ok:
                                # Interleave rank-by-rank across all parallel sub-queries so every
                                # clause gets its top evidence before any single query uses the budget.
                                merged_citations: list[Citation] = []
                                max_len = max((len(lst) for lst in citation_lists), default=0)
                                for rank in range(max_len):
                                    for lst in citation_lists:
                                        if rank < len(lst):
                                            merged_citations.append(lst[rank])
                                outcome_iter: Any = merged_citations
                            else:
                                outcome_iter = ()
                        else:
                            call_budget = max(0, round_search_budget // max(1, remaining_active_searches))
                            remaining_active_searches = max(1, remaining_active_searches - 1)
                            chunk_cap = (
                                MAX_RENDER_EXCERPT_CHARS
                                if active_search_calls <= 2
                                else min(MAX_RENDER_EXCERPT_CHARS, max(320, call_budget // 2))
                            )
                            if not is_error:
                                executed_search_count_in_round += 1
                                norm_q = _normalize_query(str(tool_args.get("query") or ""))
                                if norm_q and norm_q not in prior_queries:
                                    prior_queries.add(norm_q)
                                    executed_search_queries.append(norm_q)
                            outcome_iter = outcome

                        if is_error:
                            lines.append("检索失败，请换一个检索角度重试。")
                        else:
                            had_search_success = True
                            budget_exhausted = False
                            for citation in outcome_iter:
                                key = citation_key(citation)
                                if key in evidence:
                                    continue
                                norm_excerpt = clean_excerpt(citation.excerpt)
                                if not norm_excerpt or has_near_duplicate_in_doc(
                                    citation, norm_excerpt, selected_by_doc
                                ):
                                    continue
                                if call_budget <= 0:
                                    budget_exhausted = True
                                    break
                                line = _render(len(order) + 1, citation, max_excerpt_chars=chunk_cap)
                                rendered = line if len(line) <= call_budget else line[:call_budget]
                                if not rendered:
                                    budget_exhausted = True
                                    break
                                evidence[key] = citation
                                order.append(citation)
                                selected_by_doc.setdefault(
                                    (citation.document_id, citation.version), []
                                ).append((citation.page, citation.section, norm_excerpt))
                                doc_allowlist.add(citation.document_id)
                                pool.add("S", citation, dedup_key=str(key))
                                found += 1
                                lines.append(rendered)
                                consumed = len(rendered) + 2
                                call_budget -= consumed
                                round_search_budget = max(0, round_search_budget - consumed)
                            if not found:
                                if budget_exhausted:
                                    lines.append("本次检索已达到结果长度上限，请基于已有证据作答。")
                                else:
                                    lines.append("本次检索没有新资料，请换一个角度或直接作答。")
                        new += found
                        tool_content = "\n\n".join(lines) + f"\n\n（累计证据 {len(order)} 条）"
                    trace_result = tool_content
                    if report is not None and not is_error:
                        tool_args["retrieval"] = {
                            "strategy": report.strategy,
                            "channels": dict(report.channels),
                            "fused_candidates": report.fused_candidates,
                            "rerank_strategy": report.rerank_strategy,
                            "rerank_model": report.rerank_model,
                        }
                        summary = format_retrieval_summary(report)
                        if summary:
                            trace_result = f"{summary}\n\n{tool_content}"
                    hits = found
                    call_args_for_msg = {"query": tool_args.get("query", state["question"])}
                else:
                    if is_error:
                        tool_content = f"工具调用失败：{outcome}"
                        hits = 0
                    else:
                        had_non_search_ok = True
                        raw_text = outcome if isinstance(outcome, str) else json.dumps(outcome, ensure_ascii=False)
                        tool_content = _truncate_trace(raw_text, max(500, settings.agent_tool_result_chars))
                        hits = 1
                    trace_result = tool_content
                    call_args_for_msg = dict(tool_args)

                tool_messages.append({
                    "role": "tool",
                    "tool_name": tool_name,
                    "tool_call_id": call_id,
                    "content": tool_content,
                })
                invocation = ToolInvocation(
                    id=invocation_id,
                    name=tool_name,
                    arguments=tool_args,
                    result=_truncate_trace(trace_result),
                    status="error" if is_error else "ok",
                    duration_ms=tool_duration_ms,
                    hits=hits,
                )
                invocations.append(invocation)
                await emit_stream_event({
                    "type": "tool_end",
                    "round": round_number,
                    "invocation": invocation.model_dump(),
                })
                assistant_tool_calls.append({
                    "function": {"name": tool_name, "arguments": call_args_for_msg},
                    "id": call_id,
                })

            messages.append({
                "role": "assistant",
                "content": state["content"],
                "tool_calls": assistant_tool_calls,
            })
            messages.extend(tool_messages)

            if had_search_success:
                searched_knowledge = True
            else:
                searched_knowledge = bool(state.get("searched_knowledge"))
            if had_search_success:
                empty_streak = 0 if new else state["empty_streak"] + 1
            else:
                empty_streak = state["empty_streak"]
            used_after = state["used"] + len(fanout_queries)
            steps = list(state["steps"])
            llm_ms = state.get("last_duration_ms") or 0
            llm_usage = state.get("last_usage")
            step = AgentStep(
                round=round_number,
                kind="agent_round",
                title=f"第 {round_number} 轮思考与检索" if had_search else f"第 {round_number} 轮思考与工具调用",
                model=str(state["model"]),
                duration_ms=llm_ms + tools_ms,
                thought=_combine_thought(state.get("last_thinking"), state["content"]),
                queries=effective_search_queries,
                new_evidence=new,
                evidence_total=len(order),
                usage=llm_usage,
                tool_calls=invocations,
                note="no_new_evidence" if (had_search_success and not new) else None,
            )
            steps.append(step)
            await emit_stream_event({"type": "step", "step": step.model_dump()})
            if (
                had_search_success
                and not had_non_search_ok
                and empty_streak >= settings.agent_stop_after_empty_searches
            ):
                note = "no_new_evidence"
            elif used_after >= budget:
                note = "budget_exhausted"
            elif _should_converge_early(
                state["question"],
                round_number=round_number,
                order=order,
                new_evidence=new,
                had_search_success=had_search_success,
                had_non_search_ok=had_non_search_ok,
                executed_search_count_in_round=executed_search_count_in_round,
                used_multiclause_fanout=bool(fanout_queries),
                active_tool_names=set(active_tools.keys()),
            ):
                note = "sufficient_evidence"
            else:
                note = None
            return {
                **state,
                "evidence": evidence,
                "order": order,
                "used": used_after,
                "executed_search_queries": executed_search_queries,
                "messages": messages,
                "steps": steps,
                "empty_streak": empty_streak,
                "searched_knowledge": searched_knowledge,
                "streamed_final": False,
                "last_thinking": "",
                "last_usage": None,
                "last_duration_ms": 0,
                "answer": "" if note else state["answer"],
                "note": note,
            }

        async def finish(state: AgentState) -> dict:
            response = await self._finish(
                state["model"],
                state["messages"],
                state["order"],
                state["steps"],
                state["answer"],
                state["model_error"],
                state["note"],
                state.get("last_usage"),
                state.get("last_duration_ms") or 0,
                searched_knowledge=bool(state.get("searched_knowledge")),
                has_platform_evidence=any(pool.count(p) > 0 for p in ("D", "T", "W")),
                streamed_final=bool(state.get("streamed_final")),
                last_thinking=state.get("last_thinking") or "",
                thinking=state.get("thinking"),
            )
            return {**state, "response": response}

        def route_after_model(state: AgentState) -> str:
            return "run_tools" if state.get("tool_calls") else "finish"

        def route_after_tools(state: AgentState) -> str:
            return "finish" if state["note"] else "call_model"

        graph.add_node("call_model", call_model)
        graph.add_node("run_tools", run_tools)
        graph.add_node("finish", finish)
        graph.add_edge(START, "call_model")
        graph.add_conditional_edges("call_model", route_after_model, {"run_tools": "run_tools", "finish": "finish"})
        graph.add_conditional_edges("run_tools", route_after_tools, {"call_model": "call_model", "finish": "finish"})
        graph.add_edge("finish", END)
        return graph.compile()

    async def _finish(
        self,
        model: str,
        messages: list[dict],
        order: list[Citation],
        steps: list[AgentStep],
        answer: str,
        model_error: str | None,
        note: str | None,
        last_usage: TokenUsage | None = None,
        last_duration_ms: int = 0,
        *,
        searched_knowledge: bool = False,
        has_platform_evidence: bool = False,
        streamed_final: bool = False,
        last_thinking: str = "",
        thinking: bool | None = None,
    ) -> QueryResponse:
        trace = list(steps)
        callback = get_stream_callback()
        final_thinking = last_thinking.strip()

        # Knowledge-base lookup was explicitly invoked, yet yielded zero valid evidence:
        # strictly refuse instead of fabricating local knowledge-base facts.
        if searched_knowledge and not order and not has_platform_evidence:
            if streamed_final and callback is not None:
                await emit_stream_event({"type": "clear_delta"})
            if note:
                trace.append(AgentStep(
                    round=len(steps) + 1,
                    kind="status",
                    title="停止检索",
                    model=str(model),
                    evidence_total=0,
                    note=note,
                ))
            elif last_usage is not None:
                trace.append(AgentStep(
                    round=len(steps) + 1,
                    kind="llm_answer",
                    title="生成最终回答",
                    model=str(model),
                    duration_ms=last_duration_ms,
                    thought=final_thinking or None,
                    usage=last_usage,
                    evidence_total=0,
                ))
            return QueryResponse(
                status="refused",
                answer="现有知识库中没有足以支持该问题的可靠证据，因此我不能确认答案。",
                confidence="none",
                reason="insufficient_evidence",
                mode="agent",
                trace=trace,
            )

        final_usage = last_usage
        final_duration_ms = last_duration_ms
        if not answer:
            final_round = len(steps) + 1
            await emit_stream_event({
                "type": "status",
                "stage": "generating",
                "message": (
                    f"已收集 {len(order)} 条证据，正在生成回答…"
                    if order
                    else "正在整理回答…"
                ),
            })
            closing_prompt = FINAL_PROMPT if order else FINAL_GENERAL_PROMPT
            async def _on_final_promote(promoted: str) -> None:
                await emit_stream_event({"type": "clear_delta"})
                await emit_stream_event({
                    "type": "thinking_delta",
                    "round": final_round,
                    "delta": promoted,
                })

            effective_thinking = True if thinking is True else False
            compacted_history = _compact_messages_for_llm(messages)
            message = await self._invoke_llm(
                model,
                compacted_history + [{"role": "user", "content": closing_prompt}],
                [],
                thinking=effective_thinking,
                on_delta=lambda delta: emit_stream_event({"type": "delta", "delta": delta}),
                on_thinking=lambda delta: emit_stream_event({
                    "type": "thinking_delta",
                    "round": final_round,
                    "delta": delta,
                }),
                on_promote_thinking=_on_final_promote,
            )
            answer = (message.get("content") or "").strip()
            final_thinking = (message.get("thinking") or "").strip() or final_thinking
            final_usage = _parse_usage(message.get("usage"))
            final_duration_ms = _parse_duration_ms(message.get("duration_ms"))
        elif callback is not None and not streamed_final:
            await emit_stream_event({"type": "delta", "delta": answer})

        trace.append(AgentStep(
            round=len(steps) + 1,
            kind="llm_answer",
            title="生成最终回答",
            model=str(model),
            duration_ms=final_duration_ms,
            thought=final_thinking or None,
            usage=final_usage,
            evidence_total=len(order),
            note=note,
        ))
        if not answer:
            return QueryResponse(
                status="refused",
                answer="处理已完成，但模型没有给出可用的回答。",
                confidence="none",
                reason="empty_answer",
                mode="agent",
                trace=trace,
            )

        if not order:
            return QueryResponse(
                status="answered",
                answer=answer,
                citations=[],
                confidence="none",
                model=model,
                reason=model_error,
                mode="agent",
                trace=trace,
            )

        # Labels are assigned in collection order, so the numbers the model already
        # saw in tool results stay valid here.
        evidence_budget = max(
            settings.context_max_chars // 2,
            sum(len(" ".join(c.excerpt.split())) + 16 for c in order),
        )
        _, citations = ContextBuilder(evidence_budget).build(order)
        if not citations:
            return QueryResponse(
                status="refused",
                answer="现有知识库中没有足以支持该问题的可靠证据，因此我不能确认答案。",
                confidence="none",
                reason="empty_context",
                mode="agent",
                trace=trace,
            )
        return QueryResponse(
            status="answered",
            answer=answer,
            citations=citations,
            confidence=policy_from_settings().confidence_for(citations),
            model=model,
            reason=model_error,
            mode="agent",
            trace=trace,
        )
