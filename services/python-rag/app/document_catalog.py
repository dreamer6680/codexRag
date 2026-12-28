"""Owner- and tenant-scoped Postgres document catalog for parsed artifact metadata."""
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path
import threading
import time
from typing import Any
from uuid import UUID

from .auth import AuthenticatedUser
from .models import DocumentRecord
from .settings import settings


_MIGRATED_DSNS: set[str] = set()
VALID_DOCUMENT_VISIBILITIES: frozenset[str] = frozenset({"private", "department", "tenant"})

_SCOPE_CACHE_TTL_SECONDS = 15.0
_SCOPE_CACHE_MAX_SIZE = 256
_SCOPE_CACHE_LOCK = threading.RLock()
_SCOPE_CACHE: OrderedDict[tuple[Any, ...], tuple[float, tuple[tuple[str, int], ...]]] = OrderedDict()
_SCOPE_CACHE_GENERATION = 0


def clear_scope_cache() -> None:
    """Invalidate cached `ready_document_scopes` results and bump generation."""
    global _SCOPE_CACHE_GENERATION
    with _SCOPE_CACHE_LOCK:
        _SCOPE_CACHE.clear()
        _SCOPE_CACHE_GENERATION += 1


def scope_cache_generation() -> int:
    with _SCOPE_CACHE_LOCK:
        return _SCOPE_CACHE_GENERATION


def _uses_default_connect(catalog_obj: Any, default_connect: Any) -> bool:
    return (
        getattr(type(catalog_obj), "_connect", None) is default_connect
        and "_connect" not in getattr(catalog_obj, "__dict__", {})
    )


def _normalize_uuid_list(values: Iterable[UUID | str] | None) -> list[UUID]:
    normalized: list[UUID] = []
    seen: set[UUID] = set()
    for item in values or ():
        if item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        parsed = item if isinstance(item, UUID) else UUID(text)
        if parsed not in seen:
            seen.add(parsed)
            normalized.append(parsed)
    return normalized


def _row_to_record(row: dict[str, Any]) -> DocumentRecord:
    data = dict(row)
    raw_tenant = data.get("tenant_id")
    data["tenant_id"] = str(raw_tenant) if raw_tenant is not None else None
    data["visibility"] = data.get("visibility") or "private"
    raw_depts = data.get("allowed_department_ids") or []
    data["allowed_department_ids"] = [
        str(item) for item in raw_depts if item is not None and str(item).strip()
    ]
    return DocumentRecord(**data)


def is_document_visible_to(
    record_or_row: DocumentRecord | dict[str, Any],
    *,
    user_id: UUID,
    tenant_id: UUID | None = None,
    role: str | None = None,
    department_ids: Iterable[UUID | str] | None = None,
) -> bool:
    """Evaluate document visibility RBAC for a caller within an optional tenant boundary."""
    if isinstance(record_or_row, dict):
        doc_owner = record_or_row.get("owner_id")
        doc_tenant = record_or_row.get("tenant_id")
        visibility = str(record_or_row.get("visibility") or "private").strip().lower()
        raw_allowed = record_or_row.get("allowed_department_ids") or ()
    else:
        doc_owner = record_or_row.owner_id
        doc_tenant = record_or_row.tenant_id
        visibility = str(record_or_row.visibility or "private").strip().lower()
        raw_allowed = record_or_row.allowed_department_ids or ()

    doc_tenant_str = str(doc_tenant).strip() if doc_tenant is not None else None
    if tenant_id is not None and doc_tenant_str and doc_tenant_str != str(tenant_id):
        return False

    doc_owner_str = str(doc_owner).strip() if doc_owner is not None else None
    if role in ("platform_admin", "tenant_admin") or (
        doc_owner_str is not None and doc_owner_str == str(user_id)
    ):
        return True

    if visibility == "tenant":
        return True

    if visibility == "department":
        doc_depts = {str(item).strip() for item in raw_allowed if item is not None and str(item).strip()}
        caller_depts = {
            str(item).strip() for item in (department_ids or ()) if item is not None and str(item).strip()
        }
        return bool(doc_depts & caller_depts)

    return False


def reset_schema_cache() -> None:
    _MIGRATED_DSNS.clear()
    clear_scope_cache()


def apply_migrations(conn) -> None:
    """Every .sql file in migrations/ is idempotent and runs in name order."""
    for migration in sorted((Path(__file__).resolve().parents[1] / "migrations").glob("*.sql")):
        conn.execute(migration.read_text(encoding="utf-8"))


def ensure_schema_once(catalog_obj, default_connect) -> None:
    """Run idempotent SQL migrations once per DSN unless `_connect` is stubbed."""
    uses_default_connect = _uses_default_connect(catalog_obj, default_connect)
    dsn = settings.postgres_dsn
    if uses_default_connect and dsn in _MIGRATED_DSNS:
        return
    with catalog_obj._connect() as conn:
        apply_migrations(conn)
    if uses_default_connect:
        _MIGRATED_DSNS.add(dsn)


class DocumentCatalog:
    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(settings.postgres_dsn, row_factory=dict_row)

    def ensure_schema(self) -> None:
        ensure_schema_once(self, DocumentCatalog._connect)

    def upsert_user(self, user: AuthenticatedUser) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_users (id, email, display_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    email = EXCLUDED.email,
                    display_name = COALESCE(EXCLUDED.display_name, app_users.display_name),
                    updated_at = now()
                """,
                (user.id, user.email, user.display_name),
            )

    def _record_values(self, record: DocumentRecord, owner_id: UUID) -> dict:
        """Normalize a record into psycopg parameters (no derived columns)."""
        values = record.model_dump(
            exclude={"created_at", "updated_at", "knowledge_base_name"}
        )
        values["owner_id"] = owner_id
        values["knowledge_base_id"] = (
            UUID(str(values["knowledge_base_id"])) if values.get("knowledge_base_id") else None
        )
        values["tenant_id"] = (
            UUID(str(values["tenant_id"])) if values.get("tenant_id") else None
        )
        visibility = str(values.get("visibility") or "private").strip().lower()
        if visibility not in VALID_DOCUMENT_VISIBILITIES:
            raise ValueError(f"Invalid document visibility: {visibility}")
        values["visibility"] = visibility
        values["allowed_department_ids"] = _normalize_uuid_list(values.get("allowed_department_ids"))
        return values

    def upsert(self, record: DocumentRecord, owner_id: UUID) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rag_documents (
                    owner_id, document_id, document_name, version, content_type, parser, status,
                    knowledge_base_id, tenant_id, visibility, allowed_department_ids,
                    page_count, pdf_type, chunk_count,
                    original_object_key, markdown_object_key
                )
                VALUES (
                    %(owner_id)s, %(document_id)s, %(document_name)s, %(version)s, %(content_type)s, %(parser)s,
                    %(status)s, %(knowledge_base_id)s, %(tenant_id)s, %(visibility)s, %(allowed_department_ids)s,
                    %(page_count)s, %(pdf_type)s, %(chunk_count)s,
                    %(original_object_key)s, %(markdown_object_key)s
                )
                ON CONFLICT (document_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    document_name = EXCLUDED.document_name,
                    version = EXCLUDED.version,
                    content_type = EXCLUDED.content_type,
                    parser = EXCLUDED.parser,
                    status = EXCLUDED.status,
                    knowledge_base_id = EXCLUDED.knowledge_base_id,
                    tenant_id = COALESCE(EXCLUDED.tenant_id, rag_documents.tenant_id),
                    visibility = EXCLUDED.visibility,
                    allowed_department_ids = EXCLUDED.allowed_department_ids,
                    page_count = EXCLUDED.page_count,
                    pdf_type = EXCLUDED.pdf_type,
                    chunk_count = EXCLUDED.chunk_count,
                    original_object_key = EXCLUDED.original_object_key,
                    markdown_object_key = EXCLUDED.markdown_object_key,
                    updated_at = now()
                WHERE rag_documents.owner_id = EXCLUDED.owner_id
                """,
                self._record_values(record, owner_id),
            )
        clear_scope_cache()

    def reserve_index_version(
        self,
        owner_id: UUID,
        document_id: str,
        document_name: str,
        version: int,
    ) -> bool:
        """Reserve a new version without withdrawing the owner's ready version."""
        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO rag_document_index_reservations (document_id, owner_id, version, status)
                SELECT %(document_id)s, %(owner_id)s, %(version)s, 'indexing'
                WHERE NOT EXISTS (
                    SELECT 1 FROM rag_documents
                    WHERE document_id = %(document_id)s AND owner_id <> %(owner_id)s
                )
                  AND %(version)s > COALESCE(
                    (SELECT version FROM rag_documents
                     WHERE document_id = %(document_id)s AND owner_id = %(owner_id)s), 0
                  )
                ON CONFLICT (document_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    version = EXCLUDED.version,
                    status = 'indexing',
                    updated_at = now()
                WHERE rag_document_index_reservations.owner_id = EXCLUDED.owner_id
                  AND rag_document_index_reservations.version < EXCLUDED.version
                  AND EXCLUDED.version > COALESCE(
                    (SELECT version FROM rag_documents
                     WHERE document_id = EXCLUDED.document_id
                       AND owner_id = EXCLUDED.owner_id), 0
                  )
                RETURNING document_id
                """,
                {"document_id": document_id, "owner_id": owner_id, "version": version},
            ).fetchone()
        return row is not None

    def finalize_index(self, record: DocumentRecord, owner_id: UUID) -> bool:
        """Atomically publish an index result if this owner still holds the reservation."""
        self.ensure_schema()
        values = self._record_values(record, owner_id)
        with self._connect() as conn:
            reservation = conn.execute(
                """
                SELECT document_id
                FROM rag_document_index_reservations
                WHERE document_id = %s AND owner_id = %s
                  AND version = %s AND status = 'indexing'
                FOR UPDATE
                """,
                (record.document_id, owner_id, record.version),
            ).fetchone()
            if reservation is None:
                return False
            published = conn.execute(
                """
                INSERT INTO rag_documents (
                    owner_id, document_id, document_name, version, content_type, parser, status,
                    knowledge_base_id, tenant_id, visibility, allowed_department_ids,
                    page_count, pdf_type, chunk_count,
                    original_object_key, markdown_object_key
                ) VALUES (
                    %(owner_id)s, %(document_id)s, %(document_name)s, %(version)s,
                    %(content_type)s, %(parser)s, 'ready', %(knowledge_base_id)s,
                    %(tenant_id)s, %(visibility)s, %(allowed_department_ids)s,
                    %(page_count)s, %(pdf_type)s, %(chunk_count)s,
                    %(original_object_key)s, %(markdown_object_key)s
                )
                ON CONFLICT (document_id) DO UPDATE SET
                    document_name = EXCLUDED.document_name,
                    version = EXCLUDED.version,
                    content_type = EXCLUDED.content_type,
                    parser = EXCLUDED.parser,
                    status = 'ready',
                    knowledge_base_id = EXCLUDED.knowledge_base_id,
                    tenant_id = COALESCE(EXCLUDED.tenant_id, rag_documents.tenant_id),
                    visibility = EXCLUDED.visibility,
                    allowed_department_ids = EXCLUDED.allowed_department_ids,
                    page_count = EXCLUDED.page_count,
                    pdf_type = EXCLUDED.pdf_type,
                    chunk_count = EXCLUDED.chunk_count,
                    original_object_key = EXCLUDED.original_object_key,
                    markdown_object_key = EXCLUDED.markdown_object_key,
                    updated_at = now()
                WHERE rag_documents.owner_id = EXCLUDED.owner_id
                  AND rag_documents.version < EXCLUDED.version
                RETURNING document_id
                """,
                values,
            ).fetchone()
            if published is None:
                return False
            conn.execute(
                """
                UPDATE rag_document_index_reservations
                SET status = 'ready', updated_at = now()
                WHERE document_id = %s AND owner_id = %s AND version = %s
                """,
                (record.document_id, owner_id, record.version),
            )
        clear_scope_cache()
        return True

    def mark_index_failed(self, owner_id: UUID, document_id: str, version: int) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE rag_document_index_reservations
                SET status = 'index_failed', updated_at = now()
                WHERE document_id = %s AND owner_id = %s
                  AND version = %s AND status = 'indexing'
                """,
                (document_id, owner_id, version),
            )

    def ready_document_scopes(
        self,
        owner_id: UUID,
        document_ids: list[str] | None = None,
        knowledge_base_ids: list[str] | None = None,
        *,
        tenant_context: Any | None = None,
    ) -> list[tuple[str, int]]:
        """Ready (document_id, version) pairs inside the caller's allowed scope.

        An empty `knowledge_base_ids` list means "no restriction", matching how an
        empty conversation grant is stored. A non-empty list is intersected with
        `document_ids`, so a selected document outside the granted bases can never
        be retrieved.
        """
        can_cache = _uses_default_connect(self, DocumentCatalog._connect)
        cache_key: tuple[Any, ...] | None = None
        if can_cache:
            if tenant_context is None:
                cache_key = (
                    settings.postgres_dsn,
                    str(owner_id),
                    "",
                    "",
                    "",
                    (),
                    tuple(sorted(str(item) for item in (document_ids or ()))),
                    tuple(sorted(str(item) for item in (knowledge_base_ids or ()))),
                )
            else:
                cache_key = (
                    settings.postgres_dsn,
                    str(owner_id),
                    str(tenant_context.tenant_id),
                    str(tenant_context.user_id),
                    str(tenant_context.role or ""),
                    tuple(
                        sorted(
                            str(item).strip()
                            for item in (tenant_context.department_ids or ())
                            if item is not None and str(item).strip()
                        )
                    ),
                    tuple(sorted(str(item) for item in (document_ids or ()))),
                    tuple(sorted(str(item) for item in (knowledge_base_ids or ()))),
                )
            now = time.monotonic()
            with _SCOPE_CACHE_LOCK:
                entry = _SCOPE_CACHE.get(cache_key)
                if entry is not None:
                    expires_at, scopes = entry
                    if expires_at > now:
                        _SCOPE_CACHE.move_to_end(cache_key)
                        return list(scopes)
                    _SCOPE_CACHE.pop(cache_key, None)

        self.ensure_schema()
        if tenant_context is None:
            params: list[object] = [owner_id]
            selected = ""
            if document_ids:
                selected += " AND document_id = ANY(%s)"
                params.append(document_ids)
            if knowledge_base_ids:
                selected += " AND knowledge_base_id = ANY(%s)"
                params.append([UUID(str(item)) for item in knowledge_base_ids])
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT document_id, version, owner_id,
                           tenant_id::text AS tenant_id,
                           COALESCE(visibility, 'private') AS visibility,
                           COALESCE(allowed_department_ids, '{{}}') AS allowed_department_ids
                    FROM rag_documents
                    WHERE owner_id = %s AND status = 'ready'{selected}
                    ORDER BY updated_at DESC
                    """,
                    tuple(params),
                ).fetchall()
            result = [(row["document_id"], row["version"]) for row in rows]
        else:
            params = [tenant_context.tenant_id, tenant_context.user_id]
            visibility_sql = ""
            if tenant_context.role not in ("platform_admin", "tenant_admin"):
                visibility_sql = (
                    " AND (owner_id = %s OR COALESCE(visibility, 'private') = 'tenant'"
                    " OR (COALESCE(visibility, 'private') = 'department'"
                    " AND COALESCE(allowed_department_ids, '{}') && %s::uuid[]))"
                )
                params.extend([tenant_context.user_id, list(tenant_context.department_ids)])
            selected = ""
            if document_ids:
                selected += " AND document_id = ANY(%s)"
                params.append(document_ids)
            if knowledge_base_ids:
                selected += " AND knowledge_base_id = ANY(%s)"
                params.append([UUID(str(item)) for item in knowledge_base_ids])
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT document_id, version, owner_id,
                           tenant_id::text AS tenant_id,
                           COALESCE(visibility, 'private') AS visibility,
                           COALESCE(allowed_department_ids, '{{}}') AS allowed_department_ids
                    FROM rag_documents
                    WHERE (tenant_id = %s OR (tenant_id IS NULL AND owner_id = %s))
                      AND status = 'ready'{visibility_sql}{selected}
                    ORDER BY updated_at DESC
                    """,
                    tuple(params),
                ).fetchall()
            result = [
                (row["document_id"], row["version"])
                for row in rows
                if is_document_visible_to(
                    row,
                    user_id=tenant_context.user_id,
                    tenant_id=tenant_context.tenant_id,
                    role=tenant_context.role,
                    department_ids=tenant_context.department_ids,
                )
            ]

        if can_cache and cache_key is not None:
            expires_at = time.monotonic() + _SCOPE_CACHE_TTL_SECONDS
            with _SCOPE_CACHE_LOCK:
                _SCOPE_CACHE[cache_key] = (expires_at, tuple(result))
                _SCOPE_CACHE.move_to_end(cache_key)
                while len(_SCOPE_CACHE) > _SCOPE_CACHE_MAX_SIZE:
                    _SCOPE_CACHE.popitem(last=False)
        return result

    def list_documents(
        self,
        owner_id: UUID,
        knowledge_base_id: str | None = None,
        *,
        tenant_context: Any | None = None,
    ) -> list[DocumentRecord]:
        self.ensure_schema()
        if tenant_context is None:
            params: list[object] = [owner_id]
            selected = ""
            if knowledge_base_id:
                selected = " AND d.knowledge_base_id = %s"
                params.append(UUID(str(knowledge_base_id)))
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT d.owner_id, d.document_id, d.document_name, d.version, d.content_type,
                           d.parser, d.status, d.knowledge_base_id::text,
                           kb.name AS knowledge_base_name,
                           d.tenant_id::text AS tenant_id,
                           COALESCE(d.visibility, 'private') AS visibility,
                           COALESCE(d.allowed_department_ids, '{{}}') AS allowed_department_ids,
                           d.page_count, d.pdf_type, d.chunk_count, d.original_object_key,
                           d.markdown_object_key, d.created_at::text, d.updated_at::text
                    FROM rag_documents d
                    LEFT JOIN knowledge_bases kb ON kb.id = d.knowledge_base_id
                    WHERE d.owner_id = %s{selected}
                    ORDER BY d.updated_at DESC
                    """,
                    tuple(params),
                ).fetchall()
            return [_row_to_record(row) for row in rows]

        params = [tenant_context.tenant_id, tenant_context.user_id]
        visibility_sql = ""
        if tenant_context.role not in ("platform_admin", "tenant_admin"):
            visibility_sql = (
                " AND (d.owner_id = %s OR COALESCE(d.visibility, 'private') = 'tenant'"
                " OR (COALESCE(d.visibility, 'private') = 'department'"
                " AND COALESCE(d.allowed_department_ids, '{}') && %s::uuid[]))"
            )
            params.extend([tenant_context.user_id, list(tenant_context.department_ids)])
        selected = ""
        if knowledge_base_id:
            selected = " AND d.knowledge_base_id = %s"
            params.append(UUID(str(knowledge_base_id)))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT d.owner_id, d.document_id, d.document_name, d.version, d.content_type,
                       d.parser, d.status, d.knowledge_base_id::text,
                       kb.name AS knowledge_base_name,
                       d.tenant_id::text AS tenant_id,
                       COALESCE(d.visibility, 'private') AS visibility,
                       COALESCE(d.allowed_department_ids, '{{}}') AS allowed_department_ids,
                       d.page_count, d.pdf_type, d.chunk_count, d.original_object_key,
                       d.markdown_object_key, d.created_at::text, d.updated_at::text
                FROM rag_documents d
                LEFT JOIN knowledge_bases kb ON kb.id = d.knowledge_base_id
                WHERE (d.tenant_id = %s OR (d.tenant_id IS NULL AND d.owner_id = %s)){visibility_sql}{selected}
                ORDER BY d.updated_at DESC
                """,
                tuple(params),
            ).fetchall()
        return [
            _row_to_record(row)
            for row in rows
            if is_document_visible_to(
                row,
                user_id=tenant_context.user_id,
                tenant_id=tenant_context.tenant_id,
                role=tenant_context.role,
                department_ids=tenant_context.department_ids,
            )
        ]

    def get(
        self,
        document_id: str,
        owner_id: UUID,
        *,
        tenant_context: Any | None = None,
    ) -> DocumentRecord | None:
        self.ensure_schema()
        if tenant_context is None:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT d.owner_id, d.document_id, d.document_name, d.version, d.content_type,
                           d.parser, d.status, d.knowledge_base_id::text,
                           kb.name AS knowledge_base_name,
                           d.tenant_id::text AS tenant_id,
                           COALESCE(d.visibility, 'private') AS visibility,
                           COALESCE(d.allowed_department_ids, '{}') AS allowed_department_ids,
                           d.page_count, d.pdf_type, d.chunk_count, d.original_object_key,
                           d.markdown_object_key, d.created_at::text, d.updated_at::text
                    FROM rag_documents d
                    LEFT JOIN knowledge_bases kb ON kb.id = d.knowledge_base_id
                    WHERE d.document_id = %s AND d.owner_id = %s
                    """,
                    (document_id, owner_id),
                ).fetchone()
            return _row_to_record(row) if row else None

        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT d.owner_id, d.document_id, d.document_name, d.version, d.content_type,
                       d.parser, d.status, d.knowledge_base_id::text,
                       kb.name AS knowledge_base_name,
                       d.tenant_id::text AS tenant_id,
                       COALESCE(d.visibility, 'private') AS visibility,
                       COALESCE(d.allowed_department_ids, '{}') AS allowed_department_ids,
                       d.page_count, d.pdf_type, d.chunk_count, d.original_object_key,
                       d.markdown_object_key, d.created_at::text, d.updated_at::text
                FROM rag_documents d
                LEFT JOIN knowledge_bases kb ON kb.id = d.knowledge_base_id
                WHERE d.document_id = %s
                  AND (d.tenant_id = %s OR (d.tenant_id IS NULL AND d.owner_id = %s))
                """,
                (document_id, tenant_context.tenant_id, tenant_context.user_id),
            ).fetchone()
        if not row:
            return None
        if not is_document_visible_to(
            row,
            user_id=tenant_context.user_id,
            tenant_id=tenant_context.tenant_id,
            role=tenant_context.role,
            department_ids=tenant_context.department_ids,
        ):
            return None
        return _row_to_record(row)

    def get_document(
        self,
        document_id: str,
        owner_id: UUID,
        *,
        tenant_context: Any | None = None,
    ) -> DocumentRecord | None:
        return self.get(document_id, owner_id, tenant_context=tenant_context)

    def move_document(
        self,
        document_id: str,
        owner_id: UUID,
        knowledge_base_id: str,
        *,
        tenant_context: Any | None = None,
    ) -> DocumentRecord | None:
        """Move one owned (or tenant-admin-managed) document into another knowledge base."""
        self.ensure_schema()
        kb_uuid = UUID(str(knowledge_base_id))
        with self._connect() as conn:
            if tenant_context is not None and tenant_context.role in ("platform_admin", "tenant_admin"):
                owned = conn.execute(
                    "SELECT 1 FROM knowledge_bases WHERE id = %s AND (owner_id = %s OR tenant_id = %s)",
                    (kb_uuid, tenant_context.user_id, tenant_context.tenant_id),
                ).fetchone()
                if owned is None:
                    raise LookupError("知识库不存在")
                updated = conn.execute(
                    """
                    UPDATE rag_documents SET knowledge_base_id = %s, updated_at = now()
                    WHERE document_id = %s
                      AND (tenant_id = %s OR (tenant_id IS NULL AND owner_id = %s))
                    RETURNING document_id
                    """,
                    (kb_uuid, document_id, tenant_context.tenant_id, tenant_context.user_id),
                ).fetchone()
            else:
                owned = conn.execute(
                    "SELECT 1 FROM knowledge_bases WHERE id = %s AND owner_id = %s",
                    (kb_uuid, owner_id),
                ).fetchone()
                if owned is None:
                    raise LookupError("知识库不存在")
                updated = conn.execute(
                    """
                    UPDATE rag_documents SET knowledge_base_id = %s, updated_at = now()
                    WHERE document_id = %s AND owner_id = %s
                    RETURNING document_id
                    """,
                    (kb_uuid, document_id, owner_id),
                ).fetchone()
        if updated:
            clear_scope_cache()
        return self.get(document_id, owner_id, tenant_context=tenant_context) if updated else None

    def update_document_access(
        self,
        document_id: str,
        owner_id: UUID,
        *,
        visibility: str | None = None,
        allowed_department_ids: list[str] | list[UUID] | None = None,
        tenant_context: Any | None = None,
    ) -> DocumentRecord | None:
        """Update document visibility and department allowlist (owner or tenant_admin only)."""
        self.ensure_schema()
        updates: list[str] = []
        params: list[object] = []

        normalized_visibility: str | None = None
        if visibility is not None:
            normalized_visibility = str(visibility).strip().lower()
            if normalized_visibility not in VALID_DOCUMENT_VISIBILITIES:
                raise ValueError(f"无效的可见范围: {visibility}")
            updates.append("visibility = %s")
            params.append(normalized_visibility)

        if allowed_department_ids is not None:
            normalized_depts = _normalize_uuid_list(allowed_department_ids)
            if normalized_visibility in ("private", "tenant"):
                normalized_depts = []
            updates.append("allowed_department_ids = %s")
            params.append(normalized_depts)
        elif normalized_visibility in ("private", "tenant"):
            updates.append("allowed_department_ids = %s")
            params.append([])

        if tenant_context is not None:
            updates.append("tenant_id = COALESCE(tenant_id, %s)")
            params.append(tenant_context.tenant_id)

        if not updates:
            return self.get(document_id, owner_id, tenant_context=tenant_context)

        updates.append("updated_at = now()")
        set_clause = ", ".join(updates)

        with self._connect() as conn:
            if tenant_context is None:
                where_clause = "document_id = %s AND owner_id = %s"
                params.extend([document_id, owner_id])
            elif tenant_context.role in ("platform_admin", "tenant_admin"):
                where_clause = (
                    "document_id = %s AND (tenant_id = %s OR (tenant_id IS NULL AND owner_id = %s))"
                )
                params.extend([document_id, tenant_context.tenant_id, tenant_context.user_id])
            else:
                where_clause = (
                    "document_id = %s AND owner_id = %s AND (tenant_id = %s OR tenant_id IS NULL)"
                )
                params.extend([document_id, tenant_context.user_id, tenant_context.tenant_id])

            updated = conn.execute(
                f"""
                UPDATE rag_documents
                SET {set_clause}
                WHERE {where_clause}
                RETURNING document_id
                """,
                tuple(params),
            ).fetchone()
        if updated:
            clear_scope_cache()
        return self.get(document_id, owner_id, tenant_context=tenant_context) if updated else None

    def ensure_default_knowledge_base(self, owner_id: UUID) -> str:
        """Delegate to the knowledge-base catalog without a circular import."""
        from .knowledge_base_catalog import KnowledgeBaseCatalog

        return str(KnowledgeBaseCatalog().ensure_default(owner_id).id)

    def knowledge_base_exists(self, knowledge_base_id: str, owner_id: UUID) -> bool:
        from .knowledge_base_catalog import KnowledgeBaseCatalog

        return KnowledgeBaseCatalog().get(knowledge_base_id, owner_id) is not None
