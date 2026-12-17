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


def bm25_search(
    query: str,
    docs: Sequence[KeywordDoc],
    *,
    limit: int = 12,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[Citation]:
    """Run Okapi BM25 + exact-phrase bonus over docs and return calibrated Citations."""
    if limit <= 0 or not docs:
        return []

    query_tokens = tokenize(query, remove_fillers=True)
    if not query_tokens:
        query_tokens = tokenize(query, remove_fillers=False)
    if not query_tokens:
        return []

    eligible_docs = [doc for doc in docs if doc.chunk_confidence >= 0.7 and doc.text.strip()]
    if not eligible_docs:
        return []

    unique_query_terms = list(dict.fromkeys(query_tokens))
    query_term_set = set(unique_query_terms)

    doc_term_freqs: list[Counter[str]] = []
    doc_lengths: list[int] = []
    doc_freq: Counter[str] = Counter()

    for doc in eligible_docs:
        terms = tokenize(doc.text, remove_fillers=False)
        counts = Counter(terms)
        doc_term_freqs.append(counts)
        doc_lengths.append(len(terms))
        for term in query_term_set:
            if counts.get(term, 0) > 0:
                doc_freq[term] += 1

    corpus_size = len(eligible_docs)
    avg_doc_len = sum(doc_lengths) / corpus_size if corpus_size else 0.0
    if avg_doc_len <= 0.0:
        return []

    idf: dict[str, float] = {}
    for term in unique_query_terms:
        df = doc_freq.get(term, 0)
        if df > 0:
            idf[term] = math.log((corpus_size - df + 0.5) / (df + 0.5) + 1.0)

    if not idf:
        return []

    segments = extract_significant_segments(query)
    total_seg_weight = sum(len(seg) for seg in segments)
    total_unique = len(unique_query_terms)

    scored: list[tuple[float, float, KeywordDoc]] = []
    for doc, counts, dl in zip(eligible_docs, doc_term_freqs, doc_lengths):
        if dl == 0:
            continue
        matched_unique = 0
        bm25_raw = 0.0
        denom_base = k1 * (1.0 - b + b * (dl / avg_doc_len))
        for term in unique_query_terms:
            tf = counts.get(term, 0)
            if tf <= 0:
                continue
            matched_unique += 1
            bm25_raw += idf.get(term, 0.0) * (tf * (k1 + 1.0)) / (tf + denom_base)

        if matched_unique == 0 or bm25_raw <= 0.0:
            continue

        phrase_ratio = 0.0
        if segments and total_seg_weight > 0:
            doc_lower = " ".join(doc.text.lower().split())
            matched_seg_weight = sum(len(seg) for seg in segments if seg in doc_lower)
            phrase_ratio = matched_seg_weight / total_seg_weight

        coverage = matched_unique / total_unique
        # Exact-phrase bonus boosts verbatim entity/code matches while keeping
        # single-token incidental overlaps bounded by query coverage.
        boosted_bm25 = bm25_raw + 2.0 * phrase_ratio * coverage
        magnitude = boosted_bm25 / (boosted_bm25 + 2.5)
        calibrated = (0.45 * coverage + 0.55 * math.sqrt(coverage) * magnitude) * (
            0.92 + 0.08 * phrase_ratio
        )
        calibrated = min(1.0, max(0.0, round(calibrated, 4)))
        scored.append((calibrated, boosted_bm25, doc))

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
