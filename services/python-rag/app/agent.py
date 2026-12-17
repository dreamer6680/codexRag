"""Agentic RAG: a LangGraph ReAct loop whose only variable is the plan.

Retrieval stays a fixed tool. The loop limits are enforced by graph edges, not
by the prompt: models demonstrably ignore "stop when you have enough" and keep
spending tokens. Prompt = soft guidance, graph routing = hard guarantee.
"""

import asyncio
import json
import time
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph

from .context import ContextBuilder
from .evidence import policy_from_settings
from .models import AgentStep, Citation, QueryResponse, TokenUsage, ToolInvocation
from .ollama import OllamaClient
from .retrieval import (
    CatalogUnavailableError,
    RetrievalReport,
    citation_key,
    format_retrieval_summary,
)
from .settings import settings
from .tools import SEARCH_TOOL, KnowledgeSearchTool

MAX_TOOL_RESULT_TRACE_CHARS = 4000

SYSTEM_PROMPT = """你是本地知识库问答助手。回答前先用 search_knowledge 检索资料，再依据资料作答。

规则：
1. 只依据工具返回的资料回答，不使用外部知识，不编造。
2. 资料足够回答时立即停止检索并直接给出答案，不为细节继续查。
3. 同一检索角度最多查两次。工具提示"没有新资料"时，换一个角度或直接作答。
4. 答案中的每项结论都标注证据编号，例如 [2]。
5. 资料不足以支撑答案时，直接说明知识库中没有找到相关内容。"""

FINAL_PROMPT = "检索阶段已结束。请只依据以上已获得的资料直接作答，不要再调用工具。"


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
    return str(name).strip() if name else SEARCH_TOOL["function"]["name"]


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


def _render(index: int, citation: Citation) -> str:
    location = [citation.document_name]
    if citation.page is not None:
        location.append(f"第 {citation.page} 页")
    if citation.section:
        location.append(citation.section)
    return f"[{index}] {' · '.join(location)}\n{' '.join(citation.excerpt.split())}"


class AgentState(TypedDict, total=False):
    question: str
    owner_id: UUID
    document_ids: list[str]
    knowledge_base_ids: list[str]
    strategy: str
    prompt_history: str
    model: str
    model_error: str | None
    messages: list[dict]
    evidence: dict
    order: list[Citation]
    steps: list[AgentStep]
    used: int
    empty_streak: int
    content: str
    answer: str
    queries: list[str]
    tool_calls: list[dict]
    last_usage: TokenUsage | None
    last_duration_ms: int
    note: str | None
    response: QueryResponse


class AgentRunner:
    def __init__(self, client: OllamaClient | None = None, tool: KnowledgeSearchTool | None = None) -> None:
        self.client = client or OllamaClient()
        self.tool = tool or KnowledgeSearchTool()

    async def run(
        self,
        question: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        prompt_history: str = "",
        knowledge_base_ids: list[str] | None = None,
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

        system = SYSTEM_PROMPT
        if prompt_history.strip():
            system += f"\n\n对话上下文（用于理解指代，不作为证据）：\n{prompt_history.strip()}"

        initial: AgentState = {
            "question": question,
            "owner_id": owner_id,
            "document_ids": document_ids or [],
            "knowledge_base_ids": knowledge_base_ids or [],
            "strategy": strategy or "",
            "prompt_history": prompt_history,
            "model": model,
            "model_error": model_error,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": question},
            ],
            "evidence": {},
            "order": [],
            "steps": [],
            "used": 0,
            "empty_streak": 0,
            "content": "",
            "answer": "",
            "queries": [],
            "tool_calls": [],
            "last_usage": None,
            "last_duration_ms": 0,
            "note": None,
        }
        result = await self._graph().ainvoke(initial)
        return result["response"]

    def _graph(self):
        graph = StateGraph(AgentState)

        async def call_model(state: AgentState) -> dict:
            allowed = state["used"] < settings.agent_max_tool_calls
            message = await self.client.chat_tools(
                state["model"], state["messages"], [SEARCH_TOOL] if allowed else []
            )
            content = (message.get("content") or "").strip()
            calls = (message.get("tool_calls") or [])[: max(0, settings.agent_max_tool_calls - state["used"])]
            queries = [_parse_query(call, state["question"]) for call in calls]
            return {
                **state,
                "content": content,
                "answer": content,
                "queries": queries,
                "tool_calls": calls,
                "last_usage": _parse_usage(message.get("usage")),
                "last_duration_ms": _parse_duration_ms(message.get("duration_ms")),
                "used": state["used"] + len(calls),
                "note": None,
            }

        async def run_tools(state: AgentState) -> dict:
            queries = state["queries"]

            async def _timed_search(query: str) -> tuple[Any, int, RetrievalReport | None]:
                started = time.perf_counter()
                report: RetrievalReport | None = None
                try:
                    outcome = await self.tool.search(
                        query,
                        state["owner_id"],
                        state["document_ids"] or None,
                        state["strategy"] or None,
                        state["knowledge_base_ids"] or None,
                    )
                    raw_report = getattr(self.tool, "last_report", None)
                    if isinstance(raw_report, RetrievalReport):
                        report = raw_report
                except BaseException as exc:
                    outcome = exc
                elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
                return outcome, elapsed_ms, report

            tools_started = time.perf_counter()
            timed_outcomes = await asyncio.gather(*(_timed_search(query) for query in queries))
            tools_ms = max(0, int((time.perf_counter() - tools_started) * 1000))

            # The catalog being down is an outage, not "no results". Never let the
            # model paper over it with an answer of its own.
            for outcome, _, _ in timed_outcomes:
                if isinstance(outcome, CatalogUnavailableError):
                    raise outcome

            evidence = dict(state["evidence"])
            order = list(state["order"])
            messages = list(state["messages"])
            tool_messages: list[dict] = []
            invocations: list[ToolInvocation] = []
            raw_calls = state.get("tool_calls") or []
            new = 0
            result_budget = settings.agent_tool_result_chars
            round_number = len(state["steps"]) + 1
            for index, (outcome, tool_duration_ms, report) in enumerate(timed_outcomes):
                raw_call = raw_calls[index] if index < len(raw_calls) else {}
                tool_name = _parse_tool_name(raw_call)
                call_id = f"call_{round_number}_{index}"
                invocation_id = str(raw_call.get("id") or call_id)
                tool_args = _parse_arguments(raw_call, queries[index])
                lines: list[str] = []
                found = 0
                is_error = isinstance(outcome, BaseException)
                if is_error:
                    lines.append("检索失败，请换一个检索角度重试。")
                else:
                    for citation in outcome:
                        key = citation_key(citation)
                        if key in evidence:
                            continue
                        evidence[key] = citation
                        order.append(citation)
                        found += 1
                        if result_budget > 0:
                            line = _render(len(order), citation)
                            lines.append(line[:result_budget])
                            result_budget -= len(line) + 1
                    if not found:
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
                tool_messages.append({
                    "role": "tool",
                    "tool_name": tool_name,
                    "tool_call_id": call_id,
                    "content": tool_content,
                })
                invocations.append(ToolInvocation(
                    id=invocation_id,
                    name=tool_name,
                    arguments=tool_args,
                    result=_truncate_trace(trace_result),
                    status="error" if is_error else "ok",
                    duration_ms=tool_duration_ms,
                    hits=found,
                ))

            messages.append({
                "role": "assistant",
                "content": state["content"],
                "tool_calls": [{
                    "function": {"name": invocations[index].name, "arguments": {"query": query}},
                    "id": f"call_{round_number}_{index}",
                } for index, query in enumerate(queries)],
            })
            messages.extend(tool_messages)

            empty_streak = 0 if new else state["empty_streak"] + 1
            steps = list(state["steps"])
            llm_ms = state.get("last_duration_ms") or 0
            llm_usage = state.get("last_usage")
            steps.append(AgentStep(
                round=round_number,
                kind="agent_round",
                title=f"第 {round_number} 轮思考与检索",
                model=str(state["model"]),
                duration_ms=llm_ms + tools_ms,
                thought=state["content"] or None,
                queries=queries,
                new_evidence=new,
                evidence_total=len(order),
                usage=llm_usage,
                tool_calls=invocations,
                note="no_new_evidence" if not new else None,
            ))
            if empty_streak >= settings.agent_stop_after_empty_searches:
                note = "no_new_evidence"
            elif state["used"] >= settings.agent_max_tool_calls:
                note = "budget_exhausted"
            else:
                note = None
            return {
                **state,
                "evidence": evidence,
                "order": order,
                "messages": messages,
                "steps": steps,
                "empty_streak": empty_streak,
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
            )
            return {**state, "response": response}

        def route_after_model(state: AgentState) -> str:
            return "run_tools" if state["queries"] else "finish"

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
    ) -> QueryResponse:
        trace = list(steps)
        if not order:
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
            message = await self.client.chat_tools(
                model, messages + [{"role": "user", "content": FINAL_PROMPT}], []
            )
            answer = (message.get("content") or "").strip()
            final_usage = _parse_usage(message.get("usage"))
            final_duration_ms = _parse_duration_ms(message.get("duration_ms"))

        trace.append(AgentStep(
            round=len(steps) + 1,
            kind="llm_answer",
            title="生成最终回答",
            model=str(model),
            duration_ms=final_duration_ms,
            usage=final_usage,
            evidence_total=len(order),
            note=note,
        ))
        if not answer:
            return QueryResponse(
                status="refused",
                answer="检索已完成，但模型没有给出可用的回答。",
                confidence="none",
                reason="empty_answer",
                mode="agent",
                trace=trace,
            )
        # Labels are assigned in collection order, so the numbers the model already
        # saw in tool results stay valid here.
        _, citations = ContextBuilder(max(1000, settings.context_max_chars // 2)).build(order)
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
