"""Embedding port shared by RAG and future memory modules.

`BaseEmbedding` stays a small async port so tests and alternate backends can be
injected. The production adapter delegates to LangChain's `OllamaEmbeddings`.
"""

from abc import ABC, abstractmethod

from langchain_core.embeddings import Embeddings

from .ollama import OllamaClient


class BaseEmbedding(ABC):
    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class LangChainEmbedding(BaseEmbedding):
    """Bridge any LangChain `Embeddings` into the async port."""

    def __init__(self, embedding: Embeddings) -> None:
        self.embedding = embedding

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await self.embedding.aembed_documents(texts)


class OllamaEmbedding(LangChainEmbedding):
    def __init__(self, client: OllamaClient | None = None) -> None:
        # `client` is accepted for backwards compatibility; embedding is now
        # owned by LangChain rather than by the HTTP client.
        super().__init__(client.embeddings() if client else OllamaClient().embeddings())


def default_embedding() -> BaseEmbedding:
    return LangChainEmbedding(OllamaClient().embeddings())
