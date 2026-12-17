"""Evidence-first LangGraph pipeline. Retrieval is intentionally injectable for tests."""
from typing import TypedDict
from uuid import UUID
from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph
from .agent import AgentRunner
from .models import AgentStep, Citation, QueryResponse
from .ollama import OllamaClient
from .context import ContextBuilder
from .evidence import policy_from_settings
from .retrieval import CatalogUnavailableError, MultiStrategyRetriever
from .settings import settings


ANSWER_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "你是严格的本地知识库助手。只能根据给定证据回答；不能补充外部知识；每项结论都要标记 [编号]。"),
    ("human", "{history}{question}\n\n证据：\n{evidence}"),
])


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


async def retrieve(state: RAGState) -> RAGState:
    # Low-confidence/OCR-uncertain chunks are filtered by the store before evidence gating.
    try:
        candidates = await MultiStrategyRetriever().retrieve(
            state.get("retrieval_query") or state["question"],
            state["owner_id"],
            state.get("document_ids"),
            state.get("strategy"),
            state.get("knowledge_base_ids"),
        )
        decision = policy_from_settings().filter(candidates, question=state["question"])
        return {
            "citations": decision.citations,
            "confidence": decision.confidence,
            "reason": decision.reason,
        }
    except CatalogUnavailableError:
        return {
            "status": "unavailable",
            "answer": "文档目录当前不可用。",
            "citations": [],
            "confidence": "none",
            "reason": "catalog_unavailable",
        }
    except Exception:
        # An unavailable vector database must never cause fabricated output.
        return {
            "status": "unavailable",
            "answer": "检索服务当前不可用。",
            "citations": [],
            "confidence": "none",
            "reason": "retrieval_unavailable",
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
    evidence, citations = ContextBuilder(max(1000, settings.context_max_chars // 2)).build(state["citations"])
    if not citations:
        return await refuse({**state, "citations": [], "reason": "empty_context"})
    client = OllamaClient()
    model, error = await client.choose_chat_model()
    if not model:
        return {"status": "unavailable", "answer": "本地模型当前不可用。", "confidence": "none", "reason": error or "ollama_unavailable"}
    confidence = policy_from_settings().confidence_for(citations)
    history = state.get("prompt_history", "").strip()
    messages = ANSWER_PROMPT.format_messages(
        history=f"对话上下文：\n{history}\n\n" if history else "",
        question=f"当前问题：{state['question']}",
        evidence=evidence,
    )
    text = await client.chat(model, messages[0].content, messages[1].content)
    return {"status": "answered", "answer": text, "citations": citations, "confidence": confidence, "model": model, "reason": error}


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


async def _run_pipeline(
    question: str,
    owner_id: UUID,
    document_ids: list[str] | None,
    strategy: str | None,
    retrieval_query: str | None,
    prompt_history: str | None,
    knowledge_base_ids: list[str] | None = None,
) -> QueryResponse:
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
    )


async def run_query(
    question: str,
    owner_id: UUID,
    document_ids: list[str] | None = None,
    strategy: str | None = None,
    retrieval_query: str | None = None,
    prompt_history: str | None = None,
    mode: str | None = None,
    knowledge_base_ids: list[str] | None = None,
) -> QueryResponse:
    """Dispatch to the agentic loop or the fixed pipeline.

    The agent is an added capability, never a single point of failure: any failure
    inside the loop degrades to the deterministic pipeline instead of an error.
    """
    if (mode or settings.rag_default_mode or "pipeline").lower() != "agent":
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
            question, owner_id, document_ids, strategy, prompt_history or "", knowledge_base_ids
        )
    except Exception:
        result = await _run_pipeline(
            question,
            owner_id,
            document_ids,
            strategy,
            retrieval_query,
            prompt_history,
            knowledge_base_ids,
        )
        result.trace = [AgentStep(round=0, note="pipeline_fallback")]
        return result
