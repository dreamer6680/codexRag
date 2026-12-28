"""Pure-Python CJK + English tokenization and Okapi BM25 keyword search."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
import math
import re

from .models import Citation

QUERY_FILLERS: tuple[str, ...] = (
    "是什么",
    "有哪些",
    "为什么",
    "请问",
    "怎么",
    "如何",
    "是否",
    "一下",
    "这篇",
    "这个",
    "那个",
    "哪些",
    "需要",
)

_FILLER_RE = re.compile("|".join(re.escape(word) for word in QUERY_FILLERS))
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._-]+[a-z0-9]+)*|[\u4e00-\u9fff]+")
_COMPOUND_SPLIT_RE = re.compile(r"[._-]+")
_SEGMENT_RE = re.compile(
    r"[a-z0-9]+(?:[._-]+[a-z0-9]+)*(?:\s+[a-z0-9]+(?:[._-]+[a-z0-9]+)*)*|[\u4e00-\u9fff]{2,}"
)


@dataclass(frozen=True)
class KeywordDoc:
    document_id: str
    document_name: str
    version: int
    text: str
    page: int | None = None
    section: str | None = None
    chunk_confidence: float = 1.0


@dataclass(frozen=True)
class PreparedBM25Index:
    """Pre-tokenized corpus index for fast repeated Okapi BM25 queries."""

    docs: tuple[KeywordDoc, ...]
    normalized_texts: tuple[str, ...]
    doc_lengths: tuple[int, ...]
    doc_freq: dict[str, int]
    postings: dict[str, tuple[tuple[int, int], ...]]
    corpus_size: int
    avg_doc_len: float


_BOILERPLATE_DF_RATIO = 0.65
_BOILERPLATE_MIN_CORPUS = 5


def _strip_query_fillers(text: str) -> str:
    return _FILLER_RE.sub(" ", text)


def tokenize(text: str, *, remove_fillers: bool = True) -> list[str]:
    """Tokenize mixed ASCII identifiers/words and CJK runs into BM25 terms.

    - ASCII identifiers/alphanumeric tokens are lowercased; compound tokens
      separated by `.`, `_`, or `-` emit both the full token and its sub-tokens
      (e.g. `bge-m3` -> `["bge-m3", "bge", "m3"]`).
    - CJK contiguous runs emit sliding 2-grams (or the single character when the
      run length is 1). Common Chinese question filler words are stripped when
      `remove_fillers=True`.
    """
    if not text:
        return []
    prepared = _strip_query_fillers(text) if remove_fillers else text
    lowered = prepared.lower()
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(lowered):
        piece = match.group(0)
        if piece[0].isascii():
            tokens.append(piece)
            parts = [part for part in _COMPOUND_SPLIT_RE.split(piece) if part]
            if len(parts) > 1:
                tokens.extend(parts)
        else:
            if len(piece) == 1:
                tokens.append(piece)
            else:
                tokens.extend(piece[idx : idx + 2] for idx in range(len(piece) - 1))
    return tokens


def extract_significant_segments(query: str) -> list[str]:
    """Extract normalized significant ASCII/CJK segments for verbatim phrase checks."""
    if not query:
        return []
    cleaned = " ".join(_strip_query_fillers(query).lower().split())
    segments: list[str] = []
    seen: set[str] = set()
    for match in _SEGMENT_RE.finditer(cleaned):
        segment = " ".join(match.group(0).split())
        if len(segment) < 2 or segment in seen:
            continue
        seen.add(segment)
        segments.append(segment)
    return segments


def exact_phrase_ratio(query: str, text: str) -> float:
    """Return length-weighted fraction of significant query segments found verbatim in text."""
    segments = extract_significant_segments(query)
    if not segments or not text:
        return 0.0
    normalized_text = " ".join(text.lower().split())
    total_weight = sum(len(seg) for seg in segments)
    if total_weight <= 0:
        return 0.0
    matched_weight = sum(len(seg) for seg in segments if seg in normalized_text)
    return matched_weight / total_weight


def prepare_bm25_index(docs: Sequence[KeywordDoc]) -> PreparedBM25Index:
    """Pre-tokenize eligible corpus chunks and build inverted postings + DF table."""
    eligible_docs = tuple(doc for doc in docs if doc.chunk_confidence >= 0.7 and doc.text.strip())
    if not eligible_docs:
        return PreparedBM25Index(
            docs=(),
            normalized_texts=(),
            doc_lengths=(),
            doc_freq={},
            postings={},
            corpus_size=0,
            avg_doc_len=0.0,
        )

    normalized_texts: list[str] = []
    doc_lengths: list[int] = []
    doc_freq: dict[str, int] = {}
    postings_lists: dict[str, list[tuple[int, int]]] = {}

    for idx, doc in enumerate(eligible_docs):
        normalized_texts.append(" ".join(doc.text.lower().split()))
        terms = tokenize(doc.text, remove_fillers=False)
        doc_lengths.append(len(terms))
        if not terms:
            continue
        counts = Counter(terms)
        for term, tf in counts.items():
            doc_freq[term] = doc_freq.get(term, 0) + 1
            postings_lists.setdefault(term, []).append((idx, tf))

    corpus_size = len(eligible_docs)
    avg_doc_len = sum(doc_lengths) / corpus_size if corpus_size else 0.0
    postings = {term: tuple(entries) for term, entries in postings_lists.items()}
    return PreparedBM25Index(
        docs=eligible_docs,
        normalized_texts=tuple(normalized_texts),
        doc_lengths=tuple(doc_lengths),
        doc_freq=doc_freq,
        postings=postings,
        corpus_size=corpus_size,
        avg_doc_len=avg_doc_len,
    )


def bm25_search_prepared(
    query: str,
    index: PreparedBM25Index,
    *,
    limit: int = 12,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[Citation]:
    """Run corpus-DF-aware Okapi BM25 + exact-phrase search on a PreparedBM25Index."""
    if limit <= 0 or index.corpus_size == 0 or index.avg_doc_len <= 0.0:
        return []

    query_tokens = tokenize(query, remove_fillers=True)
    if not query_tokens:
        query_tokens = tokenize(query, remove_fillers=False)
    if not query_tokens:
        return []

    unique_query_terms = list(dict.fromkeys(query_tokens))
    corpus_size = index.corpus_size
    avg_doc_len = index.avg_doc_len
    doc_freq = index.doc_freq

    use_df_calibration = corpus_size >= _BOILERPLATE_MIN_CORPUS
    boilerplate_terms: set[str] = set()
    if use_df_calibration:
        for term in unique_query_terms:
            if (doc_freq.get(term, 0) / corpus_size) >= _BOILERPLATE_DF_RATIO:
                boilerplate_terms.add(term)

    distinctive_terms = [t for t in unique_query_terms if t not in boilerplate_terms]
    if not distinctive_terms:
        distinctive_terms = unique_query_terms
    distinctive_set = set(distinctive_terms)
    total_distinctive = len(distinctive_terms)

    idf: dict[str, float] = {}
    for term in unique_query_terms:
        df = doc_freq.get(term, 0)
        if df > 0:
            idf[term] = math.log((corpus_size - df + 0.5) / (df + 0.5) + 1.0)

    if not idf:
        return []

    # Accumulate raw BM25 and match counts via inverted postings: O(query_terms * matching_docs)
    raw_scores: dict[int, float] = {}
    matched_unique_counts: dict[int, int] = {}
    matched_distinctive_counts: dict[int, int] = {}
    doc_lengths = index.doc_lengths
    postings = index.postings

    for term, term_idf in idf.items():
        term_postings = postings.get(term)
        if not term_postings:
            continue
        is_distinctive = term in distinctive_set
        for doc_idx, tf in term_postings:
            dl = doc_lengths[doc_idx]
            if dl == 0:
                continue
            denom_base = k1 * (1.0 - b + b * (dl / avg_doc_len))
            raw_scores[doc_idx] = raw_scores.get(doc_idx, 0.0) + (
                term_idf * (tf * (k1 + 1.0)) / (tf + denom_base)
            )
            matched_unique_counts[doc_idx] = matched_unique_counts.get(doc_idx, 0) + 1
            if is_distinctive:
                matched_distinctive_counts[doc_idx] = matched_distinctive_counts.get(doc_idx, 0) + 1

    if not raw_scores:
        return []

    segments = extract_significant_segments(query)
    total_seg_weight = sum(len(seg) for seg in segments)
    distinctive_segments = segments
    if use_df_calibration and boilerplate_terms and segments:
        filtered_segs = [
            seg
            for seg in segments
            if any(tok not in boilerplate_terms for tok in tokenize(seg, remove_fillers=False))
        ]
        if filtered_segs:
            distinctive_segments = filtered_segs
    total_distinctive_seg_weight = sum(len(seg) for seg in distinctive_segments)

    total_unique = len(unique_query_terms)
    docs = index.docs
    normalized_texts = index.normalized_texts

    scored: list[tuple[float, float, KeywordDoc]] = []
    for doc_idx, bm25_raw in raw_scores.items():
        matched_unique = matched_unique_counts.get(doc_idx, 0)
        if matched_unique == 0 or bm25_raw <= 0.0:
            continue

        doc_lower = normalized_texts[doc_idx]
        phrase_ratio = 0.0
        if segments and total_seg_weight > 0:
            matched_seg_weight = sum(len(seg) for seg in segments if seg in doc_lower)
            phrase_ratio = matched_seg_weight / total_seg_weight

        distinctive_phrase_ratio = phrase_ratio
        if distinctive_segments is not segments and total_distinctive_seg_weight > 0:
            matched_d_weight = sum(len(seg) for seg in distinctive_segments if seg in doc_lower)
            distinctive_phrase_ratio = matched_d_weight / total_distinctive_seg_weight

        coverage = matched_unique / total_unique
        distinctive_coverage = (
            matched_distinctive_counts.get(doc_idx, 0) / total_distinctive
            if total_distinctive > 0
            else coverage
        )
        effective_coverage = (
            (0.35 * coverage + 0.65 * distinctive_coverage) if use_df_calibration else coverage
        )
        effective_phrase = distinctive_phrase_ratio if use_df_calibration else phrase_ratio

        # Exact-phrase bonus boosts verbatim entity/code matches while keeping
        # single-token incidental overlaps bounded by query coverage.
        boosted_bm25 = bm25_raw + 2.0 * effective_phrase * effective_coverage
        magnitude = boosted_bm25 / (boosted_bm25 + 2.5)
        calibrated = (
            0.45 * effective_coverage + 0.55 * math.sqrt(effective_coverage) * magnitude
        ) * (0.92 + 0.08 * effective_phrase)

        # Out-of-scope / boilerplate-only cap: prevent generic corpus words from
        # inflating unrelated queries past the evidence floor (0.52).
        if use_df_calibration and distinctive_coverage < 0.25 and distinctive_phrase_ratio < 0.25:
            calibrated = min(calibrated, 0.28 + 0.55 * distinctive_coverage)

        calibrated = min(1.0, max(0.0, round(calibrated, 4)))
        scored.append((calibrated, boosted_bm25, docs[doc_idx]))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [
        Citation(
            document_id=doc.document_id,
            document_name=doc.document_name,
            version=doc.version,
            page=doc.page,
            section=doc.section,
            excerpt=doc.text,
            confidence=score,
        )
        for score, _raw, doc in scored[:limit]
    ]


def bm25_search(
    query: str,
    docs: Sequence[KeywordDoc],
    *,
    limit: int = 12,
    k1: float = 1.5,
    b: float = 0.75,
    prepared_index: PreparedBM25Index | None = None,
) -> list[Citation]:
    """Run Okapi BM25 + exact-phrase bonus over docs and return calibrated Citations."""
    if limit <= 0:
        return []
    index = prepared_index if prepared_index is not None else prepare_bm25_index(docs)
    return bm25_search_prepared(query, index, limit=limit, k1=k1, b=b)
