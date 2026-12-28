"""Unit tests for the Multi-Tenant Enterprise Agent Platform capabilities."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.platform.agent_profiles import (
    DEFAULT_AGENT_TEMPLATES,
    AgentProfileService,
    CreateAgentProfileRequest,
    UpdateAgentProfileRequest,
)
from app.platform.approvals import (
    ActionApprovalService,
    ApprovalError,
)
from app.platform.business_definitions import (
    BUSINESS_ENTITIES,
    DATA_TYPES,
    DEFAULT_ROLE_PERMISSIONS,
    has_entity_permission,
    list_public_schemas,
    public_schema,
)
from app.platform.business_service import (
    BusinessDataService,
    DataError,
    mask_value,
)
from app.platform.connectors import (
    ConnectorSecurityError,
    CreateConnectorRequest,
    TenantConnectorService,
    UpdateConnectorRequest,
    validate_outbound_url,
)
from app.platform.data_query import DataQueryTool
from app.platform.evidence_pool import (
    EvidencePool,
    format_no_new_notice,
    format_truncation_notice,
)
from app.platform.memory_service import MemoryService
from app.platform.sample_data import commit_preview, generate_preview
from app.tools import tool_spec


# ---------------------------------------------------------------------------
# 1. EvidencePool tests
# ---------------------------------------------------------------------------
def test_evidence_pool_numbering_dedup_and_notices() -> None:
    pool = EvidencePool()

    s1, new1 = pool.add("S", {"chunk": "doc-1"}, dedup_key="doc:1")
    s1_dup, new1_dup = pool.add("S", {"chunk": "doc-1"}, dedup_key="doc:1")
    s2, new2 = pool.add("S", {"chunk": "doc-2"}, dedup_key="doc:2")
    d1, new_d1 = pool.add("D", {"row": "A1001"}, dedup_key="orders:A1001")
    t1, new_t1 = pool.add("T", {"connector": "erp"}, dedup_key="erp:1")
    w1, new_w1 = pool.add("W", {"approval": "ap-1"}, dedup_key="ap:1")

    assert (s1, new1) == ("S1", True)
    assert (s1_dup, new1_dup) == ("S1", False)
    assert (s2, new2) == ("S2", True)
    assert (d1, new_d1) == ("D1", True)
    assert (t1, new_t1) == ("T1", True)
    assert (w1, new_w1) == ("W1", True)
    assert pool.count() == 5
    assert pool.count("S") == 2

    with pytest.raises(ValueError):
        pool.add("X", {"bad": True})

    no_new = format_no_new_notice(["S1", "D1"])
    assert "[S1]" in no_new and "[D1]" in no_new and "请勿重复" in no_new

    trunc = format_truncation_notice(requested=120, returned=50, cap=50, hidden=70)
    assert "120" in trunc and "50" in trunc and "70" in trunc


# ---------------------------------------------------------------------------
# 2. Business definitions & BusinessDataService tests
# ---------------------------------------------------------------------------
def test_business_definitions_cover_all_nine_entities_and_public_schemas() -> None:
    assert len(BUSINESS_ENTITIES) == 9
    assert set(DATA_TYPES.keys()) == set(BUSINESS_ENTITIES)
    assert DATA_TYPES["customers"]["fields"]["phone"]["sensitive"] is True
    assert DATA_TYPES["orders"]["fields"]["amount"]["derived"] is True
    assert DATA_TYPES["inventory"]["unique"] == ["product_id", "warehouse"]
    assert DATA_TYPES["shipments"]["unique"] == ["tracking_no"]
    assert DATA_TYPES["service_tickets"]["id_prefix"] == "TK"
    assert set(DATA_TYPES["service_tickets"]["fields"]["category"]["options"]) == {
        "售后退款",
        "物流异常",
        "库存补货",
        "客诉升级",
        "内部协作",
    }

    schemas = list_public_schemas()
    assert len(schemas) == 9
    ticket_schema = public_schema("service_tickets")
    assert json.dumps(ticket_schema, ensure_ascii=False)
    assert "dept_cs" in DEFAULT_ROLE_PERMISSIONS
    assert "dept_supply" in DEFAULT_ROLE_PERMISSIONS
    assert "dept_finance" in DEFAULT_ROLE_PERMISSIONS
    # Auditor never gains write even with a department preset
    assert not has_entity_permission("auditor", "orders", "update", ["dept_cs"])
    assert has_entity_permission("member", "orders", "update", ["dept_cs"])


def test_business_service_cross_tenant_isolation_derived_amount_and_masking() -> None:
    svc = BusinessDataService()
    t_xh = "tenant_xinghai"
    t_ly = "tenant_lingyun"

    p_xh = svc.create_record(
        t_xh,
        "products",
        {"sku": "XH-001", "name": "空气净化器", "category": "智能家电", "price": 1299.5},
        record_id="P_XH_01",
    )
    c_xh = svc.create_record(
        t_xh,
        "customers",
        {"name": "陈思远", "phone": "10012345678", "level": "VIP", "email": "chen@xinghai.example"},
        record_id="C_XH_01",
    )
    p_ly = svc.create_record(
        t_ly,
        "products",
        {"sku": "LY-001", "name": "多参数监护仪", "category": "监护设备", "price": 18600.0},
        record_id="P_LY_01",
    )
    c_ly = svc.create_record(
        t_ly,
        "customers",
        {"name": "仁济医院", "phone": "10099998888", "level": "企业客户"},
        record_id="C_LY_01",
    )

    # Tenant isolation on list & get
    assert [r["id"] for r in svc.list_records(t_xh, "products")] == [p_xh["id"]]
    assert svc.get_record(t_ly, "products", p_xh["id"]) is None

    # Cross-tenant FK reference rejected
    with pytest.raises(DataError) as exc_info:
        svc.create_record(
            t_xh,
            "orders",
            {
                "customer_id": c_ly["id"],  # belongs to tenant_lingyun!
                "product_id": p_xh["id"],
                "quantity": 2,
                "ordered_at": "2026-12-01",
            },
        )
    assert "customer_id" in exc_info.value.errors

    # Derived orders.amount ignores caller-supplied spoofed amount
    order = svc.create_record(
        t_xh,
        "orders",
        {
            "customer_id": c_xh["id"],
            "product_id": p_xh["id"],
            "quantity": 3,
            "amount": 1.0,  # spoofed; must be recomputed
            "ordered_at": "2026-12-01",
        },
    )
    assert order["id"].startswith("A")
    assert order["amount"] == pytest.approx(3898.5)

    # Updating quantity recomputes derived amount
    updated_order = svc.update_record(t_xh, "orders", order["id"], {"quantity": 4})
    assert updated_order["amount"] == pytest.approx(5198.0)

    # Unique constraint on inventory (product_id, warehouse) within same tenant
    inv = svc.create_record(
        t_xh,
        "inventory",
        {"product_id": p_xh["id"], "warehouse": "华东中心仓", "quantity": 10, "safety_stock": 20},
        record_id="I_XH_01",
    )
    with pytest.raises(DataError) as dup_inv:
        svc.create_record(
            t_xh,
            "inventory",
            {"product_id": p_xh["id"], "warehouse": "华东中心仓", "quantity": 50, "safety_stock": 20},
        )
    assert "product_id+warehouse" in dup_inv.value.errors
    # Different tenant can use same warehouse name without conflict
    svc.create_record(
        t_ly,
        "inventory",
        {"product_id": p_ly["id"], "warehouse": "华东中心仓", "quantity": 15, "safety_stock": 10},
        record_id="I_LY_01",
    )

    # Soft delete hides record & cannot delete across tenants
    assert svc.delete_record(t_ly, "inventory", inv["id"]) is False
    assert svc.get_record(t_xh, "inventory", inv["id"]) is not None
    assert svc.delete_record(t_xh, "inventory", inv["id"]) is True
    assert svc.get_record(t_xh, "inventory", inv["id"]) is None

    # Sensitive phone masking rules
    assert mask_value("phone", "10012345678") == "100****5678"
    # Default read -> masked
    c_default = svc.get_record(t_xh, "customers", c_xh["id"], role="tenant_admin")
    assert c_default is not None and c_default["phone"] == "100****5678"
    # Low-privilege member/auditor requesting include_sensitive=True -> STILL masked
    c_member = svc.get_record(
        t_xh, "customers", c_xh["id"], role="member", include_sensitive=True
    )
    c_auditor = svc.get_record(
        t_xh, "customers", c_xh["id"], role="auditor", include_sensitive=True
    )
    assert c_member is not None and c_member["phone"] == "100****5678"
    assert c_auditor is not None and c_auditor["phone"] == "100****5678"
    # Admin non-chat with include_sensitive=True -> unmasked
    c_admin = svc.get_record(
        t_xh, "customers", c_xh["id"], role="tenant_admin", include_sensitive=True, for_chat=False
    )
    assert c_admin is not None and c_admin["phone"] == "10012345678"
    # Admin in chat with include_sensitive=True -> NEVER unmasked
    c_chat = svc.get_record(
        t_xh, "customers", c_xh["id"], role="tenant_admin", include_sensitive=True, for_chat=True
    )
    assert c_chat is not None and c_chat["phone"] == "100****5678"


# ---------------------------------------------------------------------------
# 3. DataQueryTool tests
# ---------------------------------------------------------------------------
def test_data_query_tool_whitelist_field_lt_sensitive_rejection_and_rules() -> None:
    svc = BusinessDataService()
    tid = "tenant_xinghai"

    p1 = svc.create_record(
        tid, "products", {"sku": "XH-101", "name": "吹风机", "category": "个护", "price": 400.0}
    )
    p2 = svc.create_record(
        tid, "products", {"sku": "XH-102", "name": "吸尘器", "category": "家电", "price": 900.0}
    )
    c1 = svc.create_record(
        tid, "customers", {"name": "林婉清", "phone": "10087654321", "level": "VIP"}
    )
    svc.create_record(
        tid,
        "orders",
        {
            "customer_id": c1["id"],
            "product_id": p1["id"],
            "quantity": 2,
            "status": "待发货",
            "ordered_at": "2026-12-05",
        },
        record_id="A1024",
    )
    svc.create_record(
        tid,
        "inventory",
        {"product_id": p1["id"], "warehouse": "华东仓", "quantity": 5, "safety_stock": 20},
    )
    svc.create_record(
        tid,
        "inventory",
        {"product_id": p2["id"], "warehouse": "华东仓", "quantity": 80, "safety_stock": 20},
    )
    svc.create_record(
        tid,
        "reviews",
        {"product_id": p1["id"], "rating": 2, "content": "包装有压痕"},
    )
    svc.create_record(
        tid,
        "reviews",
        {"product_id": p2["id"], "rating": 5, "content": "吸力很强"},
    )
    svc.create_record(
        tid,
        "promotions",
        {
            "name": "年终大促",
            "discount_type": "折扣",
            "discount_value": 0.85,
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
            "status": "进行中",
        },
    )

    qt = DataQueryTool(svc)

    # field_lt low-stock query
    low_stock = qt.execute_plan(
        tid,
        "member",
        None,
        {
            "entity": "inventory",
            "filters": [{"field": "quantity", "op": "field_lt", "value": "safety_stock"}],
            "limit": 100,  # must be capped to 50
        },
    )
    assert low_stock["ok"] is True
    assert low_stock["total_matched"] == 1
    assert low_stock["rows"][0]["product_id"] == p1["id"]
    assert low_stock["plan"]["limit"] == 50

    # Reject unknown field
    bad_field = qt.execute_plan(
        tid,
        "tenant_admin",
        None,
        {"entity": "orders", "filters": [{"field": "drop_table", "op": "eq", "value": "1"}]},
    )
    assert bad_field["ok"] is False
    assert "未知字段" in bad_field["error"]

    # Reject sensitive field in filter, group_by, sort
    for bad_plan in (
        {"entity": "customers", "filters": [{"field": "phone", "op": "contains", "value": "100"}]},
        {"entity": "customers", "group_by": "phone", "aggregate": {"fn": "count", "field": "*"}},
        {"entity": "customers", "sort": {"field": "phone", "order": "asc"}},
    ):
        res = qt.execute_plan(tid, "tenant_admin", None, bad_plan)
        assert res["ok"] is False
        assert "敏感字段" in res["error"]

    # Querying customers always returns masked phones
    cust_res = qt.execute_plan(tid, "tenant_admin", None, {"entity": "customers"})
    assert cust_res["ok"] is True
    assert cust_res["rows"][0]["phone"] == "100****4321"
    assert "phone" in cust_res["masked_fields"]

    # Deterministic rule_plan fallbacks
    all_readable = list(BUSINESS_ENTITIES)
    p_low = qt.rule_plan("帮我查一下有哪些低库存预警商品", all_readable)
    assert p_low is not None and p_low["entity"] == "inventory"
    assert p_low["filters"][0] == {"field": "quantity", "op": "field_lt", "value": "safety_stock"}

    p_order = qt.rule_plan("查询订单 A1024 的详情", all_readable)
    assert p_order is not None and p_order["entity"] == "orders"
    assert p_order["filters"][0]["value"] == "A1024"

    p_bad_rev = qt.rule_plan("最近有哪些差评", all_readable)
    assert p_bad_rev is not None and p_bad_rev["entity"] == "reviews"
    assert p_bad_rev["filters"][0] == {"field": "rating", "op": "lte", "value": 2}

    p_promo = qt.rule_plan("当前进行中的促销活动有哪些", all_readable)
    assert p_promo is not None and p_promo["entity"] == "promotions"
    assert p_promo["filters"][0] == {"field": "status", "op": "eq", "value": "进行中"}

    p_sum = qt.rule_plan("统计待发货订单的总金额", all_readable)
    assert p_sum is not None and p_sum["aggregate"] == {"fn": "sum", "field": "amount"}
    assert {"field": "status", "op": "eq", "value": "待发货"} in p_sum["filters"]

    # StructuredTool schema must NEVER expose tenant_id or role
    pool = EvidencePool()
    lc_tool = qt.as_structured_tool(tid, "member", None, evidence_pool=pool)
    assert lc_tool.name == "query_business_data"
    spec = tool_spec(lc_tool)
    props = spec["function"]["parameters"]["properties"]
    assert "tenant_id" not in props
    assert "role" not in props

    # Calling StructuredTool twice produces [D1] then anti-loop notice
    out1 = asyncio.run(lc_tool.ainvoke({"entity": "orders"}))
    assert "[D1]" in out1 and "A1024" in out1
    out2 = asyncio.run(lc_tool.ainvoke({"entity": "orders"}))
    assert "未获得新证据" in out2 and "[D1]" in out2

    # Self-correction error message on invalid field
    err_out = asyncio.run(
        lc_tool.ainvoke(
            {"entity": "customers", "filters": [{"field": "phone", "op": "eq", "value": "100"}]}
        )
    )
    assert "修正后重试" in err_out and "敏感字段" in err_out


# ---------------------------------------------------------------------------
# 4. Sample data preview & atomic commit tests
# ---------------------------------------------------------------------------
def test_sample_data_preview_commit_and_atomic_rollback() -> None:
    svc = BusinessDataService()
    tid = "tenant_lingyun"

    # Seed products & customers via preview -> commit
    p_prev = generate_preview(svc, tid, "products", 4, prompt="凌云医疗器械与冷链耗材", seed=42)
    assert p_prev["source"] == "template+code"
    assert p_prev["count"] == 4
    p_commit = commit_preview(svc, tid, "products", p_prev["rows"], actor="admin")
    assert p_commit["committed_count"] == 4

    c_prev = generate_preview(svc, tid, "customers", 3, prompt="三甲医院客户", seed=42)
    # All synthetic phones match 100xxxxxxxx and are unique
    phones = [r["phone"] for r in c_prev["rows"]]
    assert len(set(phones)) == 3
    assert all(p.startswith("100") and len(p) == 11 for p in phones)
    commit_preview(svc, tid, "customers", c_prev["rows"], actor="admin")

    # Orders + shipments preserve FK & ordered dates (ordered_at <= shipped_at <= delivered_at)
    o_prev = generate_preview(svc, tid, "orders", 5, seed=42)
    o_commit = commit_preview(svc, tid, "orders", o_prev["rows"], actor="admin")
    order_dates = {r["id"]: r["ordered_at"] for r in o_commit["records"]}

    s_prev = generate_preview(svc, tid, "shipments", 4, seed=42)
    s_commit = commit_preview(svc, tid, "shipments", s_prev["rows"], actor="admin")
    for ship in s_commit["records"]:
        assert ship["shipped_at"] >= order_dates[ship["order_id"]]
        if ship["delivered_at"]:
            assert ship["delivered_at"] >= ship["shipped_at"]

    # Optional LLM fn integration + CODE_FIELDS enforcement
    def fake_llm(_prompt: str) -> str:
        return json.dumps([{"name": "自定义超声探头", "category": "影像设备", "price": 5600}])

    llm_prev = generate_preview(svc, tid, "products", 1, llm_fn=fake_llm, seed=7)
    assert llm_prev["source"] == "llm+code"
    assert llm_prev["rows"][0]["name"] == "自定义超声探头"
    assert llm_prev["rows"][0]["sku"].startswith("LY-")

    # Atomic rollback: if second row is invalid, ZERO rows are committed
    before_count = svc.count_records(tid, "products")
    bad_batch = [
        {"sku": "LY-ATOMIC-1", "name": "合法器械", "category": "耗材", "price": 100.0},
        {"sku": "LY-ATOMIC-2", "name": "", "category": "耗材", "price": -5.0},  # invalid!
    ]
    with pytest.raises(DataError):
        commit_preview(svc, tid, "products", bad_batch, actor="admin")
    assert svc.count_records(tid, "products") == before_count


# ---------------------------------------------------------------------------
# 5. AgentProfileService tests
# ---------------------------------------------------------------------------
def test_agent_profile_defaults_and_tenant_scoping() -> None:
    svc = AgentProfileService()
    profiles = svc.ensure_defaults("tenant_xinghai")
    assert len(profiles) == len(DEFAULT_AGENT_TEMPLATES) == 4
    slugs = {p.slug for p in profiles}
    assert slugs == {"general-assistant", "after-sales-ops", "biz-analyst", "compliance-advisor"}
    assert sum(1 for p in profiles if p.is_default) == 1

    # Idempotent second call
    profiles_again = svc.ensure_defaults("tenant_xinghai")
    assert len(profiles_again) == 4

    # Tenant isolation
    assert svc.list_profiles("tenant_lingyun") == []
    custom = svc.create_profile(
        "tenant_lingyun",
        CreateAgentProfileRequest(
            slug="clinical-qa",
            name="临床质控助手",
            enabled_capabilities=["rag"],
            is_default=True,
        ),
    )
    assert svc.get_profile("tenant_xinghai", custom.id) is None
    updated = svc.update_profile(
        "tenant_lingyun",
        custom.id,
        UpdateAgentProfileRequest(temperature=0.05),
    )
    assert updated is not None and updated.temperature == pytest.approx(0.05)
    assert svc.delete_profile("tenant_lingyun", custom.id) is True


# ---------------------------------------------------------------------------
# 6. Connector SSRF blocking & HITL tool building tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://localhost:8080/api",
        "http://127.0.0.1/admin",
        "http://[::1]:8000/internal",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/erp",
        "http://172.16.0.5/secret",
        "http://192.168.1.10/router",
        "http://[fe80::1]/meta",
        "https://user:pass@api.example.com/v1",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
    ],
)
def test_connector_ssrf_blocks_private_loopback_metadata_and_bad_schemes(blocked_url: str) -> None:
    with pytest.raises(ConnectorSecurityError):
        validate_outbound_url(blocked_url)


def test_connector_dns_rebinding_blocked_and_hitl_tool_routing() -> None:
    # DNS resolving to private/metadata IP must be blocked
    with pytest.raises(ConnectorSecurityError):
        validate_outbound_url(
            "https://rebind.attacker.example/hook",
            resolver=lambda _host: ["169.254.169.254"],
        )

    # Valid public URL passes
    assert (
        validate_outbound_url(
            "https://erp.xinghai.example/api",
            resolver=lambda _host: ["93.184.216.34"],
        )
        == "https://erp.xinghai.example/api"
    )

    approvals = ActionApprovalService()
    conns = TenantConnectorService(resolver=lambda _host: ["93.184.216.34"])

    # Creating a connector pointing to metadata IP fails immediately
    with pytest.raises(ConnectorSecurityError):
        conns.create_connector(
            "tenant_xinghai",
            CreateConnectorRequest(
                kind="http",
                name="bad-meta",
                base_url="http://169.254.169.254/latest",
            ),
        )

    erp_read = conns.create_connector(
        "tenant_xinghai",
        CreateConnectorRequest(
            kind="http",
            name="erp_query",
            base_url="https://erp.xinghai.example",
            allowed_paths=["/orders/*"],
            allowed_methods=["GET"],
            require_approval=False,
        ),
    )
    erp_write = conns.create_connector(
        "tenant_xinghai",
        CreateConnectorRequest(
            kind="http",
            name="erp_refund",
            base_url="https://erp.xinghai.example",
            allowed_paths=["/refunds"],
            allowed_methods=["POST"],
            require_approval=True,
        ),
    )

    # Tenant isolation
    assert conns.list_connectors("tenant_lingyun") == []

    async def fake_http(**kwargs):
        return {"ok": True, "url": kwargs["url"], "status": "shipped"}

    pool = EvidencePool()
    tools = conns.build_tools(
        "tenant_xinghai",
        approval_service=approvals,
        evidence_pool=pool,
        actor="user-1",
        conversation_id="conv-1",
        http_executor=fake_http,
    )
    by_name = {t.name: t for t in tools}
    assert "connector_erp_query" in by_name
    assert "connector_erp_refund" in by_name

    # Disallowed path is rejected cleanly
    blocked_path = asyncio.run(
        by_name["connector_erp_query"].ainvoke({"path": "/admin/secret", "method": "GET"})
    )
    assert "白名单路径" in blocked_path

    # Allowed read executes directly and registers [T1]
    ok_read = asyncio.run(
        by_name["connector_erp_query"].ainvoke({"path": "/orders/A1024", "method": "GET"})
    )
    assert "[T1]" in ok_read and "shipped" in ok_read

    # Approval-required connector routes to HITL approval and registers [W1]
    hitl_out = asyncio.run(
        by_name["connector_erp_refund"].ainvoke(
            {"path": "/refunds", "method": "POST", "payload": {"order_id": "A1024", "amount": 200}}
        )
    )
    assert "[W1]" in hitl_out and "人工审批" in hitl_out
    pending = approvals.list_approvals("tenant_xinghai", status="pending")
    assert len(pending) == 1
    assert pending[0].tool_name == "connector_erp_refund"

    # Update connector validation also blocks SSRF
    with pytest.raises(ConnectorSecurityError):
        conns.update_connector(
            "tenant_xinghai",
            erp_read.id,
            UpdateConnectorRequest(base_url="http://10.0.0.8/internal"),
        )
    assert conns.delete_connector("tenant_xinghai", erp_write.id) is True


# ---------------------------------------------------------------------------
# 7. ActionApprovalService HITL lifecycle & idempotency tests
# ---------------------------------------------------------------------------
def test_approval_idempotency_and_approve_modify_reject_lifecycle() -> None:
    svc = ActionApprovalService()
    tid = "tenant_xinghai"

    a1 = svc.request_approval(
        tid,
        tool_name="create_refund_ticket",
        arguments={"order_id": "A1024", "amount": 500.0},
        summary="为订单 A1024 发起 500 元退款工单",
        requested_by="user-cs-1",
        idempotency_key="refund:A1024:v1",
        conversation_id="conv-100",
    )
    # Idempotent retry returns the exact same record
    a1_dup = svc.request_approval(
        tid,
        tool_name="create_refund_ticket",
        arguments={"order_id": "A1024", "amount": 500.0},
        summary="duplicate",
        requested_by="user-cs-1",
        idempotency_key="refund:A1024:v1",
        conversation_id="conv-100",
    )
    assert a1_dup.id == a1.id
    assert len(svc.list_approvals(tid)) == 1

    # Member & auditor lack approval authority
    with pytest.raises(PermissionError):
        svc.decide(tid, a1.id, "u-mem", "member", "approve")
    with pytest.raises(PermissionError):
        svc.decide(tid, a1.id, "u-aud", "auditor", "reject")

    # Cross-tenant decision fails
    with pytest.raises(ApprovalError):
        svc.decide("tenant_lingyun", a1.id, "admin-ly", "tenant_admin", "approve")

    # Approve executes at most once
    exec_calls: list[dict] = []

    def _exec(args: dict) -> dict:
        exec_calls.append(args)
        return {"ticket_id": "TK1001", "amount": args["amount"]}

    done = svc.decide(
        tid,
        a1.id,
        "admin-1",
        "tenant_admin",
        "approve",
        note="核实无误同意退款",
        executor=_exec,
    )
    assert done.status == "executed"
    assert done.approved_by == "admin-1"
    assert done.result == {"ticket_id": "TK1001", "amount": 500.0}
    assert len(exec_calls) == 1

    # Re-deciding an already-executed approval is rejected (never executes twice)
    with pytest.raises(ApprovalError):
        svc.decide(tid, a1.id, "admin-1", "tenant_admin", "approve", executor=_exec)
    assert len(exec_calls) == 1

    # Idempotent request after executed still returns executed record instead of duplicating
    a1_after = svc.request_approval(
        tid,
        tool_name="create_refund_ticket",
        arguments={"order_id": "A1024", "amount": 500.0},
        summary="retry after executed",
        requested_by="user-cs-1",
        idempotency_key="refund:A1024:v1",
    )
    assert a1_after.id == a1.id and a1_after.status == "executed"

    # Modify decision runs executor with modified arguments
    a2 = svc.request_approval(
        tid,
        tool_name="create_refund_ticket",
        arguments={"order_id": "A1025", "amount": 800.0},
        summary="退款 800",
        requested_by="user-cs-1",
        idempotency_key="refund:A1025:v1",
    )
    mod_done = svc.decide(
        tid,
        a2.id,
        "editor-1",
        "dept_editor",
        "modify",
        modified_arguments={"order_id": "A1025", "amount": 400.0},
        note="按规则折半退款",
        executor=_exec,
    )
    assert mod_done.status == "executed"
    assert mod_done.arguments["amount"] == 400.0
    assert mod_done.result["amount"] == 400.0

    # Reject decision never runs executor
    a3 = svc.request_approval(
        tid,
        tool_name="create_refund_ticket",
        arguments={"order_id": "A1026", "amount": 9999.0},
        summary="超额退款",
        requested_by="user-cs-1",
        idempotency_key="refund:A1026:v1",
    )
    rej = svc.decide(
        tid,
        a3.id,
        "admin-1",
        "tenant_admin",
        "reject",
        note="超过退货时效",
        executor=_exec,
    )
    assert rej.status == "rejected"
    assert len(exec_calls) == 2


# ---------------------------------------------------------------------------
# 8. MemoryService scoping & prompt formatting tests
# ---------------------------------------------------------------------------
def test_memory_service_tenant_and_user_scoping_and_truncation() -> None:
    svc = MemoryService()
    svc.upsert_memory(
        "tenant_xinghai",
        scope="tenant",
        key="refund_sla",
        content="普通商品支持 7 天无理由退货，VIP 客户享 15 天退换。",
    )
    svc.upsert_memory(
        "tenant_lingyun",
        scope="tenant",
        key="cold_chain_sla",
        content="体外诊断试剂全程 2-8℃ 冷链运输。",
    )
    u1_mem = svc.upsert_memory(
        "tenant_xinghai",
        scope="user",
        user_id="user-alice",
        key="output_style",
        content="回复请优先使用表格列出单号与金额。",
    )
    svc.upsert_memory(
        "tenant_xinghai",
        scope="user",
        user_id="user-bob",
        key="secret_pref",
        content="Bob 个人偏好：英文摘要。",
    )

    # Upsert same key updates in place
    u1_updated = svc.upsert_memory(
        "tenant_xinghai",
        scope="user",
        user_id="user-alice",
        key="output_style",
        content="回复请使用中文 Markdown 表格列出单号与金额。",
    )
    assert u1_updated.id == u1_mem.id
    assert "Markdown" in u1_updated.content

    # Alice sees tenant_xinghai shared memory + her own memory, NEVER Bob's or tenant_lingyun's
    alice_ctx = svc.format_prompt_context("tenant_xinghai", user_id="user-alice", max_chars=1200)
    assert "7 天无理由退货" in alice_ctx
    assert "Markdown 表格" in alice_ctx
    assert "Bob" not in alice_ctx
    assert "冷链" not in alice_ctx

    # Bob cannot delete Alice's user memory
    assert svc.delete_memory("tenant_xinghai", u1_mem.id, user_id="user-bob") is False
    assert svc.delete_memory("tenant_xinghai", u1_mem.id, user_id="user-alice") is True

    # max_chars strictly enforced
    short_ctx = svc.format_prompt_context("tenant_xinghai", user_id="user-bob", max_chars=40)
    assert len(short_ctx) <= 40
    assert short_ctx.endswith("...")
