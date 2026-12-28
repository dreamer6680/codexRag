"""Schema-driven, tenant-isolated Business Data Service.

Supports both PostgreSQL (via psycopg) and a full-featured in-memory backend for
fast unit tests and sandbox execution without requiring a live database.

Security & integrity invariants:
- Every read, create, update, and soft-delete is strictly scoped to ``tenant_id``.
- Foreign-key references must resolve to an active record in the SAME ``tenant_id``.
- Unique constraints (single or composite) are enforced per ``(tenant_id, entity)``.
- Derived fields (e.g. ``orders.amount = product.price * quantity``) are always
  recomputed server-side from authoritative records.
- Sensitive fields (e.g. ``customers.phone``) are masked unless BOTH
  ``include_sensitive=True`` AND the caller has ``update`` permission on the entity,
  and are NEVER unmasked when ``for_chat=True``.
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
import json
import re

from .business_definitions import (
    DATA_TYPES,
    has_entity_permission,
    sensitive_fields_for,
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class DataError(ValueError):
    """Structured validation or integrity error with per-field messages."""

    def __init__(self, message: str, errors: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.errors: dict[str, str] = dict(errors or {})


def mask_value(field_name: str, value: Any) -> Any:
    """Mask sensitive values such as phone numbers, emails, and generic secrets."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return text

    lowered = field_name.lower()
    if "phone" in lowered or "mobile" in lowered or "tel" in lowered:
        digits = re.sub(r"\s+", "", text)
        if len(digits) >= 7:
            return f"{digits[:3]}****{digits[-4:]}"
        if len(digits) >= 4:
            return f"{digits[:1]}***{digits[-2:]}"
        return "****"

    if "email" in lowered or "@" in text:
        local, sep, domain = text.partition("@")
        if sep and domain:
            prefix = local[:2] if len(local) >= 2 else local[:1]
            return f"{prefix}***@{domain}"

    if len(text) <= 2:
        return "*" * len(text)
    if len(text) <= 6:
        return f"{text[0]}***{text[-1]}"
    return f"{text[:2]}****{text[-2:]}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_unique_groups(schema: dict[str, Any]) -> list[tuple[str, ...]]:
    raw = schema.get("unique") or []
    if not raw:
        return []
    if all(isinstance(item, str) for item in raw):
        return [tuple(raw)]
    groups: list[tuple[str, ...]] = []
    for item in raw:
        if isinstance(item, str):
            groups.append((item,))
        elif isinstance(item, (list, tuple)) and item:
            groups.append(tuple(str(col) for col in item))
    return groups


def _ensure_tenant_id(tenant_id: str) -> str:
    cleaned = str(tenant_id or "").strip()
    if not cleaned:
        raise DataError("tenant_id 不能为空", {"tenant_id": "缺少有效的租户标识"})
    return cleaned


def _ensure_entity(entity: str) -> dict[str, Any]:
    schema = DATA_TYPES.get(entity)
    if schema is None:
        raise DataError(f"未知业务实体: {entity}", {"entity": f"不支持的实体类型: {entity}"})
    return schema


_ENTITY_TABLES: dict[str, str] = {
    "products": "biz_products",
    "customers": "biz_customers",
    "orders": "biz_orders",
    "inventory": "biz_inventory",
    "shipments": "biz_shipments",
    "after_sales": "biz_after_sales",
    "promotions": "biz_promotions",
    "reviews": "biz_reviews",
    "service_tickets": "biz_service_tickets",
}


def _entity_table(entity: str) -> str:
    table = _ENTITY_TABLES.get(entity)
    if table is None:
        raise DataError(f"未知业务实体: {entity}", {"entity": f"不支持的实体类型: {entity}"})
    return table


def _pg_column_values(entity: str, record_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Map canonical entity fields to dedicated columns of ``biz_<entity>``."""
    if entity == "products":
        return {
            "sku": data.get("sku") or record_id,
            "name": data.get("name") or "",
            "category": data.get("category") or "",
            "unit_price": float(data.get("price") or 0.0),
            "status": data.get("status") or "在售",
        }
    if entity == "customers":
        return {
            "customer_code": record_id,
            "name": data.get("name") or "",
            "tier": data.get("level") or "普通",
            "region": data.get("region") or "",
            "contact_email": data.get("email") or None,
            "contact_phone": data.get("phone") or None,
        }
    if entity == "orders":
        return {
            "order_no": record_id,
            "customer_id": data.get("customer_id") or "",
            "order_date": data.get("ordered_at") or _utc_now_iso(),
            "status": data.get("status") or "待发货",
            "total_amount": float(data.get("amount") or 0.0),
            "channel": data.get("channel") or "线上商城",
        }
    if entity == "inventory":
        return {
            "product_id": data.get("product_id") or "",
            "warehouse_code": data.get("warehouse") or "WH-MAIN",
            "quantity_on_hand": int(data.get("quantity") or 0),
            "reorder_point": int(data.get("safety_stock") or 0),
        }
    if entity == "shipments":
        return {
            "order_id": data.get("order_id") or "",
            "carrier": data.get("carrier") or "",
            "tracking_no": data.get("tracking_no") or "",
            "status": data.get("status") or "运输中",
            "shipped_at": data.get("shipped_at") or None,
            "delivered_at": data.get("delivered_at") or None,
        }
    if entity == "after_sales":
        return {
            "order_id": data.get("order_id") or "",
            "customer_id": data.get("customer_id") or "",
            "case_type": data.get("type") or "退货退款",
            "reason": data.get("reason") or "",
            "refund_amount": float(data.get("refund_amount") or 0.0),
            "status": data.get("status") or "待审核",
        }
    if entity == "promotions":
        return {
            "code": record_id,
            "name": data.get("name") or "",
            "discount_type": data.get("discount_type") or "折扣",
            "discount_value": float(data.get("discount_value") or 0.0),
            "starts_at": data.get("start_date") or None,
            "ends_at": data.get("end_date") or None,
            "status": data.get("status") or "进行中",
        }
    if entity == "reviews":
        return {
            "product_id": data.get("product_id") or "",
            "customer_id": data.get("customer_id") or None,
            "order_id": data.get("order_id") or None,
            "rating": int(data.get("rating") or 5),
            "comment": data.get("content") or "",
        }
    if entity == "service_tickets":
        return {
            "order_id": data.get("order_id") or None,
            "subject": data.get("title") or "",
            "priority": data.get("priority") or "中",
            "status": data.get("status") or "待处理",
            "assignee": data.get("assignee") or None,
            "resolution": data.get("description") or "",
        }
    return {}


class BusinessDataService:
    """Tenant-isolated CRUD service for all declarative business entities."""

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
        # In-memory storage: (tenant_id, entity) -> {record_id: envelope_dict}
        self._store: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        self._counters: dict[tuple[str, str], int] = {}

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

    # ------------------------------------------------------------------
    # Low-level backend primitives (always scoped by tenant_id + entity)
    # ------------------------------------------------------------------
    def _fetch_raw(
        self,
        tenant_id: str,
        entity: str,
        record_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        if self._use_memory:
            row = self._store.get((tenant_id, entity), {}).get(record_id)
            if row is None:
                return None
            if not include_deleted and row.get("deleted_at") is not None:
                return None
            return deepcopy(row)

        self.ensure_schema()
        table = _entity_table(entity)
        sql = (
            f"SELECT tenant_id, id, attributes, created_by, batch_id, "
            f"created_at, updated_at, deleted_at "
            f"FROM {table} WHERE tenant_id = %s AND id = %s"
        )
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        with self._connect() as conn:
            row = conn.execute(sql, (tenant_id, record_id)).fetchone()
        return self._from_pg_row(entity, row) if row else None

    def _list_raw(
        self,
        tenant_id: str,
        entity: str,
        *,
        include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        if self._use_memory:
            bucket = self._store.get((tenant_id, entity), {})
            rows = [
                deepcopy(row)
                for row in bucket.values()
                if include_deleted or row.get("deleted_at") is None
            ]
            rows.sort(key=lambda r: (r.get("created_at", ""), r["record_id"]))
            return rows

        self.ensure_schema()
        table = _entity_table(entity)
        sql = (
            f"SELECT tenant_id, id, attributes, created_by, batch_id, "
            f"created_at, updated_at, deleted_at "
            f"FROM {table} WHERE tenant_id = %s"
        )
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        sql += " ORDER BY created_at ASC, id ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, (tenant_id,)).fetchall()
        return [self._from_pg_row(entity, row) for row in rows]

    def _insert_raw(self, envelope: dict[str, Any]) -> None:
        tenant_id = envelope["tenant_id"]
        entity = envelope["entity"]
        record_id = envelope["record_id"]
        if self._use_memory:
            bucket = self._store.setdefault((tenant_id, entity), {})
            if record_id in bucket:
                raise DataError(
                    f"记录编号 {record_id} 已存在",
                    {"id": f"编号 {record_id} 在当前租户下已存在"},
                )
            bucket[record_id] = deepcopy(envelope)
            return

        self.ensure_schema()
        table = _entity_table(entity)
        extra_cols = _pg_column_values(entity, record_id, envelope["data"])
        col_names = [
            "tenant_id",
            "id",
            *extra_cols.keys(),
            "attributes",
            "created_by",
            "batch_id",
            "created_at",
            "updated_at",
            "deleted_at",
        ]
        placeholders = [
            "%s::jsonb" if col == "attributes" else "%s" for col in col_names
        ]
        values = [
            tenant_id,
            record_id,
            *extra_cols.values(),
            json.dumps(envelope["data"], ensure_ascii=False),
            envelope["created_by"],
            envelope.get("batch_id"),
            envelope["created_at"],
            envelope["updated_at"],
            envelope.get("deleted_at"),
        ]
        sql = (
            f"INSERT INTO {table} ({', '.join(col_names)}) "
            f"VALUES ({', '.join(placeholders)})"
        )
        with self._connect() as conn:
            conn.execute(sql, tuple(values))

    def _update_raw(self, envelope: dict[str, Any]) -> None:
        tenant_id = envelope["tenant_id"]
        entity = envelope["entity"]
        record_id = envelope["record_id"]
        if self._use_memory:
            bucket = self._store.setdefault((tenant_id, entity), {})
            bucket[record_id] = deepcopy(envelope)
            return

        self.ensure_schema()
        table = _entity_table(entity)
        extra_cols = _pg_column_values(entity, record_id, envelope["data"])
        assignments = [f"{col} = %s" for col in extra_cols]
        assignments.extend(
            [
                "attributes = %s::jsonb",
                "updated_at = %s",
                "deleted_at = %s",
            ]
        )
        values = [
            *extra_cols.values(),
            json.dumps(envelope["data"], ensure_ascii=False),
            envelope["updated_at"],
            envelope.get("deleted_at"),
            tenant_id,
            record_id,
        ]
        sql = (
            f"UPDATE {table} SET {', '.join(assignments)} "
            f"WHERE tenant_id = %s AND id = %s"
        )
        with self._connect() as conn:
            conn.execute(sql, tuple(values))

    def _from_pg_row(self, entity: str, row: dict[str, Any]) -> dict[str, Any]:
        attrs = row.get("attributes") or {}
        if isinstance(attrs, str):
            attrs = json.loads(attrs)
        return {
            "tenant_id": str(row["tenant_id"]),
            "entity": entity,
            "record_id": str(row["id"]),
            "data": dict(attrs),
            "created_by": row.get("created_by") or "",
            "updated_by": row.get("created_by") or "",
            "batch_id": row.get("batch_id"),
            "created_at": (
                row["created_at"].isoformat()
                if hasattr(row["created_at"], "isoformat")
                else str(row["created_at"])
            ),
            "updated_at": (
                row["updated_at"].isoformat()
                if hasattr(row["updated_at"], "isoformat")
                else str(row["updated_at"])
            ),
            "deleted_at": (
                row["deleted_at"].isoformat()
                if row.get("deleted_at") is not None and hasattr(row["deleted_at"], "isoformat")
                else row.get("deleted_at")
            ),
        }

    def _next_record_id(self, tenant_id: str, entity: str) -> str:
        prefix = DATA_TYPES[entity]["id_prefix"]
        key = (tenant_id, entity)
        if self._use_memory:
            existing = self._store.get(key, {})
            seq = self._counters.get(key, 1000)
            while True:
                seq += 1
                candidate = f"{prefix}{seq}"
                if candidate not in existing:
                    self._counters[key] = seq
                    return candidate

        existing_rows = self._list_raw(tenant_id, entity, include_deleted=True)
        max_num = 1000
        pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
        existing_ids: set[str] = set()
        for row in existing_rows:
            rid = row["record_id"]
            existing_ids.add(rid)
            m = pattern.match(rid)
            if m:
                max_num = max(max_num, int(m.group(1)))
        seq = max(self._counters.get(key, 1000), max_num) + 1
        while f"{prefix}{seq}" in existing_ids:
            seq += 1
        self._counters[key] = seq
        return f"{prefix}{seq}"

    # ------------------------------------------------------------------
    # Validation, derivation, FK, unique, projection
    # ------------------------------------------------------------------
    def _coerce_and_validate(
        self,
        tenant_id: str,
        entity: str,
        raw_input: dict[str, Any],
        *,
        existing_data: dict[str, Any] | None = None,
        exclude_record_id: str | None = None,
    ) -> dict[str, Any]:
        schema = _ensure_entity(entity)
        fields_spec: dict[str, dict[str, Any]] = schema["fields"]
        errors: dict[str, str] = {}

        # 1. Reject unknown keys
        for key in raw_input:
            if key not in fields_spec:
                errors[key] = f"实体 {entity} 不存在字段 {key}"

        merged: dict[str, Any] = dict(existing_data) if existing_data is not None else {}
        for field_name, spec in fields_spec.items():
            if spec.get("derived"):
                # Derived fields are always computed server-side.
                continue
            if field_name in raw_input:
                merged[field_name] = raw_input[field_name]
            elif field_name not in merged:
                if "default" in spec:
                    merged[field_name] = deepcopy(spec["default"])
                else:
                    merged[field_name] = None

        # 2. Type & constraint checks
        cleaned: dict[str, Any] = {}
        for field_name, spec in fields_spec.items():
            if spec.get("derived"):
                continue
            value = merged.get(field_name)
            required = bool(spec.get("required", False))
            ftype = spec.get("type", "string")

            if value is None or (isinstance(value, str) and not value.strip()):
                if required:
                    errors[field_name] = f"{spec.get('label', field_name)} 为必填项"
                    continue
                cleaned[field_name] = "" if ftype in {"string", "date"} and spec.get("default") == "" else None
                continue

            if ftype == "string":
                cleaned[field_name] = str(value).strip()
            elif ftype == "enum":
                text = str(value).strip()
                options = spec.get("options", [])
                if text not in options:
                    errors[field_name] = f"取值无效，允许值: {', '.join(options)}"
                    continue
                cleaned[field_name] = text
            elif ftype == "date":
                text = str(value).strip()
                if not _DATE_RE.match(text):
                    errors[field_name] = "日期格式需为 YYYY-MM-DD"
                    continue
                try:
                    datetime.strptime(text, "%Y-%m-%d")
                except ValueError:
                    errors[field_name] = "无效日期"
                    continue
                cleaned[field_name] = text
            elif ftype == "int":
                if isinstance(value, bool):
                    errors[field_name] = "必须为整数"
                    continue
                try:
                    if isinstance(value, float) and not value.is_integer():
                        raise ValueError("non-integer float")
                    num = int(value)
                except (TypeError, ValueError):
                    errors[field_name] = "必须为整数"
                    continue
                if "min" in spec and num < spec["min"]:
                    errors[field_name] = f"不能小于 {spec['min']}"
                    continue
                if "max" in spec and num > spec["max"]:
                    errors[field_name] = f"不能大于 {spec['max']}"
                    continue
                cleaned[field_name] = num
            elif ftype == "float":
                if isinstance(value, bool):
                    errors[field_name] = "必须为数值"
                    continue
                try:
                    num_f = float(value)
                except (TypeError, ValueError):
                    errors[field_name] = "必须为数值"
                    continue
                if "min" in spec and num_f < spec["min"]:
                    errors[field_name] = f"不能小于 {spec['min']}"
                    continue
                if "max" in spec and num_f > spec["max"]:
                    errors[field_name] = f"不能大于 {spec['max']}"
                    continue
                cleaned[field_name] = round(num_f, 4)
            else:
                cleaned[field_name] = value

        # 3. Date ordering invariants
        if entity == "shipments":
            shipped = cleaned.get("shipped_at") or ""
            delivered = cleaned.get("delivered_at") or ""
            if shipped and delivered and delivered < shipped:
                errors["delivered_at"] = "签收日期不能早于发货日期"
        elif entity == "promotions":
            start = cleaned.get("start_date") or ""
            end = cleaned.get("end_date") or ""
            if start and end and end < start:
                errors["end_date"] = "结束日期不能早于开始日期"

        if errors:
            raise DataError("字段校验失败", errors)

        # 4. Same-tenant foreign-key checks
        ref_records: dict[str, dict[str, Any]] = {}
        for field_name, spec in fields_spec.items():
            ref_entity = spec.get("ref")
            if not ref_entity:
                continue
            ref_id = cleaned.get(field_name)
            if not ref_id:
                continue
            target = self._fetch_raw(tenant_id, ref_entity, str(ref_id))
            if target is None:
                errors[field_name] = (
                    f"引用无效：当前租户的 {ref_entity} 中不存在有效记录 {ref_id}"
                )
            else:
                ref_records[field_name] = target["data"]

        if errors:
            raise DataError("外键引用校验失败", errors)

        # 5. Derived fields computation
        if entity == "orders":
            product = ref_records.get("product_id")
            if product is None:
                product_env = self._fetch_raw(tenant_id, "products", str(cleaned["product_id"]))
                product = product_env["data"] if product_env else None
            if product is None:
                raise DataError("外键引用校验失败", {"product_id": "关联商品不存在"})
            price = float(product.get("price", 0.0))
            qty = int(cleaned["quantity"])
            cleaned["amount"] = round(price * qty, 2)

        # 6. Same-tenant unique constraints
        unique_groups = _normalize_unique_groups(schema)
        if unique_groups:
            existing_rows = self._list_raw(tenant_id, entity, include_deleted=False)
            for group in unique_groups:
                candidate_tuple = tuple(cleaned.get(col) for col in group)
                if any(v is None or v == "" for v in candidate_tuple):
                    continue
                for row in existing_rows:
                    if exclude_record_id is not None and row["record_id"] == exclude_record_id:
                        continue
                    row_tuple = tuple(row["data"].get(col) for col in group)
                    if row_tuple == candidate_tuple:
                        key_label = "+".join(group)
                        errors[key_label] = f"唯一性冲突：当前租户中已存在相同的 ({key_label}) 组合"
                        break

        if errors:
            raise DataError("唯一性约束校验失败", errors)

        return cleaned

    def _project_record(
        self,
        envelope: dict[str, Any],
        *,
        role: str,
        department_codes: Sequence[str] | None,
        include_sensitive: bool,
        for_chat: bool,
    ) -> dict[str, Any]:
        entity = envelope["entity"]
        can_unmask = (
            bool(include_sensitive)
            and not for_chat
            and has_entity_permission(role, entity, "update", department_codes)
        )
        sensitive_cols = sensitive_fields_for(entity)
        data = deepcopy(envelope["data"])
        if not can_unmask and sensitive_cols:
            for col in sensitive_cols:
                if col in data and data[col] not in (None, ""):
                    data[col] = mask_value(col, data[col])

        result: dict[str, Any] = {
            "id": envelope["record_id"],
            "tenant_id": envelope["tenant_id"],
            "entity": entity,
            **data,
            "_created_at": envelope["created_at"],
            "_updated_at": envelope["updated_at"],
            "_created_by": envelope["created_by"],
            "_updated_by": envelope["updated_by"],
            "_batch_id": envelope.get("batch_id"),
        }
        return result

    def _require_permission(
        self,
        role: str,
        entity: str,
        action: str,
        department_codes: Sequence[str] | None,
    ) -> None:
        if not has_entity_permission(role, entity, action, department_codes):
            raise PermissionError(
                f"角色 {role} 无权对实体 {entity} 执行 {action} 操作"
            )

    # ------------------------------------------------------------------
    # Public CRUD API
    # ------------------------------------------------------------------
    def create_record(
        self,
        tenant_id: str,
        entity: str,
        payload: dict[str, Any],
        *,
        record_id: str | None = None,
        actor: str = "system",
        role: str = "tenant_admin",
        department_codes: Sequence[str] | None = None,
        batch_id: str | None = None,
        include_sensitive: bool = False,
        for_chat: bool = False,
    ) -> dict[str, Any]:
        tid = _ensure_tenant_id(tenant_id)
        _ensure_entity(entity)
        self._require_permission(role, entity, "create", department_codes)

        cleaned = self._coerce_and_validate(tid, entity, payload)
        rid = str(record_id).strip() if record_id else self._next_record_id(tid, entity)
        if record_id and self._fetch_raw(tid, entity, rid, include_deleted=True) is not None:
            raise DataError(
                f"记录编号 {rid} 已存在",
                {"id": f"编号 {rid} 在当前租户下已存在"},
            )

        now = _utc_now_iso()
        envelope = {
            "tenant_id": tid,
            "entity": entity,
            "record_id": rid,
            "data": cleaned,
            "created_by": actor,
            "updated_by": actor,
            "batch_id": batch_id,
            "created_at": now,
            "updated_at": now,
            "deleted_at": None,
        }
        self._insert_raw(envelope)
        return self._project_record(
            envelope,
            role=role,
            department_codes=department_codes,
            include_sensitive=include_sensitive,
            for_chat=for_chat,
        )

    def get_record(
        self,
        tenant_id: str,
        entity: str,
        record_id: str,
        *,
        role: str = "tenant_admin",
        department_codes: Sequence[str] | None = None,
        include_sensitive: bool = False,
        for_chat: bool = False,
    ) -> dict[str, Any] | None:
        tid = _ensure_tenant_id(tenant_id)
        _ensure_entity(entity)
        self._require_permission(role, entity, "read", department_codes)

        envelope = self._fetch_raw(tid, entity, str(record_id).strip())
        if envelope is None:
            return None
        return self._project_record(
            envelope,
            role=role,
            department_codes=department_codes,
            include_sensitive=include_sensitive,
            for_chat=for_chat,
        )

    def list_records(
        self,
        tenant_id: str,
        entity: str,
        *,
        role: str = "tenant_admin",
        department_codes: Sequence[str] | None = None,
        include_sensitive: bool = False,
        for_chat: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        tid = _ensure_tenant_id(tenant_id)
        _ensure_entity(entity)
        self._require_permission(role, entity, "read", department_codes)

        envelopes = self._list_raw(tid, entity, include_deleted=False)
        start = max(0, offset)
        sliced = envelopes[start:] if limit is None else envelopes[start : start + max(0, limit)]
        return [
            self._project_record(
                env,
                role=role,
                department_codes=department_codes,
                include_sensitive=include_sensitive,
                for_chat=for_chat,
            )
            for env in sliced
        ]

    def update_record(
        self,
        tenant_id: str,
        entity: str,
        record_id: str,
        patch: dict[str, Any],
        *,
        actor: str = "system",
        role: str = "tenant_admin",
        department_codes: Sequence[str] | None = None,
        include_sensitive: bool = False,
        for_chat: bool = False,
    ) -> dict[str, Any]:
        tid = _ensure_tenant_id(tenant_id)
        _ensure_entity(entity)
        self._require_permission(role, entity, "update", department_codes)

        rid = str(record_id).strip()
        existing = self._fetch_raw(tid, entity, rid)
        if existing is None:
            raise DataError(
                f"记录 {rid} 不存在",
                {"id": f"当前租户的 {entity} 中未找到有效记录 {rid}"},
            )

        cleaned = self._coerce_and_validate(
            tid,
            entity,
            patch,
            existing_data=existing["data"],
            exclude_record_id=rid,
        )
        existing["data"] = cleaned
        existing["updated_by"] = actor
        existing["updated_at"] = _utc_now_iso()
        self._update_raw(existing)
        return self._project_record(
            existing,
            role=role,
            department_codes=department_codes,
            include_sensitive=include_sensitive,
            for_chat=for_chat,
        )

    def delete_record(
        self,
        tenant_id: str,
        entity: str,
        record_id: str,
        *,
        actor: str = "system",
        role: str = "tenant_admin",
        department_codes: Sequence[str] | None = None,
    ) -> bool:
        tid = _ensure_tenant_id(tenant_id)
        _ensure_entity(entity)
        self._require_permission(role, entity, "delete", department_codes)

        rid = str(record_id).strip()
        existing = self._fetch_raw(tid, entity, rid)
        if existing is None:
            return False
        now = _utc_now_iso()
        existing["deleted_at"] = now
        existing["updated_by"] = actor
        existing["updated_at"] = now
        self._update_raw(existing)
        return True

    def count_records(
        self,
        tenant_id: str,
        entity: str,
        *,
        role: str = "tenant_admin",
        department_codes: Sequence[str] | None = None,
    ) -> int:
        tid = _ensure_tenant_id(tenant_id)
        _ensure_entity(entity)
        self._require_permission(role, entity, "read", department_codes)
        return len(self._list_raw(tid, entity, include_deleted=False))

    def list_ids(self, tenant_id: str, entity: str) -> list[str]:
        """Internal helper returning active record IDs for FK pool sampling."""
        tid = _ensure_tenant_id(tenant_id)
        _ensure_entity(entity)
        return [row["record_id"] for row in self._list_raw(tid, entity, include_deleted=False)]
