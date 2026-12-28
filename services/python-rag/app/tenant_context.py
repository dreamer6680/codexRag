"""Multi-tenant RBAC context, PostgreSQL RLS helper, secret encryption, and tenant catalog."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
import psycopg
from psycopg.rows import dict_row

from .auth import AuthenticatedUser
from .settings import settings

TenantRole = Literal[
    "platform_admin",
    "tenant_admin",
    "dept_editor",
    "member",
    "auditor",
]

VALID_TENANT_ROLES: frozenset[str] = frozenset(
    {"platform_admin", "tenant_admin", "dept_editor", "member", "auditor"}
)

_ENCRYPTED_PREFIX = "enc::"


def _derive_fernet_key(master_key: str) -> bytes:
    digest = hashlib.sha256(master_key.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plaintext: str, master_key: str) -> str:
    """Encrypt plaintext with Fernet using a SHA-256 derived key and `enc::` prefix."""
    if not plaintext:
        return ""
    if plaintext.startswith(_ENCRYPTED_PREFIX):
        return plaintext
    fernet = Fernet(_derive_fernet_key(master_key))
    token = fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{_ENCRYPTED_PREFIX}{token}"


def decrypt_secret(ciphertext: str, master_key: str) -> str:
    """Decrypt an `enc::` secret, or return legacy plaintext unchanged."""
    if not ciphertext:
        return ""
    if not ciphertext.startswith(_ENCRYPTED_PREFIX):
        return ciphertext
    token = ciphertext[len(_ENCRYPTED_PREFIX) :].encode("ascii")
    fernet = Fernet(_derive_fernet_key(master_key))
    try:
        return fernet.decrypt(token).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Failed to decrypt secret with provided master key") from exc


@dataclass(frozen=True)
class TenantContext:
    tenant_id: UUID
    tenant_slug: str
    tenant_name: str
    user_id: UUID
    email: str | None
    display_name: str | None
    role: TenantRole
    department_ids: tuple[UUID, ...] = ()
    department_codes: tuple[str, ...] = ()

    @property
    def is_admin(self) -> bool:
        return self.role in ("platform_admin", "tenant_admin")

    @property
    def can_manage_tenant(self) -> bool:
        return self.role in ("platform_admin", "tenant_admin")

    @property
    def can_write_data(self) -> bool:
        return self.role in ("platform_admin", "tenant_admin", "dept_editor")


def apply_rls_context(conn: Any, tenant_id: UUID, *, enforce: bool = True) -> None:
    """Bind the current transaction to a single tenant for PostgreSQL RLS."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (str(tenant_id),),
        )
        cur.execute(
            "SELECT set_config('app.rls_enforced', %s, true)",
            ("on" if enforce else "off",),
        )


@dataclass
class _TenantRecord:
    id: UUID
    slug: str
    name: str
    plan: str = "standard"
    token_quota_monthly: int = 10_000_000
    status: str = "active"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "slug": self.slug,
            "name": self.name,
            "plan": self.plan,
            "token_quota_monthly": self.token_quota_monthly,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


class InMemoryTenantStore:
    """In-memory backing store for TenantCatalog, used in offline unit tests."""

    def __init__(self) -> None:
        self.tenants: dict[UUID, _TenantRecord] = {}
        self.tenants_by_slug: dict[str, UUID] = {}
        self.members: dict[tuple[UUID, UUID], dict[str, Any]] = {}
        self.departments: dict[UUID, dict[str, Any]] = {}
        self.department_members: set[tuple[UUID, UUID, UUID]] = set()
        self.usage_ledger: list[dict[str, Any]] = []

    def ensure_personal_tenant(self, user: AuthenticatedUser) -> dict[str, Any]:
        slug = f"personal-{str(user.id)[:8]}"
        existing_id = self.tenants_by_slug.get(slug)
        if existing_id is not None:
            tenant = self.tenants[existing_id]
        else:
            tenant = _TenantRecord(
                id=uuid4(),
                slug=slug,
                name=user.display_name or user.email or "个人空间",
                plan="personal",
            )
            self.tenants[tenant.id] = tenant
            self.tenants_by_slug[slug] = tenant.id
        key = (tenant.id, user.id)
        if key not in self.members:
            now = datetime.now(timezone.utc).isoformat()
            self.members[key] = {
                "tenant_id": str(tenant.id),
                "user_id": str(user.id),
                "email": user.email,
                "display_name": user.display_name,
                "role": "tenant_admin",
                "status": "active",
                "created_at": now,
                "updated_at": now,
            }
        return tenant.to_dict()

    def create_tenant(
        self,
        *,
        slug: str,
        name: str,
        plan: str = "standard",
        token_quota_monthly: int = 10_000_000,
        owner: AuthenticatedUser | None = None,
    ) -> dict[str, Any]:
        if slug in self.tenants_by_slug:
            raise ValueError(f"Tenant slug already exists: {slug}")
        tenant = _TenantRecord(
            id=uuid4(),
            slug=slug,
            name=name,
            plan=plan,
            token_quota_monthly=token_quota_monthly,
        )
        self.tenants[tenant.id] = tenant
        self.tenants_by_slug[slug] = tenant.id
        if owner is not None:
            self.upsert_member(
                tenant.id,
                owner.id,
                role="tenant_admin",
                email=owner.email,
                display_name=owner.display_name,
            )
        return tenant.to_dict()

    def list_user_tenants(self, user_id: UUID) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for (tid, uid), member in self.members.items():
            if uid == user_id and member["status"] == "active":
                tenant = self.tenants.get(tid)
                if tenant and tenant.status == "active":
                    item = tenant.to_dict()
                    item["role"] = member["role"]
                    results.append(item)
        results.sort(key=lambda r: r["created_at"])
        return results

    def list_departments(self, tenant_id: UUID) -> list[dict[str, Any]]:
        depts = [d for d in self.departments.values() if d["tenant_id"] == str(tenant_id)]
        depts.sort(key=lambda d: d["code"])
        return depts

    def create_department(
        self,
        tenant_id: UUID,
        *,
        code: str,
        name: str,
        parent_id: UUID | None = None,
    ) -> dict[str, Any]:
        for existing in self.departments.values():
            if existing["tenant_id"] == str(tenant_id) and existing["code"] == code:
                raise ValueError(f"Department code already exists: {code}")
        dept_id = uuid4()
        now = datetime.now(timezone.utc).isoformat()
        record = {
            "id": str(dept_id),
            "tenant_id": str(tenant_id),
            "code": code,
            "name": name,
            "parent_id": str(parent_id) if parent_id else None,
            "created_at": now,
            "updated_at": now,
        }
        self.departments[dept_id] = record
        return record

    def list_members(self, tenant_id: UUID) -> list[dict[str, Any]]:
        return [
            dict(m)
            for (tid, _), m in self.members.items()
            if tid == tenant_id
        ]

    def upsert_member(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        role: TenantRole,
        status: str = "active",
        email: str | None = None,
        display_name: str | None = None,
        department_ids: list[UUID] | None = None,
    ) -> dict[str, Any]:
        if role not in VALID_TENANT_ROLES:
            raise ValueError(f"Invalid tenant role: {role}")
        now = datetime.now(timezone.utc).isoformat()
        key = (tenant_id, user_id)
        existing = self.members.get(key)
        record = {
            "tenant_id": str(tenant_id),
            "user_id": str(user_id),
            "email": email if email is not None else (existing["email"] if existing else None),
            "display_name": (
                display_name
                if display_name is not None
                else (existing["display_name"] if existing else None)
            ),
            "role": role,
            "status": status,
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }
        self.members[key] = record
        if department_ids is not None:
            self.department_members = {
                item
                for item in self.department_members
                if not (item[0] == tenant_id and item[2] == user_id)
            }
            for dept_id in department_ids:
                self.department_members.add((tenant_id, dept_id, user_id))
        return dict(record)

    def get_user_departments(
        self, tenant_id: UUID, user_id: UUID
    ) -> tuple[tuple[UUID, ...], tuple[str, ...]]:
        dept_ids: list[UUID] = []
        dept_codes: list[str] = []
        for tid, did, uid in self.department_members:
            if tid == tenant_id and uid == user_id:
                dept = self.departments.get(did)
                if dept is not None:
                    dept_ids.append(did)
                    dept_codes.append(dept["code"])
        return tuple(dept_ids), tuple(dept_codes)

    def record_usage(
        self,
        tenant_id: UUID,
        *,
        user_id: UUID | None = None,
        conversation_id: UUID | None = None,
        model_id: str = "",
        operation: str = "chat",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int | None = None,
        cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        total = total_tokens if total_tokens is not None else prompt_tokens + completion_tokens
        entry = {
            "id": str(uuid4()),
            "tenant_id": str(tenant_id),
            "user_id": str(user_id) if user_id else None,
            "conversation_id": str(conversation_id) if conversation_id else None,
            "model_id": model_id,
            "operation": operation,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total,
            "cost_usd": cost_usd,
            "created_at": datetime.now(timezone.utc),
        }
        self.usage_ledger.append(entry)
        return {**entry, "created_at": entry["created_at"].isoformat()}

    def monthly_usage_summary(
        self, tenant_id: UUID, *, now: datetime | None = None
    ) -> dict[str, Any]:
        ref = now or datetime.now(timezone.utc)
        month_start = ref.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        prompt_sum = 0
        completion_sum = 0
        total_sum = 0
        cost_sum = 0.0
        request_count = 0
        for row in self.usage_ledger:
            if row["tenant_id"] == str(tenant_id) and row["created_at"] >= month_start:
                prompt_sum += row["prompt_tokens"]
                completion_sum += row["completion_tokens"]
                total_sum += row["total_tokens"]
                cost_sum += row["cost_usd"]
                request_count += 1
        tenant = self.tenants.get(tenant_id)
        quota = tenant.token_quota_monthly if tenant else 0
        return {
            "tenant_id": str(tenant_id),
            "month": month_start.strftime("%Y-%m"),
            "prompt_tokens": prompt_sum,
            "completion_tokens": completion_sum,
            "total_tokens": total_sum,
            "cost_usd": round(cost_sum, 6),
            "request_count": request_count,
            "token_quota_monthly": quota,
            "remaining_tokens": max(0, quota - total_sum),
        }


class TenantCatalog:
    """Manages tenants, memberships, departments, and monthly token quotas.

    Backed by PostgreSQL in production, or an `InMemoryTenantStore` in unit tests.
    """

    def __init__(
        self,
        dsn: str | None = None,
        *,
        memory_store: InMemoryTenantStore | None = None,
    ) -> None:
        self._dsn = dsn if dsn is not None else settings.postgres_dsn
        self._memory = memory_store

    def _connect(self) -> psycopg.Connection[dict[str, Any]]:
        return psycopg.connect(self._dsn, row_factory=dict_row)

    def ensure_schema(self) -> None:
        if self._memory is not None:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM tenants LIMIT 1")

    def ensure_personal_tenant(self, user: AuthenticatedUser) -> dict[str, Any]:
        if self._memory is not None:
            return self._memory.ensure_personal_tenant(user)
        slug = f"personal-{str(user.id)[:8]}"
        name = user.display_name or user.email or "个人空间"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app_users (id, email, display_name)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (id) DO UPDATE
                    SET email = COALESCE(EXCLUDED.email, app_users.email),
                        display_name = COALESCE(EXCLUDED.display_name, app_users.display_name),
                        updated_at = now()
                    """,
                    (user.id, user.email, user.display_name),
                )
                cur.execute(
                    """
                    INSERT INTO tenants (slug, name, plan, status)
                    VALUES (%s, %s, 'personal', 'active')
                    ON CONFLICT (slug) DO UPDATE SET updated_at = tenants.updated_at
                    RETURNING id, slug, name, plan, token_quota_monthly, status, created_at, updated_at
                    """,
                    (slug, name),
                )
                tenant = cur.fetchone()
                assert tenant is not None
                cur.execute(
                    """
                    INSERT INTO tenant_members (tenant_id, user_id, role, status)
                    VALUES (%s, %s, 'tenant_admin', 'active')
                    ON CONFLICT (tenant_id, user_id) DO NOTHING
                    """,
                    (tenant["id"], user.id),
                )
            conn.commit()
        return _serialize_row(tenant)

    def list_user_tenants(self, user_id: UUID) -> list[dict[str, Any]]:
        if self._memory is not None:
            return self._memory.list_user_tenants(user_id)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT t.id, t.slug, t.name, t.plan, t.token_quota_monthly,
                           t.status, t.created_at, t.updated_at, tm.role
                    FROM tenants t
                    JOIN tenant_members tm ON tm.tenant_id = t.id
                    WHERE tm.user_id = %s
                      AND tm.status = 'active'
                      AND t.status = 'active'
                    ORDER BY t.created_at ASC
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
        return [_serialize_row(r) for r in rows]

    def resolve_context(
        self,
        user: AuthenticatedUser,
        requested_tenant_id: str | UUID | None = None,
    ) -> TenantContext:
        """Resolve and authorize a user's TenantContext.

        Fail-closed: if `requested_tenant_id` is provided, the user MUST be an active
        member of that tenant (by UUID or slug), otherwise HTTP 403 is raised.
        If omitted, defaults to the user's first active tenant (creating a personal
        tenant if the user has none).
        """
        tenants = self.list_user_tenants(user.id)
        if not tenants and requested_tenant_id is None:
            self.ensure_personal_tenant(user)
            tenants = self.list_user_tenants(user.id)

        selected: dict[str, Any] | None = None
        if requested_tenant_id is not None:
            req_str = str(requested_tenant_id).strip()
            for item in tenants:
                if item["id"] == req_str or item["slug"] == req_str:
                    selected = item
                    break
            if selected is None:
                raise HTTPException(
                    status_code=403,
                    detail="无权访问请求的租户空间",
                )
        else:
            if not tenants:
                raise HTTPException(status_code=403, detail="用户未归属任何有效租户")
            selected = tenants[0]

        tenant_id = UUID(str(selected["id"]))
        role: TenantRole = selected["role"]
        dept_ids, dept_codes = self._get_user_departments(tenant_id, user.id)
        return TenantContext(
            tenant_id=tenant_id,
            tenant_slug=selected["slug"],
            tenant_name=selected["name"],
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=role,
            department_ids=dept_ids,
            department_codes=dept_codes,
        )

    def _get_user_departments(
        self, tenant_id: UUID, user_id: UUID
    ) -> tuple[tuple[UUID, ...], tuple[str, ...]]:
        if self._memory is not None:
            return self._memory.get_user_departments(tenant_id, user_id)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT d.id, d.code
                    FROM department_members dm
                    JOIN departments d ON d.id = dm.department_id
                    WHERE dm.tenant_id = %s AND dm.user_id = %s
                    ORDER BY d.code ASC
                    """,
                    (tenant_id, user_id),
                )
                rows = cur.fetchall()
        dept_ids = tuple(UUID(str(r["id"])) for r in rows)
        dept_codes = tuple(str(r["code"]) for r in rows)
        return dept_ids, dept_codes

    def create_tenant(
        self,
        *,
        slug: str,
        name: str,
        plan: str = "standard",
        token_quota_monthly: int = 10_000_000,
        owner: AuthenticatedUser | None = None,
    ) -> dict[str, Any]:
        if self._memory is not None:
            return self._memory.create_tenant(
                slug=slug,
                name=name,
                plan=plan,
                token_quota_monthly=token_quota_monthly,
                owner=owner,
            )
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO tenants (slug, name, plan, token_quota_monthly, status)
                    VALUES (%s, %s, %s, %s, 'active')
                    RETURNING id, slug, name, plan, token_quota_monthly, status, created_at, updated_at
                    """,
                    (slug, name, plan, token_quota_monthly),
                )
                tenant = cur.fetchone()
                assert tenant is not None
                if owner is not None:
                    cur.execute(
                        """
                        INSERT INTO app_users (id, email, display_name)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (owner.id, owner.email, owner.display_name),
                    )
                    cur.execute(
                        """
                        INSERT INTO tenant_members (tenant_id, user_id, role, status)
                        VALUES (%s, %s, 'tenant_admin', 'active')
                        ON CONFLICT (tenant_id, user_id) DO UPDATE SET role = 'tenant_admin', status = 'active'
                        """,
                        (tenant["id"], owner.id),
                    )
            conn.commit()
        return _serialize_row(tenant)

    def list_departments(self, tenant_id: UUID) -> list[dict[str, Any]]:
        if self._memory is not None:
            return self._memory.list_departments(tenant_id)
        with self._connect() as conn:
            apply_rls_context(conn, tenant_id)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, tenant_id, code, name, parent_id, created_at, updated_at
                    FROM departments
                    WHERE tenant_id = %s
                    ORDER BY code ASC
                    """,
                    (tenant_id,),
                )
                rows = cur.fetchall()
        return [_serialize_row(r) for r in rows]

    def create_department(
        self,
        tenant_id: UUID,
        *,
        code: str,
        name: str,
        parent_id: UUID | None = None,
    ) -> dict[str, Any]:
        if self._memory is not None:
            return self._memory.create_department(
                tenant_id, code=code, name=name, parent_id=parent_id
            )
        with self._connect() as conn:
            apply_rls_context(conn, tenant_id)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO departments (tenant_id, code, name, parent_id)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, tenant_id, code, name, parent_id, created_at, updated_at
                    """,
                    (tenant_id, code, name, parent_id),
                )
                row = cur.fetchone()
                assert row is not None
            conn.commit()
        return _serialize_row(row)

    def list_members(self, tenant_id: UUID) -> list[dict[str, Any]]:
        if self._memory is not None:
            return self._memory.list_members(tenant_id)
        with self._connect() as conn:
            apply_rls_context(conn, tenant_id)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT tm.tenant_id, tm.user_id, u.email, u.display_name,
                           tm.role, tm.status, tm.created_at, tm.updated_at
                    FROM tenant_members tm
                    LEFT JOIN app_users u ON u.id = tm.user_id
                    WHERE tm.tenant_id = %s
                    ORDER BY tm.created_at ASC
                    """,
                    (tenant_id,),
                )
                rows = cur.fetchall()
        return [_serialize_row(r) for r in rows]

    def upsert_member(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        role: TenantRole,
        status: str = "active",
        email: str | None = None,
        display_name: str | None = None,
        department_ids: list[UUID] | None = None,
    ) -> dict[str, Any]:
        if role not in VALID_TENANT_ROLES:
            raise ValueError(f"Invalid tenant role: {role}")
        if self._memory is not None:
            return self._memory.upsert_member(
                tenant_id,
                user_id,
                role=role,
                status=status,
                email=email,
                display_name=display_name,
                department_ids=department_ids,
            )
        with self._connect() as conn:
            apply_rls_context(conn, tenant_id)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app_users (id, email, display_name)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (id) DO UPDATE
                    SET email = COALESCE(EXCLUDED.email, app_users.email),
                        display_name = COALESCE(EXCLUDED.display_name, app_users.display_name),
                        updated_at = now()
                    """,
                    (user_id, email, display_name),
                )
                cur.execute(
                    """
                    INSERT INTO tenant_members (tenant_id, user_id, role, status)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (tenant_id, user_id) DO UPDATE
                    SET role = EXCLUDED.role,
                        status = EXCLUDED.status,
                        updated_at = now()
                    RETURNING tenant_id, user_id, role, status, created_at, updated_at
                    """,
                    (tenant_id, user_id, role, status),
                )
                row = cur.fetchone()
                assert row is not None
                if department_ids is not None:
                    cur.execute(
                        "DELETE FROM department_members WHERE tenant_id = %s AND user_id = %s",
                        (tenant_id, user_id),
                    )
                    for dept_id in department_ids:
                        cur.execute(
                            """
                            INSERT INTO department_members (tenant_id, department_id, user_id)
                            VALUES (%s, %s, %s)
                            ON CONFLICT DO NOTHING
                            """,
                            (tenant_id, dept_id, user_id),
                        )
            conn.commit()
        return _serialize_row(row)

    def record_usage(
        self,
        tenant_id: UUID,
        *,
        user_id: UUID | None = None,
        conversation_id: UUID | None = None,
        model_id: str = "",
        operation: str = "chat",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int | None = None,
        cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        if self._memory is not None:
            return self._memory.record_usage(
                tenant_id,
                user_id=user_id,
                conversation_id=conversation_id,
                model_id=model_id,
                operation=operation,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                cost_usd=cost_usd,
            )
        total = total_tokens if total_tokens is not None else prompt_tokens + completion_tokens
        with self._connect() as conn:
            apply_rls_context(conn, tenant_id)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO tenant_usage_ledger (
                        tenant_id, user_id, conversation_id, model_id, operation,
                        prompt_tokens, completion_tokens, total_tokens, cost_usd
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, tenant_id, user_id, conversation_id, model_id, operation,
                              prompt_tokens, completion_tokens, total_tokens, cost_usd, created_at
                    """,
                    (
                        tenant_id,
                        user_id,
                        conversation_id,
                        model_id,
                        operation,
                        prompt_tokens,
                        completion_tokens,
                        total,
                        cost_usd,
                    ),
                )
                row = cur.fetchone()
                assert row is not None
            conn.commit()
        return _serialize_row(row)

    def monthly_usage_summary(
        self, tenant_id: UUID, *, now: datetime | None = None
    ) -> dict[str, Any]:
        if self._memory is not None:
            return self._memory.monthly_usage_summary(tenant_id, now=now)
        ref = now or datetime.now(timezone.utc)
        month_start = ref.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        with self._connect() as conn:
            apply_rls_context(conn, tenant_id)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT token_quota_monthly FROM tenants WHERE id = %s",
                    (tenant_id,),
                )
                t_row = cur.fetchone()
                quota = int(t_row["token_quota_monthly"]) if t_row else 0
                cur.execute(
                    """
                    SELECT COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                           COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                           COUNT(*) AS request_count
                    FROM tenant_usage_ledger
                    WHERE tenant_id = %s AND created_at >= %s
                    """,
                    (tenant_id, month_start),
                )
                agg = cur.fetchone()
                assert agg is not None
        total = int(agg["total_tokens"])
        return {
            "tenant_id": str(tenant_id),
            "month": month_start.strftime("%Y-%m"),
            "prompt_tokens": int(agg["prompt_tokens"]),
            "completion_tokens": int(agg["completion_tokens"]),
            "total_tokens": total,
            "cost_usd": round(float(agg["cost_usd"]), 6),
            "request_count": int(agg["request_count"]),
            "token_quota_monthly": quota,
            "remaining_tokens": max(0, quota - total),
        }

    def check_quota(
        self,
        tenant_id: UUID,
        *,
        estimated_tokens: int = 0,
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        summary = self.monthly_usage_summary(tenant_id, now=now)
        quota = summary["token_quota_monthly"]
        if quota <= 0:
            return True, summary
        allowed = (summary["total_tokens"] + max(0, estimated_tokens)) <= quota
        return allowed, summary


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, UUID):
            out[k] = str(v)
        elif isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out
