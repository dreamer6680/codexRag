"""Human-in-the-Loop (HITL) Action Approval & Idempotent Execution Audit Service.

Backs onto PostgreSQL ``agent_action_audits`` (migration 006) or an in-memory store.

Guarantees:
- Idempotent ``request_approval`` on ``(tenant_id, idempotency_key)``: duplicate
  requests while an existing approval is pending/approved/executed return the
  existing record instead of creating duplicate approvals.
- ``decide`` enforces tenant ownership, approver role authority, and at-most-once
  execution of ``executor(final_args)`` for ``approve`` / ``modify`` decisions.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4
import json

from pydantic import BaseModel, Field

ApprovalStatus = Literal["pending", "approved", "rejected", "executed", "failed", "expired"]
ApprovalDecision = Literal["approve", "modify", "reject"]

APPROVER_ROLES: frozenset[str] = frozenset({"platform_admin", "tenant_admin", "dept_editor"})
_ACTIVE_IDEMPOTENT_STATUSES: frozenset[str] = frozenset({"pending", "approved", "executed"})


class ApprovalError(ValueError):
    """Raised when an approval transition or lookup is invalid."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ActionApproval(BaseModel):
    id: str
    tenant_id: str
    conversation_id: str | None = None
    agent_id: str | None = None
    requested_by: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    summary: str
    idempotency_key: str
    status: ApprovalStatus = "pending"
    approved_by: str | None = None
    decision_note: str = ""
    result: Any = None
    created_at: datetime = Field(default_factory=_utc_now)
    decided_at: datetime | None = None


class ActionApprovalService:
    """Tenant-scoped HITL approval queue and execution ledger."""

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
        # In-memory store: tenant_id -> {audit_id: ActionApproval}
        self._store: dict[str, dict[str, ActionApproval]] = {}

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
    def _from_pg_row(row: dict[str, Any]) -> ActionApproval:
        inp = row.get("input_payload") or {}
        out = row.get("output_payload") or {}
        if isinstance(inp, str):
            inp = json.loads(inp)
        if isinstance(out, str):
            out = json.loads(out)
        raw_status = row.get("status") or "pending"
        status: ApprovalStatus = "expired" if raw_status == "cancelled" else raw_status  # type: ignore[assignment]
        return ActionApproval(
            id=str(row["id"]),
            tenant_id=str(row["tenant_id"]),
            conversation_id=str(row["conversation_id"]) if row.get("conversation_id") else None,
            agent_id=str(row["agent_id"]) if row.get("agent_id") else None,
            requested_by=str(inp.get("requested_by") or row.get("user_id") or ""),
            tool_name=row.get("action_name") or "",
            arguments=dict(inp.get("arguments") or {}),
            summary=str(inp.get("summary") or ""),
            idempotency_key=str(inp.get("idempotency_key") or ""),
            status=status,
            approved_by=str(out.get("approved_by") or row.get("approver_id") or "") or None,
            decision_note=row.get("approval_note") or "",
            result=out.get("result") if "result" in out else ({"error": row["error"]} if row.get("error") else None),
            created_at=row["created_at"],
            decided_at=row["updated_at"] if status != "pending" else None,
        )

    def _find_by_idempotency(
        self,
        tenant_id: str,
        idempotency_key: str,
    ) -> ActionApproval | None:
        if not idempotency_key:
            return None
        if self._use_memory:
            bucket = self._store.get(tenant_id, {})
            for record in bucket.values():
                if (
                    record.idempotency_key == idempotency_key
                    and record.status in _ACTIVE_IDEMPOTENT_STATUSES
                ):
                    return deepcopy(record)
            return None

        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM agent_action_audits
                WHERE tenant_id = %s
                  AND input_payload->>'idempotency_key' = %s
                  AND status IN ('pending', 'approved', 'executed')
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (tenant_id, idempotency_key),
            ).fetchone()
        return self._from_pg_row(row) if row else None

    def request_approval(
        self,
        tenant_id: str,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        summary: str,
        requested_by: str,
        idempotency_key: str,
        conversation_id: str | None = None,
        agent_id: str | None = None,
        risk_level: str = "medium",
    ) -> ActionApproval:
        """Create a pending HITL approval or return the existing idempotent record."""
        if not tenant_id:
            raise ApprovalError("tenant_id 不能为空")
        if not idempotency_key:
            raise ApprovalError("idempotency_key 不能为空")

        existing = self._find_by_idempotency(tenant_id, idempotency_key)
        if existing is not None:
            return existing

        now = _utc_now()
        approval = ActionApproval(
            id=str(uuid4()),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            agent_id=agent_id,
            requested_by=requested_by,
            tool_name=tool_name,
            arguments=deepcopy(arguments),
            summary=summary,
            idempotency_key=idempotency_key,
            status="pending",
            created_at=now,
        )

        if self._use_memory:
            self._store.setdefault(tenant_id, {})[approval.id] = approval
            return deepcopy(approval)

        self.ensure_schema()
        input_payload = {
            "arguments": approval.arguments,
            "summary": approval.summary,
            "idempotency_key": approval.idempotency_key,
            "requested_by": approval.requested_by,
        }
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO agent_action_audits (
                    id, tenant_id, conversation_id, agent_id, action_type, action_name,
                    risk_level, status, input_payload, output_payload
                )
                VALUES (%s, %s, %s, %s, 'hitl_tool', %s, %s, 'pending', %s::jsonb, '{}'::jsonb)
                RETURNING *
                """,
                (
                    approval.id,
                    tenant_id,
                    conversation_id,
                    agent_id,
                    tool_name,
                    risk_level,
                    json.dumps(input_payload, ensure_ascii=False),
                ),
            ).fetchone()
        return self._from_pg_row(row)

    def get_approval(self, tenant_id: str, audit_id: str) -> ActionApproval | None:
        if self._use_memory:
            item = self._store.get(tenant_id, {}).get(audit_id)
            return deepcopy(item) if item is not None else None

        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_action_audits WHERE tenant_id = %s AND id::text = %s",
                (tenant_id, audit_id),
            ).fetchone()
        return self._from_pg_row(row) if row else None

    def list_approvals(
        self,
        tenant_id: str,
        *,
        status: ApprovalStatus | None = None,
        conversation_id: str | None = None,
    ) -> list[ActionApproval]:
        if self._use_memory:
            items = [
                deepcopy(rec)
                for rec in self._store.get(tenant_id, {}).values()
                if (status is None or rec.status == status)
                and (conversation_id is None or rec.conversation_id == conversation_id)
            ]
            items.sort(key=lambda r: r.created_at, reverse=True)
            return items

        self.ensure_schema()
        clauses = ["tenant_id = %s"]
        params: list[Any] = [tenant_id]
        if status is not None:
            pg_status = "cancelled" if status == "expired" else status
            clauses.append("status = %s")
            params.append(pg_status)
        if conversation_id is not None:
            clauses.append("conversation_id::text = %s")
            params.append(conversation_id)
        sql = f"SELECT * FROM agent_action_audits WHERE {' AND '.join(clauses)} ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._from_pg_row(row) for row in rows]

    def decide(
        self,
        tenant_id: str,
        audit_id: str,
        actor_id: str,
        actor_role: str,
        decision: ApprovalDecision,
        *,
        modified_arguments: dict[str, Any] | None = None,
        note: str = "",
        executor: Callable[[dict[str, Any]], Any] | None = None,
    ) -> ActionApproval:
        """Approve, modify-and-approve, or reject a pending approval with at-most-once execution."""
        if actor_role not in APPROVER_ROLES:
            raise PermissionError(
                f"角色 {actor_role!r} 无审批权限（需要 {', '.join(sorted(APPROVER_ROLES))}）"
            )
        if decision not in {"approve", "modify", "reject"}:
            raise ApprovalError(f"不支持的审批决定: {decision!r}")

        record = self.get_approval(tenant_id, audit_id)
        if record is None:
            raise ApprovalError(f"审批单 {audit_id} 在当前租户下不存在")
        if record.status != "pending":
            raise ApprovalError(
                f"审批单 {audit_id} 当前状态为 {record.status}，已终态或已执行，禁止重复操作"
            )

        now = _utc_now()
        final_args = deepcopy(record.arguments)
        if decision == "modify":
            if modified_arguments is None or not isinstance(modified_arguments, dict):
                raise ApprovalError("decision='modify' 必须提供 modified_arguments 字典")
            final_args = deepcopy(modified_arguments)

        new_status: ApprovalStatus
        exec_result: Any = None
        error_text: str | None = None

        if decision == "reject":
            new_status = "rejected"
        elif executor is not None:
            try:
                exec_result = executor(deepcopy(final_args))
                new_status = "executed"
            except Exception as exc:
                error_text = f"{type(exc).__name__}: {exc}"
                exec_result = {"error": error_text}
                new_status = "failed"
        else:
            new_status = "approved"

        updated = record.model_copy(
            update={
                "arguments": final_args,
                "status": new_status,
                "approved_by": actor_id,
                "decision_note": note,
                "result": exec_result,
                "decided_at": now,
            }
        )

        if self._use_memory:
            self._store[tenant_id][updated.id] = updated
            return deepcopy(updated)

        self.ensure_schema()
        input_payload = {
            "arguments": updated.arguments,
            "summary": updated.summary,
            "idempotency_key": updated.idempotency_key,
            "requested_by": updated.requested_by,
        }
        output_payload = {
            "approved_by": actor_id,
            "result": exec_result,
        }
        pg_status = "cancelled" if new_status == "expired" else new_status
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE agent_action_audits
                SET status = %s,
                    input_payload = %s::jsonb,
                    output_payload = %s::jsonb,
                    approval_note = %s,
                    error = %s,
                    updated_at = now()
                WHERE tenant_id = %s AND id = %s AND status = 'pending'
                RETURNING *
                """,
                (
                    pg_status,
                    json.dumps(input_payload, ensure_ascii=False),
                    json.dumps(output_payload, ensure_ascii=False),
                    note,
                    error_text,
                    tenant_id,
                    updated.id,
                ),
            ).fetchone()
        if row is None:
            raise ApprovalError(f"审批单 {audit_id} 已被并发处理，拒绝重复执行")
        return self._from_pg_row(row)
