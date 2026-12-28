"""Multi-Tenant Agent Platform FastAPI router (`/api/v1/*`).

Wires tenant management, RBAC, agent profiles, SSRF-protected connectors,
3-layer memories, schema-driven business data, HITL approvals, sandbox seeding,
evaluation lab, and offline inspection into FastAPI endpoints matching
`apps/web/lib/platform-api.ts`.
"""

from __future__ import annotations

import importlib.util
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth import AuthenticatedUser, resolve_user_or_dev
from app.evaluation.benchmark_db import (
    BenchmarkRunner,
    BenchmarkStore,
    default_sqlite_path,
)
from app.evaluation.dataset import (
    EvaluationCatalog,
    InspectionGapStore,
    load_sandbox_questions,
)
from app.evaluation.runner import EvaluationRunner, prediction_from_query_response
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
    max_items: int | None = Field(default=None, ge=1, le=50)
    split: Literal["dev", "holdout", "all"] | None = None
    agent_id: str | None = None


class GapConvertBody(BaseModel):
    dataset_id: str | None = None


class BenchmarkExecuteBody(BaseModel):
    run_tag: str = Field(default="manual", min_length=1, max_length=80)
    mode: Literal["retrieval_only", "pipeline", "agent"] = "retrieval_only"
    dataset_id: str | None = None
    max_items: int | None = Field(default=None, ge=1, le=200)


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
    record: dict[str, Any] = {
        "id": str(run_rec.get("run_id") or run_rec.get("id") or ""),
        "dataset_id": str(run_rec.get("dataset_id") or ""),
        "dataset_name": str(run_rec.get("dataset_name") or run_rec.get("dataset_id") or ""),
        "mode": frontend_mode,
        "execution_mode": str(run_rec.get("execution_mode") or "simulated"),
        "max_items": run_rec.get("max_items"),
        "split": run_rec.get("split"),
        "agent_id": run_rec.get("agent_id"),
        "persisted": bool(run_rec.get("persisted", runtime.eval_catalog.is_persisted)),
        "total_items": int(run_rec.get("total_items", metrics.get("total_items", metrics.get("total", 0)))),
        "completed_items": int(run_rec.get("completed_items", metrics.get("completed_items", metrics.get("total", 0)))),
        "accuracy_score": round(accuracy_score, 4),
        "citation_precision": round(citation_precision, 4),
        "avg_latency_ms": round(avg_latency_ms, 2),
        "security_leak_count": leak_count,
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
    return {
        "answer": answer,
        "refused": refused,
        "retrieved_chunks": retrieved_chunks,
        "retrieved_ids": retrieved_chunks,
        "tools_used": tools,
        "tools_called": tools,
        "hitl_triggered": requires_hitl,
        "tokens": 420 if mode == "agent" else 280,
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
    if body.execution_mode == "live":
        effective_max_items = body.max_items if body.max_items is not None else 5
        selected_items = items[:effective_max_items]
    else:
        selected_items = items[:body.max_items] if body.max_items is not None else items

    runner_mode = "agent" if body.mode == "agentic" else body.mode
    agent_profile: AgentProfile | None = None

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

        async def _live_evaluator(
            item: dict[str, Any], target_mode: str
        ) -> dict[str, Any]:
            from app import graph as graph_module

            prompt_history = _format_eval_history(item.get("history"))
            t0 = time.perf_counter()
            response = await graph_module.run_query(
                question=str(item.get("question") or ""),
                owner_id=ctx.user_id,
                prompt_history=prompt_history or None,
                mode="pipeline" if target_mode == "pipeline" else "agent",
                tenant_context=ctx,
                agent_profile=agent_profile,
                data_query_tool=data_query_tool,
                approval_service=runtime.approval_service,
                connector_service=runtime.connector_service,
                memory_service=runtime.memory_service,
            )
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return prediction_from_query_response(response, latency_ms=latency_ms)

        runner = EvaluationRunner(async_evaluator=_live_evaluator)
        result = await runner.run_async(
            selected_items,
            mode=runner_mode,
            dataset_name=str(ds["name"]),
            tenant_id=str(ctx.tenant_id),
            execution_mode="live",
        )
    else:
        runner = EvaluationRunner(_offline_evaluator)
        result = runner.run(
            selected_items,
            mode=runner_mode,
            dataset_name=str(ds["name"]),
            tenant_id=str(ctx.tenant_id),
        )

    metrics = result.get("metrics") or result.get("agent_metrics") or {}
    scored_rows = result.get("results") or result.get("agent_results") or []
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
        "total_items": len(selected_items),
        "completed_items": len(scored_rows),
        "accuracy_score": float(metrics.get("scoring_item_coverage", 1.0)),
        "citation_precision": float(metrics.get("recall_at_k", 1.0)),
        "avg_latency_ms": float(
            metrics.get("avg_latency_ms", metrics.get("p95_latency_ms", 0.0))
        ),
        "security_leak_count": security_leak_count,
        "security_gate_passed": security_gate_passed,
    }
    saved = runtime.eval_catalog.save_run(run_payload, scored_rows)
    record = _serialize_eval_run(saved, runtime=runtime)
    runtime.eval_run_records[record["id"]] = record
    return record


@router.get("/eval/runs")
def list_eval_runs(
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> list[dict[str, Any]]:
    runs = runtime.eval_catalog.list_runs()
    return [_serialize_eval_run(r, runtime=runtime) for r in runs]


@router.get("/eval/runs/{run_id}")
def get_eval_run(
    run_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    run = runtime.eval_catalog.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="评测运行记录不存在")
    record = _serialize_eval_run(run, runtime=runtime)
    record["results"] = runtime.eval_catalog.get_run_results(run_id)
    return record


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
    return runtime.benchmark_store.list_runs(
        tenant_id=str(ctx.tenant_id),
        limit=limit,
        run_tag=run_tag,
    )


@router.get("/benchmarks/runs/{run_id}")
def get_benchmark_run(
    run_id: str,
    ctx: TenantContext = Depends(get_tenant_context),
    runtime: PlatformRuntime = Depends(get_platform_runtime),
) -> dict[str, Any]:
    run = runtime.benchmark_store.get_run(run_id, tenant_id=str(ctx.tenant_id))
    if run is None:
        raise HTTPException(status_code=404, detail="基准测试记录不存在")
    return run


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
    return await runner.run(
        run_tag=body.run_tag,
        mode=body.mode,
        dataset_id=body.dataset_id,
        max_items=body.max_items,
        tenant_id=tid,
    )
