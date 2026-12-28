"""3-Layer Enterprise Memory Service (user-scoped & tenant-scoped long-term memories).

Backs onto PostgreSQL ``tenant_memories`` (migration 006) or an in-memory store.

Scoping invariants:
- ``tenant`` memories are shared across members of the same ``tenant_id`` and
  never leak across tenants.
- ``user`` memories are isolated to ``(tenant_id, user_id)`` so another user in
  the same tenant cannot read or inject them.
- ``format_prompt_context`` assembles concise tenant + user memory blocks capped
  to ``max_chars`` characters for system prompt injection.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4
import json

from pydantic import BaseModel, Field

MemoryScope = Literal["user", "tenant"]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MemoryEntry(BaseModel):
    id: str
    tenant_id: str
    scope: MemoryScope
    user_id: str | None = None
    key: str
    content: str
    source: str = "manual"
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)


class MemoryService:
    """Tenant- and user-isolated long-term memory service."""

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
        # In-memory store: tenant_id -> {memory_id: MemoryEntry}
        self._store: dict[str, dict[str, MemoryEntry]] = {}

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
    def _from_pg_row(row: dict[str, Any]) -> MemoryEntry:
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            meta = json.loads(meta)
        layer = row.get("layer") or "tenant"
        scope: MemoryScope = "user" if layer == "user" else "tenant"
        user_id = row.get("scope_id") if scope == "user" else None
        return MemoryEntry(
            id=str(row["id"]),
            tenant_id=str(row["tenant_id"]),
            scope=scope,
            user_id=str(user_id) if user_id else None,
            key=row["memory_key"],
            content=row["content"],
            source=str(meta.get("source") or "manual"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def upsert_memory(
        self,
        tenant_id: str,
        *,
        scope: MemoryScope,
        key: str,
        content: str,
        user_id: str | None = None,
        source: str = "manual",
    ) -> MemoryEntry:
        if not tenant_id:
            raise ValueError("tenant_id 不能为空")
        if scope not in {"user", "tenant"}:
            raise ValueError(f"不支持的记忆作用域: {scope!r}")
        cleaned_key = key.strip()
        cleaned_content = content.strip()
        if not cleaned_key:
            raise ValueError("memory key 不能为空")
        if not cleaned_content:
            raise ValueError("memory content 不能为空")
        if scope == "user" and not (user_id and user_id.strip()):
            raise ValueError("user 作用域记忆必须指定 user_id")

        norm_user = user_id.strip() if scope == "user" and user_id else None
        scope_id = norm_user if scope == "user" and norm_user else tenant_id

        if self._use_memory:
            bucket = self._store.setdefault(tenant_id, {})
            now = _utc_now()
            for existing_id, existing in bucket.items():
                if (
                    existing.scope == scope
                    and existing.user_id == norm_user
                    and existing.key == cleaned_key
                ):
                    updated = existing.model_copy(
                        update={
                            "content": cleaned_content,
                            "source": source,
                            "updated_at": now,
                        }
                    )
                    bucket[existing_id] = updated
                    return deepcopy(updated)

            entry = MemoryEntry(
                id=str(uuid4()),
                tenant_id=tenant_id,
                scope=scope,
                user_id=norm_user,
                key=cleaned_key,
                content=cleaned_content,
                source=source,
                created_at=now,
                updated_at=now,
            )
            bucket[entry.id] = entry
            return deepcopy(entry)

        self.ensure_schema()
        mid = str(uuid4())
        meta = json.dumps({"source": source}, ensure_ascii=False)
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO tenant_memories (
                    id, tenant_id, layer, scope_id, memory_key, content, metadata
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (tenant_id, layer, scope_id, memory_key) DO UPDATE SET
                    content = EXCLUDED.content,
                    metadata = EXCLUDED.metadata,
                    updated_at = now()
                RETURNING *
                """,
                (mid, tenant_id, scope, scope_id, cleaned_key, cleaned_content, meta),
            ).fetchone()
        return self._from_pg_row(row)

    def list_memories(
        self,
        tenant_id: str,
        *,
        scope: MemoryScope | None = None,
        user_id: str | None = None,
    ) -> list[MemoryEntry]:
        """List memories visible to ``(tenant_id, user_id)`` without leaking other users' entries."""
        if self._use_memory:
            bucket = self._store.get(tenant_id, {})
            result: list[MemoryEntry] = []
            for entry in bucket.values():
                if scope == "tenant":
                    if entry.scope == "tenant":
                        result.append(deepcopy(entry))
                elif scope == "user":
                    if entry.scope == "user" and user_id is not None and entry.user_id == user_id:
                        result.append(deepcopy(entry))
                else:
                    if entry.scope == "tenant":
                        result.append(deepcopy(entry))
                    elif entry.scope == "user" and user_id is not None and entry.user_id == user_id:
                        result.append(deepcopy(entry))
            result.sort(key=lambda e: (e.scope != "tenant", e.updated_at), reverse=False)
            return result

        self.ensure_schema()
        with self._connect() as conn:
            if scope == "tenant":
                rows = conn.execute(
                    """
                    SELECT * FROM tenant_memories
                    WHERE tenant_id = %s AND layer = 'tenant'
                    ORDER BY updated_at DESC
                    """,
                    (tenant_id,),
                ).fetchall()
            elif scope == "user":
                if not user_id:
                    return []
                rows = conn.execute(
                    """
                    SELECT * FROM tenant_memories
                    WHERE tenant_id = %s AND layer = 'user' AND scope_id = %s
                    ORDER BY updated_at DESC
                    """,
                    (tenant_id, user_id),
                ).fetchall()
            else:
                if user_id:
                    rows = conn.execute(
                        """
                        SELECT * FROM tenant_memories
                        WHERE tenant_id = %s
                          AND (layer = 'tenant' OR (layer = 'user' AND scope_id = %s))
                        ORDER BY layer ASC, updated_at DESC
                        """,
                        (tenant_id, user_id),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM tenant_memories
                        WHERE tenant_id = %s AND layer = 'tenant'
                        ORDER BY updated_at DESC
                        """,
                        (tenant_id,),
                    ).fetchall()
        return [self._from_pg_row(row) for row in rows]

    def delete_memory(
        self,
        tenant_id: str,
        memory_id: str,
        *,
        user_id: str | None = None,
    ) -> bool:
        if self._use_memory:
            bucket = self._store.get(tenant_id, {})
            entry = bucket.get(memory_id)
            if entry is None:
                return False
            if user_id is not None and entry.scope == "user" and entry.user_id != user_id:
                return False
            del bucket[memory_id]
            return True

        self.ensure_schema()
        with self._connect() as conn:
            if user_id is not None:
                cur = conn.execute(
                    """
                    DELETE FROM tenant_memories
                    WHERE tenant_id = %s AND id::text = %s
                      AND (layer = 'tenant' OR scope_id = %s)
                    """,
                    (tenant_id, memory_id, user_id),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM tenant_memories WHERE tenant_id = %s AND id::text = %s",
                    (tenant_id, memory_id),
                )
            return cur.rowcount > 0

    def format_prompt_context(
        self,
        tenant_id: str,
        user_id: str | None = None,
        max_chars: int = 1200,
    ) -> str:
        """Render tenant-shared and user-specific memories into a bounded prompt block."""
        if max_chars <= 0:
            return ""

        tenant_entries = self.list_memories(tenant_id, scope="tenant")
        user_entries = (
            self.list_memories(tenant_id, scope="user", user_id=user_id)
            if user_id
            else []
        )
        if not tenant_entries and not user_entries:
            return ""

        sections: list[str] = []
        if tenant_entries:
            lines = ["[租户长期记忆]"]
            for entry in tenant_entries:
                lines.append(f"- {entry.key}: {entry.content}")
            sections.append("\n".join(lines))

        if user_entries:
            lines = ["[用户偏好记忆]"]
            for entry in user_entries:
                lines.append(f"- {entry.key}: {entry.content}")
            sections.append("\n".join(lines))

        combined = "\n\n".join(sections)
        if len(combined) <= max_chars:
            return combined
        if max_chars <= 3:
            return combined[:max_chars]
        return combined[: max_chars - 3].rstrip() + "..."
