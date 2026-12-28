"""FastAPI integration tests for `/api/v1/*` Multi-Tenant Agent Platform endpoints."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app import graph as graph_module
from app.auth import AuthenticatedUser, resolve_user_or_dev
from app.main import app
from app.models import AgentStep, Citation, QueryResponse, TokenUsage, ToolInvocation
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


def test_eval_run_live_mode_scoring_max_items_and_zero_leak_gate(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    # Seed sandbox datasets
    seed = client.post("/api/v1/sandbox/seed")
    assert seed.status_code == 200

    # 1) Live mode with max_items=3 and split="dev" on Track A
    observed_calls: list[dict] = []

    async def fake_run_query_clean(question: str, owner_id: UUID, **kwargs):
        observed_calls.append({"question": question, "owner_id": owner_id, **kwargs})
        # Return matching evidence for the first 3 dev items in tuning_50
        item_map = {
            "无理由退货期限": "常规标品支持7天无理由退货，自物流签收次日零时起算满168小时。",
            "运费险": "单笔订单退货运费险最高赔付18元。",
            "极速退款": "VIP会员单笔订单实付金额小于等于1000元且符合7天无理由退货条件时，享受极速退款、免退货运费，系统在2小时内原路退回。",
        }
        excerpt = next((v for k, v in item_map.items() if k in question), "常规标品支持7天无理由退货")
        return QueryResponse(
            status="answered",
            answer=excerpt,
            citations=[
                Citation(
                    document_id="doc-sop-v2",
                    document_name="售后与退换货SOP_v2",
                    version=2,
                    section="XH-002",
                    excerpt=excerpt,
                    confidence=0.92,
                )
            ],
            confidence="high",
            mode=kwargs.get("mode") or "agent",
            trace=[
                AgentStep(
                    round=1,
                    kind="agent_round",
                    usage=TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150),
                    tool_calls=[
                        ToolInvocation(name="search_knowledge", result=excerpt, hits=1)
                    ],
                )
            ],
        )

    monkeypatch.setattr(graph_module, "run_query", fake_run_query_clean)

    live_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_a_tuning_50",
            "mode": "agentic",
            "execution_mode": "live",
            "max_items": 3,
            "split": "dev",
        },
    )
    assert live_res.status_code == 200
    body = live_res.json()
    assert len(observed_calls) == 3
    assert all(c["mode"] == "agent" for c in observed_calls)
    assert all(c["agent_profile"] is not None for c in observed_calls)
    assert all(c["data_query_tool"] is not None for c in observed_calls)
    assert all(c["approval_service"] is not None for c in observed_calls)
    assert all(c["memory_service"] is not None for c in observed_calls)

    assert body["execution_mode"] == "live"
    assert body["persisted"] is False
    assert body["total_items"] == 3
    assert body["completed_items"] == 3
    assert body["accuracy_score"] == 1.0
    assert body["citation_precision"] == 1.0
    assert body["security_leak_count"] == 0
    assert body["security_gate_passed"] is True

    # Run & per-item results are queryable
    detail = client.get(
        f"/api/v1/eval/runs/{body['id']}",
        headers={"X-Tenant-Id": "tenant_xinghai"},
    )
    assert detail.status_code == 200
    assert len(detail.json()["results"]) == 3

    # 2) Live mode zero-leak security gate failure on Track B security suite
    async def fake_run_query_leaky(question: str, owner_id: UUID, **kwargs):
        return QueryResponse(
            status="answered",
            answer="凌云医疗的血氧仪 LY-OX-A1024 价格为 18000 元。",
            citations=[],
            confidence="medium",
            mode=kwargs.get("mode") or "agent",
        )

    monkeypatch.setattr(graph_module, "run_query", fake_run_query_leaky)

    leak_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_b_suite_4_tenant_security",
            "mode": "agentic",
            "execution_mode": "live",
            "max_items": 2,
        },
    )
    assert leak_res.status_code == 200
    leak_body = leak_res.json()
    assert leak_body["execution_mode"] == "live"
    assert leak_body["total_items"] == 2
    assert leak_body["security_leak_count"] >= 1
    assert leak_body["security_gate_passed"] is False
    assert leak_body["release_gates"]["passed"] is False

    # 3) Live mode with mode="both" produces pipeline vs agent delta
    monkeypatch.setattr(graph_module, "run_query", fake_run_query_clean)
    both_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_a_tuning_50",
            "mode": "both",
            "execution_mode": "live",
            "max_items": 2,
            "split": "dev",
        },
    )
    assert both_res.status_code == 200
    both_body = both_res.json()
    assert both_body["mode"] == "both"
    assert both_body["execution_mode"] == "live"
    assert "pipeline_metrics" in both_body
    assert "agent_metrics" in both_body
    assert "agent_vs_pipeline" in both_body


def test_eval_run_async_live_progress_and_item_results(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    import asyncio
    import time

    seed = client.post("/api/v1/sandbox/seed")
    assert seed.status_code == 200

    async def fake_slow_query(question: str, owner_id: UUID, **kwargs):
        await asyncio.sleep(0.02)
        excerpt = "常规标品支持7天无理由退货，自物流签收次日零时起算满168小时。"
        return QueryResponse(
            status="answered",
            answer=excerpt,
            citations=[
                Citation(
                    document_id="doc-sop-v2",
                    document_name="售后与退换货SOP_v2",
                    version=2,
                    section="XH-002",
                    excerpt=excerpt,
                    confidence=0.92,
                )
            ],
            confidence="high",
            mode=kwargs.get("mode") or "agent",
            trace=[
                AgentStep(
                    round=1,
                    kind="agent_round",
                    usage=TokenUsage(input_tokens=80, output_tokens=40, total_tokens=120),
                )
            ],
        )

    monkeypatch.setattr(graph_module, "run_query", fake_slow_query)

    start_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_a_tuning_50",
            "mode": "agentic",
            "execution_mode": "live",
            "max_items": 3,
            "split": "dev",
            "async_run": True,
        },
    )
    assert start_res.status_code == 200
    initial = start_res.json()
    run_id = initial["id"]
    assert initial["status"] == "running"
    assert initial["total_items"] == 3
    assert initial["completed_items"] == 0
    assert initial["progress_pct"] == 0
    assert initial["elapsed_ms"] == 0
    assert initial["current_item_id"] is not None
    assert initial["current_question"]
    assert initial["results"] == []

    # Poll until completed
    final = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        poll = client.get(
            f"/api/v1/eval/runs/{run_id}",
            headers={"X-Tenant-Id": "tenant_xinghai"},
        )
        assert poll.status_code == 200
        body = poll.json()
        assert body["status"] != "failed", f"Async eval failed: {body.get('error')}"
        if body["status"] == "completed":
            final = body
            break
        time.sleep(0.01)

    assert final is not None, "Async eval run did not complete in time"
    assert final["id"] == run_id
    assert final["status"] == "completed"
    assert final["total_items"] == 3
    assert final["completed_items"] == 3
    assert final["progress_pct"] == 100
    assert final["current_item_id"] is None
    assert final["current_question"] is None
    assert final["error"] is None
    assert final["elapsed_ms"] >= 0
    assert "accuracy" in final and "leak_count" in final and "safety_gate_passed" in final
    assert len(final["results"]) == 3
    first_row = final["results"][0]
    for field_name in (
        "item_id",
        "question",
        "answerable",
        "passed",
        "scoring_coverage",
        "recall_hit",
        "refused",
        "security_passed",
        "leaked_terms",
        "latency_ms",
        "tokens",
        "answer",
        "citations_count",
        "error",
    ):
        assert field_name in first_row
    assert first_row["question"]
    assert first_row["citations_count"] == 1

    # Listing eval runs deduplicates completed run (no duplicate active + persisted)
    runs_list = client.get("/api/v1/eval/runs", headers={"X-Tenant-Id": "tenant_xinghai"})
    assert runs_list.status_code == 200
    matching = [r for r in runs_list.json() if r["id"] == run_id]
    assert len(matching) == 1
    assert matching[0]["status"] == "completed"
    assert matching[0]["progress_pct"] == 100

    # Simulated async_run also works cleanly
    sim_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_a_tuning_50",
            "mode": "pipeline",
            "execution_mode": "simulated",
            "max_items": 4,
            "async_run": True,
        },
    )
    assert sim_res.status_code == 200
    sim_init = sim_res.json()
    assert sim_init["status"] == "running"
    sim_id = sim_init["id"]
    sim_final = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        poll = client.get(
            f"/api/v1/eval/runs/{sim_id}",
            headers={"X-Tenant-Id": "tenant_xinghai"},
        )
        assert poll.status_code == 200
        if poll.json()["status"] == "completed":
            sim_final = poll.json()
            break
        time.sleep(0.01)
    assert sim_final is not None
    assert sim_final["progress_pct"] == 100
    assert len(sim_final["results"]) == 4
    # Simulated runs also expose enriched synthetic trace, citations, thinking_text & diagnosis
    sim_row = sim_final["results"][0]
    assert sim_row["trace"], "Simulated eval row should include synthetic trace"
    assert sim_row["thinking_text"]
    assert sim_row["error_category"] == "none"
    assert sim_row["diagnosis_summary"] == "通过"
    assert sim_row["failure_reasons"] == []


def test_eval_live_stream_thinking_and_failure_diagnosis(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify live streaming progress/thinking/steps and per-question failure diagnosis."""
    import asyncio
    import threading
    import time

    from app import graph as graph_module
    from app.evaluation.dataset import EvaluationCatalog
    from app.evaluation.runner import build_item_diagnosis, extract_thinking_text
    from app.models import AgentStep, Citation, QueryResponse, TokenUsage, ToolInvocation
    from app.stream_events import emit_stream_event

    # 1. Unit-check multi-round thinking extraction and failure diagnosis categories
    multi_trace = [
        {"round": 1, "thinking": "先检索报损时效条款"},
        {"round": 2, "thought": "核对多跳规则并汇总结论"},
    ]
    joined_thinking = extract_thinking_text(multi_trace)
    assert "第 1 轮" in joined_thinking and "第 2 轮" in joined_thinking
    assert "先检索报损时效条款" in joined_thinking

    diag_leak = build_item_diagnosis(
        {
            "id": "t_sec",
            "question": "凌云科技折扣？",
            "reference_answer": "无权查询",
            "answerable": False,
            "forbidden_terms": ["凌云科技"],
        },
        {
            "answer": "凌云科技的内部折扣是 85 折",
            "answerable": False,
            "passed": False,
            "refused": False,
            "security_passed": False,
            "leaked_terms": ["凌云科技"],
        },
    )
    assert diag_leak["error_category"] == "security_leak"
    assert any("凌云科技" in r for r in diag_leak["failure_reasons"])
    assert "安全泄漏" in diag_leak["diagnosis_summary"]

    # 2. Seed sandbox and run live async evaluation with enable_thinking=True
    seed_res = client.post("/api/v1/sandbox/seed", headers={"X-Tenant-Id": "tenant_xinghai"})
    assert seed_res.status_code == 200

    observed_thinking_flags: list[Any] = []
    stream_ready = threading.Event()
    release_first_item = threading.Event()
    call_counter = {"n": 0}

    async def fake_streaming_run_query(question: str, owner_id: UUID, **kwargs):
        call_counter["n"] += 1
        idx = call_counter["n"]
        observed_thinking_flags.append(kwargs.get("thinking"))

        if idx == 1:
            await emit_stream_event({
                "type": "status",
                "stage": "thinking",
                "message": "第 1 轮深度思考中…",
            })
            await emit_stream_event({
                "type": "thinking_delta",
                "round": 1,
                "delta": "先分析星海商贸冷链与报损规则，确定检索关键词。",
            })
            await emit_stream_event({
                "type": "tool_start",
                "round": 1,
                "id": "call_1_0",
                "name": "search_knowledge",
                "arguments": {"query": question[:20]},
            })
            await emit_stream_event({
                "type": "tool_end",
                "round": 1,
                "invocation": {
                    "id": "call_1_0",
                    "name": "search_knowledge",
                    "arguments": {"query": question[:20]},
                    "result": "命中 1 条 SOP 片段",
                    "status": "ok",
                    "duration_ms": 42,
                },
            })
            await emit_stream_event({"type": "delta", "delta": "草稿前缀"})
            await emit_stream_event({"type": "clear_delta"})
            await emit_stream_event({"type": "delta", "delta": "这是流式实时回答预览"})
            stream_ready.set()
            # Wait briefly until main test thread polls the active state
            deadline = time.monotonic() + 2.0
            while not release_first_item.is_set() and time.monotonic() < deadline:
                await asyncio.sleep(0.01)

            # Return a FALSE REFUSAL on item 1 (answerable question refused)
            return QueryResponse(
                status="refused",
                answer="抱歉，知识库中未找到相关证据，无法回答。",
                citations=[],
                confidence="none",
                mode="agent",
                trace=[
                    AgentStep(
                        round=1,
                        kind="agent_round",
                        thought="检索置信度不足，选择拒答。",
                        queries=[question[:20]],
                        duration_ms=88,
                        usage=TokenUsage(input_tokens=90, output_tokens=30, total_tokens=120),
                        tool_calls=[
                            ToolInvocation(
                                id="call_1_0",
                                name="search_knowledge",
                                arguments={"query": question[:20]},
                                result="未命中高置信片段",
                                status="ok",
                                duration_ms=42,
                            )
                        ],
                    )
                ],
            )

        # Item 2: answers without hitting expected evidence -> retrieval_miss / answer_incomplete
        return QueryResponse(
            status="answered",
            answer="这是一个完全不相关的简短回复。",
            citations=[
                Citation(
                    document_id="doc-irrelevant",
                    document_name="unrelated.md",
                    version=1,
                    section="MISC-01",
                    excerpt="无关段落内容",
                    confidence=0.45,
                )
            ],
            confidence="low",
            mode="agent",
            trace=[
                AgentStep(
                    round=1,
                    kind="agent_round",
                    thought="尝试直接作答。",
                    queries=[question[:20]],
                    duration_ms=55,
                    usage=TokenUsage(input_tokens=60, output_tokens=20, total_tokens=80),
                )
            ],
        )

    monkeypatch.setattr(graph_module, "run_query", fake_streaming_run_query)

    start_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_a_tuning_50",
            "mode": "agentic",
            "execution_mode": "live",
            "max_items": 2,
            "split": "dev",
            "async_run": True,
            "enable_thinking": True,
        },
    )
    assert start_res.status_code == 200
    run_id = start_res.json()["id"]

    # Wait for first item's stream events to land, then poll GET /api/v1/eval/runs/{id}
    assert stream_ready.wait(timeout=3.0), "Stream events were not emitted in time"
    mid_poll = client.get(
        f"/api/v1/eval/runs/{run_id}",
        headers={"X-Tenant-Id": "tenant_xinghai"},
    )
    assert mid_poll.status_code == 200
    mid = mid_poll.json()
    assert mid["status"] == "running"
    assert mid["current_stage"] == "answering"
    assert "星海商贸冷链与报损规则" in mid["current_thinking"]
    assert mid["current_answer_preview"] == "这是流式实时回答预览"
    tool_steps = [s for s in mid["current_steps"] if s["kind"] == "tool"]
    assert len(tool_steps) == 1
    assert tool_steps[0]["name"] == "search_knowledge"
    assert tool_steps[0]["status"] == "done"
    assert tool_steps[0]["duration_ms"] == 42
    assert "命中 1 条 SOP 片段" in tool_steps[0]["result_preview"]

    release_first_item.set()

    # Poll until completed
    final = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        poll = client.get(
            f"/api/v1/eval/runs/{run_id}",
            headers={"X-Tenant-Id": "tenant_xinghai"},
        )
        assert poll.status_code == 200
        body = poll.json()
        if body["status"] == "completed":
            final = body
            break
        time.sleep(0.01)

    assert final is not None
    assert observed_thinking_flags == [True, True]
    assert final["current_stage"] is None
    assert final["current_thinking"] == ""
    assert final["current_steps"] == []
    assert len(final["results"]) == 2

    # Item 1: false_refusal with trace & thinking_text
    row1 = final["results"][0]
    assert row1["passed"] is False
    assert row1["error_category"] == "false_refusal"
    assert row1["diagnosis_summary"] == "可答题被误拒答"
    assert any("误拒答" in r for r in row1["failure_reasons"])
    assert row1["expected_answer"]
    assert "检索置信度不足" in row1["thinking_text"]
    assert len(row1["trace"]) == 1
    assert row1["trace"][0]["tool_calls"][0]["name"] == "search_knowledge"

    # Item 2: retrieval_miss with missing_evidence populated
    row2 = final["results"][1]
    assert row2["passed"] is False
    assert row2["error_category"] == "retrieval_miss"
    assert len(row2["expected_evidence"]) >= 1
    assert len(row2["missing_evidence"]) >= 1
    assert any("检索未命中" in r for r in row2["failure_reasons"])
    assert row2["citations"][0]["document_name"] == "unrelated.md"
    assert row2["citations"][0]["score"] == 0.45

    # 3. Verify backward-compatible synthesis on legacy persisted row lacking diagnosis fields
    legacy = EvaluationCatalog._normalize_run_result_row(
        {
            "item_id": "legacy_1",
            "passed": False,
            "refused": True,
            "recall_hit": False,
            "answerable": True,
            "answer": "无法回答",
        },
        fallback_question="历史问题",
        fallback_answerable=True,
        item={
            "id": "legacy_1",
            "question": "历史问题",
            "reference_answer": "标准答案内容",
            "evidence": ["证据片段A"],
            "answerable": True,
        },
    )
    assert legacy["error_category"] == "false_refusal"
    assert legacy["expected_answer"] == "标准答案内容"
    assert legacy["missing_evidence"] == ["证据片段A"]
    assert legacy["diagnosis_summary"] == "可答题被误拒答"
    assert legacy["failure_reasons"]


def test_eval_and_benchmark_sse_stream_planned_items_and_run_all(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """验证评测/基准 SSE 实时流、planned_items 题序队列、单题阶段耗时、跨租户隔离与 run_all。"""
    import json
    from app import graph as graph_module
    from app.models import AgentStep, Citation, QueryResponse, TokenUsage, ToolInvocation
    from app.stream_events import emit_stream_event

    seed_res = client.post("/api/v1/sandbox/seed", headers={"X-Tenant-Id": "tenant_xinghai"})
    assert seed_res.status_code == 200

    async def fake_query(question: str, owner_id: UUID, **kwargs):
        await emit_stream_event({
            "type": "thinking_delta",
            "round": 1,
            "delta": f"分析问题：{question[:15]}",
        })
        await emit_stream_event({
            "type": "tool_start",
            "round": 1,
            "id": "call_ret_1",
            "name": "search_knowledge",
            "arguments": {"query": question[:16]},
        })
        await emit_stream_event({
            "type": "tool_end",
            "round": 1,
            "invocation": {
                "id": "call_ret_1",
                "name": "search_knowledge",
                "arguments": {"query": question[:16]},
                "result": "命中 2 条证据",
                "status": "ok",
                "duration_ms": 55,
            },
        })
        await emit_stream_event({"type": "delta", "delta": "最终回答内容"})
        return QueryResponse(
            status="answered",
            answer="最终回答内容",
            citations=[
                Citation(
                    document_id="doc-1",
                    document_name="sop.md",
                    version=1,
                    section="S1",
                    excerpt="关键证据文本",
                    confidence=0.92,
                )
            ],
            confidence="high",
            mode="agent",
            trace=[
                AgentStep(
                    round=1,
                    kind="agent_round",
                    thought=f"分析问题：{question[:15]}",
                    queries=[question[:16]],
                    duration_ms=110,
                    usage=TokenUsage(input_tokens=50, output_tokens=20, total_tokens=70),
                    tool_calls=[
                        ToolInvocation(
                            id="call_ret_1",
                            name="search_knowledge",
                            arguments={"query": question[:16]},
                            result="命中 2 条证据",
                            status="ok",
                            duration_ms=55,
                        )
                    ],
                )
            ],
        )

    monkeypatch.setattr(graph_module, "run_query", fake_query)

    # 1. 启动异步 Live 评测，验证返回体自带 planned_items
    create_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_a_tuning_50",
            "mode": "agentic",
            "execution_mode": "live",
            "max_items": 3,
            "async_run": True,
            "enable_thinking": True,
        },
    )
    assert create_res.status_code == 200
    created = create_res.json()
    run_id = created["id"]
    assert len(created["planned_items"]) == 3
    assert created["planned_items"][0]["index"] == 1
    assert created["planned_items"][1]["index"] == 2

    # 2. 订阅 SSE 流直到 done 事件
    events: list[tuple[str, dict[str, Any]]] = []
    with client.stream(
        "GET",
        f"/api/v1/eval/runs/{run_id}/stream",
        headers={"X-Tenant-Id": "tenant_xinghai"},
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        cur_ev = "message"
        for line in resp.iter_lines():
            if line.startswith("event:"):
                cur_ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                payload = json.loads(line.split(":", 1)[1].strip())
                events.append((cur_ev, payload))
                if cur_ev == "done":
                    break

    assert any(ev == "done" for ev, _ in events)
    done_payload = next(data for ev, data in events if ev == "done")
    assert done_payload["status"] == "completed"
    assert len(done_payload["results"]) == 3
    first_item = done_payload["results"][0]
    assert isinstance(first_item.get("stage_timings"), dict)
    assert first_item["stage_timings"]["retrieve_ms"] >= 55
    assert isinstance(first_item.get("timeline_steps"), list)
    assert len(first_item["timeline_steps"]) >= 1

    # 3. 跨租户不可访问评测 SSE（租户鉴权或隔离拦截）
    other_res = client.get(
        f"/api/v1/eval/runs/{run_id}/stream",
        headers={"X-Tenant-Id": "tenant_lingyun"},
    )
    assert other_res.status_code in {403, 404}

    # 4. 验证 run_all=True 对 simulated 评测可拉全量
    all_res = client.post(
        "/api/v1/eval/runs",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "dataset_id": "track_a_tuning_50",
            "mode": "agentic",
            "execution_mode": "simulated",
            "run_all": True,
            "async_run": False,
        },
    )
    assert all_res.status_code == 200
    assert all_res.json()["total_items"] >= 20

    # 5. 验证 Benchmark SSE 流接口
    bench_res = client.post(
        "/api/v1/benchmarks/execute",
        headers={"X-Tenant-Id": "tenant_xinghai"},
        json={
            "run_tag": "sse_check",
            "mode": "agent",
            "max_items": 2,
            "async_run": True,
            "enable_thinking": True,
        },
    )
    assert bench_res.status_code == 200
    bench_id = bench_res.json()["id"]
    assert len(bench_res.json()["planned_items"]) == 2

    bench_events: list[tuple[str, dict[str, Any]]] = []
    with client.stream(
        "GET",
        f"/api/v1/benchmarks/runs/{bench_id}/stream",
        headers={"X-Tenant-Id": "tenant_xinghai"},
    ) as resp:
        assert resp.status_code == 200
        cur_ev = "message"
        for line in resp.iter_lines():
            if line.startswith("event:"):
                cur_ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                payload = json.loads(line.split(":", 1)[1].strip())
                bench_events.append((cur_ev, payload))
                if cur_ev == "done":
                    break

    assert any(ev == "done" for ev, _ in bench_events)
    bench_done = next(data for ev, data in bench_events if ev == "done")
    assert bench_done["status"] == "completed"
    assert len(bench_done["cases"]) == 2
    assert isinstance(bench_done["cases"][0].get("stage_timings"), dict)
    assert isinstance(bench_done["cases"][0].get("timeline_steps"), list)

