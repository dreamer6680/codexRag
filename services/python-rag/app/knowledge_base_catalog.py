"""Owner-scoped knowledge bases.

A knowledge base is the unit of access control for chat retrieval: a document
belongs to exactly one base, and a conversation may only search the bases the
user explicitly granted it. Every query filters by `owner_id`, so another user's
base is never reachable even if its id is guessed.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from .document_catalog import ensure_schema_once
from .models import KnowledgeBase
from .settings import settings

DEFAULT_KNOWLEDGE_BASE_NAME = "默认知识库"


class KnowledgeBaseNotFound(LookupError):
    pass


class KnowledgeBaseInUse(RuntimeError):
    pass


class KnowledgeBaseCatalog:
    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(settings.postgres_dsn, row_factory=dict_row)

    def ensure_schema(self) -> None:
        ensure_schema_once(self, KnowledgeBaseCatalog._connect)

    def ensure_default(self, owner_id: UUID) -> KnowledgeBase:
        """Return the owner's default base, creating it on first use."""
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO knowledge_bases (id, owner_id, name, description)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (
                    uuid4(),
                    owner_id,
                    DEFAULT_KNOWLEDGE_BASE_NAME,
                    "上传或索引资料时未指定知识库时使用",
                ),
            )
            row = conn.execute(
                """
                SELECT id, name, description, created_at, updated_at
                FROM knowledge_bases
                WHERE owner_id = %s AND name = %s
                """,
                (owner_id, DEFAULT_KNOWLEDGE_BASE_NAME),
            ).fetchone()
        return KnowledgeBase(**row)

    def list(self, owner_id: UUID) -> list[KnowledgeBase]:
        self.ensure_schema()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT kb.id, kb.name, kb.description, kb.created_at, kb.updated_at,
                       COUNT(d.document_id)::int AS document_count
                FROM knowledge_bases kb
                LEFT JOIN rag_documents d ON d.knowledge_base_id = kb.id
                WHERE kb.owner_id = %s
                GROUP BY kb.id
                ORDER BY kb.created_at
                """,
                (owner_id,),
            ).fetchall()
        return [KnowledgeBase(**row) for row in rows]

    def get(self, knowledge_base_id: UUID | str, owner_id: UUID) -> KnowledgeBase | None:
        try:
            base_id = UUID(str(knowledge_base_id))
        except (TypeError, ValueError):
            return None
        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT kb.id, kb.name, kb.description, kb.created_at, kb.updated_at,
                       COUNT(d.document_id)::int AS document_count
                FROM knowledge_bases kb
                LEFT JOIN rag_documents d ON d.knowledge_base_id = kb.id
                WHERE kb.id = %s AND kb.owner_id = %s
                GROUP BY kb.id
                """,
                (base_id, owner_id),
            ).fetchone()
        return KnowledgeBase(**row) if row else None

    def create(self, owner_id: UUID, name: str, description: str = "") -> KnowledgeBase:
        self.ensure_schema()
        cleaned = " ".join(name.split())
        if not cleaned:
            raise ValueError("知识库名称不能为空")
        with self._connect() as conn:
            try:
                row = conn.execute(
                    """
                    INSERT INTO knowledge_bases (id, owner_id, name, description)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, name, description, created_at, updated_at
                    """,
                    (uuid4(), owner_id, cleaned, description.strip()),
                ).fetchone()
            except Exception as exc:  # unique violation on (owner_id, lower(name))
                if "knowledge_bases_owner_name_idx" in str(exc) or "duplicate key" in str(exc):
                    raise ValueError("知识库名称已存在") from exc
                raise
        return KnowledgeBase(**row)

    def update(
        self,
        knowledge_base_id: UUID | str,
        owner_id: UUID,
        name: str | None = None,
        description: str | None = None,
    ) -> KnowledgeBase | None:
        base = self.get(knowledge_base_id, owner_id)
        if not base:
            return None
        cleaned_name = " ".join(name.split()) if name is not None else None
        if name is not None and not cleaned_name:
            raise ValueError("知识库名称不能为空")
        self.ensure_schema()
        with self._connect() as conn:
            try:
                conn.execute(
                    """
                    UPDATE knowledge_bases
                    SET name = COALESCE(%s, name),
                        description = COALESCE(%s, description),
                        updated_at = now()
                    WHERE id = %s AND owner_id = %s
                    """,
                    (
                        cleaned_name,
                        description.strip() if description is not None else None,
                        base.id,
                        owner_id,
                    ),
                )
            except Exception as exc:
                if "knowledge_bases_owner_name_idx" in str(exc) or "duplicate key" in str(exc):
                    raise ValueError("知识库名称已存在") from exc
                raise
        return self.get(base.id, owner_id)

    def delete(self, knowledge_base_id: UUID | str, owner_id: UUID) -> bool:
        base = self.get(knowledge_base_id, owner_id)
        if not base:
            return False
        if base.document_count:
            raise KnowledgeBaseInUse("知识库中仍有资料，请先移动或删除这些资料")
        self.ensure_schema()
        with self._connect() as conn:
            try:
                deleted = conn.execute(
                    "DELETE FROM knowledge_bases WHERE id = %s AND owner_id = %s RETURNING id",
                    (base.id, owner_id),
                ).fetchone()
            except Exception as exc:
                if "foreign key" in str(exc).lower() or exc.__class__.__name__ == "ForeignKeyViolation":
                    raise KnowledgeBaseInUse("知识库中仍有资料，请先移动或删除这些资料") from exc
                raise
        return deleted is not None

    def ensure_owned(self, owner_id: UUID, knowledge_base_ids: list[str]) -> list[UUID]:
        """Fail closed unless every requested id belongs to the caller."""
        if not knowledge_base_ids:
            return []
        try:
            requested = list(dict.fromkeys(UUID(str(item)) for item in knowledge_base_ids))
        except (TypeError, ValueError) as exc:
            raise KnowledgeBaseNotFound("包含无效的知识库") from exc
        self.ensure_schema()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM knowledge_bases WHERE owner_id = %s AND id = ANY(%s)",
                (owner_id, requested),
            ).fetchall()
        owned = {row["id"] for row in rows}
        if owned != set(requested):
            raise KnowledgeBaseNotFound("包含无权访问的知识库")
        return requested
