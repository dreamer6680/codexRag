"""Tenant-scoped Agent Profiles and default enterprise assistant templates.

Supports both PostgreSQL (``agent_profiles`` table from migration 006) and an
in-memory store for fast unit tests and sandbox execution.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

AgentStatus = Literal["active", "disabled", "archived"]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AgentProfile(BaseModel):
    id: str
    tenant_id: str
    slug: str
    name: str
    description: str = ""
    system_prompt: str = ""
    enabled_capabilities: list[str] = Field(default_factory=lambda: ["rag", "biz_query"])
    allowed_connector_ids: list[str] = Field(default_factory=list)
    allowed_kb_ids: list[str] = Field(default_factory=list)
    model_override: str | None = None
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tool_calls: int = Field(default=6, ge=1, le=20)
    is_default: bool = False
    mode: str | None = None
    status: AgentStatus = "active"
    created_by: str | None = None
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)


class CreateAgentProfileRequest(BaseModel):
    slug: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    system_prompt: str = Field(default="", max_length=8000)
    enabled_capabilities: list[str] = Field(default_factory=lambda: ["rag", "biz_query"])
    allowed_connector_ids: list[str] = Field(default_factory=list)
    allowed_kb_ids: list[str] = Field(default_factory=list)
    model_override: str | None = None
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tool_calls: int = Field(default=6, ge=1, le=20)
    is_default: bool = False


class UpdateAgentProfileRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    system_prompt: str | None = Field(default=None, max_length=8000)
    enabled_capabilities: list[str] | None = None
    allowed_connector_ids: list[str] | None = None
    allowed_kb_ids: list[str] | None = None
    model_override: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tool_calls: int | None = Field(default=None, ge=1, le=20)
    is_default: bool | None = None
    status: AgentStatus | None = None


DEFAULT_AGENT_TEMPLATES: list[dict[str, Any]] = [
    {
        "slug": "general-assistant",
        "name": "全能业务助手",
        "description": "统一编排知识库检索、业务数据查询、工单审批流与租户连接器的默认企业助手。",
        "system_prompt": (
            "你是当前租户的企业全能业务助手。回答必须严格基于工具返回的带编号证据"
            "（[S*] 知识文档、[D*] 业务数据、[T*] 外部系统、[W*] 审批动作），禁止编造数据或跨租户引用；"
            "涉及写操作或高风险动作时必须发起人工审批。"
        ),
        "enabled_capabilities": ["rag", "biz_query", "workflow", "connector", "memory"],
        "temperature": 0.2,
        "max_tool_calls": 6,
        "is_default": True,
    },
    {
        "slug": "after-sales-ops",
        "name": "售后运营专员",
        "description": "专注订单履约核查、物流异常诊断、售后政策解读与退款/补发审批工单发起。",
        "system_prompt": (
            "你是售后运营专员。优先核查订单、物流运单、售后单与售后制度文档，给出明确的处理路径；"
            "涉及退款、赔付或创建服务工单时需整理关键单号与金额并提交 HITL 审批确认。"
        ),
        "enabled_capabilities": ["rag", "biz_query", "workflow", "memory"],
        "temperature": 0.15,
        "max_tool_calls": 6,
        "is_default": False,
    },
    {
        "slug": "biz-analyst",
        "name": "经营数据分析师",
        "description": "专注结构化业务数据聚合、低库存预警、商品口碑分析与经营指标洞察。",
        "system_prompt": (
            "你是经营数据分析师。使用结构化业务查询工具执行白名单过滤、聚合与分组统计，"
            "绝不输出或猜测敏感个人隐私字段；回答中需清晰列出口径、统计基数与 [D*] 数据引用。"
        ),
        "enabled_capabilities": ["biz_query", "rag", "memory"],
        "temperature": 0.1,
        "max_tool_calls": 8,
        "is_default": False,
    },
    {
        "slug": "compliance-advisor",
        "name": "合规知识顾问",
        "description": "专注制度、SOP、质量合规与合同条款问答，无充分文档依据时严格拒答。",
        "system_prompt": (
            "你是企业合规知识顾问。仅依据知识库中的正式制度与文档作答并逐条标注 [S*] 引用；"
            "若文档未覆盖该问题或证据不足，必须明确说明并拒绝猜测。"
        ),
        "enabled_capabilities": ["rag", "memory"],
        "temperature": 0.1,
        "max_tool_calls": 4,
        "is_default": False,
    },
]


class AgentProfileService:
    """Tenant-scoped CRUD service for Agent Profiles."""

    def __init__(
        self,
        postgres_dsn: str | None = None,
        *,
        use_memory: bool | None = None,
    ) -> None:
        if use_memory is None:
            self._use_memory = postgres_dsn is None
        else:
            self._use_memory = use_memory
        self._postgres_dsn = postgres_dsn
        self._schema_ready = False
        # In-memory store: tenant_id -> {profile_id: AgentProfile}
        self._store: dict[str, dict[str, AgentProfile]] = {}

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        dsn = self._postgres_dsn
        if not dsn:
            from app.settings import settings

            dsn = settings.postgres_dsn
        return psycopg.connect(dsn, row_factory=dict_row)

    def ensure_schema(self) -> None:
        if self._use_memory or self._schema_ready:
            return
        from app.document_catalog import apply_migrations

        with self._connect() as conn:
            apply_migrations(conn)
        self._schema_ready = True

    @staticmethod
    def _from_pg_row(row: dict[str, Any]) -> AgentProfile:
        return AgentProfile(
            id=str(row["id"]),
            tenant_id=str(row["tenant_id"]),
            slug=row["slug"],
            name=row["name"],
            description=row.get("description") or "",
            system_prompt=row.get("system_prompt") or "",
            enabled_capabilities=list(row.get("enabled_capabilities") or []),
            allowed_connector_ids=[str(x) for x in (row.get("allowed_connector_ids") or [])],
            allowed_kb_ids=[str(x) for x in (row.get("allowed_kb_ids") or [])],
            model_override=row.get("model_override"),
            temperature=float(row.get("temperature", 0.2)),
            max_tool_calls=int(row.get("max_tool_calls", 6)),
            is_default=bool(row.get("is_default", False)),
            status=row.get("status") or "active",
            created_by=str(row["created_by"]) if row.get("created_by") else None,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def ensure_defaults(self, tenant_id: str) -> list[AgentProfile]:
        """Idempotently seed the 4 built-in templates for ``tenant_id``."""
        existing = self.list_profiles(tenant_id, include_archived=True)
        existing_slugs = {p.slug for p in existing}
        has_default = any(p.is_default and p.status == "active" for p in existing)

        for tpl in DEFAULT_AGENT_TEMPLATES:
            if tpl["slug"] in existing_slugs:
                continue
            req = CreateAgentProfileRequest(
                slug=tpl["slug"],
                name=tpl["name"],
                description=tpl["description"],
                system_prompt=tpl["system_prompt"],
                enabled_capabilities=list(tpl["enabled_capabilities"]),
                temperature=tpl["temperature"],
                max_tool_calls=tpl["max_tool_calls"],
                is_default=bool(tpl["is_default"]) and not has_default,
            )
            created = self.create_profile(tenant_id, req)
            if created.is_default:
                has_default = True
        return self.list_profiles(tenant_id)

    def list_profiles(
        self,
        tenant_id: str,
        *,
        include_archived: bool = False,
    ) -> list[AgentProfile]:
        if self._use_memory:
            profiles = [
                deepcopy(p)
                for p in self._store.get(tenant_id, {}).values()
                if include_archived or p.status != "archived"
            ]
            profiles.sort(key=lambda p: (not p.is_default, p.created_at, p.slug))
            return profiles

        self.ensure_schema()
        sql = "SELECT * FROM agent_profiles WHERE tenant_id = %s"
        if not include_archived:
            sql += " AND status != 'archived'"
        sql += " ORDER BY is_default DESC, created_at ASC, slug ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, (tenant_id,)).fetchall()
        return [self._from_pg_row(row) for row in rows]

    def get_profile(self, tenant_id: str, profile_id: str) -> AgentProfile | None:
        if self._use_memory:
            bucket = self._store.get(tenant_id, {})
            direct = bucket.get(profile_id)
            if direct is not None:
                return deepcopy(direct)
            for p in bucket.values():
                if p.slug == profile_id:
                    return deepcopy(p)
            return None

        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM agent_profiles
                WHERE tenant_id = %s AND (id::text = %s OR slug = %s)
                LIMIT 1
                """,
                (tenant_id, profile_id, profile_id),
            ).fetchone()
        return self._from_pg_row(row) if row else None

    def create_profile(
        self,
        tenant_id: str,
        request: CreateAgentProfileRequest,
        *,
        created_by: str | None = None,
    ) -> AgentProfile:
        if self._use_memory:
            bucket = self._store.setdefault(tenant_id, {})
            if any(p.slug == request.slug for p in bucket.values()):
                raise ValueError(f"Agent slug {request.slug!r} already exists in tenant {tenant_id}")
            if request.is_default:
                for p in bucket.values():
                    p.is_default = False
            now = _utc_now()
            profile = AgentProfile(
                id=str(uuid4()),
                tenant_id=tenant_id,
                slug=request.slug,
                name=request.name,
                description=request.description,
                system_prompt=request.system_prompt,
                enabled_capabilities=list(request.enabled_capabilities),
                allowed_connector_ids=list(request.allowed_connector_ids),
                allowed_kb_ids=list(request.allowed_kb_ids),
                model_override=request.model_override,
                temperature=request.temperature,
                max_tool_calls=request.max_tool_calls,
                is_default=request.is_default,
                status="active",
                created_by=created_by,
                created_at=now,
                updated_at=now,
            )
            bucket[profile.id] = profile
            return deepcopy(profile)

        self.ensure_schema()
        pid = str(uuid4())
        with self._connect() as conn:
            if request.is_default:
                conn.execute(
                    "UPDATE agent_profiles SET is_default = false WHERE tenant_id = %s",
                    (tenant_id,),
                )
            row = conn.execute(
                """
                INSERT INTO agent_profiles (
                    id, tenant_id, slug, name, description, system_prompt,
                    enabled_capabilities, allowed_connector_ids, allowed_kb_ids,
                    model_override, temperature, max_tool_calls, is_default,
                    status, created_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::uuid[], %s::uuid[], %s, %s, %s, %s, 'active', %s)
                RETURNING *
                """,
                (
                    pid,
                    tenant_id,
                    request.slug,
                    request.name,
                    request.description,
                    request.system_prompt,
                    list(request.enabled_capabilities),
                    list(request.allowed_connector_ids),
                    list(request.allowed_kb_ids),
                    request.model_override,
                    request.temperature,
                    request.max_tool_calls,
                    request.is_default,
                    created_by,
                ),
            ).fetchone()
        return self._from_pg_row(row)

    def update_profile(
        self,
        tenant_id: str,
        profile_id: str,
        request: UpdateAgentProfileRequest,
    ) -> AgentProfile | None:
        patch = request.model_dump(exclude_none=True)
        if self._use_memory:
            bucket = self._store.get(tenant_id, {})
            target = bucket.get(profile_id)
            if target is None:
                target = next((p for p in bucket.values() if p.slug == profile_id), None)
            if target is None:
                return None
            if patch.get("is_default") is True:
                for p in bucket.values():
                    p.is_default = False
            updated = target.model_copy(update={**patch, "updated_at": _utc_now()})
            bucket[updated.id] = updated
            return deepcopy(updated)

        existing = self.get_profile(tenant_id, profile_id)
        if existing is None:
            return None
        if not patch:
            return existing
        self.ensure_schema()
        assignments: list[str] = []
        values: list[Any] = []
        for col, val in patch.items():
            if col in {"allowed_connector_ids", "allowed_kb_ids"}:
                assignments.append(f"{col} = %s::uuid[]")
            else:
                assignments.append(f"{col} = %s")
            values.append(val)
        assignments.append("updated_at = now()")
        values.extend([tenant_id, existing.id])

        with self._connect() as conn:
            if patch.get("is_default") is True:
                conn.execute(
                    "UPDATE agent_profiles SET is_default = false WHERE tenant_id = %s",
                    (tenant_id,),
                )
            row = conn.execute(
                f"UPDATE agent_profiles SET {', '.join(assignments)} "
                f"WHERE tenant_id = %s AND id = %s RETURNING *",
                tuple(values),
            ).fetchone()
        return self._from_pg_row(row) if row else None

    def delete_profile(self, tenant_id: str, profile_id: str) -> bool:
        if self._use_memory:
            bucket = self._store.get(tenant_id, {})
            if profile_id in bucket:
                del bucket[profile_id]
                return True
            for pid, p in list(bucket.items()):
                if p.slug == profile_id:
                    del bucket[pid]
                    return True
            return False

        self.ensure_schema()
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM agent_profiles WHERE tenant_id = %s AND (id::text = %s OR slug = %s)",
                (tenant_id, profile_id, profile_id),
            )
            return cur.rowcount > 0
