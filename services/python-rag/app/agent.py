"""Agentic RAG: a ReAct loop whose only variable is the plan.

Retrieval stays a fixed tool. The loop limits are enforced in code, not in the
prompt: models demonstrably ignore "stop when you have enough" and keep spending
tokens. Prompt = soft guidance, budget = hard guarantee.
"""

import asyncio
import json
from uuid import UUID

from .context import ContextBuilder
from .evidence import policy_from_settings
from .models import AgentStep, Citation, QueryResponse
from .ollama import OllamaClient
from .retrieval import CatalogUnavailableError, citation_key
from .settings import settings
from .tools import SEARCH_TOOL, KnowledgeSearchTool

SYSTEM_PROMPT = """你是本地知识库问答助手。回答前先用 search_knowledge 检索资料，再依据资料作答。

规则：
1. 只依据工具返回的资料回答，不使用外部知识，不编造。
2. 资料足够回答时立即停止检索并直接给出答案，不为细节继续查。
3. 同一检索角度最多查两次。工具提示“没有新资料”时，换一个角度或直接作答。
4. 答案中的每项结论都标注证据编号，例如 [2]。
5. 资料不足以支撑答案时，直接说明知识库中没有找到相关内容。"""

FINAL_PROMPT = "检索阶段已结束。请只依据以上已获得的资料直接作答，不要再调用工具。"


def _parse_query(call: dict, fallback: str) -> str:
    function = call.get("function") or {}
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {"query": arguments}
    query = (arguments or {}).get("query") if isinstance(arguments, dict) else None
    return " ".join(str(query or "").split())[:400] or fallback


def _render(index: int, citation: Citation) -> str:
    location = [citation.document_name]
    if citation.page is not None:
        location.append(f"第 {citation.page} 页")
    if citation.section:
        location.append(citation.section)
    return f"[{index}] {' · '.join(location)}\n{' '.join(citation.excerpt.split())}"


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
        messages: list[dict] = [
            {"role": "system", "content": system},
            {"role": "user", "content": question},
        ]
        evidence: dict[tuple, Citation] = {}
        order: list[Citation] = []
        steps: list[AgentStep] = []
        used = 0
        empty_streak = 0

        while True:
            allowed = used < settings.agent_max_tool_calls
            message = await self.client.chat_tools(model, messages, [SEARCH_TOOL] if allowed else [])
            content = (message.get("content") or "").strip()
            calls = (message.get("tool_calls") or [])[: max(0, settings.agent_max_tool_calls - used)]

            if not calls:
                return await self._finish(model, messages, order, steps, content, model_error, None)

            queries = [_parse_query(call, question) for call in calls]
            used += len(calls)
            outcomes = await asyncio.gather(
                *(self.tool.search(query, owner_id, document_ids, strategy) for query in queries),
                return_exceptions=True,
            )

            # The catalog being down is an outage, not "no results". Never let the
            # model paper over it with an answer of its own.
            for outcome in outcomes:
                if isinstance(outcome, CatalogUnavailableError):
                    raise outcome

            tool_messages: list[dict] = []
            new = 0
            result_budget = settings.agent_tool_result_chars
            for outcome in outcomes:
                lines: list[str] = []
                found = 0
                if isinstance(outcome, BaseException):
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
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_name": SEARCH_TOOL["function"]["name"],
                        "content": "\n\n".join(lines) + f"\n\n（累计证据 {len(order)} 条）",
                    }
                )

            messages.append(
                {
                    "role": "assistant",
                    "content": content,
                    "tool_calls": [{"function": {"name": SEARCH_TOOL["function"]["name"], "arguments": {"query": query}}} for query in queries],
                }
            )
            messages.extend(tool_messages)
            empty_streak = 0 if new else empty_streak + 1
            steps.append(
                AgentStep(
                    round=len(steps) + 1,
                    thought=content or None,
                    queries=queries,
                    new_evidence=new,
                    evidence_total=len(order),
                    note="no_new_evidence" if not new else None,
                )
            )
            if empty_streak >= settings.agent_stop_after_empty_searches:
                return await self._finish(model, messages, order, steps, "", model_error, "no_new_evidence")
            if used >= settings.agent_max_tool_calls:
                return await self._finish(model, messages, order, steps, "", model_error, "budget_exhausted")

    async def _finish(
        self,
        model: str,
        messages: list[dict],
        order: list[Citation],
        steps: list[AgentStep],
        answer: str,
        model_error: str | None,
        note: str | None,
    ) -> QueryResponse:
        trace = list(steps)
        if note:
            trace.append(AgentStep(round=len(steps) + 1, note=note))
        if not order:
            return QueryResponse(
                status="refused",
                answer="现有知识库中没有足以支持该问题的可靠证据，因此我不能确认答案。",
                confidence="none",
                reason="insufficient_evidence",
                mode="agent",
                trace=trace,
            )
        if not answer:
            message = await self.client.chat_tools(model, messages + [{"role": "user", "content": FINAL_PROMPT}], [])
            answer = (message.get("content") or "").strip()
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
