"""Multi-route retrieval (Dense Vector + BM25 Keyword + MQE/HyDE), RRF fusion, and hybrid reranking."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from typing import Any, Awaitable
from uuid import UUID

from langchain_core.prompts import ChatPromptTemplate

from .document_catalog import DocumentCatalog
from .models import Citation
from .ollama import OllamaClient
from .reranker import HybridReranker, citation_key, fuse_rrf
from .settings import settings
from .vector_store import VectorStore

EXPAND_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "你是检索查询改写器。"),
    ("human", "为下面的问题生成 3 个语义不同、适合知识库检索的中文查询。每行一个，只输出查询文本。\n问题：{question}"),
])

HYDE_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "你负责生成假设性检索文档。"),
    ("human", "写一段可能回答该问题的简短知识库正文，用于向量检索，不要声称它是真实答案：\n{question}"),
])

_CHANNEL_LABELS = {
    "vector": "向量",
    "keyword": "关键字",
}


class CatalogUnavailableError(RuntimeError):
    """The active document-version scope could not be loaded safely."""


@dataclass(frozen=True)
class RetrievalReport:
    strategy: str
    channels: dict[str, int]
    expanded_queries: list[str]
    fused_candidates: int
    rerank_strategy: str
    rerank_model: str | None = None
    rerank_duration_ms: int = 0
    rerank_fallback: str | None = None


def _channel_label(channel_name: str) -> str:
    if channel_name in _CHANNEL_LABELS:
        return _CHANNEL_LABELS[channel_name]
    if channel_name.startswith("mqe_"):
        return f"MQE#{channel_name.split('_', 1)[1]}"
    if channel_name.startswith("hyde_"):
        return f"HyDE#{channel_name.split('_', 1)[1]}"
    return channel_name


def format_retrieval_summary(report: RetrievalReport | None) -> str:
    """Format a compact single-line Chinese telemetry summary for trace display."""
    if report is None:
        return ""
    channel_parts = [f"{_channel_label(name)} {count}" for name, count in report.channels.items()]
    recall_text = " / ".join(channel_parts) if channel_parts else "无"
    if report.rerank_model:
        rerank_text = f"{report.rerank_strategy} ({report.rerank_model}, {report.rerank_duration_ms} ms)"
    else:
        rerank_text = f"{report.rerank_strategy} ({report.rerank_duration_ms} ms)"
    if report.rerank_fallback:
        rerank_text += " [已降级]"
    return (
        f"策略 {report.strategy} · 召回 {recall_text} · "
        f"RRF 融合 {report.fused_candidates} 条 · 重排 {rerank_text}"
    )


def _supports_kwarg(fn: Any, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


class MultiStrategyRetriever:
    def __init__(
        self,
        store: VectorStore | None = None,
        llm: OllamaClient | None = None,
        catalog: DocumentCatalog | None = None,
        reranker: HybridReranker | None = None,
    ) -> None:
        self.store = store or VectorStore()
        self.llm = llm or OllamaClient()
        self.catalog = catalog or DocumentCatalog()
        self.reranker = reranker or HybridReranker()
        self.last_report: RetrievalReport | None = None

    async def _expand(self, question: str) -> list[str]:
        model, _ = await self.llm.choose_chat_model()
        if not model:
            return []
        messages = EXPAND_PROMPT.format_messages(question=question)
        text = await self.llm.chat(model, messages[0].content, messages[1].content)
        return [line.strip(" -0123456789.、") for line in text.splitlines() if line.strip()][:3]

    async def _hyde(self, question: str) -> list[str]:
        model, _ = await self.llm.choose_chat_model()
        if not model:
            return []
        messages = HYDE_PROMPT.format_messages(question=question)
        doc = (await self.llm.chat(model, messages[0].content, messages[1].content)).strip()
        return [doc] if doc else []

    async def retrieve(
        self,
        question: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        knowledge_base_ids: list[str] | None = None,
        *,
        tenant_context: Any | None = None,
    ) -> list[Citation]:
        try:
            if tenant_context is not None and _supports_kwarg(
                self.catalog.ready_document_scopes, "tenant_context"
            ):
                document_scope = self.catalog.ready_document_scopes(
                    owner_id,
                    document_ids,
                    knowledge_base_ids,
                    tenant_context=tenant_context,
                )
            else:
                document_scope = self.catalog.ready_document_scopes(
                    owner_id, document_ids, knowledge_base_ids
                )
        except Exception as exc:
            raise CatalogUnavailableError("document catalog unavailable") from exc

        selected = (strategy or settings.retrieval_strategy or "hybrid").lower()
        supports_keyword = hasattr(self.store, "keyword_search")
        expanded_queries: list[str] = []

        vector_kwargs = (
            {"tenant_context": tenant_context}
            if tenant_context is not None and _supports_kwarg(self.store.search, "tenant_context")
            else {}
        )
        keyword_kwargs = (
            {"tenant_context": tenant_context}
            if supports_keyword
            and tenant_context is not None
            and _supports_kwarg(self.store.keyword_search, "tenant_context")
            else {}
        )

        route_specs: list[tuple[str, float, Awaitable[list[Citation]]]] = []
        vector_weight = settings.retrieval_vector_weight
        keyword_weight = settings.retrieval_keyword_weight

        if selected == "vector":
            route_specs.append(
                ("vector", vector_weight, self.store.search(question, owner_id, document_scope, **vector_kwargs))
            )
        elif selected == "keyword":
            if supports_keyword:
                route_specs.append(
                    (
                        "keyword",
                        keyword_weight,
                        self.store.keyword_search(question, owner_id, document_scope, **keyword_kwargs),
                    )
                )
        else:
            route_specs.append(
                ("vector", vector_weight, self.store.search(question, owner_id, document_scope, **vector_kwargs))
            )
            if supports_keyword:
                route_specs.append(
                    (
                        "keyword",
                        keyword_weight,
                        self.store.keyword_search(question, owner_id, document_scope, **keyword_kwargs),
                    )
                )

            try:
                if selected == "mqe" or (selected == "hybrid" and settings.retrieval_enable_query_expansion):
                    extras = [q for q in await self._expand(question) if q and q != question]
                    expanded_queries.extend(extras)
                    for idx, extra_query in enumerate(extras, start=1):
                        route_specs.append(
                            (
                                f"mqe_{idx}",
                                vector_weight * 0.8,
                                self.store.search(extra_query, owner_id, document_scope, **vector_kwargs),
                            )
                        )
                elif selected == "hyde":
                    hyde_docs = [doc for doc in await self._hyde(question) if doc]
                    expanded_queries.extend(hyde_docs)
                    for idx, hyde_doc in enumerate(hyde_docs, start=1):
                        route_specs.append(
                            (
                                f"hyde_{idx}",
                                vector_weight * 0.8,
                                self.store.search(hyde_doc, owner_id, document_scope, **vector_kwargs),
                            )
                        )
            except Exception:
                # Query expansion is optional; primary vector/keyword routes proceed.
                pass

        channel_results: dict[str, list[Citation]] = {}
        channel_weights: dict[str, float] = {}
        first_error: Exception | None = None

        if route_specs:
            outcomes = await asyncio.gather(
                *(coro for _, _, coro in route_specs),
                return_exceptions=True,
            )
            for (channel_name, weight, _), outcome in zip(route_specs, outcomes):
                if isinstance(outcome, Exception):
                    if first_error is None:
                        first_error = outcome
                    continue
                if isinstance(outcome, BaseException):
                    raise outcome
                channel_results[channel_name] = list(outcome)
                channel_weights[channel_name] = weight

            if not channel_results and first_error is not None:
                raise first_error

        fused = fuse_rrf(
            channel_results,
            weights=channel_weights,
            k=settings.retrieval_rrf_k,
        )
        rerank_outcome = await self.reranker.rerank(
            question,
            fused,
            top_k=settings.retrieval_top_k,
        )
        self.last_report = RetrievalReport(
            strategy=selected,
            channels={name: len(items) for name, items in channel_results.items()},
            expanded_queries=expanded_queries,
            fused_candidates=len(fused),
            rerank_strategy=rerank_outcome.strategy,
            rerank_model=rerank_outcome.model,
            rerank_duration_ms=rerank_outcome.duration_ms,
            rerank_fallback=rerank_outcome.fallback_reason,
        )
        return rerank_outcome.citations


__all__ = [
    "CatalogUnavailableError",
    "EXPAND_PROMPT",
    "HYDE_PROMPT",
    "MultiStrategyRetriever",
    "RetrievalReport",
    "citation_key",
    "format_retrieval_summary",
]
