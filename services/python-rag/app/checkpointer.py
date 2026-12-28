"""Durable PostgreSQL LangGraph checkpointer with tenant/owner thread scoping."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Any
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.memory import MemorySaver
import psycopg
from psycopg.rows import dict_row

from .settings import settings


def build_thread_id(tenant_id: UUID | str, owner_id: UUID | str, suffix: str) -> str:
    """Build a canonical `{tenant_id}:{owner_id}:{suffix}` LangGraph thread ID."""
    clean_suffix = suffix.strip()
    if not clean_suffix:
        raise ValueError("Thread suffix must not be empty")
    return f"{tenant_id}:{owner_id}:{clean_suffix}"


def verify_thread_scope(
    thread_id: str, tenant_id: UUID | str, owner_id: UUID | str
) -> bool:
    """Verify that `thread_id` strictly belongs to `(tenant_id, owner_id)`."""
    parts = thread_id.split(":", 2)
    if len(parts) != 3 or not parts[2]:
        return False
    return parts[0] == str(tenant_id) and parts[1] == str(owner_id)


def _extract_tenant_id(thread_id: str) -> str | None:
    """Extract tenant UUID only for canonical 3-part `{tenant_id}:{owner_id}:{suffix}` threads."""
    parts = thread_id.split(":", 2)
    if len(parts) != 3 or not parts[2]:
        return None
    try:
        return str(UUID(parts[0]))
    except ValueError:
        return None


class PostgresWorkflowCheckpointer(BaseCheckpointSaver[str]):
    """LangGraph BaseCheckpointSaver backed by `workflow_checkpoints` and `workflow_writes`."""

    backend_name: str = "postgres"

    def __init__(
        self,
        dsn: str | None = None,
        *,
        conn_factory: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__()
        self._dsn = dsn if dsn is not None else settings.postgres_dsn
        self._conn_factory = conn_factory

    def _connect(self) -> Any:
        if self._conn_factory is not None:
            return self._conn_factory()
        return psycopg.connect(self._dsn, row_factory=dict_row)

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = configurable.get("checkpoint_id")

        with self._connect() as conn:
            with conn.cursor() as cur:
                if checkpoint_id:
                    cur.execute(
                        """
                        SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                               type, checkpoint, metadata
                        FROM workflow_checkpoints
                        WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s
                        LIMIT 1
                        """,
                        (thread_id, checkpoint_ns, str(checkpoint_id)),
                    )
                else:
                    cur.execute(
                        """
                        SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                               type, checkpoint, metadata
                        FROM workflow_checkpoints
                        WHERE thread_id = %s AND checkpoint_ns = %s
                        ORDER BY created_at DESC, checkpoint_id DESC
                        LIMIT 1
                        """,
                        (thread_id, checkpoint_ns),
                    )
                row = cur.fetchone()
                if row is None:
                    return None

                cur.execute(
                    """
                    SELECT task_id, channel, type, blob
                    FROM workflow_writes
                    WHERE thread_id = %s AND checkpoint_ns = %s AND checkpoint_id = %s
                    ORDER BY task_id, idx
                    """,
                    (row["thread_id"], row["checkpoint_ns"], row["checkpoint_id"]),
                )
                write_rows = cur.fetchall()

        checkpoint: Checkpoint = self.serde.loads_typed(
            (row["type"], bytes(row["checkpoint"]))
        )
        metadata: CheckpointMetadata = self.serde.loads(bytes(row["metadata"]))
        pending_writes = [
            (
                w["task_id"],
                w["channel"],
                self.serde.loads_typed((w["type"], bytes(w["blob"]))),
            )
            for w in write_rows
        ]
        parent_config: RunnableConfig | None = None
        if row["parent_checkpoint_id"]:
            parent_config = {
                "configurable": {
                    "thread_id": row["thread_id"],
                    "checkpoint_ns": row["checkpoint_ns"],
                    "checkpoint_id": row["parent_checkpoint_id"],
                }
            }
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": row["thread_id"],
                    "checkpoint_ns": row["checkpoint_ns"],
                    "checkpoint_id": row["checkpoint_id"],
                }
            },
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=pending_writes,
        )

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        if config is None:
            return
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        sql = """
            SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                   type, checkpoint, metadata
            FROM workflow_checkpoints
            WHERE thread_id = %s AND checkpoint_ns = %s
            ORDER BY created_at DESC, checkpoint_id DESC
        """
        params: list[Any] = [thread_id, checkpoint_ns]
        if limit is not None:
            sql += " LIMIT %s"
            params.append(limit)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params))
                rows = cur.fetchall()
        for row in rows:
            checkpoint: Checkpoint = self.serde.loads_typed(
                (row["type"], bytes(row["checkpoint"]))
            )
            metadata: CheckpointMetadata = self.serde.loads(bytes(row["metadata"]))
            parent_config = (
                {
                    "configurable": {
                        "thread_id": row["thread_id"],
                        "checkpoint_ns": row["checkpoint_ns"],
                        "checkpoint_id": row["parent_checkpoint_id"],
                    }
                }
                if row["parent_checkpoint_id"]
                else None
            )
            yield CheckpointTuple(
                config={
                    "configurable": {
                        "thread_id": row["thread_id"],
                        "checkpoint_ns": row["checkpoint_ns"],
                        "checkpoint_id": row["checkpoint_id"],
                    }
                },
                checkpoint=checkpoint,
                metadata=metadata,
                parent_config=parent_config,
                pending_writes=[],
            )

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        parent_checkpoint_id = configurable.get("checkpoint_id")
        checkpoint_id = str(checkpoint["id"])
        tenant_id = _extract_tenant_id(thread_id)

        cp_type, cp_bytes = self.serde.dumps_typed(checkpoint)
        meta_bytes = self.serde.dumps(metadata)

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO workflow_checkpoints (
                        thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                        type, checkpoint, metadata, tenant_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id) DO UPDATE
                    SET parent_checkpoint_id = EXCLUDED.parent_checkpoint_id,
                        type = EXCLUDED.type,
                        checkpoint = EXCLUDED.checkpoint,
                        metadata = EXCLUDED.metadata
                    """,
                    (
                        thread_id,
                        checkpoint_ns,
                        checkpoint_id,
                        parent_checkpoint_id,
                        cp_type,
                        cp_bytes,
                        meta_bytes,
                        tenant_id,
                    ),
                )
            conn.commit()
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = str(configurable["checkpoint_id"])
        tenant_id = _extract_tenant_id(thread_id)

        with self._connect() as conn:
            with conn.cursor() as cur:
                for idx, (channel, value) in enumerate(writes):
                    w_type, w_bytes = self.serde.dumps_typed(value)
                    cur.execute(
                        """
                        INSERT INTO workflow_writes (
                            thread_id, checkpoint_ns, checkpoint_id, task_id, idx,
                            channel, type, blob, tenant_id
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                        DO UPDATE SET channel = EXCLUDED.channel, type = EXCLUDED.type, blob = EXCLUDED.blob
                        """,
                        (
                            thread_id,
                            checkpoint_ns,
                            checkpoint_id,
                            task_id,
                            idx,
                            channel,
                            w_type,
                            w_bytes,
                            tenant_id,
                        ),
                    )
            conn.commit()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        items = await asyncio.to_thread(
            lambda: list(self.list(config, filter=filter, before=before, limit=limit))
        )
        for item in items:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.to_thread(
            self.put, config, checkpoint, metadata, new_versions
        )

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)


class _TaggedMemorySaver(MemorySaver):
    backend_name: str = "memory"


def create_workflow_checkpointer(dsn: str | None = None) -> BaseCheckpointSaver[Any]:
    """Return a PostgresWorkflowCheckpointer if Postgres is reachable, else MemorySaver."""
    target_dsn = dsn if dsn is not None else settings.postgres_dsn
    if not target_dsn:
        return _TaggedMemorySaver()
    try:
        with psycopg.connect(target_dsn, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM workflow_checkpoints LIMIT 1")
        return PostgresWorkflowCheckpointer(target_dsn)
    except Exception:
        return _TaggedMemorySaver()
