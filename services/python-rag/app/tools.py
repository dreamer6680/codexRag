"""Agent-callable tools.

The model chooses *what* to ask; the fixed retrieval pipeline still decides *how*
to search (recall, fusion, thresholds, rerank order). Those parameters are tuned
per corpus and must not be guessed by the model.
"""

from uuid import UUID

from .evidence import policy_from_settings
from .models import Citation
from .retrieval import MultiStrategyRetriever

SEARCH_TOOL: dict = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "在用户的知识库中检索资料。一次只查一件事，复杂的比较或多跳问题请拆成多次调用。"
            "返回带编号的证据片段，编号可直接用于回答中的引用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "检索查询。写资料中可能出现的实体名和关键词，而不是整段用户问题。",
                }
            },
            "required": ["query"],
        },
    },
}


class KnowledgeSearchTool:
    def __init__(self, retriever: MultiStrategyRetriever | None = None) -> None:
        self.retriever = retriever or MultiStrategyRetriever()

    async def search(
        self,
        query: str,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        strategy: str | None = None,
    ) -> list[Citation]:
        candidates = await self.retriever.retrieve(query, owner_id, document_ids, strategy)
        # Screening against the sub-query instead of the full question is what keeps
        # comparison answers above threshold; the full question dilutes every part.
        return policy_from_settings().filter(candidates, question=query).citations
