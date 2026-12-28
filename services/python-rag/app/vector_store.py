import asyncio
from collections import OrderedDict
import threading
import time
from typing import Any
from uuid import uuid5, NAMESPACE_URL
from uuid import UUID
from qdrant_client import QdrantClient
from qdrant_client.http.models import Distance, FieldCondition, Filter, MatchAny, MatchValue, PointStruct, Range, VectorParams
from .document_catalog import is_document_visible_to
from .models import Citation, DocumentChunkDetail, IndexRequest
from .embeddings import BaseEmbedding, OllamaEmbedding
from .keyword_search import (
    KeywordDoc,
    PreparedBM25Index,
    bm25_search_prepared,
    prepare_bm25_index,
)
from .settings import settings

COLLECTION = "document_chunks"
MAX_KEYWORD_SCROLL_CHUNKS = 5000
KEYWORD_SCROLL_PAGE_SIZE = 500

_SHARED_QDRANT_LOCK = threading.RLock()
_SHARED_QDRANT_CLIENTS: dict[str, QdrantClient] = {}

_BM25_CACHE_TTL_SECONDS = 60.0
_BM25_CACHE_MAX_SIZE = 64
_BM25_CACHE_LOCK = threading.RLock()
_BM25_CORPUS_CACHE: OrderedDict[tuple[Any, ...], tuple[float, PreparedBM25Index]] = OrderedDict()
_VECTOR_CACHE_GENERATION = 0


def _get_shared_qdrant_client(url: str) -> QdrantClient:
    normalized = str(url).strip()
    with _SHARED_QDRANT_LOCK:
        client = _SHARED_QDRANT_CLIENTS.get(normalized)
        if client is None:
            client = QdrantClient(url=normalized)
            _SHARED_QDRANT_CLIENTS[normalized] = client
        return client


def clear_vector_caches() -> None:
    """Clear the pre-tokenized BM25 corpus cache and bump mutation generation."""
    global _VECTOR_CACHE_GENERATION
    with _BM25_CACHE_LOCK:
        _BM25_CORPUS_CACHE.clear()
        _VECTOR_CACHE_GENERATION += 1


def vector_cache_generation() -> int:
    with _BM25_CACHE_LOCK:
        return _VECTOR_CACHE_GENERATION


def ocr_risk_level(confidence: float | None) -> str:
    """Classify OCR parse confidence into enterprise risk tiers."""
    score = 1.0 if confidence is None else float(confidence)
    if score >= 0.90:
        return "normal"
    if score >= 0.75:
        return "caution"
    return "low_ocr_risk"


def _scope_filter(
    owner_id: UUID,
    document_scope: list[tuple[str, int]] | None,
    *,
    tenant_id: UUID | None = None,
    tenant_context: Any | None = None,
) -> Filter:
    if tenant_context is not None:
        must: list[Any] = [
            FieldCondition(key="tenant_id", match=MatchValue(value=str(tenant_context.tenant_id))),
        ]
        if tenant_context.role not in ("platform_admin", "tenant_admin"):
            visibility_should: list[Any] = [
                FieldCondition(key="owner_id", match=MatchValue(value=str(tenant_context.user_id))),
                FieldCondition(key="visibility", match=MatchValue(value="tenant")),
            ]
            dept_values = [str(item) for item in (tenant_context.department_ids or ()) if str(item).strip()]
            if dept_values:
                visibility_should.append(
                    Filter(
                        must=[
                            FieldCondition(key="visibility", match=MatchValue(value="department")),
                            FieldCondition(
                                key="allowed_department_ids",
                                match=MatchAny(any=dept_values),
                            ),
                        ]
                    )
                )
            must.append(Filter(should=visibility_should))
    else:
        must = [
            FieldCondition(key="owner_id", match=MatchValue(value=str(owner_id))),
        ]
        if tenant_id is not None:
            must.append(FieldCondition(key="tenant_id", match=MatchValue(value=str(tenant_id))))
    return Filter(
        must=must,
        must_not=[
            FieldCondition(key="confidence", range=Range(lt=0.7)),
        ],
        should=[
            Filter(
                must=[
                    FieldCondition(key="document_id", match=MatchValue(value=document_id)),
                    FieldCondition(key="version", match=MatchValue(value=version)),
                ]
            )
            for document_id, version in document_scope
        ]
        if document_scope is not None
        else None,
    )


class VectorStore:
    def __init__(
        self,
        embedding: BaseEmbedding | None = None,
        client: Any | None = None,
    ) -> None:
        self.client = client if client is not None else _get_shared_qdrant_client(settings.qdrant_url)
        self._embedding: BaseEmbedding | None = embedding

    @property
    def embedding(self) -> BaseEmbedding:
        if self._embedding is None:
            self._embedding = OllamaEmbedding()
        return self._embedding

    @embedding.setter
    def embedding(self, value: BaseEmbedding) -> None:
        self._embedding = value

    def ensure_collection(self, dimension: int) -> None:
        if not self.client.collection_exists(COLLECTION):
            self.client.create_collection(COLLECTION, vectors_config=VectorParams(size=dimension, distance=Distance.COSINE))
            return
        get_collection = getattr(self.client, "get_collection", None)
        if callable(get_collection):
            info = get_collection(COLLECTION)
            vectors = getattr(getattr(getattr(info, "config", None), "params", None), "vectors", None)
            existing_size = getattr(vectors, "size", None)
            if isinstance(existing_size, int) and existing_size != dimension:
                raise ValueError(
                    f"Qdrant collection '{COLLECTION}' vector dimension mismatch: "
                    f"expected {existing_size}, got {dimension}"
                )

    async def index(
        self,
        request: IndexRequest,
        *,
        tenant_id: UUID | str | None = None,
        visibility: str | None = None,
        allowed_department_ids: list[str] | None = None,
    ) -> int:
        if request.owner_id is None:
            raise ValueError("owner_id is required for vector indexing")
        effective_tenant_id = tenant_id if tenant_id is not None else getattr(request, "tenant_id", None)
        effective_visibility = (
            visibility if visibility is not None else (getattr(request, "visibility", None) or "private")
        )
        raw_depts = (
            allowed_department_ids
            if allowed_department_ids is not None
            else (getattr(request, "allowed_department_ids", None) or [])
        )
        effective_depts = [str(item) for item in raw_depts if item is not None and str(item).strip()]

        vectors = await self.embedding.embed([chunk.text for chunk in request.chunks])
        self.ensure_collection(len(vectors[0]))
        points = []
        for i, (chunk, vector) in enumerate(zip(request.chunks, vectors)):
            payload = {
                "owner_id": str(request.owner_id),
                "document_id": request.document_id,
                "document_name": request.document_name,
                "version": request.version,
                "is_current": True,
                "chunk_index": i,
                "page": chunk.page,
                "section": chunk.section,
                "text": chunk.text,
                "confidence": chunk.confidence,
                "ocr_risk": ocr_risk_level(chunk.confidence),
                "char_start": chunk.char_start,
                "char_end": chunk.char_end,
                "visibility": effective_visibility,
                "allowed_department_ids": effective_depts,
            }
            if effective_tenant_id is not None and str(effective_tenant_id).strip():
                payload["tenant_id"] = str(effective_tenant_id)
            points.append(
                PointStruct(
                    id=str(uuid5(NAMESPACE_URL, f"{request.document_id}:{request.version}:{i}")),
                    vector=vector,
                    payload=payload,
                )
            )
        self.client.upsert(COLLECTION, points=points, wait=True)
        clear_vector_caches()
        return len(points)

    def update_document_visibility_payload(
        self,
        document_id: str,
        owner_id: UUID,
        *,
        tenant_id: str | None,
        visibility: str,
        allowed_department_ids: list[str],
    ) -> bool:
        """Best-effort update of visibility payload fields on all chunks of a document."""
        payload: dict[str, Any] = {
            "visibility": visibility,
            "allowed_department_ids": [
                str(item) for item in allowed_department_ids if item is not None and str(item).strip()
            ],
        }
        if tenant_id is not None and str(tenant_id).strip():
            payload["tenant_id"] = str(tenant_id)
        must = [FieldCondition(key="document_id", match=MatchValue(value=document_id))]
        if owner_id is not None:
            must.append(FieldCondition(key="owner_id", match=MatchValue(value=str(owner_id))))
        try:
            set_payload = getattr(self.client, "set_payload", None)
            if not callable(set_payload):
                return False
            set_payload(
                collection_name=COLLECTION,
                payload=payload,
                points=Filter(must=must),
                wait=True,
            )
            clear_vector_caches()
            return True
        except Exception:
            return False

    def neighbor_chunks(
        self,
        document_id: str,
        owner_id: UUID,
        center_index: int,
        direction: str = "after",
        count: int = 1,
        version: int | None = None,
    ) -> list[DocumentChunkDetail]:
        """Fetch adjacent chunks before or after `center_index` for an already-authorized document."""
        all_chunks = self.chunks_for_document(document_id, owner_id, version=version)
        step = max(1, min(count, 3))
        if direction == "before":
            candidates = [chunk for chunk in all_chunks if chunk.index < center_index]
            return candidates[-step:]
        candidates = [chunk for chunk in all_chunks if chunk.index > center_index]
        return candidates[:step]

    def chunks_for_document(self, document_id: str, owner_id: UUID, version: int | None = None) -> list[DocumentChunkDetail]:
        must = [
            FieldCondition(key="owner_id", match=MatchValue(value=str(owner_id))),
            FieldCondition(key="document_id", match=MatchValue(value=document_id)),
        ]
        if version is not None:
            must.append(FieldCondition(key="version", match=MatchValue(value=version)))
        points = []
        next_offset = None
        scroll_filter = Filter(must=must)
        while True:
            batch, next_offset = self.client.scroll(
                COLLECTION,
                scroll_filter=scroll_filter,
                limit=KEYWORD_SCROLL_PAGE_SIZE,
                offset=next_offset,
                with_payload=True,
                with_vectors=False,
            )
            if not batch:
                break
            points.extend(batch)
            if next_offset is None:
                break
        rows = sorted(points, key=lambda point: int(point.payload.get("chunk_index", 0)))
        return [
            DocumentChunkDetail(
                index=int(point.payload.get("chunk_index", index)),
                page=point.payload.get("page"),
                section=point.payload.get("section"),
                text=point.payload["text"],
                char_start=point.payload.get("char_start"),
                char_end=point.payload.get("char_end"),
                confidence=float(point.payload.get("confidence", 1)),
            )
            for index, point in enumerate(rows)
        ]

    async def search(
        self,
        question: str,
        owner_id: UUID,
        document_scope: list[tuple[str, int]] | None = None,
        *,
        limit: int | None = None,
        tenant_context: Any | None = None,
    ) -> list[Citation]:
        if document_scope is not None and not document_scope:
            return []
        vector = (await self.embedding.embed([question]))[0]
        query_filter = _scope_filter(owner_id, document_scope, tenant_context=tenant_context)
        effective_limit = limit or settings.retrieval_top_k
        response = await asyncio.to_thread(
            self.client.query_points,
            COLLECTION,
            query=vector,
            query_filter=query_filter,
            limit=effective_limit,
            score_threshold=settings.retrieval_score_threshold,
        )
        hits = response.points
        results: list[Citation] = []
        for p in hits:
            payload = getattr(p, "payload", None) or {}
            if payload.get("confidence", 1) < 0.7:
                continue
            if tenant_context is not None and not is_document_visible_to(
                payload,
                user_id=tenant_context.user_id,
                tenant_id=tenant_context.tenant_id,
                role=tenant_context.role,
                department_ids=tenant_context.department_ids,
            ):
                continue
            results.append(
                Citation(
                    document_id=payload["document_id"],
                    document_name=payload["document_name"],
                    version=payload["version"],
                    page=payload.get("page"),
                    section=payload.get("section"),
                    excerpt=payload["text"],
                    confidence=min(1, max(0, p.score)),
                )
            )
        return results

    def _scroll_and_prepare_bm25(
        self,
        scroll_filter: Filter,
        tenant_context: Any | None,
    ) -> PreparedBM25Index:
        docs: list[KeywordDoc] = []
        next_offset = None
        while len(docs) < MAX_KEYWORD_SCROLL_CHUNKS:
            batch_limit = min(KEYWORD_SCROLL_PAGE_SIZE, MAX_KEYWORD_SCROLL_CHUNKS - len(docs))
            points, next_offset = self.client.scroll(
                COLLECTION,
                scroll_filter=scroll_filter,
                limit=batch_limit,
                offset=next_offset,
                with_payload=True,
                with_vectors=False,
            )
            if not points:
                break
            for point in points:
                payload = getattr(point, "payload", None) or {}
                if tenant_context is not None and not is_document_visible_to(
                    payload,
                    user_id=tenant_context.user_id,
                    tenant_id=tenant_context.tenant_id,
                    role=tenant_context.role,
                    department_ids=tenant_context.department_ids,
                ):
                    continue
                text = payload.get("text")
                document_id = payload.get("document_id")
                document_name = payload.get("document_name")
                version = payload.get("version")
                if not isinstance(text, str) or not text.strip():
                    continue
                if document_id is None or document_name is None or version is None:
                    continue
                docs.append(
                    KeywordDoc(
                        document_id=str(document_id),
                        document_name=str(document_name),
                        version=int(version),
                        text=text,
                        page=payload.get("page"),
                        section=payload.get("section"),
                        chunk_confidence=float(payload.get("confidence", 1.0)),
                    )
                )
            if next_offset is None:
                break
        return prepare_bm25_index(docs)

    @staticmethod
    def _bm25_scope_cache_key(
        client: Any,
        owner_id: UUID,
        document_scope: list[tuple[str, int]] | None,
        tenant_context: Any | None,
    ) -> tuple[Any, ...]:
        scope_key = (
            tuple(sorted((str(doc_id), int(version)) for doc_id, version in document_scope))
            if document_scope is not None
            else None
        )
        if tenant_context is None:
            return (id(client), str(owner_id), "", "", "", (), scope_key)
        depts = tuple(
            sorted(
                str(item).strip()
                for item in (tenant_context.department_ids or ())
                if item is not None and str(item).strip()
            )
        )
        return (
            id(client),
            str(owner_id),
            str(tenant_context.tenant_id),
            str(tenant_context.user_id),
            str(tenant_context.role or ""),
            depts,
            scope_key,
        )

    async def keyword_search(
        self,
        question: str,
        owner_id: UUID,
        document_scope: list[tuple[str, int]] | None = None,
        limit: int | None = None,
        *,
        tenant_context: Any | None = None,
    ) -> list[Citation]:
        if document_scope is not None and not document_scope:
            return []
        effective_limit = limit or settings.retrieval_top_k
        use_cache = isinstance(self.client, QdrantClient)
        cache_key: tuple[Any, ...] | None = None
        if use_cache:
            cache_key = self._bm25_scope_cache_key(
                self.client, owner_id, document_scope, tenant_context
            )
            now = time.monotonic()
            with _BM25_CACHE_LOCK:
                entry = _BM25_CORPUS_CACHE.get(cache_key)
                if entry is not None:
                    expires_at, prepared = entry
                    if expires_at > now:
                        _BM25_CORPUS_CACHE.move_to_end(cache_key)
                        return bm25_search_prepared(question, prepared, limit=effective_limit)
                    _BM25_CORPUS_CACHE.pop(cache_key, None)

        scroll_filter = _scope_filter(owner_id, document_scope, tenant_context=tenant_context)
        prepared = await asyncio.to_thread(
            self._scroll_and_prepare_bm25, scroll_filter, tenant_context
        )

        if use_cache and cache_key is not None:
            expires_at = time.monotonic() + _BM25_CACHE_TTL_SECONDS
            with _BM25_CACHE_LOCK:
                _BM25_CORPUS_CACHE[cache_key] = (expires_at, prepared)
                _BM25_CORPUS_CACHE.move_to_end(cache_key)
                while len(_BM25_CORPUS_CACHE) > _BM25_CACHE_MAX_SIZE:
                    _BM25_CORPUS_CACHE.popitem(last=False)

        return bm25_search_prepared(question, prepared, limit=effective_limit)
