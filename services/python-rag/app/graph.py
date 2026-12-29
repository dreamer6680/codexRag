"""Evidence-first LangGraph pipeline. Retrieval is intentionally injectable for tests."""
import inspect
import logging
import time
from typing import Any, TypedDict
from uuid import UUID
from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph
from .agent import AgentRunner
from .chat_context import is_chitchat_utterance
from .models import AgentStep, Citation, QueryResponse, TokenUsage, ToolInvocation
from .ollama import OllamaClient
from .context import ContextBuilder
from .evidence import policy_from_settings
from .retrieval import (
    CatalogUnavailableError,
    MultiStrategyRetriever,
    RetrievalReport,
    format_retrieval_summary,
)
from .settings import settings
from .stream_events import (
    StreamEventCallback,
    emit_stream_event,
    get_stream_callback,
    reset_stream_callback,
    set_stream_callback,
)

MAX_TRACE_RESULT_CHARS = 4000

logger = logging.getLogger(__name__)

ANSWER_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "你是严格的本地知识库助手。只能根据给定证据回答；不能补充外部知识；每项结论都要标记 [编号]。"),
    ("human", "{history}{question}\n\n证据：\n{evidence}"),
])

CHITCHAT_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "你是友好的本地知识库与企业业务助手。用户当前发送的是日常问候或礼貌寒暄，"
        "请用一两句简洁自然的中文礼貌回应，并询问有什么可以帮忙；不要编造任何业务规则、数据或引用编号。",
    ),
    ("human", "{history}{question}"),
])


def _format_retrieve_result(citations: list[Citation], reason: str | None) -> str:
    if not citations:
        return f"未命中满足证据门控的资料（{reason or 'insufficient_evidence'}）"
    blocks: list[str] = []
    for index, citation in enumerate(citations, start=1):
        location = [citation.document_name]
        if citation.page is not None:
            location.append(f"第 {citation.page} 页")
        if citation.section:
            location.append(citation.section)
        location.append(f"置信度 {citation.confidence:.2f}")
        snippet = " ".join(citation.excerpt.split())
        blocks.append(f"[{index}] {' · '.join(location)}\n{snippet}")
    rendered = "\n\n".join(blocks)
    if len(rendered) > MAX_TRACE_RESULT_CHARS:
        return rendered[: MAX_TRACE_RESULT_CHARS - 1] + "…"
    return rendered


class RAGState(TypedDict, total=False):
    question: str
    owner_id: UUID
    document_ids: list[str]
    knowledge_base_ids: list[str]
    citations: list[Citation]
    answer: str
    status: str
    reason: str
    model: str
    strategy: str
    confidence: str
    retrieval_query: str
    prompt_history: str
    trace: list[AgentStep]


async def retrieve(state: RAGState) -> RAGState:
    # Low-confidence/OCR-uncertain chunks are filtered by the store before evidence gating.
    query = state.get("retrieval_query") or state["question"]
    selected = state.get("strategy") or settings.retrieval_strategy
    doc_ids = list(state.get("document_ids") or [])
    kb_ids = list(state.get("knowledge_base_ids") or [])
    arguments = {
        "query": query,
        "strategy": selected,
        "document_ids": doc_ids,
        "knowledge_base_ids": kb_ids,
    }
    await emit_stream_event({"type": "status", "stage": "retrieving", "message": "正在检索知识库并核验证据…"})
    await emit_stream_event({
        "type": "tool_start",
        "round": 1,
        "id": "rag_retrieve_1",
        "name": f"rag_retrieve ({selected})",
        "arguments": {"query": query, "strategy": selected},
    })
    started = time.perf_counter()
    try:
        retriever = MultiStrategyRetriever()
        candidates = await retriever.retrieve(
            query,
            state["owner_id"],
            state.get("document_ids"),
            state.get("strategy"),
            state.get("knowledge_base_ids"),
        )
        raw_report = getattr(retriever, "last_report", None)
        report = raw_report if isinstance(raw_report, RetrievalReport) else None
        decision = policy_from_settings().filter(candidates, question=state["question"])
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        result_text = _format_retrieve_result(decision.citations, decision.reason)
        if report is not None:
            arguments["channels"] = dict(report.channels)
            arguments["rerank_strategy"] = report.rerank_strategy
            arguments["rerank_model"] = report.rerank_model
            summary = format_retrieval_summary(report)
            if summary:
                result_text = f"{summary}\n\n{result_text}"
                if len(result_text) > MAX_TRACE_RESULT_CHARS:
                    result_text = result_text[: MAX_TRACE_RESULT_CHARS - 1] + "…"
        invocation = ToolInvocation(
            id="rag_retrieve_1",
            name=f"rag_retrieve ({selected})",
            arguments=arguments,
            result=result_text,
            status="ok",
            duration_ms=elapsed_ms,
            hits=len(decision.citations),
        )
        step = AgentStep(
            round=1,
            kind="rag_retrieve",
            title="知识库检索与证据过滤",
            duration_ms=elapsed_ms,
            queries=[query],
            new_evidence=len(decision.citations),
            evidence_total=len(decision.citations),
            tool_calls=[invocation],
            note=decision.reason,
        )
        await emit_stream_event({
            "type": "tool_end",
            "round": 1,
            "id": invocation.id,
            "name": invocation.name,
            "invocation": invocation.model_dump(),
        })
        await emit_stream_event({"type": "step", "step": step.model_dump()})
        return {
            "citations": decision.citations,
            "confidence": decision.confidence,
            "reason": decision.reason,
            "trace": [step],
        }
    except CatalogUnavailableError:
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        invocation = ToolInvocation(
            id="rag_retrieve_1",
            name=f"rag_retrieve ({selected})",
            arguments=arguments,
            result="文档目录当前不可用。",
            status="error",
            duration_ms=elapsed_ms,
            hits=0,
        )
        step = AgentStep(
            round=1,
            kind="rag_retrieve",
            title="知识库检索与证据过滤",
            duration_ms=elapsed_ms,
            queries=[query],
            new_evidence=0,
            evidence_total=0,
            tool_calls=[invocation],
            note="catalog_unavailable",
        )
        await emit_stream_event({
            "type": "tool_end",
            "round": 1,
            "id": invocation.id,
            "name": invocation.name,
            "invocation": invocation.model_dump(),
        })
        await emit_stream_event({"type": "step", "step": step.model_dump()})
        return {
            "status": "unavailable",
            "answer": "文档目录当前不可用。",
            "citations": [],
            "confidence": "none",
            "reason": "catalog_unavailable",
            "trace": [step],
        }
    except Exception:
        # An unavailable vector database must never cause fabricated output.
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        invocation = ToolInvocation(
            id="rag_retrieve_1",
            name=f"rag_retrieve ({selected})",
            arguments=arguments,
            result="检索服务当前不可用。",
            status="error",
            duration_ms=elapsed_ms,
            hits=0,
        )
        step = AgentStep(
            round=1,
            kind="rag_retrieve",
            title="知识库检索与证据过滤",
            duration_ms=elapsed_ms,
            queries=[query],
            new_evidence=0,
            evidence_total=0,
            tool_calls=[invocation],
            note="retrieval_unavailable",
        )
        await emit_stream_event({
            "type": "tool_end",
            "round": 1,
            "id": invocation.id,
            "name": invocation.name,
            "invocation": invocation.model_dump(),
        })
        await emit_stream_event({"type": "step", "step": step.model_dump()})
        return {
            "status": "unavailable",
            "answer": "检索服务当前不可用。",
            "citations": [],
            "confidence": "none",
            "reason": "retrieval_unavailable",
            "trace": [step],
        }


def evidence_gate(state: RAGState) -> str:
    if state.get("status") == "unavailable":
        return "service_unavailable"
    return "generate_answer" if state.get("citations") else "refuse_answer"


async def unavailable(state: RAGState) -> RAGState:
    return state


async def refuse(state: RAGState) -> RAGState:
    return {
        "status": "refused",
        "answer": "现有知识库中没有足以支持该问题的可靠证据，因此我不能确认答案。",
        "citations": [],
        "confidence": "none",
        "reason": state.get("reason") or "insufficient_evidence",
    }


async def answer(state: RAGState) -> RAGState:
    # Reserve half of the configured prompt budget for ranked evidence. The
    # remaining space is shared by recent conversation, summary and output.
    existing_trace = list(state.get("trace") or [])
    evidence, citations = ContextBuilder(max(1000, settings.context_max_chars // 2)).build(state["citations"])
    if not citations:
        return await refuse({**state, "citations": [], "reason": "empty_context"})
    client = OllamaClient()
    model, error = await client.choose_chat_model()
    if not model:
        step = AgentStep(
            round=len(existing_trace) + 1,
            kind="status",
            title="本地模型不可用",
            evidence_total=len(citations),
            note=error or "ollama_unavailable",
        )
        return {
            "status": "unavailable",
            "answer": "本地模型当前不可用。",
            "confidence": "none",
            "reason": error or "ollama_unavailable",
            "trace": [*existing_trace, step],
        }
    confidence = policy_from_settings().confidence_for(citations)
    history = state.get("prompt_history", "").strip()
    messages = ANSWER_PROMPT.format_messages(
        history=f"对话上下文：\n{history}\n\n" if history else "",
        question=f"当前问题：{state['question']}",
        evidence=evidence,
    )
    await emit_stream_event({
        "type": "status",
        "stage": "generating",
        "message": f"已定位 {len(citations)} 条证据，正在生成回答…",
    })
    started = time.perf_counter()
    callback = get_stream_callback()
    if callback is not None and hasattr(client, "chat_stream"):
        text = await client.chat_stream(
            model,
            messages[0].content,
            messages[1].content,
            on_delta=lambda delta: emit_stream_event({"type": "delta", "delta": delta}),
        )
    else:
        text = await client.chat(model, messages[0].content, messages[1].content)
    elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
    raw_usage = getattr(client, "last_usage", None)
    usage = raw_usage if isinstance(raw_usage, TokenUsage) else None
    step = AgentStep(
        round=len(existing_trace) + 1,
        kind="llm_answer",
        title="基于证据生成回答",
        model=str(model),
        duration_ms=elapsed_ms,
        evidence_total=len(citations),
        usage=usage,
        note=error,
    )
    await emit_stream_event({"type": "step", "step": step.model_dump()})
    return {
        "status": "answered",
        "answer": text,
        "citations": citations,
        "confidence": confidence,
        "model": model,
        "reason": error,
        "trace": [*existing_trace, step],
    }


def build_graph():
    graph = StateGraph(RAGState)
    graph.add_node("retrieve", retrieve)
    # Node names must not collide with RAGState keys (for example, "answer").
    graph.add_node("generate_answer", answer)
    graph.add_node("refuse_answer", refuse)
    graph.add_node("unavailable_answer", unavailable)
    graph.add_edge(START, "retrieve")
    graph.add_conditional_edges(
        "retrieve",
        evidence_gate,
        {
            "generate_answer": "generate_answer",
            "refuse_answer": "refuse_answer",
            "service_unavailable": "unavailable_answer",
        },
    )
    graph.add_edge("generate_answer", END)
    graph.add_edge("refuse_answer", END)
    graph.add_edge("unavailable_answer", END)
    return graph.compile()


async def _answer_chitchat_pipeline(question: str, prompt_history: str) -> QueryResponse:
    client = OllamaClient()
    model, error = await client.choose_chat_model()
    if not model:
        step = AgentStep(
            round=1,
            kind="status",
            title="本地模型不可用",
            evidence_total=0,
            note=error or "ollama_unavailable",
        )
        await emit_stream_event({"type": "step", "step": step.model_dump()})
        return QueryResponse(
            status="unavailable",
            answer="本地模型当前不可用。",
            citations=[],
            confidence="none",
            reason=error or "ollama_unavailable",
            mode="pipeline",
            trace=[step],
        )

    history = prompt_history.strip()
    messages = CHITCHAT_PROMPT.format_messages(
        history=f"对话上下文：\n{history}\n\n" if history else "",
        question=question.strip(),
    )
    await emit_stream_event({"type": "status", "stage": "generating", "message": "正在生成回答…"})
    started = time.perf_counter()
    callback = get_stream_callback()
    try:
        if callback is not None and hasattr(client, "chat_stream"):
            stream_params = inspect.signature(client.chat_stream).parameters
            stream_kwargs: dict[str, Any] = {
                "on_delta": lambda delta: emit_stream_event({"type": "delta", "delta": delta}),
            }
            if "thinking" in stream_params:
                stream_kwargs["thinking"] = False
            text = await client.chat_stream(
                model,
                messages[0].content,
                messages[1].content,
                **stream_kwargs,
            )
        else:
            chat_params = inspect.signature(client.chat).parameters
            if "thinking" in chat_params:
                text = await client.chat(model, messages[0].content, messages[1].content, thinking=False)
            else:
                text = await client.chat(model, messages[0].content, messages[1].content)
    except Exception:
        logger.warning("Chitchat LLM call failed in pipeline mode", exc_info=True)
        step = AgentStep(
            round=1,
            kind="status",
            title="本地模型不可用",
            evidence_total=0,
            note="ollama_unavailable",
        )
        await emit_stream_event({"type": "step", "step": step.model_dump()})
        return QueryResponse(
            status="unavailable",
            answer="本地模型当前不可用。",
            citations=[],
            confidence="none",
            reason="ollama_unavailable",
            mode="pipeline",
            trace=[step],
        )

    elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
    raw_usage = getattr(client, "last_usage", None)
    usage = raw_usage if isinstance(raw_usage, TokenUsage) else None
    step = AgentStep(
        round=1,
        kind="llm_answer",
        title="生成最终回答",
        model=str(model),
        duration_ms=elapsed_ms,
        evidence_total=0,
        usage=usage,
        note=error,
    )
    await emit_stream_event({"type": "step", "step": step.model_dump()})
    return QueryResponse(
        status="answered",
        answer=(text or "").strip() or "您好！有什么我可以帮您的吗？",
        citations=[],
        confidence="none",
        model=model,
        reason=error,
        mode="pipeline",
        trace=[step],
    )


async def _run_pipeline(
    question: str,
    owner_id: UUID,
    document_ids: list[str] | None,
    strategy: str | None,
    retrieval_query: str | None,
    prompt_history: str | None,
    knowledge_base_ids: list[str] | None = None,
) -> QueryResponse:
    if is_chitchat_utterance(question):
        return await _answer_chitchat_pipeline(question, prompt_history or "")
    result = await build_graph().ainvoke(
        {
            "question": question,
            "owner_id": owner_id,
            "document_ids": document_ids or [],
            "knowledge_base_ids": knowledge_base_ids or [],
            "strategy": strategy or settings.retrieval_strategy,
            "retrieval_query": retrieval_query or question,
            "prompt_history": prompt_history or "",
        }
    )
    return QueryResponse(
        status=result["status"],
        answer=result["answer"],
        citations=result.get("citations", []),
        confidence=result.get("confidence", "none"),
        model=result.get("model"),
        reason=result.get("reason"),
        mode="pipeline",
        trace=result.get("trace", []),
    )


def _resolve_effective_mode(mode: str | None, agent_profile: Any | None) -> str:
    if mode is not None and str(mode).strip():
        normalized = str(mode).strip().lower()
        return "agent" if normalized in {"agent", "agentic", "hybrid"} else normalized
    if agent_profile is not None:
        raw_mode = (
            agent_profile.get("mode")
            if isinstance(agent_profile, dict)
            else getattr(agent_profile, "mode", None)
        )
        if raw_mode is not None and str(raw_mode).strip():
            normalized = str(raw_mode).strip().lower()
            if normalized == "pipeline":
                return "pipeline"
            if normalized in {"agent", "agentic", "hybrid"}:
                return "agent"
        raw_tools = (
            agent_profile.get("tools")
            if isinstance(agent_profile, dict)
            else getattr(agent_profile, "tools", None)
        )
        if raw_tools is None:
            raw_tools = (
                agent_profile.get("enabled_capabilities")
                if isinstance(agent_profile, dict)
                else getattr(agent_profile, "enabled_capabilities", None)
            )
        if raw_tools is not None:
            caps = {str(item).strip().lower() for item in raw_tools if str(item).strip()}
            if caps and caps <= {"rag", "knowledge_search", "search_knowledge"}:
                return "pipeline"
        return "agent"
    return (settings.rag_default_mode or "pipeline").strip().lower()


async def run_query(
    question: str,
    owner_id: UUID,
    document_ids: list[str] | None = None,
    strategy: str | None = None,
    retrieval_query: str | None = None,
    prompt_history: str | None = None,
    mode: str | None = None,
    knowledge_base_ids: list[str] | None = None,
    on_event: StreamEventCallback | None = None,
    thinking: bool | None = None,
    *,
    tenant_context: Any | None = None,
    agent_profile: Any | None = None,
    data_query_tool: Any | None = None,
    approval_service: Any | None = None,
    connector_service: Any | None = None,
    memory_service: Any | None = None,
) -> QueryResponse:
    """Dispatch to the agentic loop or the fixed pipeline.

    The agent is an added capability, never a single point of failure: any failure
    inside the loop degrades to the deterministic pipeline instead of an error.
    """
    token = set_stream_callback(on_event) if on_event is not None else None
    try:
        effective_mode = _resolve_effective_mode(mode, agent_profile)
        if effective_mode != "agent":
            # Fixed pipeline answers directly from retrieved evidence without reasoning mode.
            return await _run_pipeline(
                question,
                owner_id,
                document_ids,
                strategy,
                retrieval_query,
                prompt_history,
                knowledge_base_ids,
            )
        try:
            return await AgentRunner().run(
                question,
                owner_id,
                document_ids,
                strategy,
                prompt_history or "",
                knowledge_base_ids,
                thinking=thinking,
                tenant_context=tenant_context,
                agent_profile=agent_profile,
                data_query_tool=data_query_tool,
                approval_service=approval_service,
                connector_service=connector_service,
                memory_service=memory_service,
            )
        except CatalogUnavailableError:
            return QueryResponse(
                status="unavailable",
                answer="文档目录当前不可用。",
                citations=[],
                confidence="none",
                reason="catalog_unavailable",
                mode="agent",
                trace=[
                    AgentStep(
                        round=1,
                        kind="status",
                        title="文档目录不可用",
                        note="catalog_unavailable",
                    )
                ],
            )
        except Exception:
            logger.warning("AgentRunner failed; falling back to RAG pipeline", exc_info=True)
            fallback_step = AgentStep(
                round=0,
                kind="status",
                title="Agent 异常，已降级为 RAG 流程",
                note="pipeline_fallback",
            )
            await emit_stream_event({"type": "clear_delta"})
            await emit_stream_event({
                "type": "status",
                "stage": "fallback",
                "message": "Agent 异常，已降级为 RAG 流程…",
            })
            await emit_stream_event({"type": "step", "step": fallback_step.model_dump()})
            result = await _run_pipeline(
                question,
                owner_id,
                document_ids,
                strategy,
                retrieval_query,
                prompt_history,
                knowledge_base_ids,
            )
            result.trace = [
                fallback_step,
                *result.trace,
            ]
            return result
    finally:
        if token is not None:
            reset_stream_callback(token)
