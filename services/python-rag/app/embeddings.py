"""Embedding port shared by RAG and future memory modules.

`BaseEmbedding` stays a small async port so tests and alternate backends can be
injected. The production adapter delegates to LangChain's `OllamaEmbeddings`.
"""

from abc import ABC, abstractmethod
from collections import OrderedDict
import threading
import time

from langchain_core.embeddings import Embeddings

from .ollama import OllamaClient

_EMBEDDING_CACHE_MAX_SIZE = 512
_EMBEDDING_CACHE_TTL_SECONDS = 600.0
_EMBEDDING_CACHE_LOCK = threading.RLock()
_EMBEDDING_CACHE: OrderedDict[tuple[str, str], tuple[float, tuple[float, ...]]] = OrderedDict()


def clear_embedding_cache() -> None:
    """Clear the process-wide query/document embedding cache (useful in tests)."""
    with _EMBEDDING_CACHE_LOCK:
        _EMBEDDING_CACHE.clear()


def _normalize_text(text: str) -> str:
    return " ".join(text.strip().split())


def _embedding_model_identifier(embedding: Embeddings) -> str:
    model = getattr(embedding, "model", None)
    base_url = getattr(embedding, "base_url", None)
    cls_name = f"{type(embedding).__module__}.{type(embedding).__qualname__}"
    if isinstance(model, str) and model.strip():
        return f"{cls_name}:{str(base_url or '').strip()}:{model.strip()}"
    return f"{cls_name}:{id(embedding)}"


class BaseEmbedding(ABC):
    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class LangChainEmbedding(BaseEmbedding):
    """Bridge any LangChain `Embeddings` into the async port with LRU+TTL caching."""

    def __init__(
        self,
        embedding: Embeddings,
        *,
        cache_enabled: bool = True,
        cache_max_size: int = _EMBEDDING_CACHE_MAX_SIZE,
        cache_ttl_seconds: float = _EMBEDDING_CACHE_TTL_SECONDS,
    ) -> None:
        self.embedding = embedding
        self._cache_enabled = cache_enabled
        self._cache_max_size = max(1, int(cache_max_size))
        self._cache_ttl_seconds = float(cache_ttl_seconds)
        self.last_cache_hit: bool = False

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            self.last_cache_hit = False
            return []
        if not self._cache_enabled or self._cache_ttl_seconds <= 0:
            self.last_cache_hit = False
            return await self.embedding.aembed_documents(texts)

        model_id = _embedding_model_identifier(self.embedding)
        now = time.monotonic()
        results: list[list[float] | None] = [None] * len(texts)
        missing_texts: list[str] = []
        missing_keys: list[tuple[str, str]] = []
        missing_slots_by_key: dict[tuple[str, str], list[int]] = {}

        with _EMBEDDING_CACHE_LOCK:
            for idx, text in enumerate(texts):
                key = (model_id, _normalize_text(text))
                entry = _EMBEDDING_CACHE.get(key)
                if entry is not None:
                    expires_at, cached_vec = entry
                    if expires_at > now:
                        _EMBEDDING_CACHE.move_to_end(key)
                        results[idx] = list(cached_vec)
                        continue
                    _EMBEDDING_CACHE.pop(key, None)
                slots = missing_slots_by_key.get(key)
                if slots is None:
                    missing_slots_by_key[key] = [idx]
                    missing_texts.append(text)
                    missing_keys.append(key)
                else:
                    slots.append(idx)

        if not missing_texts:
            self.last_cache_hit = True
            return [vec for vec in results if vec is not None]

        self.last_cache_hit = False
        fetched = await self.embedding.aembed_documents(missing_texts)
        if len(fetched) != len(missing_texts):
            raise ValueError(
                f"embedding backend returned {len(fetched)} vectors for {len(missing_texts)} texts"
            )

        expires_at = time.monotonic() + self._cache_ttl_seconds
        with _EMBEDDING_CACHE_LOCK:
            for key, vec in zip(missing_keys, fetched):
                vec_tuple = tuple(float(v) for v in vec)
                _EMBEDDING_CACHE[key] = (expires_at, vec_tuple)
                _EMBEDDING_CACHE.move_to_end(key)
                for slot in missing_slots_by_key[key]:
                    results[slot] = list(vec_tuple)
            while len(_EMBEDDING_CACHE) > self._cache_max_size:
                _EMBEDDING_CACHE.popitem(last=False)

        return [vec for vec in results if vec is not None]


class OllamaEmbedding(LangChainEmbedding):
    def __init__(self, client: OllamaClient | None = None) -> None:
        # `client` is accepted for backwards compatibility; embedding is now
        # owned by LangChain rather than by the HTTP client.
        super().__init__(client.embeddings() if client else OllamaClient().embeddings())
