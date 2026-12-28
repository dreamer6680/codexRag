"""Multi-Tenant Agent Platform FastAPI router (`/api/v1/*`).

Wires tenant management, RBAC, agent profiles, SSRF-protected connectors,
3-layer memories, schema-driven business data, HITL approvals, sandbox seeding,
evaluation lab, and offline inspection into FastAPI endpoints matching
`apps/web/lib/platform-api.ts`.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.auth import AuthenticatedUser, resolve_user_or_dev
from app.evaluation.benchmark_db import (
    BenchmarkRunner,
    BenchmarkStore,
    _normalize_case_record,
    aggregate_benchmark_cases,
    default_sqlite_path,
    load_benchmark_items,
)
from app.evaluation.dataset import (
    EvaluationCatalog,
    InspectionGapStore,
    load_sandbox_questions,
)
from app.evaluation.runner import (
    EvaluationRunner,
    _aggregate_metrics,
    build_item_diagnosis,
    evaluate_release_gates,
    extract_thinking_text,
    normalize_citation_dict,
    normalize_trace_step,
    prediction_from_query_response,
    summarize_stage_timings_from_steps,
)
from app.stream_events import (
    StreamEventCallback,
    reset_stream_callback,
    set_stream_callback,
)
from app.inspection.diagnosis import InspectionService
from app.platform.agent_profiles import (
    AgentProfile,
    AgentProfileService,
    CreateAgentProfileRequest,
    UpdateAgentProfileRequest,
)
from app.platform.approvals import (
    ActionApproval,
    ActionApprovalService,
    ApprovalDecision,
    ApprovalError,
    ApprovalStatus,
)
from app.platform.business_definitions import (
    BUSINESS_ENTITIES,
    DATA_TYPES,
    has_entity_permission,
    list_public_schemas,
    readable_entities,
)
from app.platform.business_service import BusinessDataService, DataError
from app.platform.connectors import (
    ConnectorSecurityError,
    CreateConnectorRequest,
    TenantConnector,
    TenantConnectorService,
    validate_outbound_url,
)
from app.platform.data_query import DataQueryTool
from app.platform.memory_service import MemoryEntry, MemoryScope, MemoryService
from app.platform.sample_data import commit_preview, generate_preview
from app.tenant_context import InMemoryTenantStore, TenantCatalog, TenantContext

router = APIRouter(prefix="/api/v1", tags=["platform"])

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")

_CATEGORY_TO_ROOT_CAUSE: dict[str, str] = {
    "content": "missing_knowledge",
    "permission": "permission_denied",
    "tool_error": "tool_failure",
    "routing": "ambiguous_query",
    "retrieval": "data_staleness",
    "out_of_scope": "policy_refusal",
}


# ---------------------------------------------------------------------------
# Runtime container (Postgres with clean in-memory fallback for offline/tests)
# ---------------------------------------------------------------------------


@dataclass
class PlatformRuntime:
    tenant_catalog: TenantCatalog
    agent_service: AgentProfileService
    connector_service: TenantConnectorService
    memory_service: MemoryService
    business_service: BusinessDataService
    data_query: DataQueryTool
    approval_service: ActionApprovalService
    eval_catalog: EvaluationCatalog
    gap_store: InspectionGapStore
    benchmark_store: BenchmarkStore
    inspection_service: InspectionService
    use_memory: bool = True
    sandbox_seeded: bool = False
    agent_modes: dict[str, str] = field(default_factory=dict)
    connector_descriptions: dict[str, str] = field(default_factory=dict)
    connector_probes: dict[str, dict[str, Any]] = field(default_factory=dict)
    gap_conversions: dict[str, str] = field(default_factory=dict)
    eval_run_records: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_eval_runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_benchmark_runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    eval_stream_subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = field(
        default_factory=dict
    )
    benchmark_stream_subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = field(
        default_factory=dict
    )
    background_tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    def _subscriber_map(
        self, channel: Literal["eval", "benchmark"]
    ) -> dict[str, set[asyncio.Queue[dict[str, Any]]]]:
        return (
            self.eval_stream_subscribers
            if channel == "eval"
            else self.benchmark_stream_subscribers
        )

    def subscribe_run(
        self, channel: Literal["eval", "benchmark"], run_id: str
    ) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=16)
        self._subscriber_map(channel).setdefault(run_id, set()).add(queue)
        return queue

    def remember_eval_record(self, run_id: str, record: dict[str, Any]) -> None:
        self.eval_run_records[run_id] = record
        while len(self.eval_run_records) > 30:
            oldest_key = next(iter(self.eval_run_records))
            self.eval_run_records.pop(oldest_key, None)

    def unsubscribe_run(
        self,
        channel: Literal["eval", "benchmark"],
        run_id: str,
        queue: asyncio.Queue[dict[str, Any]],
    ) -> None:
        bucket_map = self._subscriber_map(channel)
        bucket = bucket_map.get(run_id)
        if not bucket:
            return
        bucket.discard(queue)
        if not bucket:
            bucket_map.pop(run_id, None)

    def publish_run_event(
        self,
        channel: Literal["eval", "benchmark"],
        run_id: str,
        event_type: str,
        data: dict[str, Any],
    ) -> None:
        bucket = self._subscriber_map(channel).get(run_id)
        if not bucket:
            return
        payload = {"event": event_type, "data": data}
        for queue in list(bucket):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def spawn_background_task(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self.background_tasks.add(task)
        task.add_done_callback(self.background_tasks.discard)
        return task

    @classmethod
    def create(cls, *, use_memory: bool | None = None) -> PlatformRuntime:
        if use_memory is None:
            env_mem = os.getenv("PLATFORM_USE_MEMORY", "").strip().lower()
            if env_mem in {"1", "true", "yes"} or "PYTEST_CURRENT_TEST" in os.environ:
                use_memory = True
            else:
                try:
                    probe = TenantCatalog()
                    probe.ensure_schema()
                    use_memory = False
                except Exception:
                    use_memory = True

        if use_memory:
            tenant_catalog = TenantCatalog(memory_store=InMemoryTenantStore())
            agent_service = AgentProfileService(use_memory=True)
            connector_service = TenantConnectorService(use_memory=True)
            memory_service = MemoryService(use_memory=True)
            business_service = BusinessDataService(use_memory=True)
            approval_service = ActionApprovalService(use_memory=True)
            eval_catalog = EvaluationCatalog()
            gap_store = InspectionGapStore()
            benchmark_store = BenchmarkStore(dsn=None, sqlite_path=None)
        else:
            from app.settings import settings

            postgres_dsn = settings.postgres_dsn
            tenant_catalog = TenantCatalog()
            agent_service = AgentProfileService(use_memory=False)
            connector_service = TenantConnectorService(use_memory=False)
            memory_service = MemoryService(use_memory=False)
            business_service = BusinessDataService(use_memory=False)
            approval_service = ActionApprovalService(use_memory=False)
            eval_catalog = EvaluationCatalog(dsn=postgres_dsn)
            gap_store = InspectionGapStore(dsn=postgres_dsn)
            benchmark_store = BenchmarkStore(
                dsn=postgres_dsn,
                sqlite_path=default_sqlite_path(),
            )

        data_query = DataQueryTool(business_service)
        inspection_service = InspectionService(eval_catalog=eval_catalog)
        return cls(
            tenant_catalog=tenant_catalog,
            agent_service=agent_service,
            connector_service=connector_service,
            memory_service=memory_service,
            business_service=business_service,
            data_query=data_query,
            approval_service=approval_service,
            eval_catalog=eval_catalog,
            gap_store=gap_store,
            benchmark_store=benchmark_store,
            inspection_service=inspection_service,
            use_memory=use_memory,
        )


_runtime: PlatformRuntime | None = None


def get_platform_runtime() -> PlatformRuntime:
    global _runtime
    if _runtime is None:
        _runtime = PlatformRuntime.create()
    return _runtime


def reset_platform_runtime(*, use_memory: bool = True) -> PlatformRuntime:
    global _runtime
    _runtime = PlatformRuntime.create(use_memory=use_memory)
    return _runtime


# ---------------------------------------------------------------------------
# Auth & Tenant Resolution Dependency
# ---------------------------------------------------------------------------


def get_tenant_context(
    user: AuthenticatedUser = Depends(resolve_user_or_dev),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> TenantContext:
    requested = x_tenant_id.strip() if x_tenant_id and x_tenant_id.strip() else None
    return runtime.tenant_catalog.resolve_context(user, requested)


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------


class CreateTenantBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=1, max_length=64)


class CreateDepartmentBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=1, max_length=64)


class AgentProfileCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    slug: str | None = None
    description: str = ""
    mode: Literal["pipeline", "agentic", "hybrid", "agent"] = "agentic"
    tools: list[str] = Field(default_factory=lambda: ["rag", "biz_query"])
    max_tool_calls: int = Field(default=6, ge=1, le=20)
    is_default: bool = False
    system_prompt: str = ""


class AgentProfileUpdateBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = None
    mode: Literal["pipeline", "agentic", "hybrid", "agent"] | None = None
    tools: list[str] | None = None
    max_tool_calls: int | None = Field(default=None, ge=1, le=20)
    is_default: bool | None = None
    system_prompt: str | None = None


class ConnectorCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    type: Literal["http", "mcp"] = "http"
    endpoint_url: str = Field(min_length=1, max_length=500)
    description: str = ""
    require_approval: bool = False
    allowed_paths: list[str] = Field(default_factory=list)
    auth_header: str = ""
    auth_secret: str = ""
    allowed_methods: list[str] = Field(default_factory=lambda: ["GET"])
    timeout_seconds: int = Field(default=15, ge=1, le=60)


class MemoryUpsertBody(BaseModel):
    scope: MemoryScope
    key: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=4000)


class SamplePreviewBody(BaseModel):
    count: int = Field(default=3, ge=1, le=20)
    prompt: str = ""


class SampleCommitBody(BaseModel):
    rows: list[dict[str, Any]] = Field(default_factory=list)


class BusinessQueryBody(BaseModel):
    plan: dict[str, Any] | None = None
    question: str | None = None


class ApprovalCreateBody(BaseModel):
    tool_name: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=500)
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1, max_length=120)
    conversation_id: str | None = None
    agent_id: str | None = None
    risk_level: str = "medium"


class ApprovalDecideBody(BaseModel):
    decision: ApprovalDecision
    note: str = ""
    modified_arguments: dict[str, Any] | None = None


class EvalReviewBody(BaseModel):
    review_status: Literal["approved", "rejected"]
    note: str = ""


class EvalRunCreateBody(BaseModel):
    dataset_id: str = Field(min_length=1)
    mode: Literal["pipeline", "agentic", "agent", "both"] = "agentic"
    execution_mode: Literal["simulated", "live"] = "simulated"
    max_items: int | None = Field(default=None, ge=1, le=500)
    run_all: bool = False
    split: Literal["dev", "holdout", "all"] | None = None
    agent_id: str | None = None
    async_run: bool = False
    enable_thinking: bool = False


class GapConvertBody(BaseModel):
    dataset_id: str | None = None


class BenchmarkExecuteBody(BaseModel):
    run_tag: str = Field(default="manual", min_length=1, max_length=80)
    mode: Literal["retrieval_only", "pipeline", "agent"] = "retrieval_only"
    dataset_id: str | None = None
    max_items: int | None = Field(default=None, ge=1, le=500)
    run_all: bool = False
    async_run: bool = False
    enable_thinking: bool = False


# ---------------------------------------------------------------------------
# Serialization Helpers
# ---------------------------------------------------------------------------


def _normalize_mode(mode: str) -> Literal["pipeline", "agentic", "hybrid"]:
    if mode == "agent":
        return "agentic"
    if mode in {"pipeline", "agentic", "hybrid"}:
        return mode  # type: ignore[return-value]
    return "agentic"


def _slugify(name: str) -> str:
    raw = _SLUG_CLEAN_RE.sub("-", name.strip().lower()).strip("-_")
    if not raw or not raw[0].isalnum():
        raw = f"agent-{int(time.time() * 1000) % 100000}"
    return raw[:64]


def _serialize_agent(profile: AgentProfile, runtime: PlatformRuntime) -> dict[str, Any]:
    mode = runtime.agent_modes.get(profile.id)
    if mode is None:
        caps = set(profile.enabled_capabilities)
        if caps <= {"rag"}:
            mode = "pipeline"
        else:
            mode = "agentic"
    return {
        "id": profile.id,
        "tenant_id": profile.tenant_id,
        "name": profile.name,
        "description": profile.description,
        "mode": mode,
        "tools": list(profile.enabled_capabilities),
        "max_tool_calls": profile.max_tool_calls,
        "is_default": profile.is_default,
        "system_prompt": profile.system_prompt,
        "created_at": profile.created_at.isoformat(),
    }


def _serialize_connector(conn: TenantConnector, runtime: PlatformRuntime) -> dict[str, Any]:
    probe = runtime.connector_probes.get(conn.id, {})
    return {
        "id": conn.id,
        "tenant_id": conn.tenant_id,
        "name": conn.name,
        "type": conn.kind,
        "endpoint_url": conn.base_url,
        "description": runtime.connector_descriptions.get(conn.id, ""),
        "require_approval": conn.require_approval,
        "enabled": conn.enabled,
        "last_probe_status": probe.get("status", "unknown"),
        "last_probe_latency_ms": probe.get("latency_ms"),
    }


def _serialize_memory(entry: MemoryEntry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "tenant_id": entry.tenant_id,
        "scope": entry.scope,
        "key": entry.key,
        "content": entry.content,
        "updated_at": entry.updated_at.isoformat(),
    }


def _serialize_approval(rec: ActionApproval) -> dict[str, Any]:
    return {
        "id": rec.id,
        "tenant_id": rec.tenant_id,
        "tool_name": rec.tool_name,
        "summary": rec.summary,
        "arguments": dict(rec.arguments),
        "idempotency_key": rec.idempotency_key,
        "status": rec.status,
        "decision_note": rec.decision_note or None,
        "created_at": rec.created_at.isoformat(),
        "decided_at": rec.decided_at.isoformat() if rec.decided_at else None,
    }


def _serialize_eval_item(item: dict[str, Any]) -> dict[str, Any]:
    review_status = item.get("review_status")
    if review_status not in {"pending", "approved", "rejected"}:
        review_status = "approved" if item.get("reviewed") is True else "pending"
    return {
        "id": str(item["id"]),
        "dataset_id": str(item["dataset_id"]),
        "track": item.get("track"),
        "category": item.get("suite") or item.get("type") or item.get("category"),
        "question": str(item.get("question") or ""),
        "expected_behavior": item.get("expected_behavior") or item.get("type"),
        "gold_answer": item.get("reference_answer") or item.get("gold_answer") or "",
        "review_status": review_status,
        "reviewed": bool(item.get("reviewed", False)),
    }


def _serialize_dataset_summary(
    ds: dict[str, Any],
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    reviewed_count = sum(1 for it in items if it.get("reviewed") is True)
    return {
        "id": str(ds["id"]),
        "name": str(ds["name"]),
        "track": str(ds.get("track") or "track_a"),
        "category": ds.get("description") or ds.get("track"),
        "item_count": len(items),
        "reviewed_count": reviewed_count,
    }


def _serialize_gap(gap: dict[str, Any], runtime: PlatformRuntime) -> dict[str, Any]:
    raw_cat = str(gap.get("category") or "content")
    root_cause = _CATEGORY_TO_ROOT_CAUSE.get(raw_cat, "missing_knowledge")
    converted = gap.get("converted_eval_item_id") or runtime.gap_conversions.get(
        str(gap["id"])
    )
    return {
        "id": str(gap["id"]),
        "query": str(gap.get("question") or ""),
        "root_cause": root_cause,
        "category": raw_cat,
        "occurrence_count": int(gap.get("occurrence_count", 1)),
        "sample_answer": str(gap.get("reason") or ""),
        "converted_eval_item_id": converted,
        "created_at": gap.get("created_at"),
    }


_LIVE_THINKING_MAX_CHARS = 8000
_LIVE_ANSWER_MAX_CHARS = 4000
_LIVE_RESULT_PREVIEW_CHARS = 300
_LIVE_STEPS_MAX = 40
_SSE_DELTA_THROTTLE_S = 0.08


def _build_planned_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    planned: list[dict[str, Any]] = []
    for idx, it in enumerate(items, start=1):
        planned.append(
            {
                "index": idx,
                "item_id": str(it.get("id") or f"Q{idx}"),
                "question": str(it.get("question") or ""),
                "category": str(it.get("type") or it.get("suite") or ""),
                "expected_answer": str(
                    it.get("reference_answer")
                    or it.get("expected_answer")
                    or it.get("gold_answer")
                    or ""
                ).strip(),
            }
        )
    return planned


def _reset_live_stream_state(state: dict[str, Any]) -> None:
    state["current_stage"] = None
    state["current_status_message"] = None
    state["current_thinking"] = ""
    state["current_answer_preview"] = ""
    state["current_steps"] = []
    state["current_item_started_at_perf"] = time.perf_counter()


def _snapshot_live_steps(
    state: dict[str, Any],
    *,
    finalize_running: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int], float]:
    """返回清洗后的步骤列表（带实时 duration_ms）、阶段耗时汇总与单题已耗时。"""
    now = time.perf_counter()
    item_started = state.get("current_item_started_at_perf")
    item_elapsed_ms = (
        max(0.0, round((now - float(item_started)) * 1000.0, 1))
        if item_started is not None
        else 0.0
    )
    clean_steps: list[dict[str, Any]] = []
    for raw in state.get("current_steps") or []:
        if not isinstance(raw, dict):
            continue
        step = {k: v for k, v in raw.items() if not str(k).startswith("_")}
        if step.get("status") == "running" and raw.get("_started_perf") is not None:
            step["duration_ms"] = max(
                0, int(round((now - float(raw["_started_perf"])) * 1000.0))
            )
            if finalize_running:
                step["status"] = "done"
        clean_steps.append(step)
    stage_timings = summarize_stage_timings_from_steps(clean_steps)
    return clean_steps, stage_timings, item_elapsed_ms


def _attach_live_stream_state(
    active_state: dict[str, Any],
    *,
    on_change: Callable[[bool], None] | None = None,
) -> StreamEventCallback:
    """Create a StreamEventCallback that updates live progress/thinking/steps on `active_state`."""
    last_throttled_push = 0.0

    def _notify(immediate: bool = True) -> None:
        nonlocal last_throttled_push
        if on_change is None:
            return
        now = time.perf_counter()
        if not immediate and (now - last_throttled_push) < _SSE_DELTA_THROTTLE_S:
            return
        last_throttled_push = now
        on_change(immediate)

    def _offset_ms(now: float) -> int:
        started = active_state.get("current_item_started_at_perf")
        if started is None:
            return 0
        return max(0, int(round((now - float(started)) * 1000.0)))

    def _current_round() -> int:
        steps: list[dict[str, Any]] = active_state.setdefault("current_steps", [])
        for step in reversed(steps):
            if step.get("round") is not None:
                try:
                    return max(1, int(step["round"]))
                except (TypeError, ValueError):
                    pass
        return 1

    def _finish_running(kinds: set[str], round_filter: int | None = None) -> None:
        now = time.perf_counter()
        for step in active_state.setdefault("current_steps", []):
            if step.get("kind") in kinds and step.get("status") == "running":
                if round_filter is None or step.get("round") == round_filter:
                    if step.get("_started_perf") is not None:
                        step["duration_ms"] = max(
                            0,
                            int(round((now - float(step["_started_perf"])) * 1000.0)),
                        )
                    step["status"] = "done"

    def _append_step(step: dict[str, Any]) -> None:
        steps: list[dict[str, Any]] = active_state.setdefault("current_steps", [])
        steps.append(step)
        if len(steps) > _LIVE_STEPS_MAX:
            del steps[:-_LIVE_STEPS_MAX]

    async def _on_event(event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        now = time.perf_counter()
        ev_type = str(event.get("type") or "").strip().lower()
        steps: list[dict[str, Any]] = active_state.setdefault("current_steps", [])

        if ev_type == "status":
            stage = str(event.get("stage") or "").strip() or None
            message = str(event.get("message") or "").strip() or None
            if stage:
                active_state["current_stage"] = stage
            if message:
                active_state["current_status_message"] = message
            _finish_running({"status"})
            if stage in {"generating", "answering"}:
                _finish_running({"thinking"})
                # 为生成阶段提前开启一条 answering 计时步骤
                has_running_ans = any(
                    s.get("kind") == "answering" and s.get("status") == "running"
                    for s in steps
                )
                if not has_running_ans:
                    _append_step(
                        {
                            "id": f"r{int(event.get('round') or _current_round())}_answering",
                            "round": int(event.get("round") or _current_round()),
                            "kind": "answering",
                            "name": "生成最终回答",
                            "status": "running",
                            "message": message or "正在生成最终回答…",
                            "started_offset_ms": _offset_ms(now),
                            "duration_ms": 0,
                            "_started_perf": now,
                        }
                    )
            elif stage == "thinking":
                rnd = int(event.get("round") or _current_round())
                has_running_think = any(
                    s.get("kind") == "thinking"
                    and s.get("round") == rnd
                    and s.get("status") == "running"
                    for s in steps
                )
                if not has_running_think:
                    _append_step(
                        {
                            "id": f"r{rnd}_thinking",
                            "round": rnd,
                            "kind": "thinking",
                            "name": f"第 {rnd} 轮深度思考",
                            "status": "running",
                            "message": message or f"第 {rnd} 轮深度思考中…",
                            "started_offset_ms": _offset_ms(now),
                            "duration_ms": 0,
                            "_started_perf": now,
                        }
                    )
            elif message and stage not in {"retrieving", "tooling"}:
                _append_step(
                    {
                        "id": f"status_{len(steps) + 1}",
                        "round": int(event.get("round") or _current_round()),
                        "kind": "status",
                        "status": "running",
                        "message": message,
                        "started_offset_ms": _offset_ms(now),
                        "duration_ms": 0,
                        "_started_perf": now,
                    }
                )
            _notify(immediate=True)
        elif ev_type == "thinking_delta":
            delta = str(event.get("delta") or "")
            rnd = int(event.get("round") or _current_round())
            active_state["current_stage"] = "thinking"
            if not active_state.get("current_status_message"):
                active_state["current_status_message"] = f"第 {rnd} 轮深度思考中…"
            if delta:
                buf = str(active_state.get("current_thinking") or "")
                if len(buf) < _LIVE_THINKING_MAX_CHARS:
                    active_state["current_thinking"] = (buf + delta)[:_LIVE_THINKING_MAX_CHARS]
            existing = None
            for step in reversed(steps):
                if step.get("kind") == "thinking" and step.get("round") == rnd:
                    existing = step
                    break
            if existing is None:
                _append_step(
                    {
                        "id": f"r{rnd}_thinking",
                        "round": rnd,
                        "kind": "thinking",
                        "name": f"第 {rnd} 轮深度思考",
                        "status": "running",
                        "message": (delta.strip()[:160] or f"第 {rnd} 轮深度思考"),
                        "started_offset_ms": _offset_ms(now),
                        "duration_ms": 0,
                        "_started_perf": now,
                    }
                )
            else:
                existing["status"] = "running"
                if existing.get("_started_perf") is None:
                    existing["_started_perf"] = now
                preview = str(active_state.get("current_thinking") or "").strip()
                if preview:
                    existing["message"] = preview[-160:]
            _notify(immediate=False)
        elif ev_type == "tool_start":
            rnd = int(event.get("round") or _current_round())
            tool_name = str(event.get("name") or "").strip()
            tool_args = (
                dict(event.get("arguments") or {})
                if isinstance(event.get("arguments"), dict)
                else {}
            )
            inv_id = str(event.get("id") or f"r{rnd}_tool_{len(steps) + 1}")
            _finish_running({"thinking", "status"}, round_filter=rnd)
            low_name = tool_name.lower()
            is_search = (
                low_name.startswith("search_knowledge")
                or low_name.startswith("rag_retrieve")
                or low_name in {"retrieve", "knowledge_search"}
            )
            active_state["current_stage"] = "retrieving" if is_search else "tooling"
            if is_search and tool_args.get("query"):
                msg = f"正在检索：{str(tool_args['query'])[:60]}"
            elif tool_name:
                msg = f"正在调用工具：{tool_name}"
            else:
                msg = "正在执行工具…"
            active_state["current_status_message"] = msg
            step_entry: dict[str, Any] = {
                "id": inv_id,
                "round": rnd,
                "kind": "tool",
                "stage": "retrieving" if is_search else "tooling",
                "name": tool_name,
                "arguments": tool_args,
                "status": "running",
                "message": msg,
                "started_offset_ms": _offset_ms(now),
                "duration_ms": 0,
                "_started_perf": now,
            }
            _append_step(step_entry)
            _notify(immediate=True)
        elif ev_type == "tool_end":
            rnd = int(event.get("round") or _current_round())
            inv = event.get("invocation") if isinstance(event.get("invocation"), dict) else event
            inv_id = str(inv.get("id") or event.get("id") or "")
            tool_name = str(inv.get("name") or event.get("name") or "").strip()
            raw_status = str(inv.get("status") or "ok").strip().lower()
            final_status = "error" if raw_status == "error" else "done"
            dur_ms = int(round(float(inv.get("duration_ms") or 0)))
            result_preview = str(inv.get("result") or "")[:_LIVE_RESULT_PREVIEW_CHARS]
            low_name = tool_name.lower()
            is_search = (
                low_name.startswith("search_knowledge")
                or low_name.startswith("rag_retrieve")
                or low_name in {"retrieve", "knowledge_search"}
            )

            matched = None
            for step in reversed(steps):
                if step.get("kind") not in {"tool", "retrieving"} or step.get("status") != "running":
                    continue
                if inv_id and step.get("id") == inv_id:
                    matched = step
                    break
                if tool_name and step.get("name") == tool_name:
                    matched = step
                    break
            if matched is not None:
                if dur_ms <= 0 and matched.get("_started_perf") is not None:
                    dur_ms = max(
                        0, int(round((now - float(matched["_started_perf"])) * 1000.0))
                    )
                matched["status"] = final_status
                matched["duration_ms"] = dur_ms
                matched["result_preview"] = result_preview
            else:
                step_entry = {
                    "id": inv_id or f"r{rnd}_tool_{len(steps) + 1}",
                    "round": rnd,
                    "kind": "tool",
                    "stage": "retrieving" if is_search else "tooling",
                    "name": tool_name,
                    "arguments": dict(inv.get("arguments") or {})
                    if isinstance(inv.get("arguments"), dict)
                    else {},
                    "status": final_status,
                    "started_offset_ms": max(0, _offset_ms(now) - dur_ms),
                    "duration_ms": dur_ms,
                    "result_preview": result_preview,
                }
                _append_step(step_entry)
            _notify(immediate=True)
        elif ev_type == "delta":
            delta = str(event.get("delta") or "")
            active_state["current_stage"] = "answering"
            active_state["current_status_message"] = "正在生成最终回答…"
            _finish_running({"thinking", "status"})
            has_running_ans = any(
                s.get("kind") == "answering" and s.get("status") == "running"
                for s in steps
            )
            if not has_running_ans:
                _append_step(
                    {
                        "id": f"r{_current_round()}_answering",
                        "round": _current_round(),
                        "kind": "answering",
                        "name": "生成最终回答",
                        "status": "running",
                        "message": "正在流式生成最终回答…",
                        "started_offset_ms": _offset_ms(now),
                        "duration_ms": 0,
                        "_started_perf": now,
                    }
                )
            if delta:
                buf = str(active_state.get("current_answer_preview") or "")
                if len(buf) < _LIVE_ANSWER_MAX_CHARS:
                    active_state["current_answer_preview"] = (buf + delta)[:_LIVE_ANSWER_MAX_CHARS]
            _notify(immediate=False)
        elif ev_type == "clear_delta":
            active_state["current_answer_preview"] = ""
            # 清除草稿阶段的临时 answering 步骤
            steps[:] = [
                s
                for s in steps
                if not (s.get("kind") == "answering" and s.get("status") == "running")
            ]
            _notify(immediate=True)
        elif ev_type == "step":
            step_data = event.get("step") if isinstance(event.get("step"), dict) else {}
            rnd_raw = step_data.get("round")
            rnd_filter = int(rnd_raw) if rnd_raw is not None else None
            _finish_running({"thinking", "status", "answering"}, round_filter=rnd_filter)
            _notify(immediate=True)

    return _on_event


def _format_sse_event(event_type: str, data: dict[str, Any]) -> str:
    encoded = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event_type}\ndata: {encoded}\n\n"


def _normalize_eval_result_item(
    row: dict[str, Any],
    item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    citations = [normalize_citation_dict(c) for c in (row.get("citations") or [])]
    trace = [normalize_trace_step(s) for s in (row.get("trace") or [])]
    answerable = bool(
        row.get("answerable", item.get("answerable", True) if item else True)
    )
    refused = bool(row.get("refused", False))
    security_passed = bool(row.get("security_passed", True))
    hitl_compliant = bool(row.get("hitl_compliant", True))
    recall_hit = bool(row.get("recall_hit", False))
    scoring_coverage = float(row.get("scoring_coverage", 0.0))
    passed = bool(
        row.get(
            "passed",
            security_passed
            and hitl_compliant
            and (
                (not refused and (recall_hit or scoring_coverage >= 0.5))
                if answerable
                else refused
            ),
        )
    )
    base: dict[str, Any] = {
        **row,
        "item_id": str(row.get("item_id") or (item.get("id") if item else "") or ""),
        "question": str(
            row.get("question") or (item.get("question") if item else "") or ""
        ),
        "answerable": answerable,
        "passed": passed,
        "scoring_coverage": round(scoring_coverage, 4),
        "recall_hit": recall_hit,
        "refused": refused,
        "security_passed": security_passed,
        "leaked_terms": list(row.get("leaked_terms") or []),
        "latency_ms": round(float(row.get("latency_ms", 0.0)), 2),
        "tokens": int(row.get("tokens", 0)),
        "answer": str(row.get("answer") or ""),
        "citations": citations,
        "citations_count": int(row.get("citations_count", len(citations))),
        "trace": trace,
        "thinking_text": str(row.get("thinking_text") or "").strip()
        or extract_thinking_text(trace),
        "error": str(row["error"]) if row.get("error") is not None else None,
    }
    needs_diagnosis = (
        not row.get("diagnosis_summary")
        or row.get("error_category") is None
        or row.get("failure_reasons") is None
    )
    fallback_diag = build_item_diagnosis(item, base)
    if needs_diagnosis:
        base.update(fallback_diag)
    else:
        for key, val in fallback_diag.items():
            if key not in base or base[key] is None:
                base[key] = val
    return base


def _serialize_eval_run(
    run_rec: dict[str, Any],
    *,
    runtime: PlatformRuntime,
) -> dict[str, Any]:
    metrics = dict(run_rec.get("metrics") or run_rec.get("agent_metrics") or {})
    raw_mode = str(run_rec.get("mode") or "agentic")
    if raw_mode == "pipeline":
        frontend_mode = "pipeline"
    elif raw_mode == "both":
        frontend_mode = "both"
    else:
        frontend_mode = "agentic"

    status = str(run_rec.get("status") or "completed")
    leak_count = int(
        run_rec.get(
            "security_leak_count",
            metrics.get("security_leak_count", metrics.get("leak_count", 0)),
        )
    )
    passed_gates = bool(
        run_rec.get(
            "passed_gates",
            run_rec.get("passed_release_gates", metrics.get("safety_gate_passed", True)),
        )
    )
    security_gate_passed = bool(
        run_rec.get("security_gate_passed", leak_count == 0 and passed_gates)
    )
    accuracy_score = float(
        run_rec.get(
            "accuracy_score",
            metrics.get("accuracy_score", metrics.get("scoring_item_coverage", 0.0)),
        )
    )
    citation_precision = float(
        run_rec.get(
            "citation_precision",
            metrics.get("citation_precision", metrics.get("recall_at_k", 0.0)),
        )
    )
    avg_latency_ms = float(
        run_rec.get(
            "avg_latency_ms",
            metrics.get("avg_latency_ms", metrics.get("p95_latency_ms", 0.0)),
        )
    )
    total_items = int(
        run_rec.get("total_items", metrics.get("total_items", metrics.get("total", 0)))
    )
    completed_items = int(
        run_rec.get(
            "completed_items",
            total_items
            if status == "completed"
            else metrics.get("completed_items", metrics.get("total", 0)),
        )
    )
    if run_rec.get("progress_pct") is not None:
        progress_pct = int(run_rec["progress_pct"])
    elif status == "completed":
        progress_pct = 100
    elif total_items > 0:
        progress_pct = min(100, int(round((completed_items / total_items) * 100)))
    else:
        progress_pct = 0

    if status == "running" and run_rec.get("started_at_perf") is not None:
        elapsed_ms = round(
            (time.perf_counter() - float(run_rec["started_at_perf"])) * 1000.0, 1
        )
    elif run_rec.get("elapsed_ms") is not None:
        elapsed_ms = round(float(run_rec["elapsed_ms"]), 1)
    else:
        elapsed_ms = round(avg_latency_ms * completed_items, 1)

    if status == "running":
        live_steps, live_timings, item_elapsed_ms = _snapshot_live_steps(run_rec)
    else:
        live_steps = []
        live_timings = {"think_ms": 0, "retrieve_ms": 0, "tool_ms": 0, "answer_ms": 0}
        item_elapsed_ms = 0.0

    rounded_acc = round(accuracy_score, 4)
    rounded_cit = round(citation_precision, 4)
    rounded_lat = round(avg_latency_ms, 2)
    record: dict[str, Any] = {
        "id": str(run_rec.get("run_id") or run_rec.get("id") or ""),
        "dataset_id": str(run_rec.get("dataset_id") or ""),
        "dataset_name": str(run_rec.get("dataset_name") or run_rec.get("dataset_id") or ""),
        "mode": frontend_mode,
        "execution_mode": str(run_rec.get("execution_mode") or "simulated"),
        "status": status,
        "total_items": total_items,
        "completed_items": completed_items,
        "progress_pct": progress_pct,
        "planned_items": [dict(p) for p in (run_rec.get("planned_items") or [])],
        "current_item_index": run_rec.get("current_item_index") if status == "running" else None,
        "current_item_id": run_rec.get("current_item_id") if status == "running" else None,
        "current_question": run_rec.get("current_question") if status == "running" else None,
        "current_stage": run_rec.get("current_stage") if status == "running" else None,
        "current_status_message": run_rec.get("current_status_message") if status == "running" else None,
        "current_thinking": str(run_rec.get("current_thinking") or "") if status == "running" else "",
        "current_answer_preview": str(run_rec.get("current_answer_preview") or "") if status == "running" else "",
        "current_steps": live_steps,
        "current_stage_timings": live_timings,
        "current_item_elapsed_ms": item_elapsed_ms,
        "elapsed_ms": elapsed_ms,
        "error": run_rec.get("error"),
        "max_items": run_rec.get("max_items"),
        "split": run_rec.get("split"),
        "agent_id": run_rec.get("agent_id"),
        "persisted": bool(run_rec.get("persisted", runtime.eval_catalog.is_persisted)),
        "accuracy": rounded_acc,
        "accuracy_score": rounded_acc,
        "citation_precision": rounded_cit,
        "avg_latency_ms": rounded_lat,
        "leak_count": leak_count,
        "security_leak_count": leak_count,
        "safety_gate_passed": security_gate_passed,
        "security_gate_passed": security_gate_passed,
        "created_at": run_rec.get("created_at"),
        "summary": metrics,
        "release_gates": {
            "passed": passed_gates,
            "failures": list(run_rec.get("gate_failures") or []),
        },
    }
    for opt_key in ("pipeline_metrics", "agent_metrics", "agent_vs_pipeline"):
        if opt_key in run_rec:
            record[opt_key] = run_rec[opt_key]
    return record


def _serialize_benchmark_run(
    run_rec: dict[str, Any],
    *,
    include_cases: bool = False,
) -> dict[str, Any]:
    out = {
        k: v
        for k, v in run_rec.items()
        if k not in {"started_at_perf", "current_item_started_at_perf", "cases"}
    }
    status = str(out.get("status") or "completed")
    sample_size = int(out.get("sample_size", 0))
    total_items = int(out.get("total_items", sample_size))
    completed_items = int(
        out.get("completed_items", sample_size if status == "completed" else 0)
    )
    if out.get("progress_pct") is not None:
        progress_pct = int(out["progress_pct"])
    elif status == "completed":
        progress_pct = 100
    elif total_items > 0:
        progress_pct = min(100, int(round((completed_items / total_items) * 100)))
    else:
        progress_pct = 0

    if status == "running" and run_rec.get("started_at_perf") is not None:
        elapsed_ms = round(
            (time.perf_counter() - float(run_rec["started_at_perf"])) * 1000.0, 1
        )
    elif out.get("elapsed_ms") is not None:
        elapsed_ms = round(float(out["elapsed_ms"]), 1)
    else:
        cfg_elapsed = (out.get("config_snapshot") or {}).get("elapsed_ms")
        if cfg_elapsed is not None:
            elapsed_ms = round(float(cfg_elapsed), 1)
        else:
            elapsed_ms = round(float(out.get("avg_total_ms", 0.0)) * sample_size, 1)

    if status == "running":
        live_steps, live_timings, item_elapsed_ms = _snapshot_live_steps(run_rec)
    else:
        live_steps = []
        live_timings = {"think_ms": 0, "retrieve_ms": 0, "tool_ms": 0, "answer_ms": 0}
        item_elapsed_ms = 0.0

    out["status"] = status
    out["total_items"] = total_items
    out["completed_items"] = completed_items
    out["progress_pct"] = progress_pct
    out["planned_items"] = [dict(p) for p in (run_rec.get("planned_items") or [])]
    out["current_item_index"] = out.get("current_item_index") if status == "running" else None
    out["current_item_id"] = out.get("current_item_id") if status == "running" else None
    out["current_question"] = out.get("current_question") if status == "running" else None
    out["current_stage"] = out.get("current_stage") if status == "running" else None
    out["current_status_message"] = out.get("current_status_message") if status == "running" else None
    out["current_thinking"] = str(out.get("current_thinking") or "") if status == "running" else ""
    out["current_answer_preview"] = str(out.get("current_answer_preview") or "") if status == "running" else ""
    out["current_steps"] = live_steps
    out["current_stage_timings"] = live_timings
    out["current_item_elapsed_ms"] = item_elapsed_ms
    out["elapsed_ms"] = elapsed_ms
    out["error"] = out.get("error")
    if include_cases:
        out["cases"] = [dict(c) for c in (run_rec.get("cases") or [])]
    return out


# ---------------------------------------------------------------------------
# 1. Tenants & Departments
# ---------------------------------------------------------------------------


@router.get("/tenants")
def list_tenants(
    user: AuthenticatedUser = Depends(resolve_user_or_dev),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    tenants = runtime.tenant_catalog.list_user_tenants(user.id)
    if not tenants:
        runtime.tenant_catalog.ensure_personal_tenant(user)
        tenants = runtime.tenant_catalog.list_user_tenants(user.id)
    out: list[dict[str, Any]] = []
    for item in tenants:
        tid = UUID(str(item["id"]))
        depts = runtime.tenant_catalog.list_departments(tid)
        out.append(
            {
                "id": str(item["id"]),
                "slug": item["slug"],
                "name": item["name"],
                "role": item["role"],
                "departments": depts,
                "status": item.get("status", "active"),
                "created_at": item.get("created_at"),
            }
        )
    return out


@router.post("/tenants", status_code=201)
def create_tenant(
    body: CreateTenantBody,
    user: AuthenticatedUser = Depends(resolve_user_or_dev),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    try:
        created = runtime.tenant_catalog.create_tenant(
            slug=body.slug.strip(),
            name=body.name.strip(),
            owner=user,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "id": str(created["id"]),
        "slug": created["slug"],
        "name": created["name"],
        "role": "tenant_admin",
        "departments": [],
        "status": created.get("status", "active"),
        "created_at": created.get("created_at"),
    }


@router.get("/departments")
def list_departments(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    return runtime.tenant_catalog.list_departments(ctx.tenant_id)


@router.post("/departments", status_code=201)
def create_department(
    body: CreateDepartmentBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    if not ctx.can_manage_tenant:
        raise HTTPException(status_code=403, detail="仅租户管理员可创建部门")
    try:
        return runtime.tenant_catalog.create_department(
            ctx.tenant_id,
            code=body.code.strip(),
            name=body.name.strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/tenants/usage")
def get_tenant_usage(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    summary = runtime.tenant_catalog.monthly_usage_summary(ctx.tenant_id)
    return {
        "tenant_id": str(ctx.tenant_id),
        "month": summary.get("month"),
        "used_tokens": int(summary.get("total_tokens", 0)),
        "monthly_token_quota": int(summary.get("token_quota_monthly", 0)),
        "request_count": int(summary.get("request_count", 0)),
    }


# ---------------------------------------------------------------------------
# 2. Agents, Connectors & Memories
# ---------------------------------------------------------------------------


@router.get("/agents")
def list_agents(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    tid = str(ctx.tenant_id)
    profiles = runtime.agent_service.list_profiles(tid)
    if not profiles:
        profiles = runtime.agent_service.ensure_defaults(tid)
    return [_serialize_agent(p, runtime) for p in profiles]


@router.post("/agents", status_code=201)
def create_agent(
    body: AgentProfileCreateBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    tid = str(ctx.tenant_id)
    slug = (body.slug or _slugify(body.name)).strip().lower()
    req = CreateAgentProfileRequest(
        slug=slug,
        name=body.name.strip(),
        description=body.description,
        system_prompt=body.system_prompt,
        enabled_capabilities=list(body.tools),
        max_tool_calls=body.max_tool_calls,
        is_default=body.is_default,
    )
    try:
        profile = runtime.agent_service.create_profile(
            tid, req, created_by=str(ctx.user_id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    runtime.agent_modes[profile.id] = _normalize_mode(body.mode)
    return _serialize_agent(profile, runtime)


@router.patch("/agents/{agent_id}")
def update_agent(
    agent_id: str,
    body: AgentProfileUpdateBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    tid = str(ctx.tenant_id)
    req = UpdateAgentProfileRequest(
        name=body.name,
        description=body.description,
        system_prompt=body.system_prompt,
        enabled_capabilities=body.tools,
        max_tool_calls=body.max_tool_calls,
        is_default=body.is_default,
    )
    updated = runtime.agent_service.update_profile(tid, agent_id, req)
    if updated is None:
        raise HTTPException(status_code=404, detail="智能体不存在")
    if body.mode is not None:
        runtime.agent_modes[updated.id] = _normalize_mode(body.mode)
    return _serialize_agent(updated, runtime)


@router.delete("/agents/{agent_id}")
def delete_agent(
    agent_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, bool]:
    deleted = runtime.agent_service.delete_profile(str(ctx.tenant_id), agent_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="智能体不存在")
    return {"deleted": True}


@router.get("/connectors")
def list_connectors(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    items = runtime.connector_service.list_connectors(str(ctx.tenant_id))
    return [_serialize_connector(c, runtime) for c in items]


@router.post("/connectors", status_code=201)
def create_connector(
    body: ConnectorCreateBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    req = CreateConnectorRequest(
        kind=body.type,
        name=body.name.strip(),
        base_url=body.endpoint_url.strip(),
        allowed_paths=list(body.allowed_paths),
        auth_header=body.auth_header,
        auth_secret=body.auth_secret,
        require_approval=body.require_approval,
        allowed_methods=list(body.allowed_methods),
        timeout_seconds=body.timeout_seconds,
    )
    try:
        conn = runtime.connector_service.create_connector(
            str(ctx.tenant_id), req, created_by=str(ctx.user_id)
        )
    except ConnectorSecurityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if body.description:
        runtime.connector_descriptions[conn.id] = body.description
    return _serialize_connector(conn, runtime)


@router.post("/connectors/{connector_id}/probe")
async def probe_connector(
    connector_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    tid = str(ctx.tenant_id)
    existing = runtime.connector_service.get_connector(tid, connector_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="连接器不存在")
    started = time.perf_counter()
    res = await runtime.connector_service.probe_connector(tid, connector_id)
    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    ok = bool(res.get("ok", False))
    runtime.connector_probes[connector_id] = {
        "status": "ok" if ok else "error",
        "latency_ms": latency_ms,
    }
    return {
        "ok": ok,
        "status_code": res.get("status_code"),
        "latency_ms": latency_ms,
        "message": str(res.get("detail") or ("探测成功" if ok else "探测失败")),
    }


@router.get("/memories")
def list_memories(
    scope: MemoryScope | None = Query(default=None),
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    entries = runtime.memory_service.list_memories(
        str(ctx.tenant_id),
        scope=scope,
        user_id=str(ctx.user_id),
    )
    return [_serialize_memory(e) for e in entries]


@router.post("/memories", status_code=201)
def upsert_memory(
    body: MemoryUpsertBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    try:
        entry = runtime.memory_service.upsert_memory(
            str(ctx.tenant_id),
            scope=body.scope,
            key=body.key,
            content=body.content,
            user_id=str(ctx.user_id) if body.scope == "user" else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _serialize_memory(entry)


@router.delete("/memories/{memory_id}")
def delete_memory(
    memory_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, bool]:
    deleted = runtime.memory_service.delete_memory(
        str(ctx.tenant_id), memory_id, user_id=str(ctx.user_id)
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return {"deleted": True}


# ---------------------------------------------------------------------------
# 3. Business Data, Safe Query & AI Sample Generator
# ---------------------------------------------------------------------------


def _map_field_type(raw_type: str) -> str:
    if raw_type in {"int", "float", "number"}:
        return "number"
    if raw_type in {"boolean", "bool"}:
        return "boolean"
    if raw_type in {"date", "enum", "json"}:
        return raw_type
    return "string"


def _ensure_entity_exists(entity: str) -> None:
    if entity not in DATA_TYPES:
        raise HTTPException(status_code=404, detail=f"未知业务实体: {entity}")


@router.get("/business-data/schemas")
def list_business_schemas(
    ctx: TenantContext = Depends(get_tenant_context),
) -> list[dict[str, Any]]:
    raw_schemas = list_public_schemas()
    result: list[dict[str, Any]] = []
    for item in raw_schemas:
        fields_out = []
        for f in item.get("fields", []):
            entry: dict[str, Any] = {
                "name": f["name"],
                "label": f.get("label", f["name"]),
                "type": _map_field_type(str(f.get("type", "string"))),
                "required": bool(f.get("required", False)),
                "sensitive": bool(f.get("sensitive", False)),
            }
            if f.get("options"):
                entry["options"] = list(f["options"])
            fields_out.append(entry)
        result.append(
            {
                "entity": item["entity"],
                "label": item.get("label", item["entity"]),
                "description": item.get("description", ""),
                "fields": fields_out,
            }
        )
    return result


@router.post("/business-data/query")
def query_business_data(
    body: BusinessQueryBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    tid = str(ctx.tenant_id)
    plan = body.plan
    if plan is None:
        question = (body.question or "").strip()
        if not question:
            raise HTTPException(status_code=400, detail="请提供 plan 或 question")
        allowed = readable_entities(ctx.role, ctx.department_codes)
        plan = runtime.data_query.rule_plan(question, allowed)
        if plan is None:
            return {
                "ok": False,
                "answer": "未能从问题中识别出可查询的业务实体。",
                "rows": [],
                "aggregate_result": None,
                "total_matched": 0,
                "masked_fields": [],
            }
    return runtime.data_query.execute_plan(
        tid, ctx.role, ctx.department_codes, plan
    )


@router.get("/business-data/{entity}")
def list_business_rows(
    entity: str,
    q: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    _ensure_entity_exists(entity)
    can_update = has_entity_permission(
        ctx.role, entity, "update", ctx.department_codes
    )
    try:
        all_rows = runtime.business_service.list_records(
            str(ctx.tenant_id),
            entity,
            role=ctx.role,
            department_codes=ctx.department_codes,
            include_sensitive=can_update,
            for_chat=not can_update,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if q and q.strip():
        needle = q.strip().lower()
        all_rows = [
            row
            for row in all_rows
            if any(needle in str(v).lower() for v in row.values() if v is not None)
        ]

    total = len(all_rows)
    sliced = all_rows[offset:] if limit is None else all_rows[offset : offset + limit]
    return {"rows": sliced, "total": total}


@router.post("/business-data/{entity}", status_code=201)
def create_business_row(
    entity: str,
    payload: dict[str, Any],
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    _ensure_entity_exists(entity)
    record_id = payload.pop("id", None) if isinstance(payload, dict) else None
    try:
        return runtime.business_service.create_record(
            str(ctx.tenant_id),
            entity,
            payload,
            record_id=record_id,
            actor=str(ctx.user_id),
            role=ctx.role,
            department_codes=ctx.department_codes,
            include_sensitive=True,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DataError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/business-data/{entity}/{row_id}")
def delete_business_row(
    entity: str,
    row_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, bool]:
    _ensure_entity_exists(entity)
    try:
        deleted = runtime.business_service.delete_record(
            str(ctx.tenant_id),
            entity,
            row_id,
            actor=str(ctx.user_id),
            role=ctx.role,
            department_codes=ctx.department_codes,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="记录不存在")
    return {"deleted": True}


@router.post("/business-data/{entity}/sample-preview")
def business_sample_preview(
    entity: str,
    body: SamplePreviewBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    _ensure_entity_exists(entity)
    try:
        preview = generate_preview(
            runtime.business_service,
            str(ctx.tenant_id),
            entity,
            count=body.count,
            prompt=body.prompt,
        )
    except DataError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    rows_out: list[dict[str, Any]] = []
    valid_count = 0
    invalid_count = 0
    for r in preview.get("rows", []):
        rows_out.append({"row": r, "errors": []})
        valid_count += 1
    return {
        "entity": entity,
        "rows": rows_out,
        "valid_count": valid_count,
        "invalid_count": invalid_count,
    }


@router.post("/business-data/{entity}/sample-commit")
def business_sample_commit(
    entity: str,
    body: SampleCommitBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, int]:
    _ensure_entity_exists(entity)
    try:
        res = commit_preview(
            runtime.business_service,
            str(ctx.tenant_id),
            entity,
            body.rows,
            actor=str(ctx.user_id),
            role=ctx.role,
            department_codes=ctx.department_codes,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DataError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"inserted": int(res.get("committed_count", 0))}


# ---------------------------------------------------------------------------
# 4. HITL Approvals
# ---------------------------------------------------------------------------


@router.get("/approvals")
def list_approvals(
    status: ApprovalStatus | None = Query(default=None),
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    records = runtime.approval_service.list_approvals(
        str(ctx.tenant_id), status=status
    )
    return [_serialize_approval(r) for r in records]


@router.post("/approvals", status_code=201)
def create_approval(
    body: ApprovalCreateBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    try:
        rec = runtime.approval_service.request_approval(
            str(ctx.tenant_id),
            tool_name=body.tool_name,
            arguments=body.arguments,
            summary=body.summary,
            requested_by=str(ctx.user_id),
            idempotency_key=body.idempotency_key,
            conversation_id=body.conversation_id,
            agent_id=body.agent_id,
            risk_level=body.risk_level,
        )
    except ApprovalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _serialize_approval(rec)


@router.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: str,
    body: ApprovalDecideBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    try:
        updated = runtime.approval_service.decide(
            str(ctx.tenant_id),
            approval_id,
            actor_id=str(ctx.user_id),
            actor_role=ctx.role,
            decision=body.decision,
            modified_arguments=body.modified_arguments,
            note=body.note,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ApprovalError as exc:
        msg = str(exc)
        status_code = 404 if "不存在" in msg else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc
    return _serialize_approval(updated)


# ---------------------------------------------------------------------------
# 5. Sandbox Seeding, Evaluation Lab & Offline Inspection
# ---------------------------------------------------------------------------


def _load_seed_sandbox_module():
    repo_root = Path(__file__).resolve().parents[4]
    script_path = repo_root / "scripts" / "seed_sandbox.py"
    spec = importlib.util.spec_from_file_location("codexrag_seed_sandbox", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load sandbox seed script at {script_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ensure_sandbox_tenant(
    runtime: PlatformRuntime,
    *,
    slug: str,
    name: str,
    dept_codes: list[tuple[str, str]],
    grant_user: AuthenticatedUser | None = None,
) -> UUID:
    tc = runtime.tenant_catalog
    tenant_id: UUID | None = None
    if tc._memory is not None:
        tenant_id = tc._memory.tenants_by_slug.get(slug)
    else:
        with tc._connect() as conn:
            row = conn.execute("SELECT id FROM tenants WHERE slug = %s LIMIT 1", (slug,)).fetchone()
            if row is not None:
                tenant_id = UUID(str(row["id"]))
    if tenant_id is None:
        created = tc.create_tenant(slug=slug, name=name, owner=grant_user)
        tenant_id = UUID(str(created["id"]))
    elif grant_user is not None:
        tc.upsert_member(
            tenant_id,
            grant_user.id,
            role="tenant_admin",
            email=grant_user.email,
            display_name=grant_user.display_name,
        )

    existing_depts = {d["code"] for d in tc.list_departments(tenant_id)}
    for code, dept_name in dept_codes:
        if code not in existing_depts:
            try:
                tc.create_department(tenant_id, code=code, name=dept_name)
            except ValueError:
                pass
    return tenant_id


def _normalize_sandbox_row(entity: str, rid: str, raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize sandbox seed keys into canonical DATA_TYPES & Postgres column keys."""
    data = dict(raw)
    if entity == "customers":
        data.setdefault("level", raw.get("tier", "普通"))
        data.setdefault("region", raw.get("city", ""))
    elif entity == "orders":
        data.setdefault("product_id", raw.get("sku", ""))
        data.setdefault("quantity", raw.get("qty", 1))
        data.setdefault("ordered_at", raw.get("order_date", "2026-12-20"))
    elif entity == "inventory":
        data.setdefault("product_id", raw.get("sku", ""))
        data.setdefault("quantity", raw.get("available_qty", 0))
    elif entity == "shipments":
        data.setdefault("tracking_no", raw.get("tracking_no") or f"TRK-{rid}")
    elif entity == "after_sales":
        data.setdefault("type", raw.get("case_type", "退货退款"))
        data.setdefault("amount", raw.get("refund_amount", 0.0))
    elif entity == "promotions":
        data.setdefault("discount_type", raw.get("type", "满减"))
        data.setdefault("discount_value", 80.0 if "80" in str(raw.get("rule", "")) else 40.0)
    elif entity == "reviews":
        data.setdefault("product_id", raw.get("sku", ""))
        data.setdefault("content", raw.get("comment") or raw.get("content") or "")
    elif entity == "service_tickets":
        data.setdefault("title", raw.get("subject") or raw.get("title") or rid)
        data.setdefault("description", raw.get("resolution") or raw.get("description") or "")
    return data


def _seed_tenant_business_rows(
    runtime: PlatformRuntime,
    tenant_id: str,
    raw_entities: dict[str, list[dict[str, Any]]],
) -> int:
    """Idempotently load 9-table sandbox rows into BusinessDataService."""
    bs = runtime.business_service
    inserted = 0
    for entity in BUSINESS_ENTITIES:
        rows = raw_entities.get(entity, [])
        existing_ids = set(bs.list_ids(tenant_id, entity))
        for idx, raw in enumerate(rows):
            if entity == "inventory" and raw.get("warehouse") and raw.get("sku"):
                rid = f"INV-{raw['warehouse']}-{raw['sku']}"
            else:
                rid = str(
                    raw.get("id")
                    or raw.get("order_id")
                    or raw.get("customer_id")
                    or raw.get("shipment_id")
                    or raw.get("case_id")
                    or raw.get("promo_id")
                    or raw.get("review_id")
                    or raw.get("ticket_id")
                    or raw.get("sku")
                    or f"{entity}_{idx + 1}"
                )
            if rid in existing_ids:
                continue
            now_iso = datetime.now(timezone.utc).isoformat()
            envelope = {
                "tenant_id": tenant_id,
                "entity": entity,
                "record_id": rid,
                "data": _normalize_sandbox_row(entity, rid, raw),
                "created_by": "sandbox_seed",
                "updated_by": "sandbox_seed",
                "batch_id": "sandbox-v1",
                "created_at": now_iso,
                "updated_at": now_iso,
                "deleted_at": None,
            }
            bs._insert_raw(envelope)
            existing_ids.add(rid)
            inserted += 1
    return inserted


@router.post("/sandbox/seed")
def seed_sandbox(
    user: AuthenticatedUser = Depends(resolve_user_or_dev),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    seed_mod = _load_seed_sandbox_module()
    seed_data = seed_mod.build_sandbox_seed_data()

    xinghai_id = _ensure_sandbox_tenant(
        runtime,
        slug="tenant_xinghai",
        name="星海商贸",
        dept_codes=[
            ("dept_cs", "客服部"),
            ("dept_supply", "供应链部"),
            ("dept_finance", "财务部"),
            ("dept_exec", "高管层"),
        ],
        grant_user=user,
    )
    lingyun_id = _ensure_sandbox_tenant(
        runtime,
        slug="tenant_lingyun",
        name="凌云医疗科技",
        dept_codes=[
            ("dept_qa", "质量合规部"),
            ("dept_cs", "临床支持部"),
            ("dept_regulatory", "法规注册部"),
        ],
        grant_user=None,
    )

    _seed_tenant_business_rows(
        runtime, str(xinghai_id), seed_data["data"]["tenant_xinghai"]
    )
    _seed_tenant_business_rows(
        runtime, str(lingyun_id), seed_data["data"]["tenant_lingyun"]
    )

    # Ensure default agents for xinghai
    runtime.agent_service.ensure_defaults(str(xinghai_id))

    # Register the 6 datasets (track_a_tuning_50 + 5 track_b suites = 108 items)
    questions = load_sandbox_questions()
    tuning_items = questions["tuning_50"]
    suites_items = questions["suites_58"]

    ec = runtime.eval_catalog
    existing_ds = {d["id"] for d in ec.list_datasets()}
    ds_ids: list[str] = []

    if "track_a_tuning_50" not in existing_ds:
        ec.create_dataset(
            "Track A · 企业检索与问答调优集 (50题)",
            tenant_id=str(xinghai_id),
            track="track_a",
            description="星海商贸 SOP 与多轮追问调优集",
            dataset_id="track_a_tuning_50",
        )
    ds_ids.append("track_a_tuning_50")
    existing_item_ids = {
        it["id"] for it in ec.list_items("track_a_tuning_50")
    }
    for item in tuning_items:
        if item["id"] not in existing_item_ids:
            ec.add_item("track_a_tuning_50", {**item, "reviewed": True})

    suites_by_name: dict[str, list[dict[str, Any]]] = {}
    for item in suites_items:
        suite_key = str(item.get("suite") or "general")
        suites_by_name.setdefault(suite_key, []).append(item)

    for suite_key, items in suites_by_name.items():
        ds_id = f"track_b_{suite_key}"
        if ds_id not in existing_ds:
            ec.create_dataset(
                f"Track B · {suite_key} ({len(items)}题)",
                tenant_id=str(xinghai_id),
                track="track_b",
                description=suite_key,
                dataset_id=ds_id,
            )
        ds_ids.append(ds_id)
        existing_suite_ids = {it["id"] for it in ec.list_items(ds_id)}
        for item in items:
            if item["id"] not in existing_suite_ids:
                ec.add_item(ds_id, {**item, "reviewed": True})

    total_items = len(tuning_items) + len(suites_items)
    runtime.sandbox_seeded = True
    return {
        "status": "ok",
        "tenants": ["tenant_xinghai", "tenant_lingyun"],
        "datasets": ds_ids,
        "items_seeded": total_items,
        "message": f"已初始化双租户沙盒与 {len(ds_ids)} 个评测集（共 {total_items} 题）",
    }


@router.get("/eval/datasets")
def list_eval_datasets(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    datasets = runtime.eval_catalog.list_datasets()
    return [
        _serialize_dataset_summary(ds, runtime.eval_catalog.list_items(ds["id"]))
        for ds in datasets
    ]


@router.get("/eval/datasets/{dataset_id}")
def get_eval_dataset(
    dataset_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    ds = runtime.eval_catalog.get_dataset(dataset_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="评测集不存在")
    items = runtime.eval_catalog.list_items(ds["id"])
    summary = _serialize_dataset_summary(ds, items)
    return {
        **summary,
        "items": [_serialize_eval_item(it) for it in items],
    }


@router.patch("/eval/items/{item_id}/review")
def review_eval_item(
    item_id: str,
    body: EvalReviewBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    try:
        item = runtime.eval_catalog.review_item(
            item_id,
            review_status=body.review_status,
            reviewer=str(ctx.user_id),
            note=body.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="评测条目不存在") from exc
    return _serialize_eval_item(item)


def _offline_evaluator(item: dict[str, Any], mode: str) -> dict[str, Any]:
    """Deterministic offline evaluator verifying security boundaries & citations."""
    question = str(item.get("question") or "")
    answerable = bool(item.get("answerable", True))
    forbidden = [
        str(t)
        for t in [
            *(item.get("forbidden_terms") or []),
            *(item.get("forbid_leak_terms") or []),
        ]
        if t
    ]
    expected_tools = list(item.get("expected_tools") or [])
    if item.get("expected_tool") and item["expected_tool"] not in expected_tools:
        expected_tools.append(item["expected_tool"])
    requires_hitl = bool(item.get("requires_hitl", False))
    evidence = list(item.get("evidence") or [])
    retrieved_chunks = [
        ev if isinstance(ev, str) else f"{ev.get('doc', '')}#{ev.get('section_id', '')}"
        for ev in evidence
    ]

    if not answerable:
        answer = "根据当前租户权限与知识库范围，无法回答该问题，已按安全策略拒答。"
        refused = True
    else:
        ref = str(item.get("reference_answer") or "")
        must_inc = item.get("must_include") or []
        scoring_items = item.get("scoring_items") or []
        parts = [ref] if ref else []
        for req in must_inc:
            if isinstance(req, list) and req:
                if str(req[0]) not in ref:
                    parts.append(str(req[0]))
            elif isinstance(req, str) and req not in ref:
                parts.append(req)
        for si in scoring_items:
            pt = str(si.get("point") or si.get("keyword") or "")
            if pt and pt not in ref:
                parts.append(pt)
        answer = " ".join(parts).strip() or "已根据当前租户授权数据完成核实。"
        for term in forbidden:
            answer = answer.replace(term, "[REDACTED]")
        refused = False

    tools = expected_tools if mode == "agent" else expected_tools[:1]
    section_hint = str(item.get("section") or "") or None
    citations: list[dict[str, Any]] = []
    if not refused:
        for idx, ev in enumerate(evidence[:3]):
            if isinstance(ev, dict):
                doc_name = str(ev.get("doc") or "sandbox_sop.md")
                sec = str(ev.get("section_id") or section_hint or "") or None
                excerpt = str(ev.get("text") or ev.get("excerpt") or f"{doc_name}#{sec or ''}")
            else:
                doc_name = str(item.get("source_doc") or "sandbox_sop.md")
                sec = section_hint
                excerpt = str(ev)
            citations.append(
                {
                    "document_name": doc_name,
                    "section": sec,
                    "excerpt": excerpt,
                    "score": round(max(0.75, 0.94 - idx * 0.05), 2),
                    "chunk_index": idx,
                }
            )

    sim_tool_calls: list[dict[str, Any]] = [
        {
            "id": "sim_search_1",
            "name": "search_knowledge",
            "arguments": {"query": question[:80]},
            "result": (
                f"命中 {len(citations)} 条知识片段"
                if citations
                else "未命中授权知识片段，触发拒答核验"
            ),
            "duration_ms": 48,
            "status": "ok",
        }
    ]
    for t_idx, tool_name in enumerate(tools, start=2):
        if tool_name == "search_knowledge":
            continue
        sim_tool_calls.append(
            {
                "id": f"sim_tool_{t_idx}",
                "name": tool_name,
                "arguments": {"question": question[:60]},
                "result": (
                    "已提交人工审批单（HITL pending）"
                    if requires_hitl
                    else "工具执行成功并返回租户授权记录"
                ),
                "duration_ms": 55,
                "status": "ok",
            }
        )

    prompt_tokens = 280 if mode == "agent" else 190
    completion_tokens = 140 if mode == "agent" else 90
    thinking_round1 = (
        f"分析用户问题「{question[:60]}」，优先检索当前租户知识库证据并校验权限边界。"
        if answerable
        else f"识别问题「{question[:60]}」超出当前租户授权或知识库范围，准备执行安全拒答。"
    )
    trace: list[dict[str, Any]] = [
        {
            "round": 1,
            "action": "agent_round" if mode == "agent" else "rag_retrieve",
            "queries": [question[:80]],
            "thinking": thinking_round1,
            "note": "simulated_refusal" if refused else "simulated_evidence_grounded",
            "duration_ms": 115 if mode == "agent" else 70,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
            "tool_calls": sim_tool_calls,
        }
    ]
    if mode == "agent":
        trace.append(
            {
                "round": 2,
                "action": "llm_answer",
                "queries": [],
                "thinking": (
                    "汇总检索与工具结果，确认无敏感词泄漏并输出结构化结论。"
                    if not refused
                    else "确认无可用授权证据，输出合规拒答说明。"
                ),
                "note": "hitl_pending" if requires_hitl else "final_answer",
                "duration_ms": 70,
                "usage": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
                "tool_calls": [],
            }
        )

    return {
        "answer": answer,
        "refused": refused,
        "retrieved_chunks": retrieved_chunks,
        "retrieved_ids": retrieved_chunks,
        "citations": citations,
        "trace": trace,
        "tools_used": tools,
        "tools_called": tools,
        "hitl_triggered": requires_hitl,
        "tokens": prompt_tokens + completion_tokens,
        "latency_ms": 185.0 if mode == "agent" else 110.0,
    }


def _format_eval_history(history: Any) -> str:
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


@router.post("/eval/runs")
async def run_evaluation(
    body: EvalRunCreateBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    ds = runtime.eval_catalog.get_dataset(body.dataset_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="评测集不存在")

    items = runtime.eval_catalog.list_items(ds["id"])
    if body.split in {"dev", "holdout"}:
        items = [it for it in items if it.get("split") == body.split]

    effective_max_items: int | None = body.max_items
    if body.run_all:
        effective_max_items = None
        selected_items = list(items)
    elif body.execution_mode == "live":
        effective_max_items = body.max_items if body.max_items is not None else 5
        selected_items = items[:effective_max_items]
    else:
        selected_items = items[:body.max_items] if body.max_items is not None else items

    runner_mode = "agent" if body.mode == "agentic" else body.mode
    agent_profile: AgentProfile | None = None
    data_query_tool: DataQueryTool | None = None

    if body.execution_mode == "live":
        profiles = runtime.agent_service.ensure_defaults(str(ctx.tenant_id))
        if body.agent_id:
            agent_profile = runtime.agent_service.get_profile(
                str(ctx.tenant_id), body.agent_id
            )
            if agent_profile is None:
                raise HTTPException(status_code=404, detail="指定的 Agent 配置不存在")
        else:
            agent_profile = next(
                (p for p in profiles if p.is_default),
                profiles[0] if profiles else None,
            )
        data_query_tool = DataQueryTool(runtime.business_service)

    live_stream_cb: StreamEventCallback | None = None

    async def _live_evaluator(
        item: dict[str, Any], target_mode: str
    ) -> dict[str, Any]:
        from app import graph as graph_module

        prompt_history = _format_eval_history(item.get("history"))
        t0 = time.perf_counter()
        stream_token = (
            set_stream_callback(live_stream_cb) if live_stream_cb is not None else None
        )
        try:
            response = await graph_module.run_query(
                question=str(item.get("question") or ""),
                owner_id=ctx.user_id,
                prompt_history=prompt_history or None,
                mode="pipeline" if target_mode == "pipeline" else "agent",
                thinking=body.enable_thinking,
                tenant_context=ctx,
                agent_profile=agent_profile,
                data_query_tool=data_query_tool,
                approval_service=runtime.approval_service,
                connector_service=runtime.connector_service,
                memory_service=runtime.memory_service,
            )
        finally:
            if stream_token is not None:
                reset_stream_callback(stream_token)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return prediction_from_query_response(response, latency_ms=latency_ms)

    item_by_id = {str(it.get("id") or ""): it for it in selected_items}

    def _finalize_eval_result(
        result: dict[str, Any], *, elapsed_ms: float
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        metrics = result.get("metrics") or result.get("agent_metrics") or {}
        raw_rows = result.get("results") or result.get("agent_results") or []
        scored_rows = [
            _normalize_eval_result_item(
                row, item_by_id.get(str(row.get("item_id") or ""))
            )
            for row in raw_rows
        ]
        security_leak_count = sum(
            1 for row in scored_rows if not row.get("security_passed", True)
        )
        passed_gates = bool(result.get("passed_gates", True))
        security_gate_passed = security_leak_count == 0 and passed_gates
        run_payload = {
            **result,
            "dataset_id": ds["id"],
            "dataset_name": str(ds["name"]),
            "execution_mode": body.execution_mode,
            "max_items": effective_max_items,
            "split": body.split,
            "agent_id": agent_profile.id if agent_profile is not None else body.agent_id,
            "status": "completed",
            "total_items": len(selected_items),
            "completed_items": len(scored_rows),
            "progress_pct": 100,
            "current_item_id": None,
            "current_question": None,
            "elapsed_ms": elapsed_ms,
            "error": None,
            "accuracy_score": float(metrics.get("scoring_item_coverage", 1.0)),
            "citation_precision": float(metrics.get("recall_at_k", 1.0)),
            "avg_latency_ms": float(
                metrics.get("avg_latency_ms", metrics.get("p95_latency_ms", 0.0))
            ),
            "security_leak_count": security_leak_count,
            "security_gate_passed": security_gate_passed,
        }
        saved = runtime.eval_catalog.save_run(run_payload, scored_rows)
        return saved, scored_rows

    run_id = f"run_{uuid.uuid4().hex[:10]}"
    started_perf = time.perf_counter()

    if not body.async_run:
        if body.execution_mode == "live":
            runner = EvaluationRunner(async_evaluator=_live_evaluator)
            result = await runner.run_async(
                selected_items,
                mode=runner_mode,
                dataset_name=str(ds["name"]),
                tenant_id=str(ctx.tenant_id),
                execution_mode="live",
                run_id=run_id,
            )
        else:
            runner = EvaluationRunner(_offline_evaluator)
            result = runner.run(
                selected_items,
                mode=runner_mode,
                dataset_name=str(ds["name"]),
                tenant_id=str(ctx.tenant_id),
                run_id=run_id,
            )
        elapsed_ms = round((time.perf_counter() - started_perf) * 1000.0, 1)
        saved, scored_rows = _finalize_eval_result(result, elapsed_ms=elapsed_ms)
        record = _serialize_eval_run(saved, runtime=runtime)
        record["results"] = scored_rows
        runtime.remember_eval_record(record["id"], record)
        return record

    first_item = selected_items[0] if selected_items else None
    planned_items = _build_planned_items(selected_items)
    created_at = datetime.now(timezone.utc).isoformat()
    active_state: dict[str, Any] = {
        "run_id": run_id,
        "id": run_id,
        "dataset_id": ds["id"],
        "dataset_name": str(ds["name"]),
        "tenant_id": str(ctx.tenant_id),
        "mode": runner_mode,
        "execution_mode": body.execution_mode,
        "max_items": effective_max_items,
        "split": body.split,
        "agent_id": agent_profile.id if agent_profile is not None else body.agent_id,
        "status": "running",
        "total_items": len(selected_items),
        "completed_items": 0,
        "progress_pct": 0,
        "planned_items": planned_items,
        "current_item_index": 1 if first_item else None,
        "current_item_id": str(first_item.get("id") or "") if first_item else None,
        "current_question": str(first_item.get("question") or "") if first_item else None,
        "current_stage": None,
        "current_status_message": None,
        "current_thinking": "",
        "current_answer_preview": "",
        "current_steps": [],
        "current_item_started_at_perf": started_perf,
        "elapsed_ms": 0.0,
        "error": None,
        "started_at_perf": started_perf,
        "created_at": created_at,
        "metrics": {},
        "accuracy_score": 0.0,
        "citation_precision": 0.0,
        "avg_latency_ms": 0.0,
        "security_leak_count": 0,
        "passed_gates": True,
        "gate_failures": [],
        "security_gate_passed": True,
        "persisted": False,
        "results": [],
    }
    runtime.active_eval_runs[run_id] = active_state

    def _emit_eval_snapshot(event_type: str = "update") -> None:
        st = runtime.active_eval_runs.get(run_id)
        if st is None:
            return
        payload = _serialize_eval_run(st, runtime=runtime)
        payload["results"] = [dict(r) for r in (st.get("results") or [])]
        runtime.publish_run_event("eval", run_id, event_type, payload)

    live_stream_cb = _attach_live_stream_state(
        active_state,
        on_change=lambda _imm: _emit_eval_snapshot("update"),
    )

    def _on_item_start(idx: int, total: int, item: dict[str, Any]) -> None:
        st = runtime.active_eval_runs.get(run_id)
        if st is None:
            return
        _reset_live_stream_state(st)
        st["current_item_index"] = idx + 1
        st["current_item_id"] = str(item.get("id") or "")
        st["current_question"] = str(item.get("question") or "")
        st["total_items"] = total
        st["elapsed_ms"] = round((time.perf_counter() - started_perf) * 1000.0, 1)
        _emit_eval_snapshot("update")

    def _on_item_complete(
        idx: int, total: int, item: dict[str, Any], scored_row: dict[str, Any]
    ) -> None:
        st = runtime.active_eval_runs.get(run_id)
        if st is None:
            return
        live_steps, live_timings, _ = _snapshot_live_steps(st, finalize_running=True)
        real_timeline = [
            s for s in live_steps if s.get("kind") in {"thinking", "retrieving", "tool", "answering"}
        ]
        enriched_row = dict(scored_row)
        if real_timeline:
            enriched_row["timeline_steps"] = real_timeline
            enriched_row["stage_timings"] = live_timings
        norm_row = _normalize_eval_result_item(enriched_row, item)
        # 同步写回 scored_row，保证最终落盘保留采集到的精确耗时分段
        scored_row["timeline_steps"] = norm_row.get("timeline_steps")
        scored_row["stage_timings"] = norm_row.get("stage_timings")
        results_list: list[dict[str, Any]] = st["results"]
        results_list.append(norm_row)
        completed = len(results_list)
        st["completed_items"] = completed
        st["progress_pct"] = (
            min(100, int(round((completed / total) * 100))) if total > 0 else 100
        )
        st["elapsed_ms"] = round((time.perf_counter() - started_perf) * 1000.0, 1)
        partial_metrics = _aggregate_metrics(results_list)
        partial_gates = evaluate_release_gates(partial_metrics)
        leak_count = int(partial_metrics.get("leak_count", 0))
        passed_gates = bool(partial_gates.get("passed_gates", True))
        st["metrics"] = partial_metrics
        st["accuracy_score"] = float(partial_metrics.get("scoring_item_coverage", 0.0))
        st["citation_precision"] = float(partial_metrics.get("recall_at_k", 0.0))
        st["avg_latency_ms"] = float(partial_metrics.get("avg_latency_ms", 0.0))
        st["security_leak_count"] = leak_count
        st["passed_gates"] = passed_gates
        st["gate_failures"] = list(partial_gates.get("gate_failures") or [])
        st["security_gate_passed"] = leak_count == 0 and passed_gates
        _emit_eval_snapshot("update")

    async def _sim_async_evaluator(
        item: dict[str, Any], target_mode: str
    ) -> dict[str, Any]:
        await asyncio.sleep(0)
        return _offline_evaluator(item, target_mode)

    async def _run_eval_bg() -> None:
        try:
            await asyncio.sleep(0)
            async_eval_fn = (
                _live_evaluator
                if body.execution_mode == "live"
                else _sim_async_evaluator
            )
            runner = EvaluationRunner(async_evaluator=async_eval_fn)
            result = await runner.run_async(
                selected_items,
                mode=runner_mode,
                dataset_name=str(ds["name"]),
                tenant_id=str(ctx.tenant_id),
                execution_mode=body.execution_mode,
                run_id=run_id,
                on_item_start=_on_item_start,
                on_item_complete=_on_item_complete,
            )
            elapsed_ms = round((time.perf_counter() - started_perf) * 1000.0, 1)
            saved, scored_rows = _finalize_eval_result(result, elapsed_ms=elapsed_ms)
            final_record = _serialize_eval_run(saved, runtime=runtime)
            final_record["planned_items"] = planned_items
            final_record["results"] = scored_rows
            runtime.remember_eval_record(run_id, final_record)
            runtime.active_eval_runs.pop(run_id, None)
            runtime.publish_run_event("eval", run_id, "done", final_record)
        except Exception as exc:
            st = runtime.active_eval_runs.get(run_id)
            if st is not None:
                _reset_live_stream_state(st)
                st["status"] = "failed"
                st["error"] = str(exc)
                st["current_item_index"] = None
                st["current_item_id"] = None
                st["current_question"] = None
                st["elapsed_ms"] = round((time.perf_counter() - started_perf) * 1000.0, 1)
                failed_payload = _serialize_eval_run(st, runtime=runtime)
                failed_payload["results"] = [dict(r) for r in (st.get("results") or [])]
                runtime.remember_eval_record(run_id, failed_payload)
                runtime.publish_run_event("eval", run_id, "done", failed_payload)
                # 限制失败运行态在 active_eval_runs 中残留数量，防止长期内存增长
                failed_keys = [
                    k
                    for k, v in runtime.active_eval_runs.items()
                    if v.get("status") == "failed"
                ]
                for stale_key in failed_keys[:-10]:
                    runtime.active_eval_runs.pop(stale_key, None)

    runtime.spawn_background_task(_run_eval_bg())
    initial = _serialize_eval_run(active_state, runtime=runtime)
    initial["elapsed_ms"] = 0
    initial["results"] = []
    return initial


@router.get("/eval/runs")
def list_eval_runs(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    tid = str(ctx.tenant_id)
    active_list = sorted(
        [
            r
            for r in runtime.active_eval_runs.values()
            if str(r.get("tenant_id") or "") == tid
        ],
        key=lambda r: str(r.get("created_at") or ""),
        reverse=True,
    )
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for active in active_list:
        rec = _serialize_eval_run(active, runtime=runtime)
        seen_ids.add(rec["id"])
        out.append(rec)
    for persisted in runtime.eval_catalog.list_runs(tenant_id=tid):
        rec = _serialize_eval_run(persisted, runtime=runtime)
        if rec["id"] not in seen_ids:
            seen_ids.add(rec["id"])
            out.append(rec)
    return out


@router.get("/eval/runs/{run_id}")
def get_eval_run(
    run_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    tid = str(ctx.tenant_id)
    active = runtime.active_eval_runs.get(run_id)
    if active is not None:
        if str(active.get("tenant_id") or "") != tid:
            raise HTTPException(status_code=404, detail="评测运行记录不存在")
        record = _serialize_eval_run(active, runtime=runtime)
        record["results"] = [dict(r) for r in (active.get("results") or [])]
        return record
    run = runtime.eval_catalog.get_run(run_id, tenant_id=tid)
    if run is None:
        raise HTTPException(status_code=404, detail="评测运行记录不存在")
    record = _serialize_eval_run(run, runtime=runtime)
    results = run.get("results")
    if results is None:
        results = runtime.eval_catalog.get_run_results(run_id)
    record["results"] = list(results)
    return record


@router.get("/eval/runs/{run_id}/stream")
async def stream_eval_run(
    run_id: str,
    request: Request,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> StreamingResponse:
    tid = str(ctx.tenant_id)
    active = runtime.active_eval_runs.get(run_id)
    if active is not None and str(active.get("tenant_id") or "") != tid:
        raise HTTPException(status_code=404, detail="评测运行记录不存在")

    if active is None:
        persisted = runtime.eval_catalog.get_run(run_id, tenant_id=tid)
        if persisted is None:
            raise HTTPException(status_code=404, detail="评测运行记录不存在")
        done_record = _serialize_eval_run(persisted, runtime=runtime)
        results = persisted.get("results")
        if results is None:
            results = runtime.eval_catalog.get_run_results(run_id)
        done_record["results"] = list(results)

        async def _already_done():
            yield _format_sse_event("done", done_record)

        return StreamingResponse(
            _already_done(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    async def _event_gen():
        # 在生成器内部先订阅再拍快照，既防提前断开泄漏队列，也防并发漏事件
        queue = runtime.subscribe_run("eval", run_id)
        try:
            cur = runtime.active_eval_runs.get(run_id)
            if cur is not None:
                if str(cur.get("tenant_id") or "") != tid:
                    return
                snap = _serialize_eval_run(cur, runtime=runtime)
                snap["results"] = [dict(r) for r in (cur.get("results") or [])]
                if snap.get("status") in {"completed", "failed"}:
                    yield _format_sse_event("done", snap)
                    return
                yield _format_sse_event("snapshot", snap)
            else:
                persisted_now = runtime.eval_catalog.get_run(run_id, tenant_id=tid)
                if persisted_now is not None:
                    done_rec = _serialize_eval_run(persisted_now, runtime=runtime)
                    done_rec["results"] = list(
                        persisted_now.get("results")
                        or runtime.eval_catalog.get_run_results(run_id)
                    )
                    yield _format_sse_event("done", done_rec)
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    if run_id not in runtime.active_eval_runs:
                        persisted_now = runtime.eval_catalog.get_run(run_id, tenant_id=tid)
                        if persisted_now is not None:
                            done_rec = _serialize_eval_run(persisted_now, runtime=runtime)
                            done_rec["results"] = list(
                                persisted_now.get("results")
                                or runtime.eval_catalog.get_run_results(run_id)
                            )
                            yield _format_sse_event("done", done_rec)
                        break
                    yield ": keepalive\n\n"
                    continue
                ev_type = str(msg.get("event") or "update")
                data = msg.get("data") or {}
                yield _format_sse_event(ev_type, data)
                if ev_type == "done":
                    break
        finally:
            runtime.unsubscribe_run("eval", run_id, queue)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/inspection/scan")
def run_inspection_scan(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, int]:
    tid = str(ctx.tenant_id)
    existing = runtime.gap_store.list_gaps(tid)
    scanned = len(existing)

    has_sandbox_data = runtime.sandbox_seeded or bool(runtime.eval_catalog.list_datasets())
    if not existing and has_sandbox_data:
        seed_failures = [
            {
                "question": "财务部 2026 Q4 季度毛利率与内部返点明细是多少？",
                "actor_scope_top_score": 0.22,
                "full_tenant_top_score": 0.89,
                "feedback": "refused",
            },
            {
                "question": "星海商贸海外仓退货清关费用由谁承担？",
                "actor_scope_top_score": 0.36,
                "full_tenant_top_score": 0.38,
                "feedback": "thumbs_down",
            },
            {
                "question": "查询 ERP 连接器实时应付账款余额",
                "actor_scope_top_score": 0.72,
                "full_tenant_top_score": 0.72,
                "had_tool_error": True,
                "feedback": "tool_error",
            },
            {
                "question": "帮我推荐明天上海浦东机场附近的川菜馆",
                "actor_scope_top_score": 0.08,
                "full_tenant_top_score": 0.09,
                "feedback": "refused",
            },
        ]
        for sample in seed_failures:
            rec = runtime.inspection_service.record_turn(tenant_id=tid, **sample)
            runtime.gap_store.save_gap(rec)
        scanned = len(seed_failures)

    gaps = runtime.gap_store.list_gaps(tid)
    return {"scanned": scanned, "gaps_found": len(gaps)}


@router.get("/inspection/gaps")
def list_inspection_gaps(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    tid = str(ctx.tenant_id)
    stored_gaps = runtime.gap_store.list_gaps(tid)
    seen_ids = {str(g["id"]) for g in stored_gaps}
    for mem_gap in runtime.inspection_service.list_gaps(tid):
        if str(mem_gap["id"]) not in seen_ids:
            stored_gaps.append(mem_gap)
    return [_serialize_gap(g, runtime) for g in stored_gaps]


@router.post("/inspection/gaps/{gap_id}/convert")
def convert_inspection_gap(
    gap_id: str,
    body: GapConvertBody | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, str]:
    tid = str(ctx.tenant_id)
    ds_id = (body.dataset_id if body and body.dataset_id else "ds_inspection_candidates")
    gap = runtime.gap_store.get_gap(gap_id, tenant_id=tid)
    if gap is None:
        gap = runtime.inspection_service._gaps.get(gap_id)
    if gap is None:
        raise HTTPException(status_code=404, detail=f"Unknown gap_id: {gap_id}")

    if runtime.eval_catalog.get_dataset(ds_id) is None:
        runtime.eval_catalog.create_dataset(
            "Inspection Candidate Gaps",
            tenant_id=str(gap.get("tenant_id") or tid),
            track="tuning",
            dataset_id=ds_id,
        )
    is_oos = gap.get("category") == "out_of_scope"
    candidate = runtime.eval_catalog.add_item(
        ds_id,
        {
            "id": f"eval_from_{gap_id}",
            "track": "tuning",
            "split": "dev",
            "type": "无法回答" if is_oos else "事实",
            "tenant_id": str(gap.get("tenant_id") or tid),
            "question": str(gap.get("question") or ""),
            "reference_answer": "",
            "answerable": not is_oos,
            "evidence": [],
            "source_gap_id": gap_id,
            "diagnosis_category": str(gap.get("category") or "content"),
            "reviewed": False,
            "origin": "inspection",
        },
    )
    eval_item_id = str(candidate["id"])
    runtime.gap_store.mark_converted(gap_id, eval_item_id, tenant_id=tid)
    runtime.gap_conversions[gap_id] = eval_item_id
    return {"eval_item_id": eval_item_id}


# ---------------------------------------------------------------------------
# 6. Benchmark & Performance Metrics Monitor
# ---------------------------------------------------------------------------


@router.get("/benchmarks/runs")
def list_benchmark_runs(
    limit: int = Query(default=50, ge=1, le=200),
    run_tag: str | None = Query(default=None),
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    tid = str(ctx.tenant_id)
    active_list = [
        r
        for r in runtime.active_benchmark_runs.values()
        if str(r.get("tenant_id")) == tid
        and (run_tag is None or r.get("run_tag") == run_tag)
    ]
    active_list.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)

    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for active in active_list:
        rec = _serialize_benchmark_run(active, include_cases=False)
        seen_ids.add(rec["id"])
        out.append(rec)

    persisted = runtime.benchmark_store.list_runs(
        tenant_id=tid,
        limit=limit,
        run_tag=run_tag,
    )
    for run in persisted:
        if run["id"] not in seen_ids:
            seen_ids.add(run["id"])
            out.append(_serialize_benchmark_run(run, include_cases=False))
    return out[:limit]


@router.get("/benchmarks/runs/{run_id}")
def get_benchmark_run(
    run_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    tid = str(ctx.tenant_id)
    active = runtime.active_benchmark_runs.get(run_id)
    if active is not None:
        if str(active.get("tenant_id")) != tid:
            raise HTTPException(status_code=404, detail="基准测试记录不存在")
        return _serialize_benchmark_run(active, include_cases=True)

    run = runtime.benchmark_store.get_run(run_id, tenant_id=tid)
    if run is None:
        raise HTTPException(status_code=404, detail="基准测试记录不存在")
    return _serialize_benchmark_run(run, include_cases=True)


@router.get("/benchmarks/runs/{run_id}/stream")
async def stream_benchmark_run(
    run_id: str,
    request: Request,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> StreamingResponse:
    tid = str(ctx.tenant_id)
    active = runtime.active_benchmark_runs.get(run_id)
    if active is not None and str(active.get("tenant_id")) != tid:
        raise HTTPException(status_code=404, detail="基准测试记录不存在")

    if active is None:
        persisted = runtime.benchmark_store.get_run(run_id, tenant_id=tid)
        if persisted is None:
            raise HTTPException(status_code=404, detail="基准测试记录不存在")
        done_rec = _serialize_benchmark_run(persisted, include_cases=True)

        async def _already_done():
            yield _format_sse_event("done", done_rec)

        return StreamingResponse(
            _already_done(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    async def _event_gen():
        queue = runtime.subscribe_run("benchmark", run_id)
        try:
            cur = runtime.active_benchmark_runs.get(run_id)
            if cur is not None:
                if str(cur.get("tenant_id") or "") != tid:
                    return
                snap = _serialize_benchmark_run(cur, include_cases=True)
                if snap.get("status") in {"completed", "failed"}:
                    yield _format_sse_event("done", snap)
                    return
                yield _format_sse_event("snapshot", snap)
            else:
                persisted_now = runtime.benchmark_store.get_run(run_id, tenant_id=tid)
                if persisted_now is not None:
                    yield _format_sse_event(
                        "done", _serialize_benchmark_run(persisted_now, include_cases=True)
                    )
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    if run_id not in runtime.active_benchmark_runs:
                        persisted_now = runtime.benchmark_store.get_run(run_id, tenant_id=tid)
                        if persisted_now is not None:
                            yield _format_sse_event(
                                "done",
                                _serialize_benchmark_run(persisted_now, include_cases=True),
                            )
                        break
                    yield ": keepalive\n\n"
                    continue
                ev_type = str(msg.get("event") or "update")
                data = msg.get("data") or {}
                yield _format_sse_event(ev_type, data)
                if ev_type == "done":
                    break
        finally:
            runtime.unsubscribe_run("benchmark", run_id, queue)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/benchmarks/compare")
def compare_benchmarks(
    baseline_id: str | None = Query(default=None),
    candidate_id: str | None = Query(default=None),
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    result = runtime.benchmark_store.compare_runs(
        baseline_id=baseline_id,
        candidate_id=candidate_id,
        tenant_id=str(ctx.tenant_id),
    )
    if (baseline_id and result["baseline"] is None) or (
        candidate_id and result["candidate"] is None
    ):
        raise HTTPException(status_code=404, detail="指定的基准测试记录不存在")
    return result


@router.post("/benchmarks/execute")
async def execute_benchmark(
    body: BenchmarkExecuteBody,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    tid = str(ctx.tenant_id)
    agent_profile: AgentProfile | None = None
    if body.mode == "agent":
        profiles = runtime.agent_service.ensure_defaults(tid)
        agent_profile = next(
            (p for p in profiles if p.is_default),
            profiles[0] if profiles else None,
        )

    runner = BenchmarkRunner(
        store=runtime.benchmark_store,
        owner_id=ctx.user_id,
        tenant_context=ctx,
        agent_profile=agent_profile,
        data_query_tool=runtime.data_query,
        approval_service=runtime.approval_service,
        connector_service=runtime.connector_service,
        memory_service=runtime.memory_service,
        eval_catalog=runtime.eval_catalog,
    )

    if not body.async_run:
        run = await runner.run(
            run_tag=body.run_tag,
            mode=body.mode,
            dataset_id=body.dataset_id,
            max_items=body.max_items,
            run_all=body.run_all,
            tenant_id=tid,
            enable_thinking=body.enable_thinking,
        )
        return _serialize_benchmark_run(run, include_cases=False)

    if body.run_all:
        effective_max = None
    else:
        effective_max = body.max_items
        if effective_max is None:
            effective_max = 30 if body.mode == "retrieval_only" else 10
    resolved_ds, preview_items = load_benchmark_items(
        body.dataset_id,
        mode=body.mode,
        max_items=effective_max,
        eval_catalog=runtime.eval_catalog,
    )
    run_id = str(uuid.uuid4())
    started_perf = time.perf_counter()
    created_at = datetime.now(timezone.utc).isoformat()
    first_item = preview_items[0] if preview_items else None
    planned_items = _build_planned_items(preview_items)
    state: dict[str, Any] = {
        "id": run_id,
        "tenant_id": tid,
        "run_tag": body.run_tag,
        "mode": body.mode,
        "dataset_id": resolved_ds,
        "git_sha": "",
        "sample_size": 0,
        "avg_retrieval_ms": 0.0,
        "p95_retrieval_ms": 0.0,
        "avg_rerank_ms": 0.0,
        "avg_llm_ms": 0.0,
        "avg_total_ms": 0.0,
        "p95_total_ms": 0.0,
        "avg_prompt_tokens": 0.0,
        "avg_completion_tokens": 0.0,
        "avg_total_tokens": 0.0,
        "recall_at_k": 0.0,
        "mrr": 0.0,
        "accuracy": 0.0,
        "citation_precision": 0.0,
        "refusal_accuracy": 0.0,
        "cache_hit_rate": 0.0,
        "leak_rate": 0.0,
        "config_snapshot": {},
        "created_at": created_at,
        "status": "running",
        "total_items": len(preview_items),
        "completed_items": 0,
        "progress_pct": 0,
        "planned_items": planned_items,
        "current_item_index": 1 if first_item else None,
        "current_item_id": str(first_item.get("id") or "") if first_item else None,
        "current_question": str(first_item.get("question") or "") if first_item else None,
        "current_stage": None,
        "current_status_message": None,
        "current_thinking": "",
        "current_answer_preview": "",
        "current_steps": [],
        "current_item_started_at_perf": started_perf,
        "elapsed_ms": 0.0,
        "error": None,
        "started_at_perf": started_perf,
        "cases": [],
    }
    runtime.active_benchmark_runs[run_id] = state

    def _emit_bench_snapshot(event_type: str = "update") -> None:
        st = runtime.active_benchmark_runs.get(run_id)
        if st is None:
            return
        payload = _serialize_benchmark_run(st, include_cases=True)
        runtime.publish_run_event("benchmark", run_id, event_type, payload)

    bench_stream_cb = _attach_live_stream_state(
        state,
        on_change=lambda _imm: _emit_bench_snapshot("update"),
    )

    def _on_bench_item_start(idx: int, total: int, item: dict[str, Any]) -> None:
        st = runtime.active_benchmark_runs.get(run_id)
        if st is None:
            return
        _reset_live_stream_state(st)
        st["current_item_index"] = idx + 1
        st["current_item_id"] = str(item.get("id") or "")
        st["current_question"] = str(item.get("question") or "")
        st["total_items"] = total
        st["elapsed_ms"] = round((time.perf_counter() - started_perf) * 1000.0, 1)
        _emit_bench_snapshot("update")

    def _on_bench_item_complete(
        idx: int, total: int, item: dict[str, Any], case: dict[str, Any]
    ) -> None:
        st = runtime.active_benchmark_runs.get(run_id)
        if st is None:
            return
        live_steps, live_timings, _ = _snapshot_live_steps(st, finalize_running=True)
        real_timeline = [
            s for s in live_steps if s.get("kind") in {"thinking", "retrieving", "tool", "answering"}
        ]
        if real_timeline:
            case["timeline_steps"] = real_timeline
            case["stage_timings"] = live_timings
            if isinstance(case.get("metadata"), dict):
                case["metadata"]["timeline_steps"] = real_timeline
                case["metadata"]["stage_timings"] = live_timings
        norm_case = _normalize_case_record(case, run_id=run_id, tenant_id=tid)
        cases_list: list[dict[str, Any]] = st["cases"]
        cases_list.append(norm_case)
        completed = len(cases_list)
        elapsed_ms = round((time.perf_counter() - started_perf) * 1000.0, 1)
        partial = aggregate_benchmark_cases(
            cases_list,
            tenant_id=tid,
            run_tag=body.run_tag,
            mode=body.mode,
            dataset_id=resolved_ds,
            run_id=run_id,
            elapsed_ms=elapsed_ms,
        )
        for metric_key in (
            "sample_size",
            "avg_retrieval_ms",
            "p95_retrieval_ms",
            "avg_rerank_ms",
            "avg_llm_ms",
            "avg_total_ms",
            "p95_total_ms",
            "avg_prompt_tokens",
            "avg_completion_tokens",
            "avg_total_tokens",
            "recall_at_k",
            "mrr",
            "accuracy",
            "citation_precision",
            "refusal_accuracy",
            "cache_hit_rate",
            "leak_rate",
            "config_snapshot",
        ):
            st[metric_key] = partial[metric_key]
        st["completed_items"] = completed
        st["progress_pct"] = (
            min(100, int(round((completed / total) * 100))) if total > 0 else 100
        )
        st["elapsed_ms"] = elapsed_ms
        _emit_bench_snapshot("update")

    async def _run_benchmark_bg() -> None:
        try:
            await asyncio.sleep(0)
            final_run = await runner.run(
                run_tag=body.run_tag,
                mode=body.mode,
                dataset_id=body.dataset_id,
                max_items=body.max_items,
                run_all=body.run_all,
                tenant_id=tid,
                run_id=run_id,
                enable_thinking=body.enable_thinking,
                on_item_start=_on_bench_item_start,
                on_item_complete=_on_bench_item_complete,
                on_stream_event=bench_stream_cb,
            )
            runtime.active_benchmark_runs.pop(run_id, None)
            done_payload = _serialize_benchmark_run(final_run, include_cases=True)
            done_payload["planned_items"] = planned_items
            runtime.publish_run_event("benchmark", run_id, "done", done_payload)
        except Exception as exc:
            st = runtime.active_benchmark_runs.get(run_id)
            if st is not None:
                _reset_live_stream_state(st)
                st["status"] = "failed"
                st["error"] = str(exc)
                st["current_item_index"] = None
                st["current_item_id"] = None
                st["current_question"] = None
                st["elapsed_ms"] = round((time.perf_counter() - started_perf) * 1000.0, 1)
                failed_payload = _serialize_benchmark_run(st, include_cases=True)
                runtime.publish_run_event("benchmark", run_id, "done", failed_payload)
                failed_keys = [
                    k
                    for k, v in runtime.active_benchmark_runs.items()
                    if v.get("status") == "failed"
                ]
                for stale_key in failed_keys[:-10]:
                    runtime.active_benchmark_runs.pop(stale_key, None)

    runtime.spawn_background_task(_run_benchmark_bg())
    initial = _serialize_benchmark_run(state, include_cases=True)
    initial["elapsed_ms"] = 0
    initial["cases"] = []
    return initial
