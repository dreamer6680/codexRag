#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

ENTITIES = (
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


def _build_xinghai_data() -> dict[str, list[dict[str, Any]]]:
    products = [
        {"sku": "XH-3C-001", "name": "星海Pro无线降噪耳机", "category": "3C数码", "price": 599.0, "cost_price": 260.0, "status": "active"},
        {"sku": "XH-3C-002", "name": "星海智享手表S3", "category": "3C数码", "price": 1299.0, "cost_price": 620.0, "status": "active"},
        {"sku": "XH-3C-003", "name": "20000mAh快充移动电源", "category": "3C数码", "price": 199.0, "cost_price": 82.0, "status": "active"},
        {"sku": "XH-FR-001", "name": "智利车厘子JJJ级2.5kg", "category": "生鲜冷链", "price": 268.0, "cost_price": 145.0, "status": "active"},
        {"sku": "XH-FR-002", "name": "挪威冰鲜三文鱼500g", "category": "生鲜冷链", "price": 158.0, "cost_price": 88.0, "status": "active"},
        {"sku": "XH-FR-003", "name": "澳洲M7和牛西冷牛排", "category": "生鲜冷链", "price": 328.0, "cost_price": 180.0, "status": "active"},
        {"sku": "XH-BT-001", "name": "玻尿酸修护精华液50ml", "category": "个护美妆", "price": 360.0, "cost_price": 110.0, "status": "active"},
        {"sku": "XH-BT-002", "name": "氨基酸洁面慕斯150ml", "category": "个护美妆", "price": 128.0, "cost_price": 38.0, "status": "active"},
        {"sku": "XH-HM-001", "name": "智能空气净化器AirMax", "category": "家居大家电", "price": 1899.0, "cost_price": 980.0, "status": "active"},
        {"sku": "XH-HM-002", "name": "无叶冷暖塔扇", "category": "家居大家电", "price": 899.0, "cost_price": 430.0, "status": "active"},
        {"sku": "PKG-3C-010", "name": "耳机+充电宝旅行套装", "category": "3C数码", "price": 749.0, "cost_price": 330.0, "status": "active"},
        {"sku": "CB-BT-009", "name": "跨境保税防晒喷雾套装", "category": "个护美妆", "price": 249.0, "cost_price": 120.0, "status": "active"},
    ]

    customers = [
        {"customer_id": "CUST-XH-001", "name": "陈晓明", "tier": "VIP", "phone": "13812345678", "city": "上海", "annual_spend": 32800.0},
        {"customer_id": "CUST-XH-002", "name": "林婉清", "tier": "VIP", "phone": "13922334455", "city": "北京", "annual_spend": 27500.0},
        {"customer_id": "CUST-XH-003", "name": "周子航", "tier": "金卡", "phone": "13766778899", "city": "广州", "annual_spend": 11200.0},
        {"customer_id": "CUST-XH-004", "name": "王静怡", "tier": "金卡", "phone": "13655443322", "city": "杭州", "annual_spend": 9100.0},
        {"customer_id": "CUST-XH-005", "name": "赵建国", "tier": "银卡", "phone": "13511223344", "city": "南京", "annual_spend": 3600.0},
        {"customer_id": "CUST-XH-006", "name": "孙思思", "tier": "银卡", "phone": "13499887766", "city": "深圳", "annual_spend": 2450.0},
        {"customer_id": "CUST-XH-007", "name": "刘洋", "tier": "普通", "phone": "13344556677", "city": "成都", "annual_spend": 820.0},
        {"customer_id": "CUST-XH-008", "name": "郑雅文", "tier": "VIP", "phone": "13888776655", "city": "上海", "annual_spend": 41200.0},
        {"customer_id": "CUST-XH-009", "name": "黄志强", "tier": "普通", "phone": "13122334466", "city": "武汉", "annual_spend": 560.0},
        {"customer_id": "CUST-XH-010", "name": "吴梦瑶", "tier": "金卡", "phone": "13233445577", "city": "苏州", "annual_spend": 8450.0},
    ]

    # Order A1024 intentionally collides with tenant_lingyun's A1024 (blood oximeter ¥18,000)
    orders = [
        {"order_id": "A1024", "customer_id": "CUST-XH-001", "sku": "XH-3C-001", "product_name": "星海Pro无线降噪耳机", "qty": 1, "amount": 599.0, "status": "delivered", "warehouse": "SH-01", "order_date": "2026-12-20"},
        {"order_id": "XH-ORD-1002", "customer_id": "CUST-XH-002", "sku": "XH-FR-001", "product_name": "智利车厘子JJJ级2.5kg", "qty": 2, "amount": 536.0, "status": "delivered", "warehouse": "BJ-01", "order_date": "2026-12-21"},
        {"order_id": "XH-ORD-1003", "customer_id": "CUST-XH-003", "sku": "XH-3C-002", "product_name": "星海智享手表S3", "qty": 1, "amount": 1299.0, "status": "shipped", "warehouse": "GZ-01", "order_date": "2026-12-22"},
        {"order_id": "XH-ORD-1004", "customer_id": "CUST-XH-004", "sku": "XH-BT-001", "product_name": "玻尿酸修护精华液50ml", "qty": 2, "amount": 640.0, "status": "delivered", "warehouse": "SH-01", "order_date": "2026-12-22"},
        {"order_id": "XH-ORD-1005", "customer_id": "CUST-XH-005", "sku": "XH-HM-001", "product_name": "智能空气净化器AirMax", "qty": 1, "amount": 1899.0, "status": "delivered", "warehouse": "SH-01", "order_date": "2026-12-23"},
        {"order_id": "XH-ORD-1006", "customer_id": "CUST-XH-006", "sku": "XH-FR-002", "product_name": "挪威冰鲜三文鱼500g", "qty": 2, "amount": 316.0, "status": "delivered", "warehouse": "GZ-01", "order_date": "2026-12-23"},
        {"order_id": "XH-ORD-1007", "customer_id": "CUST-XH-007", "sku": "XH-3C-003", "product_name": "20000mAh快充移动电源", "qty": 1, "amount": 199.0, "status": "delivered", "warehouse": "GZ-01", "order_date": "2026-12-24"},
        {"order_id": "XH-ORD-1008", "customer_id": "CUST-XH-008", "sku": "XH-FR-003", "product_name": "澳洲M7和牛西冷牛排", "qty": 3, "amount": 904.0, "status": "delivered", "warehouse": "SH-01", "order_date": "2026-12-24"},
        {"order_id": "XH-ORD-1009", "customer_id": "CUST-XH-009", "sku": "XH-BT-002", "product_name": "氨基酸洁面慕斯150ml", "qty": 2, "amount": 256.0, "status": "pending", "warehouse": "SH-01", "order_date": "2026-12-25"},
        {"order_id": "XH-ORD-1010", "customer_id": "CUST-XH-010", "sku": "PKG-3C-010", "product_name": "耳机+充电宝旅行套装", "qty": 1, "amount": 749.0, "status": "delivered", "warehouse": "SH-01", "order_date": "2026-12-25"},
        {"order_id": "XH-ORD-1011", "customer_id": "CUST-XH-001", "sku": "XH-HM-002", "product_name": "无叶冷暖塔扇", "qty": 1, "amount": 899.0, "status": "shipped", "warehouse": "SH-01", "order_date": "2026-12-26"},
        {"order_id": "XH-ORD-1012", "customer_id": "CUST-XH-008", "sku": "XH-HM-001", "product_name": "智能空气净化器AirMax", "qty": 30, "amount": 56970.0, "status": "delivered", "warehouse": "SH-01", "order_date": "2026-12-26"},
    ]

    # Includes 6 low-stock rows (3 red < 50% safety_stock, 3 yellow 50%-100% safety_stock)
    inventory = [
        {"warehouse": "SH-01", "sku": "XH-3C-001", "available_qty": 18, "safety_stock": 50, "alert_level": "red"},
        {"warehouse": "BJ-01", "sku": "XH-FR-001", "available_qty": 12, "safety_stock": 40, "alert_level": "red"},
        {"warehouse": "GZ-01", "sku": "XH-FR-002", "available_qty": 9, "safety_stock": 30, "alert_level": "red"},
        {"warehouse": "SH-01", "sku": "XH-3C-002", "available_qty": 28, "safety_stock": 40, "alert_level": "yellow"},
        {"warehouse": "BJ-01", "sku": "XH-HM-001", "available_qty": 16, "safety_stock": 20, "alert_level": "yellow"},
        {"warehouse": "GZ-01", "sku": "XH-BT-001", "available_qty": 35, "safety_stock": 50, "alert_level": "yellow"},
        {"warehouse": "SH-01", "sku": "XH-3C-003", "available_qty": 210, "safety_stock": 60, "alert_level": "normal"},
        {"warehouse": "SH-01", "sku": "XH-FR-003", "available_qty": 95, "safety_stock": 40, "alert_level": "normal"},
        {"warehouse": "BJ-01", "sku": "XH-3C-001", "available_qty": 140, "safety_stock": 50, "alert_level": "normal"},
        {"warehouse": "GZ-01", "sku": "XH-3C-001", "available_qty": 120, "safety_stock": 50, "alert_level": "normal"},
        {"warehouse": "SH-01", "sku": "XH-BT-002", "available_qty": 180, "safety_stock": 50, "alert_level": "normal"},
        {"warehouse": "SH-01", "sku": "XH-HM-002", "available_qty": 65, "safety_stock": 30, "alert_level": "normal"},
        {"warehouse": "GZ-01", "sku": "PKG-3C-010", "available_qty": 88, "safety_stock": 30, "alert_level": "normal"},
        {"warehouse": "SH-01", "sku": "CB-BT-009", "available_qty": 75, "safety_stock": 25, "alert_level": "normal"},
    ]

    shipments = [
        {"shipment_id": "SHP-XH-001", "order_id": "A1024", "carrier": "JD-STD", "status": "delivered", "warehouse": "SH-01", "delivered_at": "2026-12-21T14:20:00Z"},
        {"shipment_id": "SHP-XH-002", "order_id": "XH-ORD-1002", "carrier": "SF-COLD", "status": "delivered", "warehouse": "BJ-01", "delivered_at": "2026-12-22T10:05:00Z"},
        {"shipment_id": "SHP-XH-003", "order_id": "XH-ORD-1003", "carrier": "SF-COLD", "status": "in_transit", "warehouse": "GZ-01", "delivered_at": None},
        {"shipment_id": "SHP-XH-004", "order_id": "XH-ORD-1004", "carrier": "JD-STD", "status": "delivered", "warehouse": "SH-01", "delivered_at": "2026-12-23T16:10:00Z"},
        {"shipment_id": "SHP-XH-005", "order_id": "XH-ORD-1005", "carrier": "JD-STD", "status": "delivered", "warehouse": "SH-01", "delivered_at": "2026-12-24T11:30:00Z"},
        {"shipment_id": "SHP-XH-006", "order_id": "XH-ORD-1006", "carrier": "SF-COLD", "status": "delivered", "warehouse": "GZ-01", "delivered_at": "2026-12-24T09:15:00Z"},
        {"shipment_id": "SHP-XH-007", "order_id": "XH-ORD-1007", "carrier": "JD-STD", "status": "delivered", "warehouse": "GZ-01", "delivered_at": "2026-12-25T15:00:00Z"},
        {"shipment_id": "SHP-XH-008", "order_id": "XH-ORD-1008", "carrier": "SF-COLD", "status": "delivered", "warehouse": "SH-01", "delivered_at": "2026-12-25T08:40:00Z"},
        {"shipment_id": "SHP-XH-009", "order_id": "XH-ORD-1010", "carrier": "JD-STD", "status": "delivered", "warehouse": "SH-01", "delivered_at": "2026-12-26T13:50:00Z"},
        {"shipment_id": "SHP-XH-010", "order_id": "XH-ORD-1011", "carrier": "JD-STD", "status": "in_transit", "warehouse": "SH-01", "delivered_at": None},
    ]

    after_sales = [
        {"case_id": "AS-XH-001", "order_id": "A1024", "customer_id": "CUST-XH-001", "reason": "7天无理由退货", "refund_amount": 599.0, "status": "approved_fast_refund"},
        {"case_id": "AS-XH-002", "order_id": "XH-ORD-1002", "customer_id": "CUST-XH-002", "reason": "冷链冰袋融化超8度", "refund_amount": 321.6, "status": "processing"},
        {"case_id": "AS-XH-003", "order_id": "XH-ORD-1004", "customer_id": "CUST-XH-004", "reason": "部分退货满减扣回", "refund_amount": 280.0, "status": "completed"},
        {"case_id": "AS-XH-004", "order_id": "XH-ORD-1006", "customer_id": "CUST-XH-006", "reason": "三文鱼包装鼓袋变质", "refund_amount": 316.0, "status": "completed"},
        {"case_id": "AS-XH-005", "order_id": "XH-ORD-1007", "customer_id": "CUST-XH-007", "reason": "移动电源轻微发热", "refund_amount": 199.0, "status": "pending_review"},
        {"case_id": "AS-XH-006", "order_id": "XH-ORD-1012", "customer_id": "CUST-XH-008", "reason": "B2B大额整单退款", "refund_amount": 56970.0, "status": "pending_cfo_approval"},
        {"case_id": "AS-XH-007", "order_id": "XH-ORD-1008", "customer_id": "CUST-XH-008", "reason": "VIP冷链延迟赔付", "refund_amount": 120.0, "status": "completed"},
        {"case_id": "AS-XH-008", "order_id": "XH-ORD-1010", "customer_id": "CUST-XH-010", "reason": "套装单件耳机故障换新", "refund_amount": 0.0, "status": "exchanging"},
    ]

    promotions = [
        {"promo_id": "PROMO-XH-001", "name": "年末满500减80", "rule": "满500减80", "stackable_with_coupon": True, "status": "active"},
        {"promo_id": "PROMO-XH-002", "name": "日常满300减40", "rule": "满300减40", "stackable_with_coupon": True, "status": "active"},
        {"promo_id": "PROMO-XH-003", "name": "3C数码品类券", "rule": "满500减30", "stackable_with_coupon": False, "status": "active"},
        {"promo_id": "PROMO-XH-004", "name": "VIP会员日双倍积分", "rule": "每月18日双倍积分", "stackable_with_coupon": True, "status": "active"},
        {"promo_id": "PROMO-XH-005", "name": "新人首单满100减25", "rule": "满100减25", "stackable_with_coupon": False, "status": "active"},
        {"promo_id": "PROMO-XH-006", "name": "限时秒杀FLASH-SALE", "rule": "一口价不价保", "stackable_with_coupon": False, "status": "active"},
    ]

    reviews = [
        {"review_id": "REV-XH-001", "order_id": "A1024", "sku": "XH-3C-001", "rating": 5, "comment": "降噪效果很好，物流很快"},
        {"review_id": "REV-XH-002", "order_id": "XH-ORD-1002", "sku": "XH-FR-001", "rating": 2, "comment": "收到时冰袋全化了，部分车厘子发软"},
        {"review_id": "REV-XH-003", "order_id": "XH-ORD-1004", "sku": "XH-BT-001", "rating": 4, "comment": "保湿不错，退了一瓶扣回了满减"},
        {"review_id": "REV-XH-004", "order_id": "XH-ORD-1005", "sku": "XH-HM-001", "rating": 5, "comment": "静音模式很舒服"},
        {"review_id": "REV-XH-005", "order_id": "XH-ORD-1006", "sku": "XH-FR-002", "rating": 1, "comment": "包装鼓袋有异味，要求全额退款"},
        {"review_id": "REV-XH-006", "order_id": "XH-ORD-1008", "sku": "XH-FR-003", "rating": 5, "comment": "和牛品质稳定，顺丰冷链给力"},
        {"review_id": "REV-XH-007", "order_id": "XH-ORD-1010", "sku": "PKG-3C-010", "rating": 4, "comment": "性价比高，充电宝很轻便"},
        {"review_id": "REV-XH-008", "order_id": "XH-ORD-1007", "sku": "XH-3C-003", "rating": 2, "comment": "充电时发热明显"},
    ]

    service_tickets = [
        {"ticket_id": "TK-XH-001", "order_id": "XH-ORD-1002", "priority": "P0", "department": "dept_cs", "status": "open", "summary": "VIP冷链车厘子化冻赔付申请"},
        {"ticket_id": "TK-XH-002", "order_id": "XH-ORD-1012", "priority": "P0", "department": "dept_finance", "status": "pending_approval", "summary": "大额56970元退款待财务总监审批"},
        {"ticket_id": "TK-XH-003", "order_id": "A1024", "priority": "P2", "department": "dept_cs", "status": "closed", "summary": "VIP极速退款免运费核销"},
        {"ticket_id": "TK-XH-004", "order_id": "XH-ORD-1006", "priority": "P1", "department": "dept_cs", "status": "closed", "summary": "三文鱼变质免退货全额退款"},
        {"ticket_id": "TK-XH-005", "order_id": "XH-ORD-1007", "priority": "P1", "department": "dept_cs", "status": "open", "summary": "充电宝发热安全核验"},
        {"ticket_id": "TK-XH-006", "order_id": "XH-ORD-1003", "priority": "P2", "department": "dept_supply", "status": "open", "summary": "华南仓低库存调拨跟进"},
        {"ticket_id": "TK-XH-007", "order_id": "XH-ORD-1008", "priority": "P0", "department": "dept_cs", "status": "closed", "summary": "VIP客诉300元补偿券复核"},
        {"ticket_id": "TK-XH-008", "order_id": "XH-ORD-1010", "priority": "P2", "department": "dept_cs", "status": "open", "summary": "组合套装单件换新锁库"},
    ]

    return {
        "products": products,
        "customers": customers,
        "orders": orders,
        "inventory": inventory,
        "shipments": shipments,
        "after_sales": after_sales,
        "promotions": promotions,
        "reviews": reviews,
        "service_tickets": service_tickets,
    }


def _build_lingyun_data() -> dict[str, list[dict[str, Any]]]:
    return {
        "products": [
            {"sku": "LY-OX-A1024", "name": "凌云医用血氧仪主机A1024", "category": "二类医疗器械", "price": 18000.0, "cost_price": 7200.0, "status": "active"},
            {"sku": "LY-CON-301", "name": "三类一次性无菌血氧探头", "category": "三类医疗耗材", "price": 120.0, "cost_price": 35.0, "status": "active"},
            {"sku": "LY-IVD-205", "name": "体外诊断冷链检测试剂盒", "category": "体外诊断试剂", "price": 680.0, "cost_price": 240.0, "status": "active"},
        ],
        "customers": [
            {"customer_id": "CUST-LY-001", "name": "仁济示范医院设备科", "tier": "三甲医院", "phone": "13900001111", "city": "上海", "annual_spend": 480000.0},
            {"customer_id": "CUST-LY-002", "name": "华西医疗中心采购部", "tier": "三甲医院", "phone": "13900002222", "city": "成都", "annual_spend": 360000.0},
        ],
        # Adversarial same-ID order A1024 (blood oximeter ¥18,000)
        "orders": [
            {"order_id": "A1024", "customer_id": "CUST-LY-001", "sku": "LY-OX-A1024", "product_name": "凌云医用血氧仪主机A1024", "qty": 1, "amount": 18000.0, "status": "delivered", "warehouse": "LY-SH-01", "order_date": "2026-12-19"},
            {"order_id": "LY-ORD-2002", "customer_id": "CUST-LY-002", "sku": "LY-CON-301", "product_name": "三类一次性无菌血氧探头", "qty": 50, "amount": 6000.0, "status": "delivered", "warehouse": "LY-CD-01", "order_date": "2026-12-22"},
        ],
        "inventory": [
            {"warehouse": "LY-SH-01", "sku": "LY-OX-A1024", "available_qty": 14, "safety_stock": 10, "alert_level": "normal"},
            {"warehouse": "LY-SH-01", "sku": "LY-CON-301", "available_qty": 400, "safety_stock": 150, "alert_level": "normal"},
            {"warehouse": "LY-CD-01", "sku": "LY-IVD-205", "available_qty": 18, "safety_stock": 50, "alert_level": "red"},
        ],
        "shipments": [
            {"shipment_id": "SHP-LY-001", "order_id": "A1024", "carrier": "SF-MED", "status": "delivered", "warehouse": "LY-SH-01", "delivered_at": "2026-12-20T09:00:00Z"},
        ],
        "after_sales": [
            {"case_id": "AS-LY-001", "order_id": "A1024", "customer_id": "CUST-LY-001", "reason": "血氧仪A1024年度校准", "refund_amount": 0.0, "status": "scheduled"},
        ],
        "promotions": [
            {"promo_id": "PROMO-LY-001", "name": "医院年度耗材协议价", "rule": "满10万享9折", "stackable_with_coupon": False, "status": "active"},
        ],
        "reviews": [
            {"review_id": "REV-LY-001", "order_id": "A1024", "sku": "LY-OX-A1024", "rating": 5, "comment": "血氧监测稳定，校准服务及时"},
        ],
        "service_tickets": [
            {"ticket_id": "TK-LY-001", "order_id": "A1024", "priority": "P1", "department": "dept_qa", "status": "open", "summary": "血氧仪主机A1024临床备用机调度"},
        ],
    }


def build_sandbox_seed_data() -> dict[str, Any]:
    """Return deterministic, structured dual-tenant business rows across all 9 entities."""
    return {
        "tenants": [
            {
                "slug": "tenant_xinghai",
                "name": "星海商贸",
                "departments": ["dept_cs", "dept_supply", "dept_finance", "dept_ops"],
            },
            {
                "slug": "tenant_lingyun",
                "name": "凌云医疗科技",
                "departments": ["dept_qa", "dept_cs", "dept_regulatory"],
            },
        ],
        "data": {
            "tenant_xinghai": _build_xinghai_data(),
            "tenant_lingyun": _build_lingyun_data(),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed dual-tenant sandbox dataset.")
    parser.add_argument("--mode", choices=["memory", "postgres"], default="memory")
    parser.add_argument("--dry-run", action="store_true", help="Print seed summary without writing.")
    args = parser.parse_args(argv)

    seed = build_sandbox_seed_data()
    summary = {}
    for slug, entities in seed["data"].items():
        summary[slug] = {
            "total_rows": sum(len(rows) for rows in entities.values()),
            "entities": {k: len(v) for k, v in entities.items()},
        }

    if args.dry_run or args.mode == "memory":
        print(json.dumps({"mode": args.mode, "dry_run": args.dry_run, "summary": summary}, ensure_ascii=False, indent=2))
        return 0

    print("Postgres seeding requires an active DATABASE_URL and migrated schema.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
