"""Tests for multi-tenant SQL migrations, TenantContext/RBAC, secret encryption, and checkpointer."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
import pytest

from app.auth import AuthenticatedUser
from app.checkpointer import (
    PostgresWorkflowCheckpointer,
    build_thread_id,
    create_workflow_checkpointer,
    verify_thread_scope,
)
from app.tenant_context import (
    InMemoryTenantStore,
    TenantCatalog,
    TenantContext,
    apply_rls_context,
    decrypt_secret,
    encrypt_secret,
)

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


class TestMigrations:
    @pytest.mark.parametrize(
        ("filename", "expected_tables"),
        [
            (
                "005_multi_tenant_rbac.sql",
                ["tenants", "departments", "tenant_members", "department_members"],
            ),
            (
                "006_agent_platform_core.sql",
                [
                    "agent_profiles",
                    "tenant_connectors",
                    "agent_action_audits",
                    "tenant_memories",
                    "tenant_usage_ledger",
                    "workflow_checkpoints",
                    "workflow_writes",
                ],
            ),
            (
                "007_business_domain_tables.sql",
                [
                    "biz_products",
                    "biz_customers",
                    "biz_orders",
                    "biz_inventory",
                    "biz_shipments",
                    "biz_after_sales",
                    "biz_promotions",
                    "biz_reviews",
                    "biz_service_tickets",
                    "biz_role_permissions",
                ],
            ),
            (
                "008_evaluation_lab.sql",
                ["eval_datasets", "eval_items", "eval_runs", "eval_run_results"],
            ),
            (
                "009_inspection_gaps.sql",
                ["inspection_gaps"],
            ),
        ],
    )
    def test_migration_files_exist_and_are_idempotent(
        self, filename: str, expected_tables: list[str]
    ) -> None:
        path = MIGRATIONS_DIR / filename
        assert path.is_file(), f"Missing migration {filename}"
        sql = path.read_text(encoding="utf-8")
        assert len(sql.strip()) > 100
        assert "tenant_id" in sql
        assert "ENABLE ROW LEVEL SECURITY" in sql
        for table in expected_tables:
            assert f"CREATE TABLE IF NOT EXISTS {table}" in sql


class TestSecretEncryption:
    def test_round_trip_and_prefix(self) -> None:
        encrypted = encrypt_secret("sk-super-secret-123", "master-passphrase")
        assert encrypted.startswith("enc::")
        assert encrypted != "sk-super-secret-123"
        assert decrypt_secret(encrypted, "master-passphrase") == "sk-super-secret-123"

    def test_plaintext_backward_compatibility(self) -> None:
        assert decrypt_secret("legacy-plain-token", "any-key") == "legacy-plain-token"
        assert decrypt_secret("", "any-key") == ""
        assert encrypt_secret("", "any-key") == ""

    def test_wrong_key_raises(self) -> None:
        encrypted = encrypt_secret("top-secret", "correct-key")
        with pytest.raises(ValueError, match="Failed to decrypt"):
            decrypt_secret(encrypted, "wrong-key")


class TestTenantContextAndCatalog:
    def test_role_capabilities(self) -> None:
        tid, uid = uuid4(), uuid4()
        admin = TenantContext(tid, "t1", "T1", uid, "a@x.com", "A", "tenant_admin")
        editor = TenantContext(tid, "t1", "T1", uid, "e@x.com", "E", "dept_editor")
        member = TenantContext(tid, "t1", "T1", uid, "m@x.com", "M", "member")
        auditor = TenantContext(tid, "t1", "T1", uid, "u@x.com", "U", "auditor")

        assert admin.is_admin and admin.can_manage_tenant and admin.can_write_data
        assert not editor.is_admin and not editor.can_manage_tenant and editor.can_write_data
        assert not member.is_admin and not member.can_write_data
        assert not auditor.is_admin and not auditor.can_write_data

    def test_resolve_context_fail_closed_and_cross_tenant_rejection(self) -> None:
        store = InMemoryTenantStore()
        catalog = TenantCatalog(memory_store=store)

        alice = AuthenticatedUser(id=uuid4(), email="alice@xinghai.cn", display_name="Alice")
        bob = AuthenticatedUser(id=uuid4(), email="bob@lingyun.cn", display_name="Bob")

        t_xinghai = catalog.create_tenant(
            slug="tenant_xinghai", name="星海商贸", owner=alice, token_quota_monthly=1000
        )
        t_lingyun = catalog.create_tenant(
            slug="tenant_lingyun", name="凌云医疗科技", owner=bob, token_quota_monthly=2000
        )

        # Alice can resolve her own tenant by UUID or slug.
        ctx = catalog.resolve_context(alice, requested_tenant_id=t_xinghai["id"])
        assert ctx.tenant_slug == "tenant_xinghai"
        assert ctx.is_admin is True

        ctx_by_slug = catalog.resolve_context(alice, requested_tenant_id="tenant_xinghai")
        assert ctx_by_slug.tenant_id == ctx.tenant_id

        # Alice is strictly rejected from Bob's tenant (fail-closed 403).
        with pytest.raises(HTTPException) as exc_info:
            catalog.resolve_context(alice, requested_tenant_id=t_lingyun["id"])
        assert exc_info.value.status_code == 403

        # Unknown tenant ID is also rejected with 403.
        with pytest.raises(HTTPException) as exc_info2:
            catalog.resolve_context(alice, requested_tenant_id=str(uuid4()))
        assert exc_info2.value.status_code == 403

    def test_departments_and_quota_checks(self) -> None:
        store = InMemoryTenantStore()
        catalog = TenantCatalog(memory_store=store)
        alice = AuthenticatedUser(id=uuid4(), email="alice@xinghai.cn", display_name="Alice")
        tenant = catalog.create_tenant(
            slug="tenant_xinghai", name="星海商贸", owner=alice, token_quota_monthly=500
        )
        tid = tenant["id"]
        dept = catalog.create_department(
            tenant_id=uuid4() if False else __import__("uuid").UUID(tid),
            code="OPS",
            name="运营部",
        )
        catalog.upsert_member(
            __import__("uuid").UUID(tid),
            alice.id,
            role="tenant_admin",
            department_ids=[__import__("uuid").UUID(dept["id"])],
        )

        ctx = catalog.resolve_context(alice, requested_tenant_id=tid)
        assert ctx.department_codes == ("OPS",)

        # Usage & quota enforcement
        tid_uuid = __import__("uuid").UUID(tid)
        catalog.record_usage(tid_uuid, user_id=alice.id, prompt_tokens=300, completion_tokens=100)
        allowed, summary = catalog.check_quota(tid_uuid, estimated_tokens=50)
        assert allowed is True
        assert summary["total_tokens"] == 400
        assert summary["remaining_tokens"] == 100

        allowed_over, _ = catalog.check_quota(tid_uuid, estimated_tokens=200)
        assert allowed_over is False

    def test_apply_rls_context_executes_set_config(self) -> None:
        executed: list[tuple[str, tuple[Any, ...]]] = []

        class _FakeCursor:
            def __enter__(self) -> _FakeCursor:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def execute(self, sql: str, params: tuple[Any, ...]) -> None:
                executed.append((sql, params))

        class _FakeConn:
            def cursor(self) -> _FakeCursor:
                return _FakeCursor()

        tid = uuid4()
        apply_rls_context(_FakeConn(), tid, enforce=True)
        assert len(executed) == 2
        assert executed[0][1] == (str(tid),)
        assert executed[1][1] == ("on",)


class TestCheckpointer:
    def test_thread_scope_helpers(self) -> None:
        t1, t2 = uuid4(), uuid4()
        u1, u2 = uuid4(), uuid4()
        thread_id = build_thread_id(t1, u1, "conv-42")
        assert verify_thread_scope(thread_id, t1, u1) is True
        assert verify_thread_scope(thread_id, t2, u1) is False
        assert verify_thread_scope(thread_id, t1, u2) is False
        assert verify_thread_scope("malformed-thread", t1, u1) is False

    def test_postgres_checkpointer_put_get_round_trip(self) -> None:
        checkpoints_table: dict[tuple[str, str, str], dict[str, Any]] = {}
        writes_table: list[dict[str, Any]] = []

        class _StubCursor:
            def __init__(self) -> None:
                self._one: dict[str, Any] | None = None
                self._many: list[dict[str, Any]] = []

            def __enter__(self) -> _StubCursor:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def execute(self, sql: str, params: tuple[Any, ...]) -> None:
                normalized = " ".join(sql.split())
                if normalized.startswith("INSERT INTO workflow_checkpoints"):
                    (
                        thread_id,
                        checkpoint_ns,
                        checkpoint_id,
                        parent_checkpoint_id,
                        cp_type,
                        cp_bytes,
                        meta_bytes,
                        tenant_id,
                    ) = params
                    checkpoints_table[(thread_id, checkpoint_ns, checkpoint_id)] = {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": checkpoint_id,
                        "parent_checkpoint_id": parent_checkpoint_id,
                        "type": cp_type,
                        "checkpoint": cp_bytes,
                        "metadata": meta_bytes,
                        "tenant_id": tenant_id,
                    }
                elif normalized.startswith("INSERT INTO workflow_writes"):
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
                    ) = params
                    writes_table.append(
                        {
                            "thread_id": thread_id,
                            "checkpoint_ns": checkpoint_ns,
                            "checkpoint_id": checkpoint_id,
                            "task_id": task_id,
                            "idx": idx,
                            "channel": channel,
                            "type": w_type,
                            "blob": w_bytes,
                            "tenant_id": tenant_id,
                        }
                    )
                elif "FROM workflow_checkpoints" in normalized:
                    if len(params) == 3:
                        self._one = checkpoints_table.get((params[0], params[1], params[2]))
                    else:
                        matches = [
                            row
                            for (tid, ns, _), row in checkpoints_table.items()
                            if tid == params[0] and ns == params[1]
                        ]
                        self._one = matches[-1] if matches else None
                        self._many = list(reversed(matches))
                elif "FROM workflow_writes" in normalized:
                    self._many = [
                        w
                        for w in writes_table
                        if (w["thread_id"], w["checkpoint_ns"], w["checkpoint_id"]) == params
                    ]

            def fetchone(self) -> dict[str, Any] | None:
                return self._one

            def fetchall(self) -> list[dict[str, Any]]:
                return self._many

        class _StubConn:
            def __enter__(self) -> _StubConn:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def cursor(self) -> _StubCursor:
                return _StubCursor()

            def commit(self) -> None:
                return None

        cp = PostgresWorkflowCheckpointer(conn_factory=_StubConn)
        assert cp.backend_name == "postgres"

        thread_id = build_thread_id(uuid4(), uuid4(), "wf-1")
        checkpoint_payload: dict[str, Any] = {
            "v": 1,
            "id": "cp-001",
            "ts": "2026-12-28T00:00:00Z",
            "channel_values": {"messages": ["hello"]},
            "channel_versions": {"messages": 1},
            "versions_seen": {},
            "pending_sends": [],
        }
        saved_config = cp.put(
            {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
            checkpoint_payload,  # type: ignore[arg-type]
            {"source": "input", "step": 1, "writes": {}},  # type: ignore[arg-type]
            {},
        )
        cp.put_writes(saved_config, [("messages", "world")], task_id="task-1")

        restored = cp.get_tuple(saved_config)
        assert restored is not None
        assert restored.checkpoint["id"] == "cp-001"
        assert restored.checkpoint["channel_values"] == {"messages": ["hello"]}
        assert restored.metadata["step"] == 1
        assert restored.pending_writes == [("task-1", "messages", "world")]

    def test_factory_falls_back_to_memory_when_offline(self) -> None:
        saver = create_workflow_checkpointer("postgresql://invalid:invalid@127.0.0.1:1/nope")
        assert getattr(saver, "backend_name", None) == "memory"
