"""Vector, MQE, HyDE and hybrid retrieval with reciprocal-rank fusion."""
from uuid import UUID
from langchain_core.prompts import ChatPromptTemplate
from .document_catalog import DocumentCatalog
from .models import Citation
from .ollama import OllamaClient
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


class CatalogUnavailableError(RuntimeError):
    """The active document-version scope could not be loaded safely."""


def citation_key(citation: Citation) -> tuple[str, int, int | None, str | None, str]:
    return (
        citation.document_id,
        citation.version,
        citation.page,
        citation.section,
        citation.excerpt,
    )


class MultiStrategyRetriever:
    def __init__(
        self,
        store: VectorStore | None = None,
        llm: OllamaClient | None = None,
        catalog: DocumentCatalog | None = None,
    ) -> None:
        self.store = store or VectorStore()
        self.llm = llm or OllamaClient()
        self.catalog = catalog or DocumentCatalog()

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
        return [await self.llm.chat(model, messages[0].content, messages[1].content)]

    async def retrieve(
        self,
        question: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
        knowledge_base_ids: list[str] | None = None,
    ) -> list[Citation]:
        selected = strategy or settings.retrieval_strategy
        queries = [question]
        try:
            if selected in {"mqe", "hybrid"}:
                queries.extend(await self._expand(question))
            if selected in {"hyde", "hybrid"}:
                queries.extend(await self._hyde(question))
        except Exception:
            # Query enhancement is optional; base vector retrieval remains available.
            pass

        try:
            document_scope = self.catalog.ready_document_scopes(
                owner_id, document_ids, knowledge_base_ids
            )
        except Exception as exc:
            raise CatalogUnavailableError("document catalog unavailable") from exc
        ranked_lists = [await self.store.search(query, owner_id, document_scope) for query in queries]
        scores: dict[tuple[str, int, int | None, str | None, str], float] = {}
        items: dict[tuple[str, int, int | None, str | None, str], Citation] = {}
        for ranked in ranked_lists:
            for rank, item in enumerate(ranked):
                key = citation_key(item)
                scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank + 1)
                items.setdefault(key, item)
        ordered = sorted(items, key=scores.get, reverse=True)
        return [items[key] for key in ordered[: settings.retrieval_top_k]]
