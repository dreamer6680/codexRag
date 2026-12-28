"""Weighted Reciprocal Rank Fusion (RRF) and hybrid model/lexical reranking."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import hashlib
import threading
import time
from typing import Any, Literal
from weakref import WeakKeyDictionary

import httpx

from .channel_probe import normalize_ollama_base, normalize_openai_base
from .keyword_search import exact_phrase_ratio, tokenize
from .model_catalog import ModelCatalog
from .model_ref import ModelRef
from .models import Citation

_RERANK_CACHE_MAX_SIZE = 256
_RERANK_CACHE_TTL_SECONDS = 300.0
_RERANK_CACHE_LOCK = threading.RLock()
_RERANK_CACHE: OrderedDict[tuple[Any, ...], tuple[float, tuple[tuple[int, float], ...]]] = OrderedDict()

_SHARED_HTTP_CLIENTS: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[float, httpx.AsyncClient]] = (
    WeakKeyDictionary()
)


def clear_rerank_cache() -> None:
    """Clear the process-wide model rerank score cache."""
    with _RERANK_CACHE_LOCK:
        _RERANK_CACHE.clear()


def _get_shared_rerank_client(timeout: float) -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    by_timeout = _SHARED_HTTP_CLIENTS.get(loop)
    if by_timeout is None:
        by_timeout = {}
        _SHARED_HTTP_CLIENTS[loop] = by_timeout
    client = by_timeout.get(timeout)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=timeout)
        by_timeout[timeout] = client
    return client


def prune_reranked_citations(
    citations: list[Citation],
    *,
    top_k: int,
    max_evidence: int | None = None,
    min_evidence_score: float = 0.52,
    dropoff_margin: float = 0.12,
    cross_doc_dropoff_margin: float = 0.18,
    max_diverse_docs: int = 4,
    floor: float = 0.50,
    min_keep: int = 1,
) -> list[Citation]:
    """Prune weak same-document tail while preserving top cross-document diversity."""
    if not citations or top_k <= 0:
        return []
    cap = min(top_k, max_evidence) if max_evidence is not None and max_evidence > 0 else top_k
    top_score = citations[0].confidence
    if top_score < min_evidence_score:
        return citations[:cap]

    same_doc_cutoff = max(floor, round(top_score - dropoff_margin, 6))
    cross_doc_cutoff = max(min_evidence_score, round(top_score - cross_doc_dropoff_margin, 6))

    # Pass 1: Keep rank 1 + top-scoring chunk from each distinct document (up to max_diverse_docs)
    # when within cross_doc_dropoff_margin of top_score and >= min_evidence_score.
    selected_indices: set[int] = {0}
    seen_docs: set[str] = {citations[0].document_id}
    diverse_cap = min(max_diverse_docs, cap)
    for idx, item in enumerate(citations[1:], start=1):
        if len(seen_docs) >= diverse_cap:
            break
        if item.document_id not in seen_docs and item.confidence >= cross_doc_cutoff:
            selected_indices.add(idx)
            seen_docs.add(item.document_id)

    # Pass 2: Fill remaining slots up to `cap` in rank order, pruning weak same-doc tail chunks.
    for idx, item in enumerate(citations):
        if len(selected_indices) >= cap:
            break
        if idx in selected_indices:
            continue
        if idx < min_keep or item.confidence >= same_doc_cutoff:
            selected_indices.add(idx)

    return [citations[idx] for idx in sorted(selected_indices)]


def citation_key(citation: Citation) -> tuple[str, int, int | None, str | None, str]:
    return (
        citation.document_id,
        citation.version,
        citation.page,
        citation.section,
        " ".join(citation.excerpt.split()),
    )


@dataclass(frozen=True)
class FusedCandidate:
    citation: Citation
    sources: tuple[str, ...]
    rrf_score: float
    best_score: float


@dataclass(frozen=True)
class RerankOutcome:
    citations: list[Citation]
    strategy: Literal["model_rerank", "hybrid_lexical"]
    model: str | None = None
    duration_ms: int = 0
    fallback_reason: str | None = None


def fuse_rrf(
    channels: Mapping[str, list[Citation]],
    *,
    weights: Mapping[str, float] | None = None,
    k: int = 60,
    key_fn: Callable[[Citation], Any] = citation_key,
) -> list[FusedCandidate]:
    """Fuse multi-channel ranked lists via weighted Reciprocal Rank Fusion."""
    rrf_scores: dict[Any, float] = {}
    best_citations: dict[Any, Citation] = {}
    sources_map: dict[Any, list[str]] = {}

    for channel_name, items in channels.items():
        weight = float(weights.get(channel_name, 1.0)) if weights is not None else 1.0
        if weight <= 0.0:
            continue
        seen_in_channel: set[Any] = set()
        rank = 0
        for item in items:
            key = key_fn(item)
            if key in seen_in_channel:
                continue
            seen_in_channel.add(key)
            rrf_scores[key] = rrf_scores.get(key, 0.0) + weight * (1.0 / (k + rank + 1))
            rank += 1
            existing = best_citations.get(key)
            if existing is None or item.confidence > existing.confidence:
                best_citations[key] = item
            sources = sources_map.setdefault(key, [])
            if channel_name not in sources:
                sources.append(channel_name)

    fused = [
        FusedCandidate(
            citation=best_citations[key],
            sources=tuple(sources_map[key]),
            rrf_score=rrf_scores[key],
            best_score=best_citations[key].confidence,
        )
        for key in best_citations
    ]
    fused.sort(key=lambda item: (item.rrf_score, item.best_score), reverse=True)
    return fused


def _default_rerank_ref_provider() -> ModelRef | None:
    try:
        return ModelCatalog().active_ref("rerank")
    except Exception:
        return None


def _parse_rerank_scores(payload: Any, candidate_count: int) -> list[tuple[int, float]]:
    if not isinstance(payload, dict):
        raise ValueError("rerank response must be a JSON object")
    raw_items = payload.get("results")
    if raw_items is None:
        raw_items = payload.get("data")
    if not isinstance(raw_items, list):
        raise ValueError("rerank response missing results/data list")

    parsed: dict[int, float] = {}
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        index = entry.get("index")
        raw_score = entry.get("relevance_score")
        if raw_score is None:
            raw_score = entry.get("score")
        if (
            isinstance(index, bool)
            or not isinstance(index, int)
            or index < 0
            or index >= candidate_count
        ):
            continue
        if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
            continue
        score = float(raw_score)
        if index not in parsed or score > parsed[index]:
            parsed[index] = score

    if not parsed:
        raise ValueError("rerank response contained no valid scored indices")
    return sorted(parsed.items(), key=lambda pair: pair[1], reverse=True)


def _lexical_signal(query: str, text: str) -> float:
    q_tokens = set(tokenize(query, remove_fillers=True))
    if not q_tokens:
        return 0.0
    doc_tokens = set(tokenize(text, remove_fillers=False))
    coverage = len(q_tokens & doc_tokens) / len(q_tokens)
    phrase = exact_phrase_ratio(query, text)
    return 0.7 * coverage + 0.3 * phrase


class HybridReranker:
    """Rerank fused candidates using an active rerank model with local hybrid fallback."""

    def __init__(
        self,
        *,
        rerank_ref_provider: Callable[[], ModelRef | None] | None = None,
        client_factory=httpx.AsyncClient,
        timeout: float = 12.0,
    ) -> None:
        self._rerank_ref_provider = rerank_ref_provider or _default_rerank_ref_provider
        self._client_factory = client_factory
        self._timeout = timeout

    def _resolve_rerank_ref(self) -> ModelRef | None:
        try:
            return self._rerank_ref_provider()
        except Exception:
            return None

    async def _call_model_rerank(
        self,
        ref: ModelRef,
        query: str,
        candidates: list[FusedCandidate],
        top_k: int,
    ) -> list[tuple[int, float]]:
        from .channel_probe import _validate_probe_url

        if ref.provider == "openai_compatible":
            endpoint = f"{normalize_openai_base(ref.base_url)}/rerank"
        elif ref.provider == "ollama":
            endpoint = f"{normalize_ollama_base(ref.base_url)}/api/rerank"
        else:
            raise ValueError(f"unsupported rerank provider: {ref.provider}")
        _validate_probe_url(endpoint)

        headers: dict[str, str] = {}
        api_key = (ref.api_key or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        documents = [candidate.citation.excerpt for candidate in candidates]
        top_n = min(top_k, len(candidates))
        use_shared = self._client_factory is httpx.AsyncClient
        cache_key: tuple[Any, ...] | None = None
        if use_shared:
            excerpt_hashes = tuple(
                hashlib.blake2b(doc.encode("utf-8"), digest_size=8).digest()
                for doc in documents
            )
            cache_key = (
                ref.provider,
                endpoint,
                ref.model_id,
                " ".join(query.strip().split()),
                excerpt_hashes,
                top_n,
            )
            now = time.monotonic()
            with _RERANK_CACHE_LOCK:
                entry = _RERANK_CACHE.get(cache_key)
                if entry is not None:
                    expires_at, cached_pairs = entry
                    if expires_at > now:
                        _RERANK_CACHE.move_to_end(cache_key)
                        return list(cached_pairs)
                    _RERANK_CACHE.pop(cache_key, None)

        payload = {
            "model": ref.model_id,
            "query": query,
            "documents": documents,
            "top_n": top_n,
        }
        if use_shared:
            client = _get_shared_rerank_client(self._timeout)
            response = await client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        else:
            async with self._client_factory(timeout=self._timeout) as client:
                response = await client.post(endpoint, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()

        parsed = _parse_rerank_scores(data, len(candidates))
        if use_shared and cache_key is not None:
            expires_at = time.monotonic() + _RERANK_CACHE_TTL_SECONDS
            with _RERANK_CACHE_LOCK:
                _RERANK_CACHE[cache_key] = (expires_at, tuple(parsed))
                _RERANK_CACHE.move_to_end(cache_key)
                while len(_RERANK_CACHE) > _RERANK_CACHE_MAX_SIZE:
                    _RERANK_CACHE.popitem(last=False)
        return parsed

    def _local_hybrid_rerank(
        self,
        query: str,
        candidates: list[FusedCandidate],
        top_k: int,
        *,
        duration_ms: int,
        fallback_reason: str | None = None,
    ) -> RerankOutcome:
        max_rrf = max((candidate.rrf_score for candidate in candidates), default=0.0)
        scored: list[tuple[float, float, float, Citation]] = []

        for candidate in candidates:
            best = candidate.best_score
            rrf_norm = (candidate.rrf_score / max_rrf) if max_rrf > 0.0 else 0.0
            lexical = _lexical_signal(query, candidate.citation.excerpt)
            multi_source = len(candidate.sources) >= 2

            if best < 0.52 and (lexical <= 0.0 or not multi_source or (best < 0.42 and lexical < 0.35)):
                # Weak noise below the evidence floor must never be
                # artificially inflated past 0.52.
                if lexical <= 0.0:
                    confidence = best
                else:
                    confidence = min(best + 0.03 * lexical, 0.519)
            elif lexical < 0.22:
                # Weak lexical overlap: cap total boost to <= 0.04 so marginal cosine
                # matches cannot be inflated past out-of-scope refusal guards.
                total_boost = min(0.04, 0.005 * rrf_norm + 0.08 * lexical)
                confidence = best + total_boost
            else:
                # Only grant multi-source consensus boost when lexical evidence is solid,
                # avoiding inflating moderate false cosine matches past the refusal guard.
                strong_multi_source = multi_source and lexical >= 0.22
                consensus_bonus = 0.06 if strong_multi_source else 0.0
                rank_bonus = (0.04 if strong_multi_source else 0.02) * rrf_norm
                lexical_bonus = 0.08 * lexical
                total_boost = consensus_bonus + rank_bonus + lexical_bonus
                if best < 0.58 and lexical < 0.40:
                    total_boost = min(total_boost, 0.07)
                confidence = best + total_boost

            confidence = min(1.0, max(0.0, round(confidence, 4)))
            updated = candidate.citation.model_copy(update={"confidence": confidence})
            scored.append((confidence, candidate.rrf_score, best, updated))

        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        pruned = prune_reranked_citations(
            [item[3] for item in scored[: max(top_k * 2, 12)]],
            top_k=top_k,
            min_keep=1,
        )
        return RerankOutcome(
            citations=pruned,
            strategy="hybrid_lexical",
            model=None,
            duration_ms=duration_ms,
            fallback_reason=fallback_reason,
        )

    async def rerank(
        self,
        query: str,
        candidates: list[FusedCandidate],
        *,
        top_k: int,
    ) -> RerankOutcome:
        if not candidates or top_k <= 0:
            return RerankOutcome([], "hybrid_lexical", None, 0)

        started = time.perf_counter()

        def elapsed_ms() -> int:
            return max(0, int((time.perf_counter() - started) * 1000))

        ref = self._resolve_rerank_ref()
        if ref is None:
            return self._local_hybrid_rerank(query, candidates, top_k, duration_ms=elapsed_ms())

        rerank_pool = candidates[: max(top_k * 2, 20)]
        try:
            ranked_pairs = await self._call_model_rerank(ref, query, rerank_pool, top_k)
            max_rrf = max((candidate.rrf_score for candidate in rerank_pool), default=0.0)
            blended_items: list[tuple[float, float, Citation]] = []
            for index, model_score in ranked_pairs:
                candidate = rerank_pool[index]
                rrf_norm = (candidate.rrf_score / max_rrf) if max_rrf > 0.0 else 0.0
                blended = min(1.0, max(0.0, round(0.75 * model_score + 0.25 * rrf_norm, 4)))
                if model_score < 0.52:
                    blended = min(blended, model_score)
                blended_items.append(
                    (
                        blended,
                        model_score,
                        candidate.citation.model_copy(update={"confidence": blended}),
                    )
                )
            blended_items.sort(key=lambda item: (item[0], item[1]), reverse=True)
            pruned = prune_reranked_citations(
                [item[2] for item in blended_items],
                top_k=top_k,
                min_keep=2,
            )
            return RerankOutcome(
                citations=pruned,
                strategy="model_rerank",
                model=ref.model_id,
                duration_ms=elapsed_ms(),
            )
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            return self._local_hybrid_rerank(
                query,
                candidates,
                top_k,
                duration_ms=elapsed_ms(),
                fallback_reason=reason,
            )
