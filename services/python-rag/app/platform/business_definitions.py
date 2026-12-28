"""Declarative business entity schemas and role/department permission definitions.

Defines the 9 standard enterprise business entities shared across:
- Schema-driven BusinessDataService (CRUD, validation, FK, unique, masking)
- Structured DataQueryTool (whitelist validation, LLM prompt schemas)
- Hybrid synthetic sample data generator
- Frontend data console schema rendering
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from typing import Any

ALL_ACTIONS: frozenset[str] = frozenset({"read", "create", "update", "delete"})
RW_ACTIONS: frozenset[str] = frozenset({"read", "create", "update"})
READ_ONLY: frozenset[str] = frozenset({"read"})

BUSINESS_ENTITIES: tuple[str, ...] = (
    "products",
    "customers",
    "orders",
    "inventory",
    "shipments",
    "after_sales",
    "promotions",
    "reviews",
    "service_tickets",
)


DATA_TYPES: dict[str, dict[str, Any]] = {
    "products": {
        "entity": "products",
        "label": "商品与产品",
        "description": "租户商品、医疗耗材或器械目录主数据，包含编码、品类、单价与上下架状态。",
        "id_prefix": "P",
        "unique": ["sku"],
        "fields": {
            "sku": {
                "label": "SKU编码",
                "type": "string",
                "required": True,
                "description": "租户内唯一商品编码，例如 XH-1001 或 LY-MD-01",
            },
            "name": {
                "label": "商品名称",
                "type": "string",
                "required": True,
                "description": "商品或医疗器械全称",
            },
            "category": {
                "label": "品类",
                "type": "string",
                "required": True,
                "description": "商品分类，例如 家居电器、监护设备、一次性耗材",
            },
            "price": {
                "label": "单价(元)",
                "type": "float",
                "required": True,
                "min": 0.0,
                "description": "标准销售单价（人民币元）",
            },
            "unit": {
                "label": "计量单位",
                "type": "string",
                "required": False,
                "default": "件",
                "description": "件、台、盒、套等",
            },
            "status": {
                "label": "状态",
                "type": "enum",
                "required": False,
                "default": "在售",
                "options": ["在售", "预售", "缺货", "已下架"],
                "description": "商品销售状态",
            },
            "description": {
                "label": "规格说明",
                "type": "string",
                "required": False,
                "default": "",
                "description": "核心规格、适用场景或质保信息",
            },
        },
    },
    "customers": {
        "entity": "customers",
        "label": "客户档案",
        "description": "租户客户与机构联系人主数据；手机号与邮箱属于敏感字段，默认脱敏展示。",
        "id_prefix": "C",
        "unique": ["phone"],
        "fields": {
            "name": {
                "label": "客户名称",
                "type": "string",
                "required": True,
                "description": "客户姓名或医院/企业客户名称",
            },
            "phone": {
                "label": "联系电话",
                "type": "string",
                "required": True,
                "sensitive": True,
                "description": "客户手机号（敏感字段，对话与低权限读取强制脱敏）",
            },
            "level": {
                "label": "客户等级",
                "type": "enum",
                "required": False,
                "default": "普通",
                "options": ["普通", "银卡", "金卡", "VIP", "企业客户"],
                "description": "会员或大客户分级",
            },
            "region": {
                "label": "所在地区",
                "type": "string",
                "required": False,
                "default": "",
                "description": "省市区域，例如 华东-上海",
            },
            "email": {
                "label": "联系邮箱",
                "type": "string",
                "required": False,
                "default": "",
                "sensitive": True,
                "description": "客户联系邮箱（敏感字段）",
            },
            "notes": {
                "label": "备注",
                "type": "string",
                "required": False,
                "default": "",
                "description": "客户偏好或合作说明",
            },
        },
    },
    "orders": {
        "entity": "orders",
        "label": "销售订单",
        "description": "客户采购/销售订单记录；订单金额由商品单价与数量自动派生计算。",
        "id_prefix": "A",
        "unique": [],
        "fields": {
            "customer_id": {
                "label": "客户编号",
                "type": "string",
                "required": True,
                "ref": "customers",
                "description": "关联的客户 ID（同租户）",
            },
            "product_id": {
                "label": "商品编号",
                "type": "string",
                "required": True,
                "ref": "products",
                "description": "关联的商品 ID（同租户）",
            },
            "quantity": {
                "label": "数量",
                "type": "int",
                "required": True,
                "min": 1,
                "description": "订购数量",
            },
            "amount": {
                "label": "订单金额(元)",
                "type": "float",
                "required": False,
                "derived": True,
                "min": 0.0,
                "description": "系统自动按 product.price * quantity 派生计算",
            },
            "status": {
                "label": "订单状态",
                "type": "enum",
                "required": False,
                "default": "待发货",
                "options": ["待支付", "待发货", "已发货", "已完成", "售后中", "已取消"],
                "description": "当前履约状态",
            },
            "ordered_at": {
                "label": "下单日期",
                "type": "date",
                "required": True,
                "description": "下单日期（YYYY-MM-DD）",
            },
            "channel": {
                "label": "下单渠道",
                "type": "string",
                "required": False,
                "default": "线上商城",
                "description": "线上商城、企业直采、经销商等",
            },
            "note": {
                "label": "订单备注",
                "type": "string",
                "required": False,
                "default": "",
                "description": "交付要求或备注",
            },
        },
    },
    "inventory": {
        "entity": "inventory",
        "label": "仓储库存",
        "description": "分仓库存明细与安全库存阈值，同一商品在同一仓库仅有一条有效库存记录。",
        "id_prefix": "I",
        "unique": ["product_id", "warehouse"],
        "fields": {
            "product_id": {
                "label": "商品编号",
                "type": "string",
                "required": True,
                "ref": "products",
                "description": "关联商品 ID",
            },
            "warehouse": {
                "label": "仓库名称",
                "type": "string",
                "required": True,
                "description": "例如 华东中心仓、华南保税仓、苏州冷链仓",
            },
            "quantity": {
                "label": "当前库存",
                "type": "int",
                "required": True,
                "min": 0,
                "description": "可用现货数量",
            },
            "safety_stock": {
                "label": "安全库存",
                "type": "int",
                "required": True,
                "min": 0,
                "default": 20,
                "description": "预警阈值；当 quantity < safety_stock 时触发低库存预警",
            },
            "updated_at": {
                "label": "盘点日期",
                "type": "date",
                "required": False,
                "default": "",
                "description": "最近一次库存盘点日期（YYYY-MM-DD）",
            },
        },
    },
    "shipments": {
        "entity": "shipments",
        "label": "物流运单",
        "description": "订单发货与物流轨迹记录，运单号在租户内唯一。",
        "id_prefix": "S",
        "unique": ["tracking_no"],
        "fields": {
            "order_id": {
                "label": "订单编号",
                "type": "string",
                "required": True,
                "ref": "orders",
                "description": "关联订单 ID",
            },
            "carrier": {
                "label": "承运商",
                "type": "string",
                "required": True,
                "description": "顺丰速运、京东物流、医药冷链专线等",
            },
            "tracking_no": {
                "label": "运单号",
                "type": "string",
                "required": True,
                "description": "租户内唯一物流单号",
            },
            "status": {
                "label": "物流状态",
                "type": "enum",
                "required": False,
                "default": "运输中",
                "options": ["已揽收", "运输中", "派送中", "已签收", "异常件"],
                "description": "当前物流节点状态",
            },
            "shipped_at": {
                "label": "发货日期",
                "type": "date",
                "required": True,
                "description": "发货日期（YYYY-MM-DD）",
            },
            "delivered_at": {
                "label": "签收日期",
                "type": "date",
                "required": False,
                "default": "",
                "description": "实际签收日期（YYYY-MM-DD，未签收为空）",
            },
            "current_location": {
                "label": "当前位置",
                "type": "string",
                "required": False,
                "default": "",
                "description": "最近扫描网点或城市",
            },
        },
    },
    "after_sales": {
        "entity": "after_sales",
        "label": "售后单",
        "description": "退货、退款、换货与器械维修售后申请记录。",
        "id_prefix": "R",
        "unique": [],
        "fields": {
            "order_id": {
                "label": "订单编号",
                "type": "string",
                "required": True,
                "ref": "orders",
                "description": "关联订单 ID",
            },
            "customer_id": {
                "label": "客户编号",
                "type": "string",
                "required": False,
                "ref": "customers",
                "description": "关联客户 ID（可选）",
            },
            "type": {
                "label": "售后类型",
                "type": "enum",
                "required": False,
                "default": "退货退款",
                "options": ["退货退款", "仅退款", "换货", "维修", "补偿"],
                "description": "售后处理方式",
            },
            "reason": {
                "label": "申请原因",
                "type": "string",
                "required": True,
                "description": "质量问题、包装破损、错发漏发、校准需求等",
            },
            "refund_amount": {
                "label": "退款金额(元)",
                "type": "float",
                "required": False,
                "default": 0.0,
                "min": 0.0,
                "description": "涉及退款或补偿金额",
            },
            "status": {
                "label": "处理状态",
                "type": "enum",
                "required": False,
                "default": "待审核",
                "options": ["待审核", "处理中", "已退款", "已完成", "已驳回"],
                "description": "售后审批与执行状态",
            },
            "created_at": {
                "label": "申请日期",
                "type": "date",
                "required": False,
                "default": "",
                "description": "售后提交日期（YYYY-MM-DD）",
            },
        },
    },
    "promotions": {
        "entity": "promotions",
        "label": "促销活动",
        "description": "价格优惠、满减及渠道促销政策台账。",
        "id_prefix": "M",
        "unique": [],
        "fields": {
            "name": {
                "label": "活动名称",
                "type": "string",
                "required": True,
                "description": "促销或返利活动名称",
            },
            "product_id": {
                "label": "适用商品",
                "type": "string",
                "required": False,
                "ref": "products",
                "description": "指定商品 ID（为空表示全场或品类通用）",
            },
            "discount_type": {
                "label": "优惠类型",
                "type": "enum",
                "required": False,
                "default": "折扣",
                "options": ["满减", "折扣", "直降", "买赠"],
                "description": "优惠形式",
            },
            "discount_value": {
                "label": "优惠力度",
                "type": "float",
                "required": True,
                "min": 0.0,
                "description": "折扣率（如 0.85）或立减金额",
            },
            "start_date": {
                "label": "开始日期",
                "type": "date",
                "required": True,
                "description": "活动生效日期（YYYY-MM-DD）",
            },
            "end_date": {
                "label": "结束日期",
                "type": "date",
                "required": True,
                "description": "活动截止日期（YYYY-MM-DD）",
            },
            "status": {
                "label": "活动状态",
                "type": "enum",
                "required": False,
                "default": "进行中",
                "options": ["未开始", "进行中", "已结束", "已暂停"],
                "description": "当前活动状态",
            },
            "rules": {
                "label": "活动规则",
                "type": "string",
                "required": False,
                "default": "",
                "description": "适用门槛、叠加限制等说明",
            },
        },
    },
    "reviews": {
        "entity": "reviews",
        "label": "客户评价",
        "description": "商品与交付服务评分及反馈记录。",
        "id_prefix": "V",
        "unique": [],
        "fields": {
            "order_id": {
                "label": "订单编号",
                "type": "string",
                "required": False,
                "ref": "orders",
                "description": "关联订单 ID",
            },
            "product_id": {
                "label": "商品编号",
                "type": "string",
                "required": True,
                "ref": "products",
                "description": "评价商品 ID",
            },
            "customer_id": {
                "label": "客户编号",
                "type": "string",
                "required": False,
                "ref": "customers",
                "description": "评价客户 ID",
            },
            "rating": {
                "label": "评分",
                "type": "int",
                "required": True,
                "min": 1,
                "max": 5,
                "description": "1-5 分整数评分（<=2 为差评，>=4 为好评）",
            },
            "content": {
                "label": "评价内容",
                "type": "string",
                "required": True,
                "description": "客户反馈原文",
            },
            "created_at": {
                "label": "评价日期",
                "type": "date",
                "required": False,
                "default": "",
                "description": "评价提交日期（YYYY-MM-DD）",
            },
        },
    },
    "service_tickets": {
        "entity": "service_tickets",
        "label": "服务工单",
        "description": "跨部门售后退款、物流异常、补货申请及客诉升级协作工单。",
        "id_prefix": "TK",
        "unique": [],
        "fields": {
            "title": {
                "label": "工单标题",
                "type": "string",
                "required": True,
                "description": "工单简述",
            },
            "category": {
                "label": "工单分类",
                "type": "enum",
                "required": True,
                "options": ["售后退款", "物流异常", "库存补货", "客诉升级", "内部协作"],
                "description": "工单业务类别",
            },
            "order_id": {
                "label": "关联订单",
                "type": "string",
                "required": False,
                "ref": "orders",
                "description": "关联订单 ID（可选）",
            },
            "priority": {
                "label": "优先级",
                "type": "enum",
                "required": False,
                "default": "中",
                "options": ["低", "中", "高", "紧急"],
                "description": "工单处理紧急程度",
            },
            "status": {
                "label": "工单状态",
                "type": "enum",
                "required": False,
                "default": "待处理",
                "options": ["待审批", "待处理", "处理中", "已完成", "已关闭"],
                "description": "当前流转状态",
            },
            "assignee": {
                "label": "处理人",
                "type": "string",
                "required": False,
                "default": "",
                "description": "负责人姓名或岗位组",
            },
            "description": {
                "label": "工单详情",
                "type": "string",
                "required": False,
                "default": "",
                "description": "问题背景与期望处理方案",
            },
            "amount": {
                "label": "涉及金额(元)",
                "type": "float",
                "required": False,
                "default": None,
                "min": 0.0,
                "description": "涉及退款、赔偿或补货金额（可选）",
            },
        },
    },
}


def _all_entities_perms(actions: frozenset[str]) -> dict[str, set[str]]:
    return {entity: set(actions) for entity in BUSINESS_ENTITIES}


DEFAULT_ROLE_PERMISSIONS: dict[str, dict[str, set[str]]] = {
    "platform_admin": _all_entities_perms(ALL_ACTIONS),
    "tenant_admin": _all_entities_perms(ALL_ACTIONS),
    "dept_editor": _all_entities_perms(RW_ACTIONS),
    "member": {
        "products": set(READ_ONLY),
        "customers": set(READ_ONLY),
        "orders": set(READ_ONLY),
        "inventory": set(READ_ONLY),
        "shipments": set(READ_ONLY),
        "after_sales": set(READ_ONLY),
        "promotions": set(READ_ONLY),
        "reviews": set(READ_ONLY),
        "service_tickets": {"read", "create"},
    },
    "auditor": _all_entities_perms(READ_ONLY),
    # Department presets (additive for non-auditor roles)
    "dept_cs": {
        "products": set(READ_ONLY),
        "customers": set(RW_ACTIONS),
        "orders": set(RW_ACTIONS),
        "inventory": set(READ_ONLY),
        "shipments": set(RW_ACTIONS),
        "after_sales": set(RW_ACTIONS),
        "promotions": set(READ_ONLY),
        "reviews": set(RW_ACTIONS),
        "service_tickets": set(RW_ACTIONS),
    },
    "dept_supply": {
        "products": set(RW_ACTIONS),
        "inventory": set(RW_ACTIONS),
        "shipments": set(RW_ACTIONS),
        "orders": set(READ_ONLY),
        "after_sales": set(READ_ONLY),
        "promotions": set(READ_ONLY),
        "service_tickets": set(RW_ACTIONS),
    },
    "dept_finance": {
        "products": set(READ_ONLY),
        "customers": set(READ_ONLY),
        "orders": set(RW_ACTIONS),
        "inventory": set(READ_ONLY),
        "shipments": set(READ_ONLY),
        "after_sales": set(RW_ACTIONS),
        "promotions": set(RW_ACTIONS),
        "reviews": set(READ_ONLY),
        "service_tickets": set(RW_ACTIONS),
    },
}


def resolve_entity_permissions(
    role: str,
    department_codes: Sequence[str] | None = None,
) -> dict[str, set[str]]:
    """Resolve effective per-entity permissions for a tenant role and department presets."""
    base = DEFAULT_ROLE_PERMISSIONS.get(role, {})
    resolved: dict[str, set[str]] = {
        entity: set(actions) for entity, actions in base.items()
    }
    if role == "auditor":
        # Auditors remain strictly read-only regardless of department membership.
        return {
            entity: (actions & READ_ONLY)
            for entity, actions in resolved.items()
            if actions & READ_ONLY
        }
    for code in department_codes or ():
        preset = DEFAULT_ROLE_PERMISSIONS.get(code)
        if not preset:
            continue
        for entity, actions in preset.items():
            resolved.setdefault(entity, set()).update(actions)
    return resolved


def has_entity_permission(
    role: str,
    entity: str,
    action: str,
    department_codes: Sequence[str] | None = None,
) -> bool:
    perms = resolve_entity_permissions(role, department_codes)
    return action in perms.get(entity, set())


def readable_entities(
    role: str,
    department_codes: Sequence[str] | None = None,
) -> list[str]:
    perms = resolve_entity_permissions(role, department_codes)
    return [entity for entity in BUSINESS_ENTITIES if "read" in perms.get(entity, set())]


def sensitive_fields_for(entity: str) -> set[str]:
    schema = DATA_TYPES.get(entity)
    if not schema:
        return set()
    return {
        field_name
        for field_name, spec in schema["fields"].items()
        if spec.get("sensitive")
    }


def public_schema(entity: str) -> dict[str, Any]:
    """Return a JSON-serializable schema description for frontend & LLM tool prompts."""
    if entity not in DATA_TYPES:
        raise KeyError(f"Unknown business entity: {entity!r}")
    raw = DATA_TYPES[entity]
    fields_out: list[dict[str, Any]] = []
    for name, spec in raw["fields"].items():
        field_item: dict[str, Any] = {
            "name": name,
            "label": spec.get("label", name),
            "type": spec.get("type", "string"),
            "required": bool(spec.get("required", False)),
            "derived": bool(spec.get("derived", False)),
            "sensitive": bool(spec.get("sensitive", False)),
            "description": spec.get("description", ""),
        }
        if "options" in spec:
            field_item["options"] = list(spec["options"])
        if "ref" in spec:
            field_item["ref"] = spec["ref"]
        if "default" in spec:
            field_item["default"] = deepcopy(spec["default"])
        if "min" in spec:
            field_item["min"] = spec["min"]
        if "max" in spec:
            field_item["max"] = spec["max"]
        fields_out.append(field_item)

    return {
        "entity": raw["entity"],
        "label": raw["label"],
        "description": raw["description"],
        "id_prefix": raw["id_prefix"],
        "unique": list(raw.get("unique", [])),
        "fields": fields_out,
    }


def list_public_schemas(entities: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Return serializable public schemas for all (or selected) business entities."""
    targets = list(BUSINESS_ENTITIES) if entities is None else [e for e in entities if e in DATA_TYPES]
    return [public_schema(entity) for entity in targets]
