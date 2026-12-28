import asyncio
from types import SimpleNamespace
from uuid import UUID

from app.agent import AgentRunner
from app.models import Citation, DocumentChunkDetail
from app.platform.approvals import ActionApprovalService
from app.platform.business_service import BusinessDataService
from app.platform.connectors import CreateConnectorRequest, TenantConnectorService
from app.platform.data_query import DataQueryTool
from app.platform.memory_service import MemoryService
from app.tenant_context import TenantContext
from app.tools import ToolRegistry

TENANT_A_ID = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
TENANT_B_ID = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
USER_A_ID = UUID("11111111-1111-1111-1111-111111111111")
USER_B_ID = UUID("22222222-2222-2222-2222-222222222222")

FORBIDDEN_SCHEMA_KEYS = {"tenant_id", "owner_id", "role", "department_codes"}


def _tenant_ctx(
    tenant_id: UUID = TENANT_A_ID,
    user_id: UUID = USER_A_ID,
    role: str = "member",
    department_codes: tuple[str, ...] = ("ops",),
) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        tenant_slug="tenant-a" if tenant_id == TENANT_A_ID else "tenant-b",
        tenant_name="星河家居" if tenant_id == TENANT_A_ID else "灵医器械",
        user_id=user_id,
        email="alice@example.com",
        display_name="Alice",
        role=role,  # type: ignore[arg-type]
        department_codes=department_codes,
    )


def _collect_schema_keys(node) -> set[str]:
    keys: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "properties" and isinstance(v, dict):
                keys.update(v.keys())
            keys.update(_collect_schema_keys(v))
    elif isinstance(node, list):
        for item in node:
            keys.update(_collect_schema_keys(item))
    return keys


class FakeClient:
    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []

    async def choose_chat_model(self):
        return "fake-platform-model", None

    async def chat_tools(self, model, messages, tools):
        self.requests.append({"model": model, "messages": messages, "tools": tools})
        return self.turns.pop(0)


class FakeSearchTool:
    def __init__(self, results, store=None):
        self.results = list(results)
        self.queries = []
        self.store = store

    async def search(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
        self.queries.append(query)
        return self.results.pop(0) if self.results else []


class FakeVectorStore:
    def __init__(self, chunks_by_doc: dict[str, list[DocumentChunkDetail]]):
        self.chunks_by_doc = chunks_by_doc
        self.neighbor_calls: list[tuple[str, int, str, int]] = []

    def neighbor_chunks(
        self,
        document_id: str,
        owner_id: UUID,
        center_index: int,
        direction: str = "after",
        count: int = 1,
        version: int | None = None,
    ) -> list[DocumentChunkDetail]:
        self.neighbor_calls.append((document_id, center_index, direction, count))
        chunks = self.chunks_by_doc.get(document_id, [])
        if direction == "before":
            return [c for c in chunks if c.index < center_index][-count:]
        return [c for c in chunks if c.index > center_index][:count]


def test_cross_source_business_and_rag_masks_phone_and_hides_tenant_fields_from_specs():
    biz = BusinessDataService(use_memory=True)
    biz.create_record(
        str(TENANT_A_ID),
        "customers",
        {
            "name": "张三",
            "phone": "13812345678",
            "level": "VIP",
            "region": "华东-上海",
            "email": "zhangsan@example.com",
        },
        role="tenant_admin",
    )
    biz.create_record(
        str(TENANT_B_ID),
        "customers",
        {
            "name": "租户B机密客户",
            "phone": "13999998888",
            "level": "VIP",
        },
        role="tenant_admin",
    )
    data_query = DataQueryTool(biz)

    rag_citation = Citation(
        document_id="doc-policy-1",
        document_name="VIP售后规范.pdf",
        version=1,
        excerpt="VIP 客户享有 24 小时极速补发与免运费退换权益。",
        confidence=0.95,
    )
    search_tool = FakeSearchTool([[rag_citation]])
    client = FakeClient([
        {
            "role": "assistant",
            "content": "同时查询客户数据与 VIP 售后规范。",
            "tool_calls": [
                {
                    "id": "call-biz",
                    "function": {
                        "name": "query_business_data",
                        "arguments": {
                            "entity": "customers",
                            "filters": [{"field": "level", "op": "eq", "value": "VIP"}],
                        },
                    },
                },
                {
                    "id": "call-rag",
                    "function": {
                        "name": "search_knowledge",
                        "arguments": {"query": "VIP 售后权益"},
                    },
                },
            ],
        },
        {"content": "VIP 客户张三（手机号 138****5678）[D1] 享有 24 小时极速补发权益 [1]。"},
    ])

    ctx = _tenant_ctx(role="tenant_admin")
    result = asyncio.run(
        AgentRunner(client=client, tool=search_tool).run(
            "查一下我们 VIP 客户信息和售后政策",
            USER_A_ID,
            tenant_context=ctx,
            data_query_tool=data_query,
        )
    )

    assert result.status == "answered"
    assert len(result.citations) == 1
    assert result.citations[0].document_id == "doc-policy-1"

    # Verify tool invocations and strict PII masking + tenant isolation
    invocations = {inv.name: inv for inv in result.trace[0].tool_calls}
    assert "query_business_data" in invocations
    assert "search_knowledge" in invocations
    biz_output = invocations["query_business_data"].result
    assert "[D1]" in biz_output
    assert "张三" in biz_output
    assert "138****5678" in biz_output
    assert "13812345678" not in biz_output
    assert "租户B机密客户" not in biz_output
    assert "13999998888" not in biz_output

    # Verify tenant_id, owner_id, role, department_codes are NEVER exposed in any tool schema
    sent_specs = client.requests[0]["tools"]
    assert any(s["function"]["name"] == "query_business_data" for s in sent_specs)
    for spec in sent_specs:
        schema_keys = _collect_schema_keys(spec["function"]["parameters"])
        assert schema_keys.isdisjoint(FORBIDDEN_SCHEMA_KEYS), (
            f"Tool {spec['function']['name']} leaked context keys: {schema_keys & FORBIDDEN_SCHEMA_KEYS}"
        )


def test_read_context_allows_retrieved_doc_and_refuses_unauthorized_doc():
    store = FakeVectorStore(
        {
            "doc-allowed": [
                DocumentChunkDetail(index=0, page=1, section="总则", text="第一段：标准退货期限为 7 天。", confidence=0.95),
                DocumentChunkDetail(index=1, page=1, section="例外条款", text="第二段：定制商品非质量问题不支持无理由退货。", confidence=0.96),
            ],
            "doc-secret": [
                DocumentChunkDetail(index=0, page=1, section="机密", text="绝密薪酬方案", confidence=0.99),
                DocumentChunkDetail(index=1, page=1, section="机密", text="高管奖金明细", confidence=0.99),
            ],
        }
    )
    allowed_citation = Citation(
        document_id="doc-allowed",
        document_name="售后手册.pdf",
        version=1,
        excerpt="第一段：标准退货期限为 7 天。",
        confidence=0.95,
    )
    search_tool = FakeSearchTool([[allowed_citation]], store=store)
    registry = ToolRegistry(search=search_tool, vector_store=store)

    client = FakeClient([
        # Round 1: tries to read unretrieved doc BEFORE searching -> must be refused
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "rc-before-search",
                    "function": {
                        "name": "read_context",
                        "arguments": {"document_id": "doc-secret", "chunk_index": 0, "direction": "after", "count": 1},
                    },
                }
            ],
        },
        # Round 2: searches knowledge base -> unlocks doc-allowed ONLY
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "sk-1",
                    "function": {"name": "search_knowledge", "arguments": {"query": "退货期限"}},
                }
            ],
        },
        # Round 3: reads neighbor of doc-allowed (succeeds) AND doc-secret (still refused!)
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "rc-ok",
                    "function": {
                        "name": "read_context",
                        "arguments": {"document_id": "doc-allowed", "chunk_index": 0, "direction": "after", "count": 1},
                    },
                },
                {
                    "id": "rc-denied",
                    "function": {
                        "name": "read_context",
                        "arguments": {"document_id": "doc-secret", "chunk_index": 0, "direction": "after", "count": 1},
                    },
                },
            ],
        },
        {"content": "标准退货期限为 7 天 [1]，但定制商品非质量问题不支持无理由退货。"},
    ])

    result = asyncio.run(
        AgentRunner(client=client, registry=registry).run(
            "退货期限和例外条款是什么？",
            USER_A_ID,
            tenant_context=_tenant_ctx(),
        )
    )

    assert result.status == "answered"
    # Round 1 attempt on doc-secret refused
    round1_call = result.trace[0].tool_calls[0]
    assert round1_call.name == "read_context"
    assert "拒绝" in round1_call.result
    assert "高管奖金明细" not in round1_call.result

    # Round 3: doc-allowed succeeded, doc-secret still refused
    round3_calls = {inv.id: inv for inv in result.trace[2].tool_calls}
    assert "定制商品非质量问题不支持无理由退货" in round3_calls["rc-ok"].result
    assert "[S" in round3_calls["rc-ok"].result
    assert "拒绝" in round3_calls["rc-denied"].result
    assert "高管奖金明细" not in round3_calls["rc-denied"].result

    # VectorStore.neighbor_chunks was ONLY ever called for doc-allowed!
    assert store.neighbor_calls == [("doc-allowed", 0, "after", 1)]


def test_create_service_ticket_triggers_hitl_approval_with_idempotency():
    biz = BusinessDataService(use_memory=True)
    approvals = ActionApprovalService(use_memory=True)
    data_query = DataQueryTool(biz)

    ticket_args = {
        "title": "订单 A1001 破损赔付",
        "category": "售后赔付",
        "description": "外包装严重破损，客户申请退款 128 元",
        "order_id": "A1001",
        "priority": "高",
        "amount": 128.0,
        "idempotency_key": "idem-a1001-damage",
    }
    client = FakeClient([
        {
            "role": "assistant",
            "content": "提交人工审批工单。",
            "tool_calls": [
                {"id": "tk-1", "function": {"name": "create_service_ticket", "arguments": ticket_args}},
                {"id": "tk-dup", "function": {"name": "create_service_ticket", "arguments": ticket_args}},
            ],
        },
        {"content": "已为您发起服务工单审批申请 [W1]，请等待管理员审批确认。"},
    ])

    ctx = _tenant_ctx(role="tenant_admin")
    result = asyncio.run(
        AgentRunner(client=client, tool=FakeSearchTool([])).run(
            "帮我给订单 A1001 建一个破损赔付工单",
            USER_A_ID,
            tenant_context=ctx,
            data_query_tool=data_query,
            approval_service=approvals,
        )
    )

    assert result.status == "answered"
    call_1 = result.trace[0].tool_calls[0]
    call_2 = result.trace[0].tool_calls[1]
    assert "[W1]" in call_1.result
    assert "approval_id:" in call_1.result
    assert "idem-a1001-damage" in call_1.result
    assert "[W1]" in call_2.result

    # Idempotency: only 1 pending approval created, and business table was NEVER mutated directly
    pending = approvals.list_approvals(str(TENANT_A_ID))
    assert len(pending) == 1
    assert pending[0].status == "pending"
    assert pending[0].tool_name == "create_service_ticket"
    assert pending[0].idempotency_key == "idem-a1001-damage"
    assert pending[0].arguments["order_id"] == "A1001"
    assert pending[0].arguments["amount"] == 128.0
    assert biz.list_records(str(TENANT_A_ID), "service_tickets", role="tenant_admin") == []

    # Verify create_service_ticket schema never exposes tenant/user/role fields
    ticket_spec = next(
        s for s in client.requests[0]["tools"] if s["function"]["name"] == "create_service_ticket"
    )
    assert _collect_schema_keys(ticket_spec["function"]["parameters"]).isdisjoint(FORBIDDEN_SCHEMA_KEYS)


def test_agent_profile_allowlist_max_tool_calls_and_memory_injection():
    biz = BusinessDataService(use_memory=True)
    data_query = DataQueryTool(biz)
    approvals = ActionApprovalService(use_memory=True)
    connectors = TenantConnectorService(use_memory=True, block_private_ips=False)
    connectors.create_connector(
        str(TENANT_A_ID),
        CreateConnectorRequest(
            name="ERP Stock",
            base_url="https://erp.example.com",
            allowed_paths=["/api/stock"],
            allowed_methods=["GET"],
        ),
    )

    memories = MemoryService(use_memory=True)
    memories.upsert_memory(str(TENANT_A_ID), scope="tenant", key="退货口径", content="VIP 客户免退货运费")
    memories.upsert_memory(
        str(TENANT_A_ID),
        scope="user",
        user_id=str(USER_A_ID),
        key="输出偏好",
        content="回答请使用简洁条目",
    )
    memories.upsert_memory(
        str(TENANT_A_ID),
        scope="user",
        user_id=str(USER_B_ID),
        key="他人隐私",
        content="绝不能泄漏给用户A",
    )
    memories.upsert_memory(
        str(TENANT_B_ID),
        scope="tenant",
        key="跨租户记忆",
        content="租户B专属配置",
    )

    # 1) Profile restricted to knowledge_search ONLY + custom system_prompt + max_tool_calls=1
    kb_only_profile = SimpleNamespace(
        id="prof-kb",
        name="纯知识顾问",
        system_prompt="你是合规知识顾问，仅依据知识库作答。",
        tools=["knowledge_search"],
        max_tool_calls=1,
    )
    client_1 = FakeClient([
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "function": {"name": "search_knowledge", "arguments": {"query": "退货"}}},
            ],
        },
        {"content": "已按合规制度整理 [1]。"},
    ])
    c1 = Citation(
        document_id="doc-1",
        document_name="合规手册.pdf",
        version=1,
        excerpt="退货需保留原始包装。",
        confidence=0.92,
    )
    ctx = _tenant_ctx(role="tenant_admin")
    res_1 = asyncio.run(
        AgentRunner(client=client_1, tool=FakeSearchTool([[c1]])).run(
            "帮我查退货规范并写日报",
            USER_A_ID,
            tenant_context=ctx,
            agent_profile=kb_only_profile,
            data_query_tool=data_query,
            approval_service=approvals,
            connector_service=connectors,
            memory_service=memories,
        )
    )

    assert res_1.status == "answered"
    # Tool allowlist enforced strictly (write_report excluded even though question mentions 日报!)
    sent_names_1 = {spec["function"]["name"] for spec in client_1.requests[0]["tools"]}
    assert sent_names_1 == {"search_knowledge", "list_documents", "read_context"}

    # max_tool_calls=1 enforced -> final turn receives empty tools list and budget_exhausted note
    assert client_1.requests[-1]["tools"] == []
    assert res_1.trace[-1].note == "budget_exhausted"

    # Custom system_prompt composed cleanly in system message; dynamic memory injected into user block only
    sys_msg = client_1.requests[0]["messages"][0]["content"]
    user_msg = client_1.requests[0]["messages"][1]["content"]
    assert "你是合规知识顾问" in sys_msg
    assert "VIP 客户免退货运费" not in sys_msg
    assert "回答请使用简洁条目" not in sys_msg
    assert "VIP 客户免退货运费" in user_msg
    assert "回答请使用简洁条目" in user_msg
    assert "绝不能泄漏给用户A" not in user_msg
    assert "租户B专属配置" not in user_msg

    # 2) Profile enabling business_query + workflow_action + external_connector (NO knowledge_search)
    ops_profile = SimpleNamespace(
        id="prof-ops",
        name="业务运营助手",
        system_prompt="你是业务运营助手。",
        tools=["business_query", "workflow_action", "external_connector"],
        max_tool_calls=4,
    )
    client_2 = FakeClient([{"content": "好的，已就绪。"}])
    res_2 = asyncio.run(
        AgentRunner(client=client_2, tool=FakeSearchTool([])).run(
            "当前有哪些可用能力？",
            USER_A_ID,
            tenant_context=ctx,
            agent_profile=ops_profile,
            data_query_tool=data_query,
            approval_service=approvals,
            connector_service=connectors,
            memory_service=memories,
        )
    )

    assert res_2.status == "answered"
    sent_names_2 = {spec["function"]["name"] for spec in client_2.requests[0]["tools"]}
    assert sent_names_2 == {
        "query_business_data",
        "create_service_ticket",
        "write_report",
        "connector_erp_stock",
    }
    assert "search_knowledge" not in sent_names_2
    assert "list_documents" not in sent_names_2
    assert "read_context" not in sent_names_2


def test_data_query_search_and_dict_filters_for_seeded_xinghai_and_tenant_isolation():
    from app.routers.platform import (
        PlatformRuntime,
        _load_seed_sandbox_module,
        _seed_tenant_business_rows,
    )

    runtime = PlatformRuntime.create(use_memory=True)
    seed_data = _load_seed_sandbox_module().build_sandbox_seed_data()
    _seed_tenant_business_rows(runtime, "tenant_xinghai", seed_data["data"]["tenant_xinghai"])
    _seed_tenant_business_rows(runtime, "tenant_lingyun", seed_data["data"]["tenant_lingyun"])

    # 1. Product search by Chinese name returns ¥599 row with [D1], scoped to tenant_xinghai
    xh_tool = runtime.data_query.as_structured_tool("tenant_xinghai", "member", ("dept_cs",))
    prod_out = asyncio.run(
        xh_tool.ainvoke({"entity": "products", "search": "星海Pro无线降噪耳机"})
    )
    assert "[D1]" in prod_out
    assert "XH-3C-001" in prod_out
    assert "599.0" in prod_out
    assert "凌云医用血氧仪" not in prod_out
    assert "18000" not in prod_out

    # 2. Order lookup via dict shorthand filters={"order_id": "A1024"} returns Xinghai's ¥599 order only
    order_out = asyncio.run(
        xh_tool.ainvoke({"entity": "orders", "filters": {"order_id": "A1024"}})
    )
    assert "[D2]" in order_out
    assert "A1024" in order_out
    assert "599.0" in order_out
    assert "星海Pro无线降噪耳机" in order_out
    assert "凌云医用血氧仪" not in order_out
    assert "18000" not in order_out

    # 3. Tool schema clearly advertises all 9 entities and search/filters without leaking tenant fields
    from app.tools import tool_spec

    spec = tool_spec(xh_tool)
    desc = spec["function"]["description"]
    for entity in (
        "products",
        "customers",
        "orders",
        "inventory",
        "shipments",
        "after_sales",
        "promotions",
        "reviews",
        "service_tickets",
    ):
        assert entity in desc
    props = spec["function"]["parameters"]["properties"]
    assert "search" in props
    assert "filters" in props
    assert _collect_schema_keys(spec["function"]["parameters"]).isdisjoint(FORBIDDEN_SCHEMA_KEYS)


def test_empty_kb_agent_still_answers_business_ledger_query_via_data_query_tool():
    from app.routers.platform import (
        PlatformRuntime,
        _load_seed_sandbox_module,
        _seed_tenant_business_rows,
    )

    runtime = PlatformRuntime.create(use_memory=True)
    seed_data = _load_seed_sandbox_module().build_sandbox_seed_data()
    _seed_tenant_business_rows(runtime, str(TENANT_A_ID), seed_data["data"]["tenant_xinghai"])

    class EmptyCatalog:
        def ready_document_scopes(self, _owner_id, _doc_ids=None, _kb_ids=None):
            return []

    class EmptyRetriever:
        catalog = EmptyCatalog()

    class EmptySearchTool(FakeSearchTool):
        retriever = EmptyRetriever()

    client = FakeClient([
        {
            "role": "assistant",
            "content": "优先查询业务台账商品价格。",
            "tool_calls": [
                {
                    "id": "biz-price-1",
                    "function": {
                        "name": "query_business_data",
                        "arguments": {"entity": "products", "search": "星海Pro无线降噪耳机"},
                    },
                }
            ],
        },
        {"content": "星海Pro无线降噪耳机（SKU: XH-3C-001）的售价为 ¥599.0 [D1]。"},
    ])

    alias_profile = SimpleNamespace(
        id="prof-alias",
        name="台账分析助手",
        system_prompt="",
        tools=["rag", "data_query", "approval", "memory_recall"],
        max_tool_calls=4,
    )

    result = asyncio.run(
        AgentRunner(client=client, tool=EmptySearchTool([])).run(
            "查询 星海Pro无线降噪耳机价格",
            USER_A_ID,
            tenant_context=_tenant_ctx(role="tenant_admin"),
            agent_profile=alias_profile,
            data_query_tool=runtime.data_query,
            approval_service=runtime.approval_service,
        )
    )

    assert result.status == "answered"
    assert "599" in result.answer
    sent_names = {spec["function"]["name"] for spec in client.requests[0]["tools"]}
    assert "query_business_data" in sent_names
    assert "create_service_ticket" in sent_names
    assert "search_knowledge" not in sent_names
    sys_msg = client.requests[0]["messages"][0]["content"]
    assert "query_business_data" in sys_msg


def test_chat_messages_endpoint_wires_tenant_agent_id_and_rejects_cross_tenant_agent(monkeypatch):
    from datetime import datetime, timezone
    from uuid import uuid4

    from fastapi.testclient import TestClient

    from app.auth import AuthenticatedUser, require_user
    from app.main import app
    from app.models import (
        ChatMessage,
        ConversationDetail,
        ConversationSummary,
        QueryResponse,
    )
    from app.routers.platform import (
        PlatformRuntime,
        _load_seed_sandbox_module,
        _seed_tenant_business_rows,
    )

    runtime = PlatformRuntime.create(use_memory=True)
    user = AuthenticatedUser(id=USER_A_ID, email="alice@example.com", display_name="Alice")
    other_user = AuthenticatedUser(id=USER_B_ID, email="bob@example.com", display_name="Bob")

    xh_tenant = runtime.tenant_catalog.create_tenant(
        slug="tenant_xinghai", name="星海商贸", owner=user
    )
    ly_tenant = runtime.tenant_catalog.create_tenant(
        slug="tenant_lingyun", name="凌云医疗科技", owner=other_user
    )
    xh_tid = str(xh_tenant["id"])
    ly_tid = str(ly_tenant["id"])

    seed_data = _load_seed_sandbox_module().build_sandbox_seed_data()
    _seed_tenant_business_rows(runtime, xh_tid, seed_data["data"]["tenant_xinghai"])
    _seed_tenant_business_rows(runtime, ly_tid, seed_data["data"]["tenant_lingyun"])

    xh_agents = runtime.agent_service.ensure_defaults(xh_tid)
    ly_agents = runtime.agent_service.ensure_defaults(ly_tid)
    analyst = next(a for a in xh_agents if a.slug == "biz-analyst")
    lingyun_agent = ly_agents[0]

    conv_id = UUID("33333333-3333-3333-3333-333333333333")
    now = datetime.now(timezone.utc)
    conv_summary = ConversationSummary(
        id=conv_id, title="业务问答", created_at=now, updated_at=now
    )

    class StubChatCatalog:
        def get_conversation(self, cid, owner_id):
            if cid != conv_id or owner_id != USER_A_ID:
                return None
            return ConversationDetail(
                **conv_summary.model_dump(),
                summary="",
                messages=[],
                selected_document_ids=[],
                knowledge_base_ids=[],
            )

        def start_turn(self, cid, owner_id, question):
            return (
                conv_summary,
                ChatMessage(
                    id=uuid4(),
                    conversation_id=cid,
                    role="user",
                    content=question,
                    status="completed",
                    created_at=now,
                ),
                ChatMessage(
                    id=uuid4(),
                    conversation_id=cid,
                    role="assistant",
                    content="",
                    status="pending",
                    created_at=now,
                ),
            )

        def finish_turn(self, assistant_id, owner_id, content, citations, confidence="none", trace=None):
            return ChatMessage(
                id=assistant_id,
                conversation_id=conv_id,
                role="assistant",
                content=content,
                status="completed",
                citations=citations,
                confidence=confidence,
                created_at=now,
            )

        def fail_turn(self, assistant_id, owner_id, error):
            return ChatMessage(
                id=assistant_id,
                conversation_id=conv_id,
                role="assistant",
                content="",
                status="failed",
                error=error,
                created_at=now,
            )

    captured: dict[str, object] = {}

    async def fake_run_query(question, owner_id, document_ids=None, *args, **kwargs):
        captured["question"] = question
        captured["owner_id"] = owner_id
        captured.update(kwargs)
        return QueryResponse(
            status="answered",
            answer="星海Pro无线降噪耳机售价 ¥599.0 [D1]。",
            citations=[],
            confidence="high",
            mode="agent",
        )

    monkeypatch.setattr("app.main.chat_catalog", StubChatCatalog())
    monkeypatch.setattr("app.main.get_platform_runtime", lambda: runtime)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    app.dependency_overrides[require_user] = lambda: user
    try:
        client = TestClient(app)

        # 1. Valid X-Tenant-Id + agent_id forwards full platform bindings to run_query
        resp = client.post(
            f"/rag/conversations/{conv_id}/messages",
            headers={"X-Tenant-Id": "tenant_xinghai"},
            json={"question": "查询 星海Pro无线降噪耳机价格", "agent_id": analyst.id},
        )
        assert resp.status_code == 200
        assert captured["tenant_context"] is not None
        assert str(captured["tenant_context"].tenant_id) == xh_tid
        assert captured["agent_profile"] is not None
        assert captured["agent_profile"].id == analyst.id
        assert captured["agent_profile"].slug == "biz-analyst"
        assert captured["agent_profile"].mode == "agentic"
        assert captured["data_query_tool"] is runtime.data_query
        assert captured["approval_service"] is runtime.approval_service
        assert captured["connector_service"] is runtime.connector_service
        assert captured["memory_service"] is runtime.memory_service

        # 2. Selecting an agent_id belonging to another tenant returns 404
        cross_agent = client.post(
            f"/rag/conversations/{conv_id}/messages",
            headers={"X-Tenant-Id": "tenant_xinghai"},
            json={"question": "跨租户智能体测试", "agent_id": lingyun_agent.id},
        )
        assert cross_agent.status_code == 404

        # 3. Requesting an unauthorized X-Tenant-Id returns 403
        cross_tenant = client.post(
            f"/rag/conversations/{conv_id}/messages",
            headers={"X-Tenant-Id": "tenant_lingyun"},
            json={"question": "跨租户访问测试"},
        )
        assert cross_tenant.status_code == 403
    finally:
        app.dependency_overrides.pop(require_user, None)


def test_run_query_dispatches_mode_from_agent_profile_and_forwards_platform_params(monkeypatch):
    from app.graph import run_query
    from app.models import QueryResponse

    captured: dict[str, object] = {}

    async def fake_agent_run(self, question, owner_id, *args, **kwargs):
        captured["path"] = "agent"
        captured["kwargs"] = kwargs
        return QueryResponse(status="answered", answer="agent ok", mode="agent")

    async def fake_pipeline(*args, **kwargs):
        captured["path"] = "pipeline"
        return QueryResponse(status="answered", answer="pipeline ok", mode="pipeline")

    monkeypatch.setattr("app.graph.AgentRunner.run", fake_agent_run)
    monkeypatch.setattr("app.graph._run_pipeline", fake_pipeline)

    ctx = _tenant_ctx(role="tenant_admin")
    biz = DataQueryTool(BusinessDataService(use_memory=True))
    approvals = ActionApprovalService(use_memory=True)
    connectors = TenantConnectorService(use_memory=True, block_private_ips=False)
    memories = MemoryService(use_memory=True)

    # 1. agent_profile.mode == "agentic" dispatches to AgentRunner with all platform params
    agentic_profile = SimpleNamespace(id="ag-1", mode="agentic", tools=["rag", "biz_query"])
    res1 = asyncio.run(
        run_query(
            "查价格",
            USER_A_ID,
            tenant_context=ctx,
            agent_profile=agentic_profile,
            data_query_tool=biz,
            approval_service=approvals,
            connector_service=connectors,
            memory_service=memories,
        )
    )
    assert res1.mode == "agent"
    assert captured["path"] == "agent"
    assert captured["kwargs"]["tenant_context"] is ctx
    assert captured["kwargs"]["agent_profile"] is agentic_profile
    assert captured["kwargs"]["data_query_tool"] is biz
    assert captured["kwargs"]["approval_service"] is approvals
    assert captured["kwargs"]["connector_service"] is connectors
    assert captured["kwargs"]["memory_service"] is memories

    # 2. agent_profile.mode == "pipeline" dispatches to fixed pipeline
    captured.clear()
    pipeline_profile = SimpleNamespace(id="ag-2", mode="pipeline", tools=["rag"])
    res2 = asyncio.run(
        run_query(
            "查规范",
            USER_A_ID,
            tenant_context=ctx,
            agent_profile=pipeline_profile,
        )
    )
    assert res2.mode == "pipeline"
    assert captured["path"] == "pipeline"
