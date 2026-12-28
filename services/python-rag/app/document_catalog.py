"""Owner-scoped Postgres document catalog for parsed artifact metadata."""
from pathlib import Path
from uuid import UUID

from .auth import AuthenticatedUser
from .models import DocumentRecord
from .settings import settings


_MIGRATED_DSNS: set[str] = set()


def reset_schema_cache() -> None:
    _MIGRATED_DSNS.clear()


def apply_migrations(conn) -> None:
    """Every .sql file in migrations/ is idempotent and runs in name order."""
    for migration in sorted((Path(__file__).resolve().parents[1] / "migrations").glob("*.sql")):
        conn.execute(migration.read_text(encoding="utf-8"))


def ensure_schema_once(catalog_obj, default_connect) -> None:
    """Run idempotent SQL migrations once per DSN unless `_connect` is stubbed."""
    uses_default_connect = getattr(type(catalog_obj), "_connect", None) is default_connect and "_connect" not in getattr(catalog_obj, "__dict__", {})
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
        return values

    def upsert(self, record: DocumentRecord, owner_id: UUID) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rag_documents (
                    owner_id, document_id, document_name, version, content_type, parser, status,
                    knowledge_base_id, page_count, pdf_type, chunk_count,
                    original_object_key, markdown_object_key
                )
                VALUES (
                    %(owner_id)s, %(document_id)s, %(document_name)s, %(version)s, %(content_type)s, %(parser)s,
                    %(status)s, %(knowledge_base_id)s, %(page_count)s, %(pdf_type)s, %(chunk_count)s,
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
                    knowledge_base_id, page_count, pdf_type, chunk_count,
                    original_object_key, markdown_object_key
                ) VALUES (
                    %(owner_id)s, %(document_id)s, %(document_name)s, %(version)s,
                    %(content_type)s, %(parser)s, 'ready', %(knowledge_base_id)s,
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
    ) -> list[tuple[str, int]]:
        """Ready (document_id, version) pairs inside the caller's allowed scope.

        An empty `knowledge_base_ids` list means "no restriction", matching how an
        empty conversation grant is stored. A non-empty list is intersected with
        `document_ids`, so a selected document outside the granted bases can never
        be retrieved.
        """
        self.ensure_schema()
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
                SELECT document_id, version
                FROM rag_documents
                WHERE owner_id = %s AND status = 'ready'{selected}
                ORDER BY updated_at DESC
                """,
                tuple(params),
            ).fetchall()
        return [(row["document_id"], row["version"]) for row in rows]

    def list_documents(
        self,
        owner_id: UUID,
        knowledge_base_id: str | None = None,
    ) -> list[DocumentRecord]:
        self.ensure_schema()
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
                       d.page_count, d.pdf_type, d.chunk_count, d.original_object_key,
                       d.markdown_object_key, d.created_at::text, d.updated_at::text
                FROM rag_documents d
                LEFT JOIN knowledge_bases kb ON kb.id = d.knowledge_base_id
                WHERE d.owner_id = %s{selected}
                ORDER BY d.updated_at DESC
                """,
                tuple(params),
            ).fetchall()
        return [DocumentRecord(**row) for row in rows]

    def get(self, document_id: str, owner_id: UUID) -> DocumentRecord | None:
        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT d.owner_id, d.document_id, d.document_name, d.version, d.content_type,
                       d.parser, d.status, d.knowledge_base_id::text,
                       kb.name AS knowledge_base_name,
                       d.page_count, d.pdf_type, d.chunk_count, d.original_object_key,
                       d.markdown_object_key, d.created_at::text, d.updated_at::text
                FROM rag_documents d
                LEFT JOIN knowledge_bases kb ON kb.id = d.knowledge_base_id
                WHERE d.document_id = %s AND d.owner_id = %s
                """,
                (document_id, owner_id),
            ).fetchone()
        return DocumentRecord(**row) if row else None

    def move_document(
        self,
        document_id: str,
        owner_id: UUID,
        knowledge_base_id: str,
    ) -> DocumentRecord | None:
        """Move one owned document into another owned knowledge base."""
        self.ensure_schema()
        with self._connect() as conn:
            owned = conn.execute(
                "SELECT 1 FROM knowledge_bases WHERE id = %s AND owner_id = %s",
                (UUID(str(knowledge_base_id)), owner_id),
            ).fetchone()
            if owned is None:
                raise LookupError("知识库不存在")
            updated = conn.execute(
                """
                UPDATE rag_documents SET knowledge_base_id = %s, updated_at = now()
                WHERE document_id = %s AND owner_id = %s
                RETURNING document_id
                """,
                (UUID(str(knowledge_base_id)), document_id, owner_id),
            ).fetchone()
        return self.get(document_id, owner_id) if updated else None

    def ensure_default_knowledge_base(self, owner_id: UUID) -> str:
        """Delegate to the knowledge-base catalog without a circular import."""
        from .knowledge_base_catalog import KnowledgeBaseCatalog

        return str(KnowledgeBaseCatalog().ensure_default(owner_id).id)

    def knowledge_base_exists(self, knowledge_base_id: str, owner_id: UUID) -> bool:
        from .knowledge_base_catalog import KnowledgeBaseCatalog

        return KnowledgeBaseCatalog().get(knowledge_base_id, owner_id) is not None
