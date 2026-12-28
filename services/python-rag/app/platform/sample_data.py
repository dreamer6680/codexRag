"""Hybrid synthetic business data generator (deterministic CODE_FIELDS + LLM/template).

Adapted from the Hooho/production-rag sample_data pattern:
- Structural & relational invariants (foreign keys from existing tenant pools,
  derived order amounts, ordered dates ``ordered_at <= shipped_at <= delivered_at``,
  unique ``100xxxxxxxx`` synthetic phones, unique tracking numbers, unique
  ``(product_id, warehouse)`` inventory pairs, unique SKUs) are ALWAYS generated
  deterministically in code (``CODE_FIELDS``).
- Textual/business descriptions can come from an optional ``llm_fn`` or fall back
  to rich deterministic Chinese templates supporting both e-commerce (星海商贸)
  and medical device (凌云医疗科技) domains.
- ``commit_preview`` validates the entire batch atomically before writing a single row.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, timedelta
from typing import Any
from uuid import uuid4
import json
import random

from .business_definitions import DATA_TYPES
from .business_service import BusinessDataService, DataError

# Fields always enforced/generated deterministically in code to guarantee FK,
# unique, date-ordering, and derived-value integrity.
CODE_FIELDS: dict[str, frozenset[str]] = {
    "products": frozenset({"sku"}),
    "customers": frozenset({"phone"}),
    "orders": frozenset({"customer_id", "product_id", "amount", "ordered_at"}),
    "inventory": frozenset({"product_id", "warehouse", "updated_at"}),
    "shipments": frozenset({"order_id", "tracking_no", "shipped_at", "delivered_at"}),
    "after_sales": frozenset({"order_id", "customer_id", "created_at"}),
    "promotions": frozenset({"product_id", "start_date", "end_date"}),
    "reviews": frozenset({"order_id", "product_id", "customer_id", "created_at"}),
    "service_tickets": frozenset({"order_id"}),
}

_MEDICAL_KEYWORDS = (
    "lingyun",
    "凌云",
    "医疗",
    "器械",
    "医院",
    "监护",
    "耗材",
    "冷链",
    "诊断",
    "手术",
    "试剂",
    "临床",
)

_ECOM_PRODUCTS = [
    ("星海静音空气净化器 Pro", "智能家电", 1299.0, "台"),
    ("星海双核高速吹风机 S3", "个护电器", 459.0, "台"),
    ("星海轻量化保温随行杯 500ml", "家居日用", 129.0, "个"),
    ("星海无线吸尘器 Lite", "智能家电", 899.0, "台"),
    ("星海全自动意式咖啡机 M2", "厨房电器", 2199.0, "台"),
    ("星海人体工学护腰办公椅", "办公家具", 1499.0, "把"),
]

_MED_PRODUCTS = [
    ("凌云多参数病人监护仪 LY-M800", "监护设备", 18600.0, "台"),
    ("凌云便携式超声诊断仪 LY-U30", "影像设备", 42000.0, "台"),
    ("凌云一次性无菌输液器(50支/盒)", "一次性耗材", 185.0, "盒"),
    ("凌云医用分子筛制氧机 LY-O5", "呼吸支持", 6800.0, "台"),
    ("凌云体外诊断免疫检测试剂盒", "IVD试剂", 960.0, "盒"),
    ("凌云智能冷链温控转运箱 28L", "冷链设备", 3200.0, "台"),
]

_ECOM_CUSTOMERS = [
    ("陈思远", "华东-上海", "VIP"),
    ("林婉清", "华南-深圳", "金卡"),
    ("周明轩", "华北-北京", "企业客户"),
    ("赵嘉宁", "西南-成都", "银卡"),
    ("孙浩然", "华东-杭州", "普通"),
    ("吴语桐", "华中-武汉", "金卡"),
]

_MED_CUSTOMERS = [
    ("华东仁济附属医院设备科", "华东-上海", "企业客户"),
    ("南山中心医院医学工程处", "华南-深圳", "VIP"),
    ("协和临床检验中心", "华北-北京", "VIP"),
    ("金陵康复专科医院采购部", "华东-南京", "企业客户"),
    ("天府医疗器械配送中心", "西南-成都", "金卡"),
    ("江城妇幼保健院物资科", "华中-武汉", "企业客户"),
]

_ECOM_WAREHOUSES = ["华东中心仓", "华南保税仓", "华北前置仓", "西南分拨仓"]
_MED_WAREHOUSES = ["苏州GSP冷链仓", "上海医疗器械主仓", "广州合规保税仓", "北京华北备件仓"]

_ECOM_CARRIERS = ["顺丰速运", "京东物流", "中通快运", "德邦快递"]
_MED_CARRIERS = ["顺丰医药冷链", "国药医药物流", "九州通冷链专线", "京东医药专送"]

_ECOM_REVIEW_GOOD = [
    "发货很快，包装严实，静音效果超出预期。",
    "做工扎实，客服响应非常及时，性价比高。",
    "公司批量采购复购多次，品质一直稳定。",
]
_ECOM_REVIEW_BAD = [
    "外包装有轻微压痕，物流比预计晚了一天。",
    "配件少发了一份说明书，希望发货前加强核对。",
]

_MED_REVIEW_GOOD = [
    "冷链全程温度曲线完整，院方验收一次通过。",
    "监护仪波形稳定，工程师上门安装培训很专业。",
    "耗材批次效期新鲜，随货注册证和检验报告齐全。",
]
_MED_REVIEW_BAD = [
    "冷链签收交接单填写不规范，需要补寄纸质回执。",
    "仪器初始校准耗时较长，建议提前预检。",
]


def _is_medical_domain(tenant_id: str, prompt: str) -> bool:
    haystack = f"{tenant_id} {prompt}".lower()
    return any(k in haystack for k in _MEDICAL_KEYWORDS)


def _extract_json_rows(raw_output: Any) -> list[dict[str, Any]]:
    if isinstance(raw_output, list):
        return [item for item in raw_output if isinstance(item, dict)]
    if isinstance(raw_output, dict) and isinstance(raw_output.get("rows"), list):
        return [item for item in raw_output["rows"] if isinstance(item, dict)]
    if not isinstance(raw_output, str):
        return []
    text = raw_output.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(line for line in lines if not line.strip().startswith("```")).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("[")
        end = text.rfind("]")
        if start == -1 or end <= start:
            return []
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return []
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if isinstance(parsed, dict) and isinstance(parsed.get("rows"), list):
        return [item for item in parsed["rows"] if isinstance(item, dict)]
    return []


def _unique_phone(rng: random.Random, used: set[str]) -> str:
    for _ in range(5000):
        candidate = f"100{rng.randint(10000000, 99999999)}"
        if candidate not in used:
            used.add(candidate)
            return candidate
    raise DataError("无法生成唯一测试手机号", {"phone": "手机号池已耗尽"})


def _unique_sku(prefix: str, rng: random.Random, used: set[str]) -> str:
    for _ in range(5000):
        candidate = f"{prefix}-{rng.randint(1000, 9999)}"
        if candidate not in used:
            used.add(candidate)
            return candidate
    raise DataError("无法生成唯一 SKU", {"sku": "SKU 池已耗尽"})


def _unique_tracking(prefix: str, rng: random.Random, used: set[str]) -> str:
    for _ in range(5000):
        candidate = f"{prefix}{rng.randint(1000000000, 9999999999)}"
        if candidate not in used:
            used.add(candidate)
            return candidate
    raise DataError("无法生成唯一运单号", {"tracking_no": "运单号池已耗尽"})


def generate_preview(
    service: BusinessDataService,
    tenant_id: str,
    entity: str,
    count: int,
    prompt: str = "",
    llm_fn: Callable[[str], Any] | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Generate a preview batch of synthetic rows without writing to storage."""
    if entity not in DATA_TYPES:
        raise DataError(f"未知业务实体: {entity}", {"entity": f"不支持的实体: {entity}"})
    if count < 1 or count > 100:
        raise DataError("count 必须在 1 到 100 之间", {"count": "生成条数需在 1..100"})

    rng = random.Random(seed if seed is not None else random.randint(1, 10_000_000))
    medical = _is_medical_domain(tenant_id, prompt)
    base_date = date(2026, 11, 1)
    warnings: list[str] = []

    # Preload same-tenant existing pools & uniqueness sets
    existing_products = service.list_records(tenant_id, "products", role="tenant_admin")
    existing_customers = service.list_records(
        tenant_id, "customers", role="tenant_admin", include_sensitive=True
    )
    existing_orders = service.list_records(tenant_id, "orders", role="tenant_admin")
    existing_inventory = service.list_records(tenant_id, "inventory", role="tenant_admin")
    existing_shipments = service.list_records(tenant_id, "shipments", role="tenant_admin")

    product_map = {p["id"]: p for p in existing_products}
    customer_ids = [c["id"] for c in existing_customers]
    product_ids = [p["id"] for p in existing_products]
    order_map = {o["id"]: o for o in existing_orders}
    order_ids = list(order_map.keys())

    # Verify required FK pools exist
    if entity in {"orders", "inventory", "reviews"} and not product_ids:
        raise DataError(
            f"生成 {entity} 前需要先有 products 数据",
            {"product_id": "当前租户暂无商品记录"},
        )
    if entity == "orders" and not customer_ids:
        raise DataError(
            "生成 orders 前需要先有 customers 数据",
            {"customer_id": "当前租户暂无客户记录"},
        )
    if entity in {"shipments", "after_sales"} and not order_ids:
        raise DataError(
            f"生成 {entity} 前需要先有 orders 数据",
            {"order_id": "当前租户暂无订单记录"},
        )

    used_skus = {str(p.get("sku", "")) for p in existing_products}
    used_phones = {str(c.get("phone", "")) for c in existing_customers}
    used_tracking = {str(s.get("tracking_no", "")) for s in existing_shipments}
    used_inv_pairs = {
        (str(i.get("product_id", "")), str(i.get("warehouse", "")))
        for i in existing_inventory
    }

    # Optional LLM textual suggestion pass
    llm_rows: list[dict[str, Any]] = []
    used_llm = False
    if llm_fn is not None:
        schema_fields = [
            fname
            for fname in DATA_TYPES[entity]["fields"]
            if fname not in CODE_FIELDS.get(entity, frozenset())
        ]
        llm_prompt = (
            f"请为业务实体 {entity} 生成 {count} 条逼真的中文测试数据（JSON 数组），"
            f"仅填充字段：{', '.join(schema_fields)}。附加要求：{prompt or '贴合真实企业业务场景'}。"
        )
        try:
            llm_rows = _extract_json_rows(llm_fn(llm_prompt))
            if llm_rows:
                used_llm = True
            else:
                warnings.append("LLM 未返回有效 JSON 数组，已自动回退到确定性模板。")
        except Exception as exc:
            warnings.append(f"LLM 生成失败（{type(exc).__name__}），已回退到确定性模板。")

    rows: list[dict[str, Any]] = []
    warehouses = _MED_WAREHOUSES if medical else _ECOM_WAREHOUSES
    carriers = _MED_CARRIERS if medical else _ECOM_CARRIERS

    # Build available inventory pairs if entity == "inventory"
    avail_inv_pairs: list[tuple[str, str]] = []
    if entity == "inventory":
        for pid in product_ids:
            for wh in warehouses:
                if (pid, wh) not in used_inv_pairs:
                    avail_inv_pairs.append((pid, wh))
        rng.shuffle(avail_inv_pairs)
        if not avail_inv_pairs:
            raise DataError(
                "所有商品与仓库组合均已存在库存记录",
                {"product_id+warehouse": "无可用的唯一 (product_id, warehouse) 组合"},
            )
        if len(avail_inv_pairs) < count:
            warnings.append(
                f"可用唯一 (product_id, warehouse) 组合仅剩 {len(avail_inv_pairs)} 个，已按上限生成。"
            )
            count = len(avail_inv_pairs)

    for idx in range(count):
        suggestion = llm_rows[idx] if idx < len(llm_rows) else {}
        row: dict[str, Any] = {}

        if entity == "products":
            catalog = _MED_PRODUCTS if medical else _ECOM_PRODUCTS
            tpl_name, tpl_cat, tpl_price, tpl_unit = catalog[idx % len(catalog)]
            suffix = f" #{idx + 1}" if idx >= len(catalog) else ""
            row = {
                "sku": _unique_sku("LY" if medical else "XH", rng, used_skus),
                "name": str(suggestion.get("name") or f"{tpl_name}{suffix}"),
                "category": str(suggestion.get("category") or tpl_cat),
                "price": float(suggestion.get("price") or tpl_price),
                "unit": str(suggestion.get("unit") or tpl_unit),
                "status": suggestion.get("status")
                if suggestion.get("status") in DATA_TYPES["products"]["fields"]["status"]["options"]
                else "在售",
                "description": str(
                    suggestion.get("description")
                    or (f"{tpl_name}，符合医疗器械质量体系标准" if medical else f"{tpl_name}，支持全国联保")
                ),
            }

        elif entity == "customers":
            tpl_list = _MED_CUSTOMERS if medical else _ECOM_CUSTOMERS
            tpl_name, tpl_region, tpl_level = tpl_list[idx % len(tpl_list)]
            suffix = f"{idx + 1}" if idx >= len(tpl_list) else ""
            phone = _unique_phone(rng, used_phones)
            row = {
                "name": str(suggestion.get("name") or f"{tpl_name}{suffix}"),
                "phone": phone,
                "level": suggestion.get("level")
                if suggestion.get("level") in DATA_TYPES["customers"]["fields"]["level"]["options"]
                else tpl_level,
                "region": str(suggestion.get("region") or tpl_region),
                "email": f"contact{phone[-4:]}@{'lingyun-med.example' if medical else 'xinghai.example'}",
                "notes": str(
                    suggestion.get("notes")
                    or ("GSP合规验收重点客户" if medical else "偏好顺丰配送")
                ),
            }

        elif entity == "orders":
            cid = rng.choice(customer_ids)
            pid = rng.choice(product_ids)
            qty = int(suggestion.get("quantity") or rng.randint(1, 6))
            qty = max(1, qty)
            price = float(product_map[pid]["price"])
            ordered_dt = base_date + timedelta(days=rng.randint(0, 40))
            status_opts = DATA_TYPES["orders"]["fields"]["status"]["options"]
            row = {
                "customer_id": cid,
                "product_id": pid,
                "quantity": qty,
                "amount": round(price * qty, 2),
                "status": suggestion.get("status")
                if suggestion.get("status") in status_opts
                else rng.choice(["待发货", "已发货", "已完成", "售后中"]),
                "ordered_at": ordered_dt.isoformat(),
                "channel": str(
                    suggestion.get("channel")
                    or ("医院直采" if medical else rng.choice(["线上商城", "企业直采", "旗舰店"]))
                ),
                "note": str(suggestion.get("note") or ""),
            }

        elif entity == "inventory":
            pid, wh = avail_inv_pairs[idx]
            used_inv_pairs.add((pid, wh))
            safety = int(suggestion.get("safety_stock") or rng.choice([20, 30, 50]))
            # Intentionally create some low-stock rows for realistic alerting
            if idx % 3 == 0:
                qty = rng.randint(1, max(1, safety - 5))
            else:
                qty = rng.randint(safety + 5, safety + 120)
            row = {
                "product_id": pid,
                "warehouse": wh,
                "quantity": qty,
                "safety_stock": safety,
                "updated_at": (base_date + timedelta(days=rng.randint(10, 45))).isoformat(),
            }

        elif entity == "shipments":
            oid = rng.choice(order_ids)
            order = order_map[oid]
            ordered_str = str(order.get("ordered_at") or base_date.isoformat())
            ordered_dt = date.fromisoformat(ordered_str[:10])
            shipped_dt = ordered_dt + timedelta(days=rng.randint(0, 3))
            status_opts = DATA_TYPES["shipments"]["fields"]["status"]["options"]
            status = (
                suggestion.get("status")
                if suggestion.get("status") in status_opts
                else rng.choice(["运输中", "派送中", "已签收", "异常件"])
            )
            delivered_str = (
                (shipped_dt + timedelta(days=rng.randint(1, 5))).isoformat()
                if status == "已签收"
                else ""
            )
            row = {
                "order_id": oid,
                "carrier": str(suggestion.get("carrier") or rng.choice(carriers)),
                "tracking_no": _unique_tracking("LYC" if medical else "SF", rng, used_tracking),
                "status": status,
                "shipped_at": shipped_dt.isoformat(),
                "delivered_at": delivered_str,
                "current_location": str(
                    suggestion.get("current_location")
                    or rng.choice(["上海转运中心", "苏州分拨中心", "深圳宝安网点", "北京顺义 hub"])
                ),
            }

        elif entity == "after_sales":
            oid = rng.choice(order_ids)
            order = order_map[oid]
            ordered_dt = date.fromisoformat(str(order.get("ordered_at") or base_date.isoformat())[:10])
            created_dt = ordered_dt + timedelta(days=rng.randint(2, 12))
            type_opts = DATA_TYPES["after_sales"]["fields"]["type"]["options"]
            status_opts = DATA_TYPES["after_sales"]["fields"]["status"]["options"]
            row = {
                "order_id": oid,
                "customer_id": order.get("customer_id"),
                "type": suggestion.get("type")
                if suggestion.get("type") in type_opts
                else ("维修" if medical else rng.choice(["退货退款", "仅退款", "换货"])),
                "reason": str(
                    suggestion.get("reason")
                    or ("传感器读数漂移需返厂校准" if medical else "外包装运输破损申请换货")
                ),
                "refund_amount": round(float(order.get("amount") or 0.0) * rng.choice([0.5, 1.0]), 2),
                "status": suggestion.get("status")
                if suggestion.get("status") in status_opts
                else rng.choice(["待审核", "处理中", "已退款", "已完成"]),
                "created_at": created_dt.isoformat(),
            }

        elif entity == "promotions":
            start_dt = base_date + timedelta(days=rng.randint(0, 15))
            end_dt = start_dt + timedelta(days=rng.randint(14, 45))
            dtype_opts = DATA_TYPES["promotions"]["fields"]["discount_type"]["options"]
            status_opts = DATA_TYPES["promotions"]["fields"]["status"]["options"]
            row = {
                "name": str(
                    suggestion.get("name")
                    or (
                        f"凌云年度医院集中采购专享季 #{idx + 1}"
                        if medical
                        else f"星海年末会员焕新大促 #{idx + 1}"
                    )
                ),
                "product_id": rng.choice(product_ids) if product_ids and idx % 2 == 0 else None,
                "discount_type": suggestion.get("discount_type")
                if suggestion.get("discount_type") in dtype_opts
                else rng.choice(["折扣", "满减", "直降"]),
                "discount_value": float(suggestion.get("discount_value") or rng.choice([0.85, 0.9, 100.0, 200.0])),
                "start_date": start_dt.isoformat(),
                "end_date": end_dt.isoformat(),
                "status": suggestion.get("status")
                if suggestion.get("status") in status_opts
                else rng.choice(["进行中", "未开始", "已结束"]),
                "rules": str(suggestion.get("rules") or "不可与内部特批价叠加使用"),
            }

        elif entity == "reviews":
            if order_ids:
                oid = rng.choice(order_ids)
                order = order_map[oid]
                pid = order["product_id"]
                cid = order["customer_id"]
                ordered_dt = date.fromisoformat(str(order.get("ordered_at") or base_date.isoformat())[:10])
                created_dt = ordered_dt + timedelta(days=rng.randint(3, 15))
            else:
                oid = None
                pid = rng.choice(product_ids)
                cid = rng.choice(customer_ids) if customer_ids else None
                created_dt = base_date + timedelta(days=rng.randint(5, 30))

            rating = int(suggestion.get("rating") or rng.choice([5, 5, 4, 4, 2, 1]))
            rating = max(1, min(5, rating))
            good_pool = _MED_REVIEW_GOOD if medical else _ECOM_REVIEW_GOOD
            bad_pool = _MED_REVIEW_BAD if medical else _ECOM_REVIEW_BAD
            row = {
                "order_id": oid,
                "product_id": pid,
                "customer_id": cid,
                "rating": rating,
                "content": str(
                    suggestion.get("content")
                    or (rng.choice(good_pool) if rating >= 4 else rng.choice(bad_pool))
                ),
                "created_at": created_dt.isoformat(),
            }

        elif entity == "service_tickets":
            oid = rng.choice(order_ids) if order_ids else None
            cat_opts = DATA_TYPES["service_tickets"]["fields"]["category"]["options"]
            pri_opts = DATA_TYPES["service_tickets"]["fields"]["priority"]["options"]
            st_opts = DATA_TYPES["service_tickets"]["fields"]["status"]["options"]
            cat = (
                suggestion.get("category")
                if suggestion.get("category") in cat_opts
                else rng.choice(cat_opts)
            )
            row = {
                "title": str(
                    suggestion.get("title")
                    or (f"[{cat}] {'冷链器械' if medical else '订单'}{oid or idx + 1}异常跟进")
                ),
                "category": cat,
                "order_id": oid,
                "priority": suggestion.get("priority")
                if suggestion.get("priority") in pri_opts
                else rng.choice(["中", "高", "紧急"]),
                "status": suggestion.get("status")
                if suggestion.get("status") in st_opts
                else rng.choice(["待审批", "待处理", "处理中"]),
                "assignee": str(suggestion.get("assignee") or ("临床支持组" if medical else "售后专员组")),
                "description": str(
                    suggestion.get("description")
                    or "客户反馈交付时效异常，请核实运单并反馈处理方案。"
                ),
                "amount": round(float(order_map[oid]["amount"]), 2) if oid and oid in order_map else 0.0,
            }

        rows.append(row)

    return {
        "entity": entity,
        "tenant_id": tenant_id,
        "count": len(rows),
        "source": "llm+code" if used_llm else "template+code",
        "rows": rows,
        "warnings": warnings,
    }


def commit_preview(
    service: BusinessDataService,
    tenant_id: str,
    entity: str,
    rows: Sequence[dict[str, Any]],
    actor: str = "system",
    batch_id: str | None = None,
    *,
    role: str = "tenant_admin",
    department_codes: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Validate all preview rows atomically and commit them under one ``batch_id``."""
    if entity not in DATA_TYPES:
        raise DataError(f"未知业务实体: {entity}", {"entity": f"不支持的实体: {entity}"})
    if not rows:
        raise DataError("待提交数据为空", {"rows": "至少需要一条记录"})

    # Phase 1: Validate every row and intra-batch uniqueness BEFORE any write.
    schema = DATA_TYPES[entity]
    unique_cols = list(schema.get("unique") or [])
    seen_unique: set[tuple[Any, ...]] = set()
    validated_payloads: list[dict[str, Any]] = []

    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise DataError(f"第 {idx + 1} 行格式无效", {f"row[{idx}]": "必须为对象"})
        # Strip derived fields from input so service recomputes authoritatively
        clean_input = {
            k: v
            for k, v in row.items()
            if k not in {"id", "tenant_id", "entity"} and not k.startswith("_")
        }
        try:
            cleaned = service._coerce_and_validate(tenant_id, entity, clean_input)
        except DataError as exc:
            prefixed = {f"row[{idx}].{k}": v for k, v in exc.errors.items()}
            raise DataError(f"第 {idx + 1} 行校验失败：{exc}", prefixed) from exc

        if unique_cols:
            key_tuple = tuple(cleaned.get(col) for col in unique_cols)
            if all(v not in (None, "") for v in key_tuple):
                if key_tuple in seen_unique:
                    raise DataError(
                        f"批次内第 {idx + 1} 行唯一性冲突",
                        {f"row[{idx}].{'+'.join(unique_cols)}": "批次内存在重复的唯一键"},
                    )
                seen_unique.add(key_tuple)
        validated_payloads.append(clean_input)

    # Phase 2: Commit all validated rows
    effective_batch = batch_id or f"batch-{uuid4().hex[:10]}"
    created: list[dict[str, Any]] = []
    for payload in validated_payloads:
        rec = service.create_record(
            tenant_id,
            entity,
            payload,
            actor=actor,
            role=role,
            department_codes=department_codes,
            batch_id=effective_batch,
        )
        created.append(rec)

    return {
        "entity": entity,
        "tenant_id": tenant_id,
        "batch_id": effective_batch,
        "committed_count": len(created),
        "records": created,
    }
