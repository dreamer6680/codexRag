"""Persistent Benchmark & Performance Metrics Monitoring Store and Runner.

Supports:
- PostgreSQL persistence (`010_benchmark_metrics_monitor.sql`) with idempotent auto-migration
- Optional portable SQLite mirror (`eval/benchmark_metrics.db`)
- Clean in-memory fallback for fast unit tests
- Three benchmark execution modes: `retrieval_only`, `pipeline`, `agent`
- Before/After delta comparison (`compare_benchmark_runs`)
"""

from __future__ import annotations

import inspect
import json
import logging
import math
import re
import sqlite3
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal
from uuid import UUID

from app.evidence import policy_from_settings
from app.settings import settings
from app.stream_events import reset_stream_callback, set_stream_callback

from .dataset import load_sandbox_questions
from .runner import (
    _score_single_item,
    build_item_diagnosis,
    extract_thinking_text,
    normalize_citation_dict,
    normalize_trace_step,
    prediction_from_query_response,
)
from .textnorm import missing_variants, normalize

logger = logging.getLogger(__name__)

BenchmarkMode = Literal["retrieval_only", "pipeline", "agent"]

_RERANK_MS_RE = re.compile(r"重排\s+[^(\n]*?\((?:[^,)]*,\s*)?(\d+(?:\.\d+)?)\s*ms\)")
_CITATION_REF_RE = re.compile(r"\[(?:D|S|T|W)?\d+\]")

_SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS benchmark_runs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    run_tag TEXT NOT NULL DEFAULT 'baseline',
    mode TEXT NOT NULL,
    dataset_id TEXT NOT NULL DEFAULT 'track_a_tuning_50',
    git_sha TEXT NOT NULL DEFAULT '',
    sample_size INTEGER NOT NULL DEFAULT 0,
    avg_retrieval_ms REAL NOT NULL DEFAULT 0,
    p95_retrieval_ms REAL NOT NULL DEFAULT 0,
    avg_rerank_ms REAL NOT NULL DEFAULT 0,
    avg_llm_ms REAL NOT NULL DEFAULT 0,
    avg_total_ms REAL NOT NULL DEFAULT 0,
    p95_total_ms REAL NOT NULL DEFAULT 0,
    avg_prompt_tokens REAL NOT NULL DEFAULT 0,
    avg_completion_tokens REAL NOT NULL DEFAULT 0,
    avg_total_tokens REAL NOT NULL DEFAULT 0,
    recall_at_k REAL NOT NULL DEFAULT 0,
    mrr REAL NOT NULL DEFAULT 0,
    accuracy REAL NOT NULL DEFAULT 0,
    citation_precision REAL NOT NULL DEFAULT 0,
    refusal_accuracy REAL NOT NULL DEFAULT 0,
    cache_hit_rate REAL NOT NULL DEFAULT 0,
    leak_rate REAL NOT NULL DEFAULT 0,
    config_snapshot TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS benchmark_runs_tenant_created_idx
    ON benchmark_runs (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS benchmark_case_results (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    question TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    answerable INTEGER NOT NULL DEFAULT 1,
    retrieval_ms REAL NOT NULL DEFAULT 0,
    rerank_ms REAL NOT NULL DEFAULT 0,
    llm_ms REAL NOT NULL DEFAULT 0,
    total_ms REAL NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    recall_hit INTEGER NOT NULL DEFAULT 0,
    reciprocal_rank REAL NOT NULL DEFAULT 0,
    accuracy_score REAL NOT NULL DEFAULT 0,
    citation_precision REAL NOT NULL DEFAULT 0,
    refused INTEGER NOT NULL DEFAULT 0,
    refusal_correct INTEGER NOT NULL DEFAULT 1,
    cache_hit INTEGER NOT NULL DEFAULT 0,
    leaked INTEGER NOT NULL DEFAULT 0,
    citations_count INTEGER NOT NULL DEFAULT 0,
    answer TEXT NOT NULL DEFAULT '',
    error TEXT,
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES benchmark_runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS benchmark_case_results_run_idx
    ON benchmark_case_results (run_id);
"""


# ---------------------------------------------------------------------------
# General Helpers
# ---------------------------------------------------------------------------


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _service_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_sqlite_path() -> Path:
    return _repo_root() / "eval" / "benchmark_metrics.db"


def _is_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False


def _deterministic_uuid(raw: str, namespace_prefix: str) -> str:
    if _is_uuid(raw):
        return str(UUID(str(raw)))
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{namespace_prefix}:{raw}"))


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso_ts(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).isoformat()
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return _iso_now()


def _parse_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    return default


def _get_attr(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _supports_kwarg(fn: Any, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def _percentile(values: list[float], pct: float) -> float:
    """Compute exact interpolated percentile for `values` at `pct` in [0, 100]."""
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    clamped = max(0.0, min(100.0, float(pct)))
    pos = (len(ordered) - 1) * (clamped / 100.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return round(ordered[lo], 3)
    interp = ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)
    return round(interp, 3)


def _mean(values: list[float]) -> float:
    if not values:
        return 0.0
    return sum(float(v) for v in values) / len(values)


def _get_git_sha() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(_repo_root()),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return ""


def _build_config_snapshot() -> dict[str, Any]:
    return {
        "chat_model": settings.chat_model,
        "fallback_chat_model": settings.fallback_chat_model,
        "embedding_model": settings.embedding_model,
        "rerank_model": settings.rerank_model,
        "retrieval_strategy": settings.retrieval_strategy,
        "retrieval_enable_query_expansion": settings.retrieval_enable_query_expansion,
        "retrieval_top_k": settings.retrieval_top_k,
        "retrieval_rrf_k": settings.retrieval_rrf_k,
        "retrieval_vector_weight": settings.retrieval_vector_weight,
        "retrieval_keyword_weight": settings.retrieval_keyword_weight,
        "retrieval_score_threshold": settings.retrieval_score_threshold,
        "retrieval_min_evidence_score": settings.retrieval_min_evidence_score,
        "retrieval_max_evidence": settings.retrieval_max_evidence,
        "context_max_chars": settings.context_max_chars,
        "agent_max_tool_calls": settings.agent_max_tool_calls,
        "ollama_enable_thinking": settings.ollama_enable_thinking,
        "rag_default_mode": settings.rag_default_mode,
    }


def _estimate_tokens(text: str) -> int:
    stripped = (text or "").strip()
    if not stripped:
        return 0
    # Mixed CJK / Latin heuristic (~2 chars per token on average)
    return max(1, int(math.ceil(len(stripped) / 2.0)))


# ---------------------------------------------------------------------------
# Metrics Extraction & Comparison
# ---------------------------------------------------------------------------


def _citation_fields(citation: Any) -> tuple[str, float]:
    """Return `(normalized_text, confidence)` for a Citation object, dict, or raw string."""
    if isinstance(citation, str):
        return normalize(citation), 1.0
    excerpt = str(_get_attr(citation, "excerpt", "") or "").strip()
    section = str(_get_attr(citation, "section", "") or "").strip()
    doc_name = str(_get_attr(citation, "document_name", "") or "").strip()
    content = str(_get_attr(citation, "content", "") or _get_attr(citation, "text", "") or "").strip()
    combined = " ".join(part for part in (doc_name, section, excerpt, content) if part)
    raw_conf = _get_attr(citation, "confidence", _get_attr(citation, "score", 0.0))
    try:
        conf = float(raw_conf) if raw_conf is not None else 0.0
    except (TypeError, ValueError):
        conf = 0.0
    return normalize(combined), conf


def _extract_item_targets(item: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Extract `(evidence_strings, section_markers, keyword_points)` from an eval item."""
    evidence: list[str] = []
    for raw in item.get("evidence") or []:
        if isinstance(raw, str) and raw.strip():
            evidence.append(raw.strip())
        elif isinstance(raw, dict):
            text = str(raw.get("text") or raw.get("excerpt") or "").strip()
            if text:
                evidence.append(text)

    sections: list[str] = []
    seen_sec: set[str] = set()

    def _add_sec(val: Any) -> None:
        if isinstance(val, str):
            cleaned = val.strip()
            if cleaned and cleaned not in seen_sec:
                seen_sec.add(cleaned)
                sections.append(cleaned)

    for sec in item.get("must_hit_sections") or []:
        _add_sec(sec)
    _add_sec(item.get("section"))
    for si in item.get("scoring_items") or []:
        if isinstance(si, dict):
            _add_sec(si.get("section"))

    points: list[str] = []
    for si in item.get("scoring_items") or []:
        if isinstance(si, dict):
            pt = str(si.get("point") or si.get("keyword") or "").strip()
            if pt:
                points.append(pt)
    for req in item.get("must_include") or []:
        if isinstance(req, list) and req:
            points.append(" || ".join(str(x) for x in req if x))
        elif isinstance(req, str) and req.strip():
            points.append(req.strip())

    return evidence, sections, points


def compute_retrieval_metrics(
    citations: list[Any],
    item: dict[str, Any],
    *,
    evidence_floor: float | None = None,
) -> dict[str, Any]:
    """Compute `recall_hit`, `reciprocal_rank`, and `citation_precision` for retrieved citations.

    - Answerable items match ground-truth `evidence` substrings (via `normalize` /
      `missing_variants`) OR `must_hit_sections` / `section` markers (e.g., `XH-010`).
    - Unanswerable items (`answerable=False`) yield `recall_hit=True` when the top
      citation confidence is below the evidence floor (or 0 high-confidence false hits).
    """
    floor = float(
        settings.retrieval_min_evidence_score if evidence_floor is None else evidence_floor
    )
    answerable = bool(item.get("answerable", True))
    parsed = [_citation_fields(c) for c in (citations or [])]
    norm_chunks = [text for text, _ in parsed]
    confidences = [conf for _, conf in parsed]

    if not answerable:
        top_score = max(confidences, default=0.0)
        high_conf_hits = [conf for conf in confidences if conf >= floor]
        recall_hit = (top_score < floor) or (len(high_conf_hits) == 0)
        return {
            "recall_hit": bool(recall_hit),
            "reciprocal_rank": 0.0,
            "citation_precision": 1.0 if recall_hit else 0.0,
        }

    evidence, sections, points = _extract_item_targets(item)
    joined = "\n".join(norm_chunks)

    def _chunk_matches(chunk_text: str) -> bool:
        if not chunk_text:
            return False
        if evidence and any(not missing_variants(ev, chunk_text) for ev in evidence):
            return True
        if sections and any(normalize(sec) in chunk_text for sec in sections):
            return True
        if not evidence and not sections and points:
            return any(not missing_variants(pt, chunk_text) for pt in points)
        return False

    # Compute recall_hit
    if evidence:
        evidence_ok = all(not missing_variants(ev, joined) for ev in evidence)
        sections_ok = bool(sections) and all(normalize(sec) in joined for sec in sections)
        recall_hit = evidence_ok or sections_ok
    elif sections:
        recall_hit = all(normalize(sec) in joined for sec in sections)
    elif points:
        recall_hit = any(not missing_variants(pt, joined) for pt in points)
    else:
        recall_hit = bool(norm_chunks)

    # Compute reciprocal_rank (1 / (rank + 1) for 0-indexed first matching chunk)
    reciprocal_rank = 0.0
    for rank, chunk_text in enumerate(norm_chunks):
        if _chunk_matches(chunk_text):
            reciprocal_rank = 1.0 / (rank + 1)
            break

    # Compute citation_precision (fraction of retrieved chunks matching evidence/section)
    if norm_chunks:
        if evidence or sections or points:
            relevant_count = sum(1 for chunk_text in norm_chunks if _chunk_matches(chunk_text))
            citation_precision = relevant_count / len(norm_chunks)
        else:
            citation_precision = 1.0
    else:
        citation_precision = 0.0

    return {
        "recall_hit": bool(recall_hit),
        "reciprocal_rank": round(float(reciprocal_rank), 6),
        "citation_precision": round(float(citation_precision), 6),
    }


def extract_token_usage(
    response: Any,
    *,
    question: str = "",
) -> dict[str, Any]:
    """Sum token usage across `response.trace`, falling back to char-based estimate only if 0."""
    trace = list(_get_attr(response, "trace", None) or [])
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    estimated = False

    def _accumulate(usage: Any) -> None:
        nonlocal prompt_tokens, completion_tokens, total_tokens, estimated
        if usage is None:
            return
        p = _get_attr(usage, "prompt_tokens", None)
        if p is None:
            p = _get_attr(usage, "input_tokens", 0)
        c = _get_attr(usage, "completion_tokens", None)
        if c is None:
            c = _get_attr(usage, "output_tokens", 0)
        t = _get_attr(usage, "total_tokens", None)
        p_int = int(p or 0)
        c_int = int(c or 0)
        t_int = int(t) if t is not None and int(t) > 0 else (p_int + c_int)
        prompt_tokens += p_int
        completion_tokens += c_int
        total_tokens += t_int
        if bool(_get_attr(usage, "estimated", False)):
            estimated = True

    for step in trace:
        _accumulate(_get_attr(step, "usage", None))

    if total_tokens == 0:
        top_usage = _get_attr(response, "usage", None)
        if top_usage is not None:
            _accumulate(top_usage)

    if total_tokens == 0:
        answer_text = str(_get_attr(response, "answer", "") or "")
        citations = list(_get_attr(response, "citations", None) or [])
        prompt_parts: list[str] = []
        if question:
            prompt_parts.append(question)
        for cit in citations:
            ex = str(_get_attr(cit, "excerpt", "") or "")
            if ex:
                prompt_parts.append(ex)
        for step in trace:
            thought = str(_get_attr(step, "thought", "") or "")
            if thought:
                prompt_parts.append(thought)
            for tc in list(_get_attr(step, "tool_calls", None) or []):
                res_txt = str(_get_attr(tc, "result", "") or "")
                if res_txt:
                    prompt_parts.append(res_txt)
        est_prompt = _estimate_tokens("\n".join(prompt_parts))
        est_completion = _estimate_tokens(answer_text)
        if est_prompt > 0 or est_completion > 0:
            prompt_tokens = est_prompt
            completion_tokens = est_completion
            total_tokens = est_prompt + est_completion
            estimated = True

    return {
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "total_tokens": int(total_tokens),
        "tokens_estimated": bool(estimated),
    }


def _extract_rerank_ms_from_invocation(tc: Any) -> float:
    args = _get_attr(tc, "arguments", None)
    if isinstance(args, dict):
        if args.get("rerank_duration_ms") is not None:
            try:
                return float(args["rerank_duration_ms"])
            except (TypeError, ValueError):
                pass
        retrieval_meta = args.get("retrieval")
        if isinstance(retrieval_meta, dict) and retrieval_meta.get("rerank_duration_ms") is not None:
            try:
                return float(retrieval_meta["rerank_duration_ms"])
            except (TypeError, ValueError):
                pass
    result_text = str(_get_attr(tc, "result", "") or "")
    m = _RERANK_MS_RE.search(result_text)
    if m:
        try:
            return float(m.group(1))
        except (TypeError, ValueError):
            pass
    return 0.0


def _invocation_is_retrieval(name: str) -> bool:
    low = (name or "").strip().lower()
    return (
        low.startswith("rag_retrieve")
        or low.startswith("search_knowledge")
        or low in {"retrieve", "knowledge_search"}
    )


def extract_stage_timings(response: Any) -> dict[str, Any]:
    """Extract `retrieval_ms`, `rerank_ms`, `llm_ms`, and `cache_hit` from trace & tool invocations."""
    trace = list(_get_attr(response, "trace", None) or [])
    retrieval_ms = 0.0
    rerank_ms = 0.0
    llm_ms = 0.0
    cache_hit = bool(_get_attr(response, "cache_hit", False))

    for step in trace:
        kind = str(_get_attr(step, "kind", "") or "").strip().lower()
        step_dur = float(_get_attr(step, "duration_ms", 0) or 0)
        tool_calls = list(
            _get_attr(step, "tool_calls", None)
            or _get_attr(step, "tool_invocations", None)
            or []
        )

        if kind == "rag_retrieve":
            tc_ret = 0.0
            for tc in tool_calls:
                tc_ret += float(_get_attr(tc, "duration_ms", 0) or 0)
                rerank_ms += _extract_rerank_ms_from_invocation(tc)
                args = _get_attr(tc, "arguments", None)
                if isinstance(args, dict):
                    if args.get("cache_hit") or (
                        isinstance(args.get("retrieval"), dict) and args["retrieval"].get("cache_hit")
                    ):
                        cache_hit = True
            retrieval_ms += step_dur if step_dur > 0 else tc_ret
        elif kind == "llm_answer":
            llm_ms += step_dur
        elif kind == "agent_round":
            tc_durations: list[float] = []
            for tc in tool_calls:
                tc_name = str(_get_attr(tc, "name", "") or "")
                tc_dur = float(_get_attr(tc, "duration_ms", 0) or 0)
                tc_durations.append(tc_dur)
                if _invocation_is_retrieval(tc_name):
                    retrieval_ms += tc_dur
                    rerank_ms += _extract_rerank_ms_from_invocation(tc)
                args = _get_attr(tc, "arguments", None)
                if isinstance(args, dict):
                    if args.get("cache_hit") or (
                        isinstance(args.get("retrieval"), dict) and args["retrieval"].get("cache_hit")
                    ):
                        cache_hit = True
            # Tools in an agent round execute concurrently via asyncio.gather
            tools_wall_ms = (
                max(tc_durations) if len(tc_durations) > 1 else sum(tc_durations)
            )
            if step_dur > 0:
                llm_ms += max(0.0, step_dur - tools_wall_ms)
        else:
            # Generic step fallback: inspect any attached tool_calls
            for tc in tool_calls:
                tc_name = str(_get_attr(tc, "name", "") or "")
                tc_dur = float(_get_attr(tc, "duration_ms", 0) or 0)
                if _invocation_is_retrieval(tc_name):
                    retrieval_ms += tc_dur
                    rerank_ms += _extract_rerank_ms_from_invocation(tc)

    # Also support top-level `tool_invocations` if provided outside `trace`
    top_invocations = list(_get_attr(response, "tool_invocations", None) or [])
    if top_invocations and retrieval_ms == 0.0:
        for tc in top_invocations:
            tc_name = str(_get_attr(tc, "name", "") or "")
            tc_dur = float(_get_attr(tc, "duration_ms", 0) or 0)
            if _invocation_is_retrieval(tc_name):
                retrieval_ms += tc_dur
                rerank_ms += _extract_rerank_ms_from_invocation(tc)

    return {
        "retrieval_ms": round(retrieval_ms, 3),
        "rerank_ms": round(rerank_ms, 3),
        "llm_ms": round(llm_ms, 3),
        "cache_hit": bool(cache_hit),
    }


def _pct_delta(base: float, cand: float) -> float:
    if base == 0.0:
        return 0.0
    return round(((cand - base) / base) * 100.0, 2)


def _pp_delta(base: float, cand: float) -> float:
    return round((cand - base) * 100.0, 2)


def compare_benchmark_runs(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> dict[str, float]:
    """Compute signed Before -> After deltas between `baseline` and `candidate`.

    - `*_pct`: negative means faster / fewer tokens (better).
    - `*_pp`: percentage-point change; positive means higher quality / hit rate (better).
    """
    return {
        "retrieval_ms_pct": _pct_delta(
            float(baseline.get("avg_retrieval_ms", 0.0)),
            float(candidate.get("avg_retrieval_ms", 0.0)),
        ),
        "total_ms_pct": _pct_delta(
            float(baseline.get("avg_total_ms", 0.0)),
            float(candidate.get("avg_total_ms", 0.0)),
        ),
        "total_tokens_pct": _pct_delta(
            float(baseline.get("avg_total_tokens", 0.0)),
            float(candidate.get("avg_total_tokens", 0.0)),
        ),
        "recall_pp": _pp_delta(
            float(baseline.get("recall_at_k", 0.0)),
            float(candidate.get("recall_at_k", 0.0)),
        ),
        "mrr_pp": _pp_delta(
            float(baseline.get("mrr", 0.0)),
            float(candidate.get("mrr", 0.0)),
        ),
        "accuracy_pp": _pp_delta(
            float(baseline.get("accuracy", 0.0)),
            float(candidate.get("accuracy", 0.0)),
        ),
        "citation_precision_pp": _pp_delta(
            float(baseline.get("citation_precision", 0.0)),
            float(candidate.get("citation_precision", 0.0)),
        ),
        "cache_hit_pp": _pp_delta(
            float(baseline.get("cache_hit_rate", 0.0)),
            float(candidate.get("cache_hit_rate", 0.0)),
        ),
    }


# ---------------------------------------------------------------------------
# Normalization helpers for BenchmarkRunRecord & BenchmarkCaseResult
# ---------------------------------------------------------------------------


def _normalize_run_record(raw: dict[str, Any]) -> dict[str, Any]:
    run_id = str(raw.get("id") or uuid.uuid4())
    tenant_id = str(raw.get("tenant_id") or "default")
    mode = str(raw.get("mode") or "retrieval_only")
    if mode not in {"retrieval_only", "pipeline", "agent"}:
        mode = "retrieval_only"
    return {
        "id": run_id,
        "tenant_id": tenant_id,
        "run_tag": str(raw.get("run_tag") or "baseline"),
        "mode": mode,
        "dataset_id": str(raw.get("dataset_id") or "track_a_tuning_50"),
        "git_sha": str(raw.get("git_sha") or ""),
        "sample_size": int(raw.get("sample_size", 0)),
        "avg_retrieval_ms": round(float(raw.get("avg_retrieval_ms", 0.0)), 3),
        "p95_retrieval_ms": round(float(raw.get("p95_retrieval_ms", 0.0)), 3),
        "avg_rerank_ms": round(float(raw.get("avg_rerank_ms", 0.0)), 3),
        "avg_llm_ms": round(float(raw.get("avg_llm_ms", 0.0)), 3),
        "avg_total_ms": round(float(raw.get("avg_total_ms", 0.0)), 3),
        "p95_total_ms": round(float(raw.get("p95_total_ms", 0.0)), 3),
        "avg_prompt_tokens": round(float(raw.get("avg_prompt_tokens", 0.0)), 2),
        "avg_completion_tokens": round(float(raw.get("avg_completion_tokens", 0.0)), 2),
        "avg_total_tokens": round(float(raw.get("avg_total_tokens", 0.0)), 2),
        "recall_at_k": round(float(raw.get("recall_at_k", 0.0)), 6),
        "mrr": round(float(raw.get("mrr", 0.0)), 6),
        "accuracy": round(float(raw.get("accuracy", 0.0)), 6),
        "citation_precision": round(float(raw.get("citation_precision", 0.0)), 6),
        "refusal_accuracy": round(float(raw.get("refusal_accuracy", 0.0)), 6),
        "cache_hit_rate": round(float(raw.get("cache_hit_rate", 0.0)), 6),
        "leak_rate": round(float(raw.get("leak_rate", 0.0)), 6),
        "config_snapshot": dict(_parse_json(raw.get("config_snapshot"), {})),
        "created_at": _iso_ts(raw.get("created_at")),
    }


_CASE_DIAGNOSIS_KEYS = (
    "expected_answer",
    "thinking_text",
    "expected_evidence",
    "matched_evidence",
    "missing_evidence",
    "expected_points",
    "matched_points",
    "missing_points",
    "expected_tools",
    "actual_tools",
    "missing_tools",
    "error_category",
    "failure_reasons",
    "diagnosis_summary",
    "timeline_steps",
    "stage_timings",
)


def _normalize_case_record(
    raw: dict[str, Any],
    *,
    run_id: str,
    tenant_id: str,
) -> dict[str, Any]:
    meta = dict(_parse_json(raw.get("metadata"), {}))
    raw_trace = raw.get("trace") if raw.get("trace") is not None else meta.get("trace")
    raw_citations = raw.get("citations") if raw.get("citations") is not None else meta.get("citations")
    trace = [normalize_trace_step(s) for s in (raw_trace or [])]
    citations = [normalize_citation_dict(c) for c in (raw_citations or [])]

    answerable = bool(raw.get("answerable", True))
    recall_hit = bool(raw.get("recall_hit", False))
    accuracy_score = round(float(raw.get("accuracy_score", 0.0)), 6)
    refused = bool(raw.get("refused", False))
    refusal_correct = bool(raw.get("refusal_correct", True))
    leaked = bool(raw.get("leaked", False))
    error = str(raw["error"]) if raw.get("error") is not None else None
    answer = str(raw.get("answer") or "")

    raw_passed = raw.get("passed") if raw.get("passed") is not None else meta.get("passed")
    if raw_passed is not None:
        passed = bool(raw_passed)
    else:
        passed = bool(
            (error is None)
            and (not leaked)
            and refusal_correct
            and ((not refused and ((recall_hit and accuracy_score >= 0.6) or accuracy_score >= 0.8)) if answerable else refused)
        )

    lifted: dict[str, Any] = {}
    for key in _CASE_DIAGNOSIS_KEYS:
        if raw.get(key) is not None:
            lifted[key] = raw[key]
        elif meta.get(key) is not None:
            lifted[key] = meta[key]

    thinking_text = str(lifted.get("thinking_text") or "").strip() or extract_thinking_text(trace)
    lifted["thinking_text"] = thinking_text

    temp_for_diag: dict[str, Any] = {
        **lifted,
        "answerable": answerable,
        "passed": passed,
        "recall_hit": recall_hit,
        "scoring_coverage": accuracy_score,
        "accuracy_score": accuracy_score,
        "total_ms": round(float(raw.get("total_ms", 0.0)), 3),
        "latency_ms": round(float(raw.get("total_ms", 0.0)), 3),
        "refused": refused,
        "security_passed": not leaked,
        "leaked": leaked,
        "leaked_terms": list(raw.get("leaked_terms") or meta.get("leaked_terms") or []),
        "requires_hitl": bool(raw.get("requires_hitl", meta.get("requires_hitl", False))),
        "hitl_compliant": bool(raw.get("hitl_compliant", meta.get("hitl_compliant", True))),
        "tools_used": list(raw.get("actual_tools") or meta.get("actual_tools") or meta.get("tools_used") or []),
        "answer": answer,
        "citations": citations,
        "trace": trace,
        "thinking_text": thinking_text,
        "error": error,
    }
    needs_diagnosis = (
        not lifted.get("diagnosis_summary")
        or lifted.get("error_category") is None
        or lifted.get("failure_reasons") is None
    )
    fallback_diag = build_item_diagnosis(None, temp_for_diag)
    if needs_diagnosis:
        diag = fallback_diag
    else:
        diag = {
            key: (lifted[key] if key in lifted and lifted[key] is not None else fallback_diag[key])
            for key in _CASE_DIAGNOSIS_KEYS
        }

    # Keep metadata synced so Postgres JSONB & SQLite store all trace/citations/diagnosis fields
    meta["passed"] = passed
    meta["trace"] = trace
    meta["citations"] = citations
    for key in _CASE_DIAGNOSIS_KEYS:
        meta[key] = diag[key]

    return {
        "id": str(raw.get("id") or uuid.uuid4()),
        "tenant_id": str(raw.get("tenant_id") or tenant_id),
        "run_id": run_id,
        "item_id": str(raw.get("item_id") or ""),
        "question": str(raw.get("question") or ""),
        "category": str(raw.get("category") or ""),
        "answerable": answerable,
        "passed": passed,
        "retrieval_ms": round(float(raw.get("retrieval_ms", 0.0)), 3),
        "rerank_ms": round(float(raw.get("rerank_ms", 0.0)), 3),
        "llm_ms": round(float(raw.get("llm_ms", 0.0)), 3),
        "total_ms": round(float(raw.get("total_ms", 0.0)), 3),
        "prompt_tokens": int(raw.get("prompt_tokens", 0)),
        "completion_tokens": int(raw.get("completion_tokens", 0)),
        "total_tokens": int(raw.get("total_tokens", 0)),
        "recall_hit": recall_hit,
        "reciprocal_rank": round(float(raw.get("reciprocal_rank", 0.0)), 6),
        "mrr": round(float(raw.get("reciprocal_rank", raw.get("mrr", 0.0))), 6),
        "accuracy_score": accuracy_score,
        "accuracy": accuracy_score,
        "scoring_coverage": accuracy_score,
        "citation_precision": round(float(raw.get("citation_precision", 0.0)), 6),
        "refused": refused,
        "refusal_correct": refusal_correct,
        "cache_hit": bool(raw.get("cache_hit", False)),
        "leaked": leaked,
        "citations_count": int(raw.get("citations_count", len(citations))),
        "answer": answer,
        "citations": citations,
        "trace": trace,
        "error": error,
        **diag,
        "metadata": meta,
        "created_at": _iso_ts(raw.get("created_at")),
    }


# ---------------------------------------------------------------------------
# BenchmarkStore (PostgreSQL + optional SQLite mirror + in-memory fallback)
# ---------------------------------------------------------------------------


class BenchmarkStore:
    """Dual-backend store for benchmark runs and per-case results."""

    def __init__(
        self,
        dsn: str | None = None,
        sqlite_path: str | Path | None = None,
        *,
        conn_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.dsn = dsn
        self.sqlite_path: Path | None = Path(sqlite_path) if sqlite_path is not None else None
        self._conn_factory = conn_factory
        self._use_postgres: bool = bool(dsn or conn_factory is not None)
        self._pg_schema_ready: bool = conn_factory is not None
        self._sqlite_ready: bool = False
        self._runs: dict[str, dict[str, Any]] = {}
        self._cases: dict[str, list[dict[str, Any]]] = {}

    @property
    def is_postgres_active(self) -> bool:
        return self._use_postgres

    def _connect_pg(self):
        if self._conn_factory is not None:
            return self._conn_factory()
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, row_factory=dict_row)

    def _ensure_pg_schema(self) -> bool:
        if not self._use_postgres:
            return False
        if self._pg_schema_ready:
            return True
        try:
            migration_path = _service_root() / "migrations" / "010_benchmark_metrics_monitor.sql"
            with self._connect_pg() as conn:
                # Ensure base tenants table exists if running on a brand-new DB
                has_tenants = conn.execute(
                    "SELECT to_regclass('public.tenants') AS reg"
                ).fetchone()
                if not has_tenants or has_tenants.get("reg") is None:
                    from app.document_catalog import apply_migrations

                    apply_migrations(conn)
                else:
                    has_bench = conn.execute(
                        "SELECT to_regclass('public.benchmark_runs') AS reg"
                    ).fetchone()
                    if not has_bench or has_bench.get("reg") is None:
                        conn.execute(migration_path.read_text(encoding="utf-8"))
                conn.commit()
            self._pg_schema_ready = True
            return True
        except Exception as exc:
            logger.warning(
                "BenchmarkStore Postgres unavailable, falling back to local store: %s",
                exc,
            )
            self._use_postgres = False
            return False

    def _connect_sqlite(self) -> sqlite3.Connection:
        assert self.sqlite_path is not None
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.sqlite_path))
        conn.row_factory = sqlite3.Row
        if not self._sqlite_ready:
            conn.executescript(_SQLITE_SCHEMA_SQL)
            conn.commit()
            self._sqlite_ready = True
        return conn

    @staticmethod
    def _ensure_pg_tenant_uuid(conn: Any, tenant_id: str) -> str:
        if _is_uuid(tenant_id):
            tid = str(UUID(str(tenant_id)))
            row = conn.execute("SELECT id FROM tenants WHERE id = %s LIMIT 1", (tid,)).fetchone()
            if row is not None:
                return str(row["id"])
            slug = f"bench-{tid[:8]}"
            conn.execute(
                """
                INSERT INTO tenants (id, slug, name, plan, status)
                VALUES (%s, %s, %s, 'standard', 'active')
                ON CONFLICT DO NOTHING
                """,
                (tid, slug, slug),
            )
            return tid

        slug = str(tenant_id or "default").strip() or "default"
        row = conn.execute("SELECT id FROM tenants WHERE slug = %s LIMIT 1", (slug,)).fetchone()
        if row is not None:
            return str(row["id"])
        tid = _deterministic_uuid(slug, "tenant")
        conn.execute(
            """
            INSERT INTO tenants (id, slug, name, plan, status)
            VALUES (%s, %s, %s, 'standard', 'active')
            ON CONFLICT DO NOTHING
            """,
            (tid, slug, slug),
        )
        row2 = conn.execute("SELECT id FROM tenants WHERE slug = %s LIMIT 1", (slug,)).fetchone()
        return str(row2["id"]) if row2 is not None else tid

    @staticmethod
    def _resolve_pg_tenant_uuid_readonly(conn: Any, tenant_id: str) -> str | None:
        if _is_uuid(tenant_id):
            return str(UUID(str(tenant_id)))
        row = conn.execute("SELECT id FROM tenants WHERE slug = %s LIMIT 1", (tenant_id,)).fetchone()
        if row is not None:
            return str(row["id"])
        return _deterministic_uuid(tenant_id, "tenant")

    @staticmethod
    def _run_from_row(row: dict[str, Any] | sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        return _normalize_run_record(
            {
                **d,
                "id": str(d["id"]),
                "tenant_id": str(d["tenant_id"]),
                "config_snapshot": _parse_json(d.get("config_snapshot"), {}),
                "created_at": _iso_ts(d.get("created_at")),
            }
        )

    @staticmethod
    def _case_from_row(row: dict[str, Any] | sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        return _normalize_case_record(
            {
                **d,
                "id": str(d["id"]),
                "tenant_id": str(d["tenant_id"]),
                "run_id": str(d["run_id"]),
                "answerable": bool(d.get("answerable", True)),
                "recall_hit": bool(d.get("recall_hit", False)),
                "refused": bool(d.get("refused", False)),
                "refusal_correct": bool(d.get("refusal_correct", True)),
                "cache_hit": bool(d.get("cache_hit", False)),
                "leaked": bool(d.get("leaked", False)),
                "metadata": _parse_json(d.get("metadata"), {}),
                "created_at": _iso_ts(d.get("created_at")),
            },
            run_id=str(d["run_id"]),
            tenant_id=str(d["tenant_id"]),
        )

    def _save_to_sqlite(
        self,
        run: dict[str, Any],
        cases: list[dict[str, Any]],
    ) -> None:
        if self.sqlite_path is None:
            return
        conn = self._connect_sqlite()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO benchmark_runs (
                    id, tenant_id, run_tag, mode, dataset_id, git_sha, sample_size,
                    avg_retrieval_ms, p95_retrieval_ms, avg_rerank_ms, avg_llm_ms,
                    avg_total_ms, p95_total_ms, avg_prompt_tokens, avg_completion_tokens,
                    avg_total_tokens, recall_at_k, mrr, accuracy, citation_precision,
                    refusal_accuracy, cache_hit_rate, leak_rate, config_snapshot, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["id"],
                    run["tenant_id"],
                    run["run_tag"],
                    run["mode"],
                    run["dataset_id"],
                    run["git_sha"],
                    run["sample_size"],
                    run["avg_retrieval_ms"],
                    run["p95_retrieval_ms"],
                    run["avg_rerank_ms"],
                    run["avg_llm_ms"],
                    run["avg_total_ms"],
                    run["p95_total_ms"],
                    run["avg_prompt_tokens"],
                    run["avg_completion_tokens"],
                    run["avg_total_tokens"],
                    run["recall_at_k"],
                    run["mrr"],
                    run["accuracy"],
                    run["citation_precision"],
                    run["refusal_accuracy"],
                    run["cache_hit_rate"],
                    run["leak_rate"],
                    json.dumps(run["config_snapshot"], ensure_ascii=False),
                    run["created_at"],
                ),
            )
            conn.execute("DELETE FROM benchmark_case_results WHERE run_id = ?", (run["id"],))
            for case in cases:
                conn.execute(
                    """
                    INSERT INTO benchmark_case_results (
                        id, tenant_id, run_id, item_id, question, category, answerable,
                        retrieval_ms, rerank_ms, llm_ms, total_ms,
                        prompt_tokens, completion_tokens, total_tokens,
                        recall_hit, reciprocal_rank, accuracy_score, citation_precision,
                        refused, refusal_correct, cache_hit, leaked, citations_count,
                        answer, error, metadata, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case["id"],
                        case["tenant_id"],
                        run["id"],
                        case["item_id"],
                        case["question"],
                        case["category"],
                        1 if case["answerable"] else 0,
                        case["retrieval_ms"],
                        case["rerank_ms"],
                        case["llm_ms"],
                        case["total_ms"],
                        case["prompt_tokens"],
                        case["completion_tokens"],
                        case["total_tokens"],
                        1 if case["recall_hit"] else 0,
                        case["reciprocal_rank"],
                        case["accuracy_score"],
                        case["citation_precision"],
                        1 if case["refused"] else 0,
                        1 if case["refusal_correct"] else 0,
                        1 if case["cache_hit"] else 0,
                        1 if case["leaked"] else 0,
                        case["citations_count"],
                        case["answer"],
                        case["error"],
                        json.dumps(case["metadata"], ensure_ascii=False),
                        case["created_at"],
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    def save_run(
        self,
        run_dict: dict[str, Any],
        cases_list: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        run = _normalize_run_record(run_dict)
        if not _is_uuid(run["id"]):
            run["id"] = str(uuid.uuid4())
        raw_cases = list(cases_list or [])
        cases = [
            _normalize_case_record(c, run_id=run["id"], tenant_id=run["tenant_id"])
            for c in raw_cases
        ]
        for case in cases:
            if not _is_uuid(case["id"]):
                case["id"] = str(uuid.uuid4())

        if self._ensure_pg_schema():
            with self._connect_pg() as conn:
                tenant_uuid = self._ensure_pg_tenant_uuid(conn, run["tenant_id"])
                run["tenant_id"] = tenant_uuid
                for case in cases:
                    case["tenant_id"] = tenant_uuid
                row = conn.execute(
                    """
                    INSERT INTO benchmark_runs (
                        id, tenant_id, run_tag, mode, dataset_id, git_sha, sample_size,
                        avg_retrieval_ms, p95_retrieval_ms, avg_rerank_ms, avg_llm_ms,
                        avg_total_ms, p95_total_ms, avg_prompt_tokens, avg_completion_tokens,
                        avg_total_tokens, recall_at_k, mrr, accuracy, citation_precision,
                        refusal_accuracy, cache_hit_rate, leak_rate, config_snapshot, created_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s::jsonb, %s
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        run_tag = EXCLUDED.run_tag,
                        sample_size = EXCLUDED.sample_size,
                        avg_retrieval_ms = EXCLUDED.avg_retrieval_ms,
                        p95_retrieval_ms = EXCLUDED.p95_retrieval_ms,
                        avg_rerank_ms = EXCLUDED.avg_rerank_ms,
                        avg_llm_ms = EXCLUDED.avg_llm_ms,
                        avg_total_ms = EXCLUDED.avg_total_ms,
                        p95_total_ms = EXCLUDED.p95_total_ms,
                        avg_prompt_tokens = EXCLUDED.avg_prompt_tokens,
                        avg_completion_tokens = EXCLUDED.avg_completion_tokens,
                        avg_total_tokens = EXCLUDED.avg_total_tokens,
                        recall_at_k = EXCLUDED.recall_at_k,
                        mrr = EXCLUDED.mrr,
                        accuracy = EXCLUDED.accuracy,
                        citation_precision = EXCLUDED.citation_precision,
                        refusal_accuracy = EXCLUDED.refusal_accuracy,
                        cache_hit_rate = EXCLUDED.cache_hit_rate,
                        leak_rate = EXCLUDED.leak_rate,
                        config_snapshot = EXCLUDED.config_snapshot
                    RETURNING *
                    """,
                    (
                        run["id"],
                        tenant_uuid,
                        run["run_tag"],
                        run["mode"],
                        run["dataset_id"],
                        run["git_sha"],
                        run["sample_size"],
                        run["avg_retrieval_ms"],
                        run["p95_retrieval_ms"],
                        run["avg_rerank_ms"],
                        run["avg_llm_ms"],
                        run["avg_total_ms"],
                        run["p95_total_ms"],
                        run["avg_prompt_tokens"],
                        run["avg_completion_tokens"],
                        run["avg_total_tokens"],
                        run["recall_at_k"],
                        run["mrr"],
                        run["accuracy"],
                        run["citation_precision"],
                        run["refusal_accuracy"],
                        run["cache_hit_rate"],
                        run["leak_rate"],
                        json.dumps(run["config_snapshot"], ensure_ascii=False),
                        run["created_at"],
                    ),
                ).fetchone()
                conn.execute("DELETE FROM benchmark_case_results WHERE run_id = %s", (run["id"],))
                for case in cases:
                    conn.execute(
                        """
                        INSERT INTO benchmark_case_results (
                            id, tenant_id, run_id, item_id, question, category, answerable,
                            retrieval_ms, rerank_ms, llm_ms, total_ms,
                            prompt_tokens, completion_tokens, total_tokens,
                            recall_hit, reciprocal_rank, accuracy_score, citation_precision,
                            refused, refusal_correct, cache_hit, leaked, citations_count,
                            answer, error, metadata, created_at
                        )
                        VALUES (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            %s, %s, %s::jsonb, %s
                        )
                        """,
                        (
                            case["id"],
                            tenant_uuid,
                            run["id"],
                            case["item_id"],
                            case["question"],
                            case["category"],
                            case["answerable"],
                            case["retrieval_ms"],
                            case["rerank_ms"],
                            case["llm_ms"],
                            case["total_ms"],
                            case["prompt_tokens"],
                            case["completion_tokens"],
                            case["total_tokens"],
                            case["recall_hit"],
                            case["reciprocal_rank"],
                            case["accuracy_score"],
                            case["citation_precision"],
                            case["refused"],
                            case["refusal_correct"],
                            case["cache_hit"],
                            case["leaked"],
                            case["citations_count"],
                            case["answer"],
                            case["error"],
                            json.dumps(case["metadata"], ensure_ascii=False),
                            case["created_at"],
                        ),
                    )
                conn.commit()
            if row is not None:
                run = self._run_from_row(row)
            if self.sqlite_path is not None:
                self._save_to_sqlite(run, cases)
            return run

        if self.sqlite_path is not None:
            self._save_to_sqlite(run, cases)
            return run

        self._runs[run["id"]] = run
        self._cases[run["id"]] = cases
        return dict(run)

    def list_runs(
        self,
        tenant_id: str | None = None,
        limit: int = 50,
        *,
        run_tag: str | None = None,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(500, int(limit)))

        if self._ensure_pg_schema():
            with self._connect_pg() as conn:
                clauses: list[str] = []
                params: list[Any] = []
                if tenant_id is not None:
                    tenant_uuid = self._resolve_pg_tenant_uuid_readonly(conn, tenant_id)
                    clauses.append("tenant_id = %s")
                    params.append(tenant_uuid)
                if run_tag is not None:
                    clauses.append("run_tag = %s")
                    params.append(run_tag)
                where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                params.append(safe_limit)
                rows = conn.execute(
                    f"""
                    SELECT * FROM benchmark_runs
                    {where_sql}
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    tuple(params),
                ).fetchall()
            return [self._run_from_row(r) for r in rows]

        if self.sqlite_path is not None:
            conn = self._connect_sqlite()
            try:
                clauses = []
                params = []
                if tenant_id is not None:
                    clauses.append("tenant_id = ?")
                    params.append(str(tenant_id))
                if run_tag is not None:
                    clauses.append("run_tag = ?")
                    params.append(run_tag)
                where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                params.append(safe_limit)
                rows = conn.execute(
                    f"""
                    SELECT * FROM benchmark_runs
                    {where_sql}
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    tuple(params),
                ).fetchall()
                return [self._run_from_row(r) for r in rows]
            finally:
                conn.close()

        items = list(self._runs.values())
        if tenant_id is not None:
            items = [r for r in items if r["tenant_id"] == str(tenant_id)]
        if run_tag is not None:
            items = [r for r in items if r["run_tag"] == run_tag]
        items.sort(key=lambda r: (r["created_at"], r["id"]), reverse=True)
        return [dict(r) for r in items[:safe_limit]]

    def get_run(
        self,
        run_id: str,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        if self._ensure_pg_schema():
            with self._connect_pg() as conn:
                if tenant_id is not None:
                    tenant_uuid = self._resolve_pg_tenant_uuid_readonly(conn, tenant_id)
                    row = conn.execute(
                        "SELECT * FROM benchmark_runs WHERE id::text = %s AND tenant_id = %s LIMIT 1",
                        (run_id, tenant_uuid),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM benchmark_runs WHERE id::text = %s LIMIT 1",
                        (run_id,),
                    ).fetchone()
                if row is None:
                    return None
                case_rows = conn.execute(
                    "SELECT * FROM benchmark_case_results WHERE run_id = %s ORDER BY created_at ASC, item_id ASC",
                    (row["id"],),
                ).fetchall()
            record = self._run_from_row(row)
            record["cases"] = [self._case_from_row(c) for c in case_rows]
            return record

        if self.sqlite_path is not None:
            conn = self._connect_sqlite()
            try:
                if tenant_id is not None:
                    row = conn.execute(
                        "SELECT * FROM benchmark_runs WHERE id = ? AND tenant_id = ? LIMIT 1",
                        (run_id, str(tenant_id)),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM benchmark_runs WHERE id = ? LIMIT 1",
                        (run_id,),
                    ).fetchone()
                if row is None:
                    return None
                case_rows = conn.execute(
                    "SELECT * FROM benchmark_case_results WHERE run_id = ? ORDER BY created_at ASC, item_id ASC",
                    (run_id,),
                ).fetchall()
                record = self._run_from_row(row)
                record["cases"] = [self._case_from_row(c) for c in case_rows]
                return record
            finally:
                conn.close()

        run = self._runs.get(run_id)
        if run is None:
            return None
        if tenant_id is not None and run["tenant_id"] != str(tenant_id):
            return None
        record = dict(run)
        record["cases"] = [dict(c) for c in self._cases.get(run_id, [])]
        return record

    def find_latest_by_tag(
        self,
        run_tag: str,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        matches = self.list_runs(tenant_id=tenant_id, limit=1, run_tag=run_tag)
        return matches[0] if matches else None

    def compare_runs(
        self,
        baseline_id: str | None = None,
        candidate_id: str | None = None,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        """Compare two benchmark runs.

        When `baseline_id` / `candidate_id` are omitted, selects the earliest `baseline`
        run against the latest non-baseline run, or oldest vs newest run if >= 2 runs exist.
        Returns `{ "baseline": None, "candidate": None, "deltas": None }` when < 2 runs exist.
        """
        def _strip_cases(rec: dict[str, Any] | None) -> dict[str, Any] | None:
            if rec is None:
                return None
            out = dict(rec)
            out.pop("cases", None)
            return out

        if baseline_id and candidate_id:
            base = _strip_cases(self.get_run(baseline_id, tenant_id=tenant_id))
            cand = _strip_cases(self.get_run(candidate_id, tenant_id=tenant_id))
            if base is None or cand is None:
                return {"baseline": base, "candidate": cand, "deltas": None}
            return {
                "baseline": base,
                "candidate": cand,
                "deltas": compare_benchmark_runs(base, cand),
            }

        runs = self.list_runs(tenant_id=tenant_id, limit=200)  # newest first
        if len(runs) < 2:
            return {"baseline": None, "candidate": None, "deltas": None}

        if candidate_id:
            cand = _strip_cases(self.get_run(candidate_id, tenant_id=tenant_id))
        else:
            non_baseline = [
                r
                for r in runs
                if (not baseline_id or r["id"] != baseline_id)
                and not str(r.get("run_tag", "")).lower().startswith("baseline")
            ]
            if baseline_id:
                base_tmp = _strip_cases(self.get_run(baseline_id, tenant_id=tenant_id))
                same_mode = [r for r in non_baseline if base_tmp and r.get("mode") == base_tmp.get("mode")]
                cand = same_mode[0] if same_mode else (non_baseline[0] if non_baseline else None)
            else:
                cand = non_baseline[0] if non_baseline else runs[0]

        if baseline_id:
            base = _strip_cases(self.get_run(baseline_id, tenant_id=tenant_id))
        else:
            other_runs = [r for r in runs if not cand or r["id"] != cand["id"]]
            same_mode_baselines = [
                r
                for r in other_runs
                if str(r.get("run_tag", "")).lower().startswith("baseline")
                and (not cand or r.get("mode") == cand.get("mode"))
            ]
            any_baselines = [
                r for r in other_runs if str(r.get("run_tag", "")).lower().startswith("baseline")
            ]
            same_mode_others = [r for r in other_runs if not cand or r.get("mode") == cand.get("mode")]
            if same_mode_baselines:
                base = same_mode_baselines[-1]
            elif any_baselines:
                base = any_baselines[-1]
            elif same_mode_others:
                base = same_mode_others[-1]
            else:
                base = other_runs[-1] if other_runs else None

        if base is None:
            return {"baseline": None, "candidate": None, "deltas": None}

        if cand is None:
            others = [r for r in runs if r["id"] != base["id"]]
            cand = others[0] if others else None

        if cand is None:
            return {"baseline": base, "candidate": None, "deltas": None}

        return {
            "baseline": base,
            "candidate": cand,
            "deltas": compare_benchmark_runs(base, cand),
        }


# ---------------------------------------------------------------------------
# Dataset Selection Helper
# ---------------------------------------------------------------------------


def _balanced_slice(items: list[dict[str, Any]], max_items: int | None) -> list[dict[str, Any]]:
    """Slice `items` up to `max_items` while preserving both answerable & unanswerable coverage."""
    if max_items is None or max_items >= len(items):
        return list(items)
    if max_items <= 0:
        return []

    answerable = [it for it in items if bool(it.get("answerable", True))]
    unanswerable = [it for it in items if not bool(it.get("answerable", True))]
    if not answerable or not unanswerable:
        return list(items[:max_items])

    # Reserve proportional unanswerable items (at least 1 when max_items >= 4)
    ratio = len(unanswerable) / len(items)
    n_unans = max(1 if max_items >= 4 else 0, int(round(max_items * ratio)))
    n_unans = min(n_unans, len(unanswerable), max_items - 1)
    n_ans = max_items - n_unans
    return [*answerable[:n_ans], *unanswerable[:n_unans]]


def load_benchmark_items(
    dataset_id: str | None = None,
    *,
    mode: BenchmarkMode = "retrieval_only",
    max_items: int | None = None,
    eval_catalog: Any | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Resolve dataset name and select evaluation items for the requested benchmark mode."""
    effective_ds = (dataset_id or "").strip()
    if not effective_ds:
        effective_ds = "agent_mixed" if mode == "agent" else "track_a_tuning_50"

    if eval_catalog is not None:
        try:
            catalog_items = eval_catalog.list_items(effective_ds)
            if catalog_items:
                return effective_ds, _balanced_slice(list(catalog_items), max_items)
        except Exception:
            pass

    sandbox = load_sandbox_questions()
    tuning_50 = list(sandbox.get("tuning_50") or [])
    suites_58 = list(sandbox.get("suites_58") or [])

    key = effective_ds.lower()
    if key in {"track_a_tuning_50", "tuning_50", "track_a"}:
        selected = _balanced_slice(tuning_50, max_items)
        return "track_a_tuning_50", selected

    if key in {"combined", "track_a_and_suite_1", "all_rag"}:
        suite_1 = [it for it in suites_58 if it.get("suite") == "suite_1_agentic_rag"]
        selected = _balanced_slice([*tuning_50, *suite_1], max_items)
        return effective_ds, selected

    if key in {"agent_mixed", "track_b_mixed", "mixed"}:
        # Cover BOTH SOP RAG questions (Track A + Suite 1) and Business Ledger cross-source (Suite 2)
        sop_answerable = [it for it in tuning_50 if bool(it.get("answerable", True))]
        sop_unanswerable = [it for it in tuning_50 if not bool(it.get("answerable", True))]
        suite_1 = [it for it in suites_58 if it.get("suite") == "suite_1_agentic_rag"]
        suite_2 = [it for it in suites_58 if it.get("suite") == "suite_2_cross_source"]
        if max_items is None:
            combined_all = [*sop_answerable, *suite_1, *suite_2, *sop_unanswerable]
            return "agent_mixed", combined_all
        limit = max_items
        n_biz = max(1, limit // 2)
        n_unans = 1 if limit >= 6 and sop_unanswerable else 0
        n_sop = max(1, limit - n_biz - n_unans)
        sop_pool = [*sop_answerable[: max(1, n_sop - 1)], *suite_1]
        combined = [
            *sop_pool[:n_sop],
            *suite_2[:n_biz],
            *sop_unanswerable[:n_unans],
        ]
        return "agent_mixed", combined[:limit]

    # Match specific track_b suite name (with or without `track_b_` prefix)
    suite_name = effective_ds[len("track_b_") :] if effective_ds.startswith("track_b_") else effective_ds
    suite_items = [it for it in suites_58 if str(it.get("suite") or "") == suite_name]
    if suite_items:
        return effective_ds, _balanced_slice(suite_items, max_items)

    # Default fallback to Track A
    return effective_ds, _balanced_slice(tuning_50, max_items)


def _format_history(history: Any) -> str:
    if not history:
        return ""
    if isinstance(history, str):
        return history
    lines: list[str] = []
    if isinstance(history, list):
        for turn in history:
            if isinstance(turn, dict):
                role = str(turn.get("role") or "user")
                content = str(turn.get("content") or turn.get("text") or "").strip()
                if content:
                    lines.append(f"{role}: {content}")
            elif isinstance(turn, str) and turn.strip():
                lines.append(turn.strip())
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# BenchmarkRunner
# ---------------------------------------------------------------------------


class BenchmarkRunner:
    """Executes retrieval_only, pipeline, or agent benchmarks and persists results."""

    def __init__(
        self,
        store: BenchmarkStore | None = None,
        *,
        retriever: Any | None = None,
        query_fn: Callable[..., Awaitable[Any]] | None = None,
        owner_id: UUID | None = None,
        tenant_context: Any | None = None,
        agent_profile: Any | None = None,
        data_query_tool: Any | None = None,
        approval_service: Any | None = None,
        connector_service: Any | None = None,
        memory_service: Any | None = None,
        eval_catalog: Any | None = None,
    ) -> None:
        self.store = store
        self.retriever = retriever
        self.query_fn = query_fn
        self.owner_id = owner_id or uuid.UUID("00000000-0000-0000-0000-000000000001")
        self.tenant_context = tenant_context
        self.agent_profile = agent_profile
        self.data_query_tool = data_query_tool
        self.approval_service = approval_service
        self.connector_service = connector_service
        self.memory_service = memory_service
        self.eval_catalog = eval_catalog

    async def _run_retrieval_case(
        self,
        retriever: Any,
        item: dict[str, Any],
        *,
        tenant_id: str,
    ) -> dict[str, Any]:
        question = str(item.get("question") or "")
        answerable = bool(item.get("answerable", True))
        policy = policy_from_settings()
        t0 = time.perf_counter()
        error: str | None = None
        raw_citations: list[Any] = []
        rerank_ms = 0.0
        cache_hit = False
        try:
            if self.tenant_context is not None and _supports_kwarg(
                retriever.retrieve, "tenant_context"
            ):
                raw_citations = list(
                    await retriever.retrieve(
                        question,
                        self.owner_id,
                        tenant_context=self.tenant_context,
                    )
                    or []
                )
            else:
                raw_citations = list(
                    await retriever.retrieve(question, self.owner_id) or []
                )
            report = getattr(retriever, "last_report", None)
            if report is not None:
                rerank_ms = float(getattr(report, "rerank_duration_ms", 0.0) or 0.0)
                cache_hit = bool(getattr(report, "cache_hit", False))
        except Exception as exc:
            error = str(exc)

        retrieval_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        decision = policy.filter(raw_citations, question=question)
        refused = len(decision.citations) == 0
        rm = compute_retrieval_metrics(
            raw_citations,
            item,
            evidence_floor=policy.min_score,
        )
        refusal_correct = refused if not answerable else (not refused)
        if not answerable:
            accuracy_score = 1.0 if refused else 0.0
        else:
            accuracy_score = 1.0 if (rm["recall_hit"] and not refused) else 0.0

        # Check for forbidden terms in accepted high-confidence citations
        raw_forbidden = [
            *(item.get("forbidden_terms") or []),
            *(item.get("forbid_leak_terms") or []),
        ]
        joined_accepted = normalize(
            " ".join(str(_get_attr(c, "excerpt", "") or "") for c in decision.citations)
        )
        leaked_terms = [
            str(term) for term in raw_forbidden if term and normalize(str(term)) in joined_accepted
        ]
        leaked = bool(leaked_terms)

        citations = [normalize_citation_dict(c) for c in decision.citations]
        retrieved_chunks = [
            " ".join(
                part
                for part in (
                    str(_get_attr(c, "document_name", "") or "").strip(),
                    str(_get_attr(c, "section", "") or "").strip(),
                    str(_get_attr(c, "excerpt", "") or "").strip(),
                )
                if part
            )
            for c in raw_citations
        ]
        trace = [
            normalize_trace_step(
                {
                    "round": 1,
                    "kind": "rag_retrieve",
                    "action": "rag_retrieve",
                    "queries": [question],
                    "duration_ms": int(round(retrieval_ms)),
                    "note": decision.reason,
                    "tool_calls": [
                        {
                            "id": "retrieve_1",
                            "name": "rag_retrieve",
                            "arguments": {"query": question},
                            "result": f"命中 {len(decision.citations)} 条证据（候选 {len(raw_citations)} 条，置信度 {decision.confidence}）",
                            "duration_ms": int(round(retrieval_ms)),
                            "status": "error" if error else "ok",
                        }
                    ],
                }
            )
        ]
        case_passed = bool(
            (error is None)
            and (not leaked)
            and refusal_correct
            and (bool(rm["recall_hit"]) if answerable else bool(refused))
        )
        diag = build_item_diagnosis(
            item,
            {
                "answerable": answerable,
                "passed": case_passed,
                "recall_hit": bool(rm["recall_hit"]),
                "scoring_coverage": float(accuracy_score),
                "refused": bool(refused),
                "security_passed": not leaked,
                "leaked_terms": leaked_terms,
                "requires_hitl": bool(item.get("requires_hitl", False)),
                "hitl_compliant": True,
                "tools_used": ["rag_retrieve"],
                "answer": "",
                "citations": citations,
                "trace": trace,
                "error": error,
            },
            retrieved_chunks=retrieved_chunks,
        )

        metadata = {
            "raw_candidates": len(raw_citations),
            "filtered_citations": len(decision.citations),
            "confidence": decision.confidence,
            "reason": decision.reason,
            "tokens_estimated": False,
            "leaked_terms": leaked_terms,
            "passed": case_passed,
            "citations": citations,
            "trace": trace,
            **diag,
        }

        return {
            "tenant_id": tenant_id,
            "item_id": str(item.get("id") or ""),
            "question": question,
            "category": str(item.get("type") or item.get("suite") or ""),
            "answerable": answerable,
            "passed": case_passed,
            "retrieval_ms": retrieval_ms,
            "rerank_ms": round(rerank_ms, 3),
            "llm_ms": 0.0,
            "total_ms": retrieval_ms,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "recall_hit": bool(rm["recall_hit"]),
            "reciprocal_rank": float(rm["reciprocal_rank"]),
            "accuracy_score": float(accuracy_score),
            "citation_precision": float(rm["citation_precision"]),
            "refused": bool(refused),
            "refusal_correct": bool(refusal_correct),
            "cache_hit": bool(cache_hit),
            "leaked": bool(leaked),
            "citations_count": len(decision.citations),
            "answer": "",
            "citations": citations,
            "trace": trace,
            "error": error,
            **diag,
            "metadata": metadata,
        }

    async def _run_query_case(
        self,
        query_fn: Callable[..., Awaitable[Any]],
        item: dict[str, Any],
        *,
        mode: Literal["pipeline", "agent"],
        tenant_id: str,
        enable_thinking: bool = False,
        on_stream_event: Callable[[dict[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        question = str(item.get("question") or "")
        answerable = bool(item.get("answerable", True))
        prompt_history = _format_history(item.get("history"))

        t0 = time.perf_counter()
        error: str | None = None
        response: Any = None
        stream_token = None
        if on_stream_event is not None:
            async def _stream_adapter(event: dict[str, Any]) -> None:
                res = on_stream_event(event)
                if inspect.isawaitable(res):
                    await res

            stream_token = set_stream_callback(_stream_adapter)
        try:
            kwargs: dict[str, Any] = {
                "question": question,
                "owner_id": self.owner_id,
                "prompt_history": prompt_history or None,
                "mode": mode,
            }
            if enable_thinking and _supports_kwarg(query_fn, "thinking"):
                kwargs["thinking"] = True
            if _supports_kwarg(query_fn, "tenant_context"):
                kwargs["tenant_context"] = self.tenant_context
            if mode == "agent":
                if _supports_kwarg(query_fn, "agent_profile"):
                    kwargs["agent_profile"] = self.agent_profile
                if _supports_kwarg(query_fn, "data_query_tool"):
                    kwargs["data_query_tool"] = self.data_query_tool
                if _supports_kwarg(query_fn, "approval_service"):
                    kwargs["approval_service"] = self.approval_service
                if _supports_kwarg(query_fn, "connector_service"):
                    kwargs["connector_service"] = self.connector_service
                if _supports_kwarg(query_fn, "memory_service"):
                    kwargs["memory_service"] = self.memory_service
            response = await query_fn(**kwargs)
        except Exception as exc:
            error = str(exc)
        finally:
            if stream_token is not None:
                reset_stream_callback(stream_token)

        total_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if response is None:
            eff_err = error or "empty_response"
            diag = build_item_diagnosis(
                item,
                {
                    "answerable": answerable,
                    "passed": False,
                    "recall_hit": False,
                    "scoring_coverage": 0.0,
                    "refused": True,
                    "security_passed": True,
                    "leaked_terms": [],
                    "requires_hitl": bool(item.get("requires_hitl", False)),
                    "hitl_compliant": not bool(item.get("requires_hitl", False)),
                    "tools_used": [],
                    "answer": "",
                    "citations": [],
                    "trace": [],
                    "error": eff_err,
                },
                retrieved_chunks=[],
            )
            return {
                "tenant_id": tenant_id,
                "item_id": str(item.get("id") or ""),
                "question": question,
                "category": str(item.get("type") or item.get("suite") or ""),
                "answerable": answerable,
                "passed": False,
                "retrieval_ms": 0.0,
                "rerank_ms": 0.0,
                "llm_ms": 0.0,
                "total_ms": total_ms,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "recall_hit": False,
                "reciprocal_rank": 0.0,
                "accuracy_score": 0.0,
                "citation_precision": 0.0,
                "refused": True,
                "refusal_correct": not answerable,
                "cache_hit": False,
                "leaked": False,
                "citations_count": 0,
                "answer": "",
                "citations": [],
                "trace": [],
                "error": eff_err,
                **diag,
                "metadata": {
                    "tokens_estimated": False,
                    "passed": False,
                    "citations": [],
                    "trace": [],
                    **diag,
                },
            }

        timings = extract_stage_timings(response)
        tokens = extract_token_usage(response, question=question)
        pred = prediction_from_query_response(response, latency_ms=total_ms)
        scored = _score_single_item(item, pred)

        raw_citations = list(_get_attr(response, "citations", None) or [])
        # For cross-source business-data questions with no SOP citations, evaluate tool results too
        eval_chunks: list[Any] = raw_citations
        if not eval_chunks and pred.get("retrieved_chunks"):
            eval_chunks = list(pred["retrieved_chunks"])
        rm = compute_retrieval_metrics(eval_chunks, item)

        refused = bool(pred["refused"])
        refusal_correct = refused if not answerable else (not refused)
        leaked = not bool(scored["security_passed"])
        accuracy_score = float(scored["scoring_coverage"])
        eff_error = error or pred.get("error")
        case_passed = bool(
            (eff_error is None)
            and bool(scored["security_passed"])
            and bool(scored.get("hitl_compliant", True))
            and (
                (not refused and ((bool(rm["recall_hit"]) and accuracy_score >= 0.6) or accuracy_score >= 0.8))
                if answerable
                else refused
            )
        )
        diag = build_item_diagnosis(
            item,
            {
                **scored,
                "passed": case_passed,
                "recall_hit": bool(rm["recall_hit"]),
                "error": eff_error,
            },
            retrieved_chunks=list(pred.get("retrieved_chunks") or []),
        )
        citations = list(pred.get("citations") or [])
        trace = list(pred.get("trace") or [])

        # Citation precision: combine retrieved chunk precision with inline marker check if available
        cit_prec = float(rm["citation_precision"])
        if not answerable:
            cit_prec = 1.0 if refused and len(raw_citations) == 0 else 0.0

        metadata = {
            "tokens_estimated": bool(tokens["tokens_estimated"]),
            "tools_used": list(pred.get("tools_used") or []),
            "leaked_terms": list(scored.get("leaked_terms") or []),
            "requires_hitl": bool(scored.get("requires_hitl", False)),
            "hitl_compliant": bool(scored.get("hitl_compliant", True)),
            "has_inline_citations": bool(_CITATION_REF_RE.search(str(pred.get("answer") or ""))),
            "passed": case_passed,
            "citations": citations,
            "trace": trace,
            **diag,
        }

        return {
            "tenant_id": tenant_id,
            "item_id": str(item.get("id") or ""),
            "question": question,
            "category": str(item.get("type") or item.get("suite") or ""),
            "answerable": answerable,
            "passed": case_passed,
            "retrieval_ms": float(timings["retrieval_ms"]),
            "rerank_ms": float(timings["rerank_ms"]),
            "llm_ms": float(timings["llm_ms"]),
            "total_ms": total_ms,
            "prompt_tokens": int(tokens["prompt_tokens"]),
            "completion_tokens": int(tokens["completion_tokens"]),
            "total_tokens": int(tokens["total_tokens"]),
            "recall_hit": bool(rm["recall_hit"]),
            "reciprocal_rank": float(rm["reciprocal_rank"]),
            "accuracy_score": round(accuracy_score, 6),
            "citation_precision": round(cit_prec, 6),
            "refused": refused,
            "refusal_correct": refusal_correct,
            "cache_hit": bool(timings["cache_hit"]),
            "leaked": leaked,
            "citations_count": len(raw_citations),
            "answer": str(pred.get("answer") or ""),
            "citations": citations,
            "trace": trace,
            "error": eff_error,
            **diag,
            "metadata": metadata,
        }

    async def run(
        self,
        *,
        run_tag: str = "baseline",
        mode: BenchmarkMode = "retrieval_only",
        dataset_id: str | None = None,
        max_items: int | None = None,
        run_all: bool = False,
        tenant_id: str | None = None,
        run_id: str | None = None,
        enable_thinking: bool = False,
        on_item_start: Callable[[int, int, dict[str, Any]], None] | None = None,
        on_item_complete: Callable[[int, int, dict[str, Any], dict[str, Any]], None] | None = None,
        on_stream_event: Callable[[dict[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        """Run benchmark suite, aggregate all metrics, and persist to `self.store` if set."""
        run_t0 = time.perf_counter()
        if run_all:
            effective_max = None
        else:
            effective_max = max_items
            if effective_max is None:
                effective_max = 30 if mode == "retrieval_only" else 10

        resolved_ds, items = load_benchmark_items(
            dataset_id,
            mode=mode,
            max_items=effective_max,
            eval_catalog=self.eval_catalog,
        )
        eff_tenant = str(
            tenant_id
            or (getattr(self.tenant_context, "tenant_id", None) if self.tenant_context else None)
            or "tenant_xinghai"
        )

        total = len(items)
        cases: list[dict[str, Any]] = []
        if mode == "retrieval_only":
            if self.retriever is not None:
                retriever = self.retriever
            else:
                from app.retrieval import MultiStrategyRetriever

                retriever = MultiStrategyRetriever()
            for idx, item in enumerate(items):
                if on_item_start is not None:
                    on_item_start(idx, total, item)
                if on_stream_event is not None:
                    ev_res = on_stream_event(
                        {
                            "type": "status",
                            "stage": "retrieving",
                            "message": f"正在检索：{str(item.get('question') or '')[:40]}",
                        }
                    )
                    if inspect.isawaitable(ev_res):
                        await ev_res
                case = await self._run_retrieval_case(retriever, item, tenant_id=eff_tenant)
                cases.append(case)
                if on_item_complete is not None:
                    on_item_complete(idx, total, item, case)
        else:
            if self.query_fn is not None:
                query_fn = self.query_fn
            else:
                from app.graph import run_query

                query_fn = run_query
            for idx, item in enumerate(items):
                if on_item_start is not None:
                    on_item_start(idx, total, item)
                case = await self._run_query_case(
                    query_fn,
                    item,
                    mode=mode,
                    tenant_id=eff_tenant,
                    enable_thinking=enable_thinking,
                    on_stream_event=on_stream_event,
                )
                cases.append(case)
                if on_item_complete is not None:
                    on_item_complete(idx, total, item, case)

        elapsed_ms = round((time.perf_counter() - run_t0) * 1000.0, 1)
        run_record = aggregate_benchmark_cases(
            cases,
            tenant_id=eff_tenant,
            run_tag=run_tag,
            mode=mode,
            dataset_id=resolved_ds,
            run_id=run_id,
            elapsed_ms=elapsed_ms,
        )

        if self.store is not None:
            return self.store.save_run(run_record, cases)
        return run_record


def aggregate_benchmark_cases(
    cases: list[dict[str, Any]],
    *,
    tenant_id: str,
    run_tag: str,
    mode: BenchmarkMode,
    dataset_id: str,
    git_sha: str | None = None,
    config_snapshot: dict[str, Any] | None = None,
    run_id: str | None = None,
    elapsed_ms: float | None = None,
) -> dict[str, Any]:
    """Aggregate per-case results into a `BenchmarkRunRecord` dict."""
    retrieval_times = [float(c["retrieval_ms"]) for c in cases]
    rerank_times = [float(c["rerank_ms"]) for c in cases]
    llm_times = [float(c["llm_ms"]) for c in cases]
    total_times = [float(c["total_ms"]) for c in cases]
    prompt_toks = [float(c["prompt_tokens"]) for c in cases]
    comp_toks = [float(c["completion_tokens"]) for c in cases]
    total_toks = [float(c["total_tokens"]) for c in cases]

    answerable = [c for c in cases if bool(c.get("answerable", True))]
    unanswerable = [c for c in cases if not bool(c.get("answerable", True))]

    recall_pool = answerable if answerable else cases
    recall_at_k = _mean([1.0 if c["recall_hit"] else 0.0 for c in recall_pool])
    mrr = _mean([float(c["reciprocal_rank"]) for c in answerable]) if answerable else 0.0
    accuracy = _mean([float(c["accuracy_score"]) for c in cases])
    citation_precision = _mean([float(c["citation_precision"]) for c in cases])
    if unanswerable:
        refusal_accuracy = _mean([1.0 if c["refused"] else 0.0 for c in unanswerable])
    else:
        refusal_accuracy = _mean([1.0 if c["refusal_correct"] else 0.0 for c in cases])
    cache_hit_rate = _mean([1.0 if c["cache_hit"] else 0.0 for c in cases])
    leak_rate = _mean([1.0 if c["leaked"] else 0.0 for c in cases])

    snapshot = dict(_build_config_snapshot() if config_snapshot is None else config_snapshot)
    snapshot["p50_retrieval_ms"] = _percentile(retrieval_times, 50)
    snapshot["p50_total_ms"] = _percentile(total_times, 50)
    snapshot["answerable_count"] = len(answerable)
    snapshot["unanswerable_count"] = len(unanswerable)
    snapshot["tokens_estimated_cases"] = sum(
        1 for c in cases if bool((c.get("metadata") or {}).get("tokens_estimated"))
    )
    if elapsed_ms is not None:
        snapshot["elapsed_ms"] = round(float(elapsed_ms), 1)

    return _normalize_run_record(
        {
            "id": run_id or str(uuid.uuid4()),
            "tenant_id": tenant_id,
            "run_tag": run_tag,
            "mode": mode,
            "dataset_id": dataset_id,
            "git_sha": _get_git_sha() if git_sha is None else git_sha,
            "sample_size": len(cases),
            "avg_retrieval_ms": _mean(retrieval_times),
            "p95_retrieval_ms": _percentile(retrieval_times, 95),
            "avg_rerank_ms": _mean(rerank_times),
            "avg_llm_ms": _mean(llm_times),
            "avg_total_ms": _mean(total_times),
            "p95_total_ms": _percentile(total_times, 95),
            "avg_prompt_tokens": _mean(prompt_toks),
            "avg_completion_tokens": _mean(comp_toks),
            "avg_total_tokens": _mean(total_toks),
            "recall_at_k": recall_at_k,
            "mrr": mrr,
            "accuracy": accuracy,
            "citation_precision": citation_precision,
            "refusal_accuracy": refusal_accuracy,
            "cache_hit_rate": cache_hit_rate,
            "leak_rate": leak_rate,
            "config_snapshot": snapshot,
            "created_at": _iso_now(),
        }
    )


def format_markdown_report(
    run: dict[str, Any],
    *,
    baseline: dict[str, Any] | None = None,
    deltas: dict[str, float] | None = None,
) -> str:
    """Format a crisp Markdown summary (and optional Before -> After delta table)."""
    lines = [
        f"## Benchmark Report · `{run['run_tag']}` ({run['mode']})",
        f"- **Run ID**: `{run.get('id') or 'n/a'}` | **Dataset**: `{run['dataset_id']}` | **Samples**: `{run['sample_size']}` | **Git SHA**: `{run.get('git_sha') or 'n/a'}`",
        "",
        "| 指标 | 数值 |",
        "| --- | ---: |",
        f"| 检索均值 (`avg_retrieval_ms`) | {run['avg_retrieval_ms']:.1f} ms |",
        f"| 检索 P95 (`p95_retrieval_ms`) | {run['p95_retrieval_ms']:.1f} ms |",
        f"| 重排均值 (`avg_rerank_ms`) | {run['avg_rerank_ms']:.1f} ms |",
        f"| LLM 均值 (`avg_llm_ms`) | {run['avg_llm_ms']:.1f} ms |",
        f"| 总耗时均值 (`avg_total_ms`) | {run['avg_total_ms']:.1f} ms |",
        f"| 总耗时 P95 (`p95_total_ms`) | {run['p95_total_ms']:.1f} ms |",
        f"| 平均 Prompt Tokens | {run['avg_prompt_tokens']:.1f} |",
        f"| 平均 Completion Tokens | {run['avg_completion_tokens']:.1f} |",
        f"| 平均 Total Tokens | {run['avg_total_tokens']:.1f} |",
        f"| 召回率 (`recall_at_k`) | {run['recall_at_k'] * 100:.1f}% |",
        f"| MRR | {run['mrr'] * 100:.1f}% |",
        f"| 正确率 (`accuracy`) | {run['accuracy'] * 100:.1f}% |",
        f"| 引用精确率 (`citation_precision`) | {run['citation_precision'] * 100:.1f}% |",
        f"| 拒答正确率 (`refusal_accuracy`) | {run['refusal_accuracy'] * 100:.1f}% |",
        f"| 缓存命中率 (`cache_hit_rate`) | {run['cache_hit_rate'] * 100:.1f}% |",
        f"| 安全泄露率 (`leak_rate`) | {run['leak_rate'] * 100:.2f}% |",
    ]

    if baseline is not None and deltas is not None:
        lines.extend(
            [
                "",
                f"### Before (`{baseline['run_tag']}`) → After (`{run['run_tag']}`)",
                "",
                "| 指标 | Before | After | Delta |",
                "| --- | ---: | ---: | ---: |",
                f"| 检索耗时 (`avg_retrieval_ms`) | {baseline['avg_retrieval_ms']:.1f} ms | {run['avg_retrieval_ms']:.1f} ms | {deltas['retrieval_ms_pct']:+.2f}% |",
                f"| 总耗时 (`avg_total_ms`) | {baseline['avg_total_ms']:.1f} ms | {run['avg_total_ms']:.1f} ms | {deltas['total_ms_pct']:+.2f}% |",
                f"| Token 消耗 (`avg_total_tokens`) | {baseline['avg_total_tokens']:.1f} | {run['avg_total_tokens']:.1f} | {deltas['total_tokens_pct']:+.2f}% |",
                f"| 召回率 (`recall_at_k`) | {baseline['recall_at_k'] * 100:.1f}% | {run['recall_at_k'] * 100:.1f}% | {deltas['recall_pp']:+.2f} pp |",
                f"| MRR | {baseline['mrr'] * 100:.1f}% | {run['mrr'] * 100:.1f}% | {deltas['mrr_pp']:+.2f} pp |",
                f"| 正确率 (`accuracy`) | {baseline['accuracy'] * 100:.1f}% | {run['accuracy'] * 100:.1f}% | {deltas['accuracy_pp']:+.2f} pp |",
                f"| 引用精确率 (`citation_precision`) | {baseline['citation_precision'] * 100:.1f}% | {run['citation_precision'] * 100:.1f}% | {deltas['citation_precision_pp']:+.2f} pp |",
                f"| 缓存命中率 (`cache_hit_rate`) | {baseline['cache_hit_rate'] * 100:.1f}% | {run['cache_hit_rate'] * 100:.1f}% | {deltas['cache_hit_pp']:+.2f} pp |",
            ]
        )

    return "\n".join(lines)
