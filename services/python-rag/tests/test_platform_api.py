"""FastAPI integration tests for `/api/v1/*` Multi-Tenant Agent Platform endpoints."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, resolve_user_or_dev
from app.main import app
from app.routers.platform import get_platform_runtime, reset_platform_runtime

USER_A = AuthenticatedUser(
    id=UUID("11111111-1111-1111-1111-111111111111"),
    email="alice@xinghai.test",
    display_name="Alice",
)
USER_B = AuthenticatedUser(
    id=UUID("22222222-2222-2222-2222-222222222222"),
    email="bob@lingyun.test",
    display_name="Bob",
)


@pytest.fixture()
def client():
    runtime = reset_platform_runtime(use_memory=True)
    current_user = {"user": USER_A}

    def _override_user():
        return current_user["user"]

    app.dependency_overrides[resolve_user_or_dev] = _override_user
    app.dependency_overrides[get_platform_runtime] = lambda: runtime
    with TestClient(app) as tc:
        tc.set_user = lambda u: current_user.__setitem__("user", u)  # type: ignore[attr-defined]
        tc.runtime = runtime  # type: ignore[attr-defined]
        yield tc
    app.dependency_overrides.clear()


def test_tenants_departments_usage_and_cross_tenant_403(client: TestClient):
    # First visit auto-provisions personal tenant
    res = client.get("/api/v1/tenants")
    assert res.status_code == 200
    tenants = res.json()
    assert len(tenants) == 1
    assert tenants[0]["role"] == "tenant_admin"

    # Create a new tenant
    created = client.post(
        "/api/v1/tenants", json={"name": "测试企业", "slug": "tenant_demo"}
    )
    assert created.status_code == 201
    demo_id = created.json()["id"]

    # Create department as tenant_admin
    dept = client.post(
        "/api/v1/departments",
        headers={"X-Tenant-Id": demo_id},
        json={"name": "客服部", "code": "dept_cs"},
    )
    assert dept.status_code == 201
    assert dept.json()["code"] == "dept_cs"

    depts = client.get("/api/v1/departments", headers={"X-Tenant-Id": demo_id})
    assert depts.status_code == 200
    assert len(depts.json()) == 1

    # Usage endpoint matches frontend contract
    usage = client.get("/api/v1/tenants/usage", headers={"X-Tenant-Id": demo_id})
    assert usage.status_code == 200
    u = usage.json()
    assert u["tenant_id"] == demo_id
    assert "used_tokens" in u and "monthly_token_quota" in u

    # Cross-tenant 403 rejection: USER_B is NOT a member of tenant_demo
    client.set_user(USER_B)  # type: ignore[attr-defined]
    denied = client.get("/api/v1/departments", headers={"X-Tenant-Id": demo_id})
    assert denied.status_code == 403


def test_agents_connectors_ssrf_and_memories(client: TestClient):
    # Agents auto-seed 4 defaults on first visit
    res = client.get("/api/v1/agents")
    assert res.status_code == 200
    agents = res.json()
    assert len(agents) == 4
    assert all("tools" in a and "mode" in a for a in agents)

    # Create, update, delete agent
    created = client.post(
        "/api/v1/agents",
        json={
            "name": "Custom Helper",
            "description": "Test agent",
            "mode": "agent",
            "tools": ["rag", "biz_query"],
            "max_tool_calls": 5,
            "system_prompt": "Be concise",
        },
    )
    assert created.status_code == 201
    agent_id = created.json()["id"]
    assert created.json()["mode"] == "agentic"

    patched = client.patch(
        f"/api/v1/agents/{agent_id}",
        json={"name": "Custom Helper v2", "mode": "pipeline"},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Custom Helper v2"
    assert patched.json()["mode"] == "pipeline"

    deleted = client.delete(f"/api/v1/agents/{agent_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    # Connectors: SSRF blocked with HTTP 400
    ssrf_loopback = client.post(
        "/api/v1/connectors",
        json={
            "name": "Local Bad",
            "type": "http",
            "endpoint_url": "http://127.0.0.1:8080/internal",
            "require_approval": False,
        },
    )
    assert ssrf_loopback.status_code == 400

    ssrf_metadata = client.post(
        "/api/v1/connectors",
        json={
            "name": "Metadata Bad",
            "type": "http",
            "endpoint_url": "http://169.254.169.254/latest/meta-data/",
            "require_approval": False,
        },
    )
    assert ssrf_metadata.status_code == 400

    # Valid public connector
    client.runtime.connector_service._resolver = lambda host: ["93.184.216.34"]  # type: ignore[attr-defined]
    ok_conn = client.post(
        "/api/v1/connectors",
        json={
            "name": "Public ERP",
            "type": "http",
            "endpoint_url": "https://api.example.com/v1",
            "description": "ERP API",
            "require_approval": True,
        },
    )
    assert ok_conn.status_code == 201
    assert len(client.get("/api/v1/connectors").json()) == 1

    # Memories CRUD
    mem = client.post(
        "/api/v1/memories",
        json={"scope": "user", "key": "pref_lang", "content": "Always reply in Chinese"},
    )
    assert mem.status_code == 201
    mem_id = mem.json()["id"]

    mems = client.get("/api/v1/memories?scope=user")
    assert mems.status_code == 200
    assert len(mems.json()) == 1
    assert mems.json()[0]["key"] == "pref_lang"

    del_mem = client.delete(f"/api/v1/memories/{mem_id}")
    assert del_mem.status_code == 200
    assert del_mem.json()["deleted"] is True


def test_business_data_phone_masking_sample_and_query(client: TestClient):
    # Schemas
    schemas = client.get("/api/v1/business-data/schemas")
    assert schemas.status_code == 200
    assert len(schemas.json()) == 9

    # Create a customer as tenant_admin
    cust = client.post(
        "/api/v1/business-data/customers",
        json={
            "name": "王小明",
            "phone": "13812345678",
            "level": "VIP",
        },
    )
    assert cust.status_code == 201
    cust_id = cust.json()["id"]

    # Sample preview & commit for products
    preview = client.post(
        "/api/v1/business-data/products/sample-preview",
        json={"count": 2, "prompt": "电商3C"},
    )
    assert preview.status_code == 200
    pv = preview.json()
    assert pv["valid_count"] == 2
    commit = client.post(
        "/api/v1/business-data/products/sample-commit",
        json={"rows": [r["row"] for r in pv["rows"]]},
    )
    assert commit.status_code == 200
    assert commit.json()["inserted"] == 2

    # Safe DataQueryTool (always masked!)
    qres = client.post(
        "/api/v1/business-data/query",
        json={"question": "查询所有客户"},
    )
    assert qres.status_code == 200
    qdata = qres.json()
    assert qdata["ok"] is True
    assert qdata["rows"][0]["phone"] == "138****5678"

    # Auditor (lacks update permission) sees masked phone in GET /business-data/customers
    tenant_id = UUID(client.get("/api/v1/tenants").json()[0]["id"])
    client.runtime.tenant_catalog.upsert_member(  # type: ignore[attr-defined]
        tenant_id, USER_B.id, role="auditor", email=USER_B.email
    )
    client.set_user(USER_B)  # type: ignore[attr-defined]
    rows_res = client.get(
        "/api/v1/business-data/customers",
        headers={"X-Tenant-Id": str(tenant_id)},
    )
    assert rows_res.status_code == 200
    assert rows_res.json()["rows"][0]["phone"] == "138****5678"

    # Switch back to USER_A and delete customer
    client.set_user(USER_A)  # type: ignore[attr-defined]
    del_res = client.delete(f"/api/v1/business-data/customers/{cust_id}")
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True


def test_hitl_approvals_lifecycle(client: TestClient):
    created = client.post(
        "/api/v1/approvals",
        json={
            "tool_name": "erp_refund",
            "summary": "对订单 A1024 发起退款 299 元",
            "arguments": {"order_id": "A1024", "amount": 299},
            "idempotency_key": f"idem-{uuid4().hex[:8]}",
        },
    )
    assert created.status_code == 201
    approval_id = created.json()["id"]
    assert created.json()["status"] == "pending"

    listed = client.get("/api/v1/approvals?status=pending")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decide",
        json={"decision": "approve", "note": "核实无误"},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    assert decided.json()["decision_note"] == "核实无误"


def test_sandbox_seed_eval_runs_and_inspection_convert(client: TestClient):
    # Seed sandbox (idempotent)
    seed = client.post("/api/v1/sandbox/seed")
    assert seed.status_code == 200
    sdata = seed.json()
    assert sdata["status"] == "ok"
    assert sdata["tenants"] == ["tenant_xinghai", "tenant_lingyun"]
    assert sdata["items_seeded"] == 108
    assert len(sdata["datasets"]) == 6

    # Verify datasets & detail
    datasets = client.get("/api/v1/eval/datasets", headers={"X-Tenant-Id": "tenant_xinghai"})
    assert datasets.status_code == 200
    ds_list = datasets.json()
    assert len(ds_list) == 6
    assert sum(d["item_count"] for d in ds_list) == 108

    detail = client.get(
        "/api/v1/eval/datasets/track_a_tuning_50",
        headers={"X-Tenant-Id": "tenant_xinghai"},
    )
    assert detail.status_code == 200
    first_item_id = detail.json()["items"][0]["id"]

    # Review item
    rev = client.patch(
        f"/api/v1/eval/items/{first_item_id}/review",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={"review_status": "approved", "note": "ok"},
    )
    assert rev.status_code == 200
    assert rev.json()["review_status"] == "approved"

    # Run evaluation & verify security gate passes
    run = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={"dataset_id": "track_a_tuning_50", "mode": "agentic"},
    )
    assert run.status_code == 200
    rdata = run.json()
    assert rdata["security_leak_count"] == 0
    assert rdata["security_gate_passed"] is True
    assert "summary" in rdata and "release_gates" in rdata

    runs = client.get("/api/v1/eval/runs", headers={"X-Tenant-Id": "tenant_xinghai"})
    assert runs.status_code == 200
    assert len(runs.json()) == 1

    # Inspection scan -> list gaps -> convert gap to reviewed=False draft eval item
    scan = client.post(
        "/api/v1/inspection/scan", headers={"X-Tenant-Id": "tenant_xinghai"}
    )
    assert scan.status_code == 200
    assert scan.json()["gaps_found"] >= 4

    gaps = client.get(
        "/api/v1/inspection/gaps", headers={"X-Tenant-Id": "tenant_xinghai"}
    )
    assert gaps.status_code == 200
    gap_list = gaps.json()
    assert len(gap_list) >= 4
    first_gap_id = gap_list[0]["id"]
    assert "root_cause" in gap_list[0] and "category" in gap_list[0]

    conv = client.post(
        f"/api/v1/inspection/gaps/{first_gap_id}/convert",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={},
    )
    assert conv.status_code == 200
    eval_item_id = conv.json()["eval_item_id"]
    assert eval_item_id.startswith("eval_from_")
    stored = client.runtime.eval_catalog._items[eval_item_id]  # type: ignore[attr-defined]
    assert stored["reviewed"] is False
