"""Structured, whitelist-validated Business Data Query tool (ZERO raw SQL from LLM).

Security & anti-loop design:
- Validates entity against caller's RBAC readable entities.
- Validates every field against the entity schema whitelist and rejects any
  ``sensitive=True`` field in filters, group_by, sort, or aggregate.
- Validates filter operators and aggregate functions against strict allowlists.
- Caps ``limit <= 50`` and always reads with ``for_chat=True`` (never unmasks PII).
- Exposes a LangChain ``StructuredTool`` (``query_business_data``) whose JSON schema
  never includes ``tenant_id`` or ``role`` and integrates with ``EvidencePool`` for
  continuous ``D1, D2...`` citations, anti-loop notices, and truncation notices.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Literal
import json
import re

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .business_definitions import (
    DATA_TYPES,
    readable_entities,
    sensitive_fields_for,
)
from .business_service import BusinessDataService
from .evidence_pool import (
    EvidencePool,
    format_no_new_notice,
    format_truncation_notice,
)

ALLOWED_OPS: frozenset[str] = frozenset(
    {"eq", "ne", "gt", "gte", "lt", "lte", "contains", "field_lt"}
)
ALLOWED_AGG_FNS: frozenset[str] = frozenset({"count", "sum", "avg", "min", "max"})
ALLOWED_SORT_ORDERS: frozenset[str] = frozenset({"asc", "desc"})
MAX_LIMIT = 50
DEFAULT_LIMIT = 20

_ID_PREFIX_TO_ENTITY: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(TK\d+)\b", re.IGNORECASE), "service_tickets"),
    (re.compile(r"\b(A\d+)\b", re.IGNORECASE), "orders"),
    (re.compile(r"\b(P\d+)\b", re.IGNORECASE), "products"),
    (re.compile(r"\b(C\d+)\b", re.IGNORECASE), "customers"),
    (re.compile(r"\b(I\d+)\b", re.IGNORECASE), "inventory"),
    (re.compile(r"\b(S\d+)\b", re.IGNORECASE), "shipments"),
    (re.compile(r"\b(R\d+)\b", re.IGNORECASE), "after_sales"),
    (re.compile(r"\b(M\d+)\b", re.IGNORECASE), "promotions"),
    (re.compile(r"\b(V\d+)\b", re.IGNORECASE), "reviews"),
]

_ENTITY_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("inventory", ("低库存", "库存不足", "安全库存", "库存", "缺货", "补货", "仓库")),
    ("after_sales", ("售后", "退货", "退款", "换货", "维修单")),
    ("shipments", ("物流", "运单", "快递", "签收", "承运商", "异常件", "物流单", "发货单")),
    ("service_tickets", ("工单", "客诉", "审批单", "服务单")),
    ("promotions", ("促销", "优惠", "折扣", "满减", "活动")),
    ("reviews", ("评价", "评论", "评分", "差评", "好评", "星级")),
    ("orders", ("订单", "下单", "销售额", "成交", "客单价", "GMV")),
    ("customers", ("客户", "会员", "买家", "联系人")),
    ("products", ("商品", "产品", "SKU", "sku", "耗材", "器械", "单价", "价格")),
]

_DEFAULT_NUMERIC_FIELD: dict[str, str] = {
    "products": "price",
    "orders": "amount",
    "inventory": "quantity",
    "after_sales": "refund_amount",
    "promotions": "discount_value",
    "reviews": "rating",
    "service_tickets": "amount",
}

_ENTITY_FIELD_ALIASES: dict[str, dict[str, str]] = {
    "products": {"product_id": "id", "product_name": "name"},
    "customers": {"customer_id": "id", "tier": "level", "city": "region"},
    "orders": {
        "order_id": "id",
        "sku": "product_id",
        "qty": "quantity",
        "order_date": "ordered_at",
    },
    "inventory": {"sku": "product_id", "available_qty": "quantity"},
    "shipments": {"shipment_id": "id"},
    "after_sales": {"case_id": "id", "case_type": "type"},
    "promotions": {"promo_id": "id", "rule": "rules"},
    "reviews": {"review_id": "id", "sku": "product_id", "comment": "content"},
    "service_tickets": {
        "ticket_id": "id",
        "subject": "title",
        "summary": "title",
        "resolution": "description",
    },
}

_ENTITY_EXTRA_SAFE_FIELDS: dict[str, frozenset[str]] = {
    "orders": frozenset({"product_name", "warehouse"}),
    "inventory": frozenset({"alert_level"}),
    "shipments": frozenset({"warehouse"}),
    "service_tickets": frozenset({"department"}),
}


class FilterSpec(BaseModel):
    field: str = Field(description="字段名（不可为敏感字段）")
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "field_lt"] = Field(
        description="比较操作符；field_lt 表示左侧字段值小于右侧字段值（如 quantity field_lt safety_stock）"
    )
    value: Any = Field(description="比较目标值；op=field_lt 时为同一实体的另一个字段名")


class AggregateSpec(BaseModel):
    fn: Literal["count", "sum", "avg", "min", "max"] = Field(description="聚合函数")
    field: str | None = Field(
        default=None,
        description="聚合目标字段（count 时可省略或填 *）",
    )


class SortSpec(BaseModel):
    field: str = Field(description="排序字段名")
    order: Literal["asc", "desc"] = Field(default="desc", description="asc 或 desc")


class QueryBusinessDataArgs(BaseModel):
    """LLM-facing schema for ``query_business_data`` (never includes tenant_id or role)."""

    entity: str = Field(
        description=(
            "业务实体名，支持 9 类台账：products(商品/价格/SKU), customers(客户), "
            "orders(订单), inventory(库存), shipments(物流), after_sales(售后单), "
            "promotions(促销), reviews(评价), service_tickets(服务工单)"
        )
    )
    search: str | None = Field(
        default=None,
        description=(
            "可选关键词模糊搜索（自动匹配非敏感文本/编码字段，如商品名 '星海Pro无线降噪耳机'、SKU 'XH-3C-001'、订单号 'A1024'、客户名）"
        ),
    )
    filters: list[FilterSpec] | dict[str, Any] = Field(
        default_factory=list,
        description=(
            "可选过滤条件：支持列表 [{\"field\": \"name\", \"op\": \"contains\", \"value\": \"星海Pro\"}] "
            "或键值简写 {\"order_id\": \"A1024\"} / {\"sku\": \"XH-3C-001\"}"
        ),
    )
    aggregate: AggregateSpec | None = Field(
        default=None,
        description="可选聚合计算 {fn: count|sum|avg|min|max, field}",
    )
    group_by: str | None = Field(
        default=None,
        description="可选分组字段名（通常配合 aggregate 使用）",
    )
    sort: SortSpec | None = Field(
        default=None,
        description="可选排序 {field, order: asc|desc}",
    )
    limit: int = Field(
        default=DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT,
        description="返回条数上限（最大 50）",
    )


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _compare_values(left: Any, right: Any) -> int | None:
    if left is None or right is None:
        return None
    l_num = _to_number(left)
    r_num = _to_number(right)
    if l_num is not None and r_num is not None:
        if l_num < r_num:
            return -1
        if l_num > r_num:
            return 1
        return 0
    l_str = str(left)
    r_str = str(right)
    if l_str < r_str:
        return -1
    if l_str > r_str:
        return 1
    return 0


def _match_filter(row: dict[str, Any], flt: dict[str, Any]) -> bool:
    field = flt["field"]
    op = flt["op"]
    target = flt["value"]
    actual = row.get(field)

    if op == "eq":
        if actual is None:
            return target is None
        l_num, r_num = _to_number(actual), _to_number(target)
        if l_num is not None and r_num is not None:
            return l_num == r_num
        return str(actual).lower() == str(target).lower()
    if op == "ne":
        return not _match_filter(row, {"field": field, "op": "eq", "value": target})
    if op == "contains":
        if actual is None:
            return False
        return str(target).lower() in str(actual).lower()
    if op == "field_lt":
        other = row.get(str(target))
        cmp_res = _compare_values(actual, other)
        return cmp_res is not None and cmp_res < 0

    cmp_res = _compare_values(actual, target)
    if cmp_res is None:
        return False
    if op == "gt":
        return cmp_res > 0
    if op == "gte":
        return cmp_res >= 0
    if op == "lt":
        return cmp_res < 0
    if op == "lte":
        return cmp_res <= 0
    return False


def _compute_agg(rows: list[dict[str, Any]], fn: str, field: str | None) -> Any:
    if fn == "count":
        if not field or field in {"*", "id"}:
            return len(rows)
        return sum(1 for row in rows if row.get(field) not in (None, ""))

    values = [
        num
        for row in rows
        if (num := _to_number(row.get(field or ""))) is not None
    ]
    if not values:
        return 0 if fn == "sum" else None
    if fn == "sum":
        return round(sum(values), 2)
    if fn == "avg":
        return round(sum(values) / len(values), 2)
    if fn == "min":
        return min(values)
    if fn == "max":
        return max(values)
    return None


class DataQueryTool:
    """Whitelist-validated structured query engine backed by ``BusinessDataService``."""

    def __init__(self, service: BusinessDataService) -> None:
        self._service = service

    def _validate_plan(
        self,
        plan: dict[str, Any],
        allowed_entities: Sequence[str],
    ) -> tuple[dict[str, Any] | None, str | None]:
        if not isinstance(plan, dict):
            return None, "查询计划必须是 JSON 对象，包含 entity、filters 等字段。"

        entity = str(plan.get("entity") or "").strip()
        if not entity:
            return None, f"缺少 entity 字段。当前角色可读实体：{', '.join(allowed_entities)}。"
        if entity not in DATA_TYPES:
            return None, (
                f"未知业务实体 {entity!r}。合法实体：{', '.join(sorted(DATA_TYPES.keys()))}。"
            )
        if entity not in allowed_entities:
            return None, (
                f"当前角色无权读取实体 {entity!r}。可读实体：{', '.join(allowed_entities) or '无'}。"
            )

        schema = DATA_TYPES[entity]
        fields_spec: dict[str, dict[str, Any]] = schema["fields"]
        aliases = _ENTITY_FIELD_ALIASES.get(entity, {})
        extra_safe = _ENTITY_EXTRA_SAFE_FIELDS.get(entity, frozenset())
        valid_fields = {"id", *fields_spec.keys(), *extra_safe}
        sensitive = sensitive_fields_for(entity)
        queryable_fields = sorted(valid_fields - sensitive)

        def _resolve_field(raw_name: str, context: str) -> tuple[str | None, str | None]:
            fname = aliases.get(raw_name, raw_name)
            if fname in sensitive or raw_name in sensitive:
                return None, (
                    f"{context}不允许使用敏感字段 {raw_name!r}（已禁止对脱敏/PII 字段做过滤、分组、排序或聚合）。"
                    f"可用字段：{', '.join(queryable_fields)}。"
                )
            if fname not in valid_fields:
                return None, (
                    f"{context}包含未知字段 {raw_name!r}。"
                    f"实体 {entity} 可用字段：{', '.join(queryable_fields)}。"
                )
            return fname, None

        raw_search = plan.get("search")
        search_val = str(raw_search).strip() if raw_search is not None else ""
        search_clean = search_val or None

        raw_filters = plan.get("filters")
        if raw_filters is None:
            raw_filters_list: list[Any] = []
        elif isinstance(raw_filters, dict):
            raw_filters_list = []
            for key, val in raw_filters.items():
                if isinstance(val, dict) and "op" in val and "value" in val:
                    raw_filters_list.append({"field": key, "op": val["op"], "value": val["value"]})
                else:
                    raw_filters_list.append({"field": key, "op": "eq", "value": val})
        elif isinstance(raw_filters, list):
            raw_filters_list = raw_filters
        else:
            return None, "filters 必须是条件列表或键值对象，例如 [{\"field\": \"status\", \"op\": \"eq\", \"value\": \"待发货\"}] 或 {\"order_id\": \"A1024\"}。"

        normalized_filters: list[dict[str, Any]] = []
        for idx, flt in enumerate(raw_filters_list):
            if not isinstance(flt, dict):
                return None, f"filters[{idx}] 必须是包含 field/op/value 的对象。"
            raw_fname = str(flt.get("field") or "").strip()
            op = str(flt.get("op") or "").strip()
            if not raw_fname:
                return None, f"filters[{idx}] 缺少 field。"
            fname, err = _resolve_field(raw_fname, f"filters[{idx}]")
            if err or fname is None:
                return None, err
            if op not in ALLOWED_OPS:
                return None, (
                    f"filters[{idx}] 的操作符 {op!r} 不合法。"
                    f"允许的操作符：{', '.join(sorted(ALLOWED_OPS))}。"
                )
            if "value" not in flt:
                return None, f"filters[{idx}] 缺少 value。"
            val = flt["value"]
            if op == "field_lt":
                raw_other = str(val or "").strip()
                other_field, err2 = _resolve_field(raw_other, f"filters[{idx}].value (field_lt 目标字段)")
                if err2 or other_field is None:
                    return None, err2
                val = other_field
            normalized_filters.append({"field": fname, "op": op, "value": val})

        raw_agg = plan.get("aggregate")
        normalized_agg: dict[str, Any] | None = None
        if raw_agg is not None:
            if not isinstance(raw_agg, dict):
                return None, "aggregate 必须是对象 {fn, field}。"
            fn = str(raw_agg.get("fn") or "").strip().lower()
            if fn not in ALLOWED_AGG_FNS:
                return None, (
                    f"聚合函数 {fn!r} 不合法。允许：{', '.join(sorted(ALLOWED_AGG_FNS))}。"
                )
            agg_field = raw_agg.get("field")
            if agg_field is not None:
                agg_field = str(agg_field).strip() or None
            if fn == "count":
                if agg_field and agg_field != "*":
                    agg_field, err = _resolve_field(agg_field, "aggregate.field")
                    if err:
                        return None, err
            else:
                if not agg_field or agg_field == "*":
                    return None, f"聚合函数 {fn} 必须指定具体的数值字段。"
                agg_field, err = _resolve_field(agg_field, "aggregate.field")
                if err or agg_field is None:
                    return None, err
                if fn in {"sum", "avg"}:
                    ftype = fields_spec.get(agg_field, {}).get("type")
                    if ftype not in {"int", "float"}:
                        return None, f"聚合函数 {fn} 仅支持数值字段，{agg_field!r} 的类型为 {ftype}。"
            normalized_agg = {"fn": fn, "field": agg_field}

        group_by = plan.get("group_by")
        if group_by is not None:
            group_by = str(group_by).strip() or None
            if group_by:
                group_by, err = _resolve_field(group_by, "group_by")
                if err:
                    return None, err

        raw_sort = plan.get("sort")
        normalized_sort: dict[str, str] | None = None
        if raw_sort is not None:
            if not isinstance(raw_sort, dict):
                return None, "sort 必须是对象 {field, order}。"
            raw_s_field = str(raw_sort.get("field") or "").strip()
            s_order = str(raw_sort.get("order") or "desc").strip().lower()
            s_field, err = _resolve_field(raw_s_field, "sort.field")
            if err or s_field is None:
                return None, err
            if s_order not in ALLOWED_SORT_ORDERS:
                return None, "sort.order 必须为 asc 或 desc。"
            normalized_sort = {"field": s_field, "order": s_order}

        raw_limit = plan.get("limit", DEFAULT_LIMIT)
        try:
            limit_val = int(raw_limit)
        except (TypeError, ValueError):
            return None, "limit 必须为整数。"
        limit_val = max(1, min(MAX_LIMIT, limit_val))

        return {
            "entity": entity,
            "search": search_clean,
            "filters": normalized_filters,
            "aggregate": normalized_agg,
            "group_by": group_by,
            "sort": normalized_sort,
            "limit": limit_val,
        }, None

    def execute_plan(
        self,
        tenant_id: str,
        role: str,
        department_codes: Sequence[str] | None,
        plan: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate and execute a structured query plan strictly within ``tenant_id``."""
        allowed = readable_entities(role, department_codes)
        clean_plan, error = self._validate_plan(plan, allowed)
        if error or clean_plan is None:
            return {
                "ok": False,
                "answer": f"查询校验失败：{error}",
                "error": error,
                "rows": [],
                "aggregate_result": None,
                "plan": plan,
                "total_matched": 0,
                "masked_fields": [],
            }

        entity = clean_plan["entity"]
        masked = sorted(sensitive_fields_for(entity))

        # Always read with include_sensitive=False and for_chat=True.
        all_rows = self._service.list_records(
            tenant_id,
            entity,
            role=role,
            department_codes=department_codes,
            include_sensitive=False,
            for_chat=True,
        )

        # Strip internal metadata keys for clean query output.
        cleaned_rows = [
            {k: v for k, v in row.items() if not k.startswith("_") and k not in {"tenant_id", "entity"}}
            for row in all_rows
        ]

        sensitive_set = set(masked) | {"cost_price"}
        search_term = clean_plan.get("search")

        def _matches_search(row: dict[str, Any], term: str) -> bool:
            needle = term.lower()
            haystack = [
                str(val).lower()
                for key, val in row.items()
                if key not in sensitive_set and val is not None and str(val).strip()
            ]
            if any(needle in item for item in haystack):
                return True
            tokens = [tok for tok in needle.split() if tok]
            if len(tokens) > 1:
                combined = " ".join(haystack)
                return all(tok in combined for tok in tokens)
            return False

        matched = [
            row
            for row in cleaned_rows
            if all(_match_filter(row, flt) for flt in clean_plan["filters"])
            and (not search_term or _matches_search(row, search_term))
        ]
        total_matched = len(matched)

        sort_spec = clean_plan["sort"]
        if sort_spec:
            s_field = sort_spec["field"]
            reverse = sort_spec["order"] == "desc"

            def _sort_key(row: dict[str, Any]) -> tuple[int, Any]:
                val = row.get(s_field)
                if val is None or val == "":
                    return (1, "")
                num = _to_number(val)
                if num is not None:
                    return (0, num)
                return (0, str(val))

            matched.sort(key=_sort_key, reverse=reverse)

        agg = clean_plan["aggregate"]
        group_by = clean_plan["group_by"]
        limit = clean_plan["limit"]

        aggregate_result: Any = None
        returned_rows: list[dict[str, Any]] = []
        if agg is not None:
            fn = agg["fn"]
            field = agg["field"]
            if group_by:
                groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for row in matched:
                    key = str(row.get(group_by) if row.get(group_by) is not None else "未分类")
                    groups[key].append(row)
                grouped = [
                    {
                        group_by: gkey,
                        "count": len(grows),
                        "value": _compute_agg(grows, fn, field),
                    }
                    for gkey, grows in groups.items()
                ]
                grouped.sort(
                    key=lambda item: (item["value"] is None, item["value"] or 0),
                    reverse=True,
                )
                aggregate_result = {
                    "fn": fn,
                    "field": field or "*",
                    "group_by": group_by,
                    "groups": grouped[:limit],
                }
                summary_parts = [
                    f"{g[group_by]}={g['value']}" for g in aggregate_result["groups"][:8]
                ]
                answer = (
                    f"实体 {entity} 共匹配 {total_matched} 条记录，按 {group_by} 分组 "
                    f"{fn}({field or '*'}) 结果：{'；'.join(summary_parts) or '无数据'}。"
                )
            else:
                val = _compute_agg(matched, fn, field)
                aggregate_result = {"fn": fn, "field": field or "*", "value": val}
                answer = (
                    f"实体 {entity} 共匹配 {total_matched} 条记录，"
                    f"{fn}({field or '*'}) = {val}。"
                )
        else:
            returned_rows = matched[:limit]
            if total_matched == 0:
                answer = f"实体 {entity} 中未找到符合条件的记录。"
            elif total_matched > len(returned_rows):
                answer = (
                    f"实体 {entity} 共匹配 {total_matched} 条记录，已返回前 {len(returned_rows)} 条。"
                )
            else:
                answer = f"实体 {entity} 共找到 {total_matched} 条记录。"

        return {
            "ok": True,
            "answer": answer,
            "rows": returned_rows,
            "aggregate_result": aggregate_result,
            "plan": clean_plan,
            "total_matched": total_matched,
            "masked_fields": masked,
        }

    def rule_plan(
        self,
        question: str,
        allowed_entities: Sequence[str],
    ) -> dict[str, Any] | None:
        """Deterministic fallback query planner when no LLM plan is supplied."""
        text = (question or "").strip()
        if not text:
            return None
        readable_set = set(allowed_entities)
        if not readable_set:
            return None

        # 1. Explicit ID lookup (e.g. A1024, P1001, TK1002)
        for pattern, entity in _ID_PREFIX_TO_ENTITY:
            match = pattern.search(text)
            if match and entity in readable_set:
                return {
                    "entity": entity,
                    "filters": [{"field": "id", "op": "eq", "value": match.group(1).upper()}],
                    "aggregate": None,
                    "group_by": None,
                    "sort": None,
                    "limit": 10,
                }

        # 2. Low-stock detection: quantity < safety_stock
        if (
            "inventory" in readable_set
            and any(k in text for k in ("低库存", "库存不足", "低于安全库存", "库存预警", "缺货预警", "需要补货"))
        ):
            agg = (
                {"fn": "count", "field": "*"}
                if any(k in text for k in ("多少", "几个", "数量", "统计", "总数"))
                else None
            )
            return {
                "entity": "inventory",
                "filters": [{"field": "quantity", "op": "field_lt", "value": "safety_stock"}],
                "aggregate": agg,
                "group_by": None,
                "sort": {"field": "quantity", "order": "asc"},
                "limit": DEFAULT_LIMIT,
            }

        # 3. Rating filters for reviews
        if "reviews" in readable_set and any(
            k in text for k in ("差评", "好评", "评分", "评价", "星级")
        ):
            filters: list[dict[str, Any]] = []
            if any(k in text for k in ("差评", "低分", "不满意", "2分及以下", "<=2")):
                filters.append({"field": "rating", "op": "lte", "value": 2})
            elif any(k in text for k in ("好评", "高分", "满意", "4分及以上", ">=4")):
                filters.append({"field": "rating", "op": "gte", "value": 4})
            agg = self._detect_aggregate(text, "reviews")
            return {
                "entity": "reviews",
                "filters": filters,
                "aggregate": agg,
                "group_by": None,
                "sort": {"field": "rating", "order": "asc" if filters and filters[0]["op"] == "lte" else "desc"},
                "limit": DEFAULT_LIMIT,
            }

        # 4. Active promotions shortcut
        if "promotions" in readable_set and any(
            k in text for k in ("促销", "优惠", "折扣", "满减", "活动")
        ):
            filters = []
            if any(k in text for k in ("进行中", "生效", "当前", "正在", "有效", "活跃")):
                filters.append({"field": "status", "op": "eq", "value": "进行中"})
            elif "未开始" in text:
                filters.append({"field": "status", "op": "eq", "value": "未开始"})
            elif "已结束" in text:
                filters.append({"field": "status", "op": "eq", "value": "已结束"})
            agg = self._detect_aggregate(text, "promotions")
            return {
                "entity": "promotions",
                "filters": filters,
                "aggregate": agg,
                "group_by": None,
                "sort": {"field": "start_date", "order": "desc"},
                "limit": DEFAULT_LIMIT,
            }

        # 5. General entity detection + enum status matching + aggregation
        detected_entity: str | None = None
        for entity, keywords in _ENTITY_KEYWORDS:
            if entity in readable_set and any(k in text for k in keywords):
                detected_entity = entity
                break

        # Try matching any enum option if entity wasn't directly named
        if detected_entity is None:
            for entity in allowed_entities:
                schema = DATA_TYPES.get(entity)
                if not schema:
                    continue
                for fname, spec in schema["fields"].items():
                    if spec.get("type") == "enum":
                        for opt in spec.get("options", []):
                            if len(opt) >= 2 and opt in text:
                                detected_entity = entity
                                break
                    if detected_entity:
                        break
                if detected_entity:
                    break

        if detected_entity is None:
            return None

        schema = DATA_TYPES[detected_entity]
        filters = []
        for fname, spec in schema["fields"].items():
            if spec.get("type") == "enum":
                for opt in spec.get("options", []):
                    if opt in text:
                        filters.append({"field": fname, "op": "eq", "value": opt})
                        break

        agg = self._detect_aggregate(text, detected_entity)
        return {
            "entity": detected_entity,
            "filters": filters,
            "aggregate": agg,
            "group_by": None,
            "sort": None,
            "limit": DEFAULT_LIMIT,
        }

    @staticmethod
    def _detect_aggregate(text: str, entity: str) -> dict[str, Any] | None:
        num_field = _DEFAULT_NUMERIC_FIELD.get(entity)
        if any(k in text for k in ("平均", "均值", "avg", "客单价")) and num_field:
            return {"fn": "avg", "field": num_field}
        if any(k in text for k in ("总金额", "总额", "合计", "总计", "总收入", "销售额", "GMV", "sum")) and num_field:
            return {"fn": "sum", "field": num_field}
        if any(k in text for k in ("最高", "最大", "max")) and num_field:
            return {"fn": "max", "field": num_field}
        if any(k in text for k in ("最低", "最小", "min")) and num_field:
            return {"fn": "min", "field": num_field}
        if any(k in text for k in ("多少条", "多少个", "多少单", "总数", "几条", "几个", "几单", "count", "统计数量")):
            return {"fn": "count", "field": "*"}
        return None

    def as_structured_tool(
        self,
        tenant_id: str,
        role: str,
        department_codes: Sequence[str] | None,
        evidence_pool: EvidencePool | None = None,
    ) -> StructuredTool:
        """Bind tenant/role context into a LangChain ``StructuredTool`` named ``query_business_data``."""
        allowed = readable_entities(role, department_codes)
        pool = evidence_pool or EvidencePool()

        async def _run_query(
            entity: str,
            search: str | None = None,
            filters: list[dict[str, Any]] | list[FilterSpec] | dict[str, Any] | None = None,
            aggregate: dict[str, Any] | AggregateSpec | None = None,
            group_by: str | None = None,
            sort: dict[str, Any] | SortSpec | None = None,
            limit: int = DEFAULT_LIMIT,
        ) -> str:
            if isinstance(filters, dict):
                raw_filters: Any = filters
            else:
                raw_filters = [
                    f.model_dump() if isinstance(f, BaseModel) else f
                    for f in (filters or [])
                ]
            plan: dict[str, Any] = {
                "entity": entity,
                "search": search,
                "filters": raw_filters,
                "aggregate": (
                    aggregate.model_dump()
                    if isinstance(aggregate, BaseModel)
                    else aggregate
                ),
                "group_by": group_by,
                "sort": sort.model_dump() if isinstance(sort, BaseModel) else sort,
                "limit": limit,
            }
            result = self.execute_plan(tenant_id, role, department_codes, plan)
            if not result["ok"]:
                return (
                    f"查询参数有误，请修正后重试：{result.get('error') or result['answer']}"
                )

            lines: list[str] = [result["answer"]]
            if result["masked_fields"]:
                lines.append(
                    f"注：敏感字段（{', '.join(result['masked_fields'])}）已按安全策略强制脱敏。"
                )

            if result["aggregate_result"] is not None:
                dedup_key = f"{entity}:agg:{json.dumps(result['plan'], sort_keys=True, ensure_ascii=False)}"
                eid, is_new = pool.add(
                    "D",
                    {
                        "entity": entity,
                        "aggregate": result["aggregate_result"],
                        "total_matched": result["total_matched"],
                    },
                    dedup_key=dedup_key,
                )
                if not is_new:
                    lines.append(format_no_new_notice([eid]))
                else:
                    lines.append(
                        f"[{eid}] {json.dumps(result['aggregate_result'], ensure_ascii=False)}"
                    )
                return "\n".join(lines)

            rows = result["rows"]
            if not rows:
                lines.append(format_no_new_notice([]))
                return "\n".join(lines)

            new_items, repeated_ids = pool.add_batch(
                "D",
                rows,
                key_fn=lambda r: f"{entity}:{r.get('id')}",
            )
            if not new_items:
                lines.append(format_no_new_notice(repeated_ids))
            else:
                for eid, row in new_items:
                    lines.append(f"[{eid}] {json.dumps(row, ensure_ascii=False)}")
                if repeated_ids:
                    lines.append(
                        f"另有 {len(repeated_ids)} 条重复记录已省略（见 {', '.join(f'[{i}]' for i in repeated_ids[:5])}）。"
                    )

            total_matched = result["total_matched"]
            cap = result["plan"]["limit"]
            if total_matched > len(rows):
                lines.append(
                    format_truncation_notice(
                        requested=total_matched,
                        returned=len(rows),
                        cap=cap,
                        hidden=total_matched - len(rows),
                    )
                )
            return "\n".join(lines)

        description = (
            "结构化查询当前租户的 9 类业务台账数据（products 商品、customers 客户、orders 订单、"
            "inventory 库存、shipments 物流、after_sales 售后单、promotions 促销、reviews 评价、"
            "service_tickets 服务工单）。禁止 SQL；支持关键词 search（如商品名/SKU/订单号/客户名）"
            "以及白名单字段 filters（列表或键值对象）、aggregate、group_by、sort，返回带 [D编号] 的脱敏证据。"
            "查询商品价格、库存、订单、客户、物流、售后、促销、评价、工单时必须优先调用此工具。"
            f"当前角色可读实体：{', '.join(allowed) or '无'}。"
        )
        return StructuredTool.from_function(
            coroutine=_run_query,
            name="query_business_data",
            description=description,
            args_schema=QueryBusinessDataArgs,
        )
