import asyncio
from uuid import UUID

from app.agent import AgentRunner
from app.graph import run_query
from app.models import Citation
from app.settings import settings

OWNER = UUID("11111111-1111-1111-1111-111111111111")


def citation(text: str, score: float = 0.9) -> Citation:
    return Citation(document_id="doc-1", document_name="handbook.pdf", version=1, excerpt=text, confidence=score)


def tool_turn(*queries: str) -> dict:
    return {
        "role": "assistant",
        "content": "需要查资料。",
        "tool_calls": [{"function": {"name": "search_knowledge", "arguments": {"query": query}}} for query in queries],
    }


class FakeClient:
    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []

    async def choose_chat_model(self):
        return "fake-model", None

    async def chat_tools(self, model, messages, tools):
        self.requests.append({"messages": messages, "tools": tools})
        return self.turns.pop(0)


class FakeTool:
    def __init__(self, results):
        self.results = list(results)
        self.queries = []

    async def search(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
        self.queries.append(query)
        return self.results.pop(0) if self.results else []


def test_tool_budget_is_enforced_and_forces_an_answer_without_tools(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 2)
    monkeypatch.setattr(settings, "agent_stop_after_empty_searches", 5)
    tool = FakeTool([[citation("a")], [citation("b")]])
    client = FakeClient([tool_turn("q1"), tool_turn("q2"), {"content": "最终答案 [1][2]"}])

    result = asyncio.run(AgentRunner(client=client, tool=tool).run("问题", OWNER))

    assert tool.queries == ["q1", "q2"]
    assert client.requests[-1]["tools"] == []
    assert result.status == "answered"
    assert result.mode == "agent"
    assert [item.excerpt for item in result.citations] == ["a", "b"]
    assert result.trace[-1].note == "budget_exhausted"


def test_parallel_tool_calls_share_the_budget_and_keep_stable_numbering(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 2)
    tool = FakeTool([[citation("甲")], [citation("乙")]])
    client = FakeClient([tool_turn("q1", "q2"), {"content": "答案 [1][2]"}])

    result = asyncio.run(AgentRunner(client=client, tool=tool).run("比较题", OWNER))

    assert tool.queries == ["q1", "q2"]
    assert [item.excerpt for item in result.citations] == ["甲", "乙"]
    assert "[1]" in client.requests[-1]["messages"][-3]["content"]
    assert "[2]" in client.requests[-1]["messages"][-2]["content"]


def test_repeated_evidence_is_deduplicated(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 3)
    same = citation("同一段资料")
    tool = FakeTool([list([same]), list([citation("同一段资料")])])
    client = FakeClient([tool_turn("q1"), tool_turn("q2"), tool_turn("q3"), {"content": "答案 [1]"}])

    result = asyncio.run(AgentRunner(client=client, tool=tool).run("问题", OWNER))

    assert [item.excerpt for item in result.citations] == ["同一段资料"]
    assert result.trace[1].new_evidence == 0
    assert result.trace[1].note == "no_new_evidence"


def test_agent_answers_directly_without_searching_for_general_queries():
    tool = FakeTool([])
    client = FakeClient([{"content": "你好！有什么我可以帮你的？"}])

    result = asyncio.run(AgentRunner(client=client, tool=tool).run("halo", OWNER))

    assert result.status == "answered"
    assert result.answer == "你好！有什么我可以帮你的？"
    assert result.citations == []
    assert result.confidence == "none"
    assert tool.queries == []


def test_agent_refuses_when_knowledge_search_returns_no_evidence(monkeypatch):
    monkeypatch.setattr(settings, "agent_stop_after_empty_searches", 3)
    tool = FakeTool([[]])
    client = FakeClient([tool_turn("公司报销标准"), {"content": "这个我知道，答案是四十二。"}])

    result = asyncio.run(AgentRunner(client=client, tool=tool).run("公司报销标准是多少？", OWNER))

    assert tool.queries == ["公司报销标准"]
    assert result.status == "refused"
    assert result.reason == "insufficient_evidence"
    assert result.citations == []


def test_agent_invokes_non_search_tools_and_answers_without_rag_refusal(monkeypatch):
    monkeypatch.setattr(settings, "agent_stop_after_empty_searches", 1)

    class StubDoc:
        document_id = "doc-1"
        document_name = "发布手册.pdf"
        status = "ready"
        knowledge_base_id = None
        knowledge_base_name = "默认知识库"
        page_count = 5
        chunk_count = 12

    class StubCatalog:
        def list_documents(self, _owner_id):
            return [StubDoc()]

    from app.tools import ToolRegistry

    registry = ToolRegistry(search=FakeTool([]), catalog=StubCatalog())
    client = FakeClient([
        {
            "content": "",
            "tool_calls": [
                {"id": "c-list", "function": {"name": "list_documents", "arguments": {}}},
                {
                    "id": "c-report",
                    "function": {
                        "name": "write_report",
                        "arguments": {"kind": "daily", "date": "2026-12-18", "done": ["完成 Agent 改造"]},
                    },
                },
            ],
        },
        {"content": "你当前有 1 份文档《发布手册.pdf》，今天的日报也已整理完成。"},
    ])

    result = asyncio.run(AgentRunner(client=client, registry=registry).run("我有哪些文档并帮我写日报", OWNER))

    assert result.status == "answered"
    assert "发布手册.pdf" in result.answer
    assert result.citations == []
    assert [inv.name for inv in result.trace[0].tool_calls] == ["list_documents", "write_report"]
    assert all(inv.status == "ok" for inv in result.trace[0].tool_calls)
    assert "# 日报 · 2026-12-18" in result.trace[0].tool_calls[1].result


def test_agent_omits_search_tool_when_scope_has_no_ready_documents():
    class EmptyCatalog:
        def ready_document_scopes(self, _owner_id, _doc_ids=None, _kb_ids=None):
            return []

    class EmptyRetriever:
        catalog = EmptyCatalog()

    class EmptySearchTool(FakeTool):
        retriever = EmptyRetriever()

    client = FakeClient([{"content": "你好！直接回答即可。"}])
    result = asyncio.run(AgentRunner(client=client, tool=EmptySearchTool([])).run("halo", OWNER))

    assert result.status == "answered"
    sent_tool_names = [spec["function"]["name"] for spec in client.requests[0]["tools"]]
    assert "search_knowledge" not in sent_tool_names
    assert "list_documents" in sent_tool_names
    # Report schema is large and only attached when the user mentions reports.
    assert "write_report" not in sent_tool_names


def test_agent_streams_direct_answer_live_and_clears_pre_tool_thought():
    from app.stream_events import reset_stream_callback, set_stream_callback

    events: list[dict] = []

    async def on_event(event: dict) -> None:
        events.append(event)

    class StreamingClient:
        def __init__(self, turns):
            self.turns = list(turns)
            self.stream_calls = 0

        async def choose_chat_model(self):
            return "qwen4:latest", None

        async def chat_tools_stream(self, _model, _messages, _tools, on_delta=None):
            self.stream_calls += 1
            turn = self.turns.pop(0)
            for piece in turn.get("stream_chunks", []):
                if on_delta is not None:
                    await on_delta(piece)
            return {
                "content": "".join(turn.get("stream_chunks", [])),
                "tool_calls": turn.get("tool_calls", []),
                "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "estimated": False},
                "duration_ms": 12,
            }

    # 1. Direct greeting streams once without duplicate delta or extra LLM call.
    token = set_stream_callback(on_event)
    try:
        client = StreamingClient([{"stream_chunks": ["你好", "！"]}])
        res = asyncio.run(AgentRunner(client=client, tool=FakeTool([])).run("halo", OWNER))
    finally:
        reset_stream_callback(token)

    assert res.status == "answered"
    assert res.answer == "你好！"
    assert client.stream_calls == 1
    assert [e["delta"] for e in events if e["type"] == "delta"] == ["你好", "！"]

    # 2. Pre-tool thought triggers clear_delta before retrieval and final streamed answer.
    events.clear()
    token = set_stream_callback(on_event)
    try:
        client = StreamingClient([
            {
                "stream_chunks": ["我先查一下。"],
                "tool_calls": [{"function": {"name": "search_knowledge", "arguments": {"query": "规范"}}}],
            },
            {"stream_chunks": ["根据文档", " [1]。"]},
        ])
        res = asyncio.run(AgentRunner(client=client, tool=FakeTool([[citation("规范内容")]])).run("规范是什么？", OWNER))
    finally:
        reset_stream_callback(token)

    assert res.status == "answered"
    assert client.stream_calls == 2
    assert any(e["type"] == "clear_delta" for e in events)
    clear_idx = next(i for i, e in enumerate(events) if e["type"] == "clear_delta")
    post_clear_deltas = [e["delta"] for e in events[clear_idx + 1 :] if e["type"] == "delta"]
    assert post_clear_deltas == ["根据文档", " [1]。"]


def test_agent_emits_live_thinking_tool_events_and_persists_thought():
    from app.stream_events import reset_stream_callback, set_stream_callback

    events: list[dict] = []

    async def on_event(event: dict) -> None:
        events.append(event)

    class ThinkingStreamingClient:
        def __init__(self):
            self.turn = 0
            self.seen_thinking: list[bool | None] = []

        async def choose_chat_model(self):
            return "qwen3.5:4b", None

        async def chat_tools_stream(self, _model, _messages, _tools, on_delta=None, on_thinking=None, *, thinking=None):
            self.turn += 1
            self.seen_thinking.append(thinking)
            if self.turn == 1:
                if on_thinking:
                    await on_thinking("需要查发布规范")
                return {
                    "content": "",
                    "thinking": "需要查发布规范",
                    "tool_calls": [{"id": "tc-1", "function": {"name": "search_knowledge", "arguments": {"query": "发布规范"}}}],
                    "usage": {"input_tokens": 50, "output_tokens": 10, "total_tokens": 60, "estimated": False},
                    "duration_ms": 20,
                }
            if on_thinking:
                await on_thinking("已找到依据，整理正文")
            if on_delta:
                await on_delta("请按规范执行 [1]。")
            return {
                "content": "请按规范执行 [1]。",
                "thinking": "已找到依据，整理正文",
                "tool_calls": [],
                "usage": {"input_tokens": 90, "output_tokens": 15, "total_tokens": 105, "estimated": False},
                "duration_ms": 25,
            }

    token = set_stream_callback(on_event)
    try:
        client = ThinkingStreamingClient()
        result = asyncio.run(
            AgentRunner(client=client, tool=FakeTool([[citation("发布规范原文")]])).run(
                "发布规范是什么？",
                OWNER,
                thinking=True,
            )
        )
    finally:
        reset_stream_callback(token)

    assert client.seen_thinking == [True, True]
    assert result.status == "answered"
    assert result.trace[0].thought == "需要查发布规范"
    assert result.trace[1].thought == "已找到依据，整理正文"
    event_types = [e["type"] for e in events]
    assert "thinking_delta" in event_types
    assert "tool_start" in event_types
    assert "tool_end" in event_types
    assert "step" in event_types
    assert [e["delta"] for e in events if e["type"] == "thinking_delta"] == [
        "需要查发布规范",
        "已找到依据，整理正文",
    ]


def test_consecutive_empty_searches_stop_the_loop(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 6)
    monkeypatch.setattr(settings, "agent_stop_after_empty_searches", 1)
    tool = FakeTool([[]])

    result = asyncio.run(AgentRunner(client=FakeClient([tool_turn("q1")]), tool=tool).run("问题", OWNER))

    assert tool.queries == ["q1"]
    assert result.status == "refused"
    assert result.trace[-1].note == "no_new_evidence"


def test_agent_failure_degrades_to_the_fixed_pipeline(monkeypatch):
    async def broken_agent(*_args, **_kwargs):
        raise RuntimeError("model does not support tools")

    async def fake_retrieve(self, question, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
        return [citation("发布前必须提交检查表")]

    async def fake_choose(self):
        return "chat-model", None

    async def fake_chat(self, model, system, prompt):
        return "需要提交检查表。[1]"

    monkeypatch.setattr("app.graph.AgentRunner.run", broken_agent)
    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", fake_retrieve)
    monkeypatch.setattr("app.graph.OllamaClient.choose_chat_model", fake_choose)
    monkeypatch.setattr("app.graph.OllamaClient.chat", fake_chat)

    result = asyncio.run(run_query("发布需要哪些材料？", OWNER, mode="agent"))

    assert result.mode == "pipeline"
    assert result.status == "answered"
    assert result.trace[0].note == "pipeline_fallback"


def test_agent_excludes_citations_beyond_tool_result_budget(monkeypatch):
    monkeypatch.setattr(settings, "agent_tool_result_chars", 40)
    monkeypatch.setattr(settings, "agent_max_tool_calls", 1)
    c1 = citation("a" * 80)
    c2 = citation("b" * 80)
    tool = FakeTool([[c1, c2]])
    client = FakeClient([tool_turn("q1"), {"content": "回答 [1]"}])

    result = asyncio.run(AgentRunner(client=client, tool=tool).run("问题", OWNER))

    assert result.status == "answered"
    assert [item.excerpt for item in result.citations] == [c1.excerpt]


def test_agent_search_error_does_not_force_insufficient_evidence_refusal():
    class ErrorTool:
        async def search(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
            raise RuntimeError("transient backend timeout")

    client = FakeClient([tool_turn("q1"), {"content": "检索暂时失败，请稍后重试。"}])
    result = asyncio.run(AgentRunner(client=client, tool=ErrorTool()).run("问题", OWNER))

    assert result.status == "answered"
    assert result.reason != "insufficient_evidence"
    assert result.trace[0].tool_calls[0].status == "error"


def test_agent_only_checks_current_question_for_report_tool():
    tool = FakeTool([])
    client = FakeClient([{"content": "好的。"}])

    asyncio.run(
        AgentRunner(client=client, tool=tool).run(
            "帮我润色这句话",
            OWNER,
            prompt_history="用户：刚才写了一份周报 report",
        )
    )

    sent_tool_names = [spec["function"]["name"] for spec in client.requests[0]["tools"]]
    assert "write_report" not in sent_tool_names


def test_agent_uses_search_with_report_and_project_platform_blocks_ssrf(monkeypatch):
    from app.retrieval import RetrievalReport
    from app.tools import KnowledgeSearchTool, project_platform

    report_obj = RetrievalReport(
        strategy="hybrid",
        channels={"vector": 1},
        expanded_queries=["q1"],
        fused_candidates=1,
        rerank_strategy="rrf",
    )

    class StubRetriever:
        def __init__(self):
            self.last_report = report_obj

        async def retrieve(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
            return [citation("报告测试资料")]

    search_tool = KnowledgeSearchTool(retriever=StubRetriever())
    found, report = asyncio.run(search_tool.search_with_report("q1", OWNER))
    assert len(found) == 1
    assert report == report_obj

    monkeypatch.setattr(settings, "agent_project_platform_url", "https://platform.internal")
    monkeypatch.setattr(settings, "agent_project_platform_token", "secret-token")
    res = asyncio.run(project_platform(path="http://evil.example/steal"))
    assert "不允许跳转到外部地址" in res


def test_extract_multiclause_subqueries_handles_enumerated_and_simple_questions():
    from app.agent import _extract_multiclause_subqueries

    # 1. `从…、…、…到…` 4-hop question skips a focused existing clause and keeps uncovered hops.
    q_cold = (
        "VIP客户购买生鲜冷链商品签收时发现冰袋完全融化且箱温高于8℃，"
        "从报损时效、基础赔付比例、VIP上浮系数到客诉升级后的最高无门槛券额度，完整处理标准是什么？"
    )
    subs_after_focused = _extract_multiclause_subqueries(q_cold, ["生鲜冷链 报损时效"], max_extra=4)
    assert len(subs_after_focused) == 3
    assert all("报损时效" not in q for q in subs_after_focused)
    assert any("基础赔付比例" in q for q in subs_after_focused)
    assert any("VIP上浮系数" in q for q in subs_after_focused)
    assert any("最高无门槛券额度" in q for q in subs_after_focused)

    # 2. An omnibus query stuffing all clauses still triggers dedicated per-clause fan-out.
    subs_after_omnibus = _extract_multiclause_subqueries(
        q_cold,
        ["生鲜冷链 报损时效 基础赔付比例 VIP上浮系数 客诉升级后的最高无门槛券额度"],
        max_extra=4,
    )
    assert len(subs_after_omnibus) == 4

    # 3. `、` + `以及` + `分别` enumeration extracts all 4 clauses with shared topic prefix.
    q_travel = "企业差旅报销中，交通标准、住宿上限、餐补额度以及超标审批流程分别是什么？"
    subs_travel = _extract_multiclause_subqueries(q_travel, ["差旅报销 交通标准"], max_extra=3)
    assert len(subs_travel) == 3
    assert any("住宿上限" in q and "差旅报销" in q for q in subs_travel)
    assert any("餐补额度" in q for q in subs_travel)
    assert any("超标审批流程" in q for q in subs_travel)

    # 4. Simple single-clause / non-enumerated questions MUST return [].
    assert _extract_multiclause_subqueries("星海商贸常规标品的无理由退货期限是几天？从什么时候开始计算？", []) == []
    assert _extract_multiclause_subqueries("退货期限和例外条款是什么？", []) == []
    assert _extract_multiclause_subqueries("公司报销标准是多少？", []) == []
    assert _extract_multiclause_subqueries("问题", []) == []


def test_agent_round1_multiclause_fanout_and_early_convergence(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 6)

    q_cold = (
        "VIP客户购买生鲜冷链商品签收时发现冰袋完全融化且箱温高于8℃，"
        "从报损时效、基础赔付比例、VIP上浮系数到客诉升级后的最高无门槛券额度，完整处理标准是什么？"
    )

    class RoutingSearchTool:
        def __init__(self):
            self.queries: list[str] = []

        async def search(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
            self.queries.append(query)
            if "报损时效" in query:
                return [
                    Citation(
                        document_id="doc-sop",
                        document_name="01_after_sales_sop_v2.md",
                        version=1,
                        section="生鲜冷链报损",
                        excerpt="XH-004 生鲜冷链签收后48小时内提交腐损或融化报损申请。",
                        confidence=0.86,
                    )
                ]
            if "基础赔付比例" in query:
                return [
                    Citation(
                        document_id="doc-sop",
                        document_name="01_after_sales_sop_v2.md",
                        version=1,
                        section="冷链赔付",
                        excerpt="冰袋完全融化且箱温高于8℃按基础赔付比例30%赔付。",
                        confidence=0.84,
                    )
                ]
            if "VIP上浮系数" in query:
                return [
                    Citation(
                        document_id="doc-vip",
                        document_name="02_vip_rights.md",
                        version=1,
                        section="VIP赔付上浮",
                        excerpt="VIP客户冷链赔付适用1.5倍上浮系数。",
                        confidence=0.88,
                    )
                ]
            if "无门槛券" in query:
                return [
                    Citation(
                        document_id="doc-vip",
                        document_name="02_vip_rights.md",
                        version=1,
                        section="客诉升级",
                        excerpt="客诉升级后最高可发200元无门槛券。",
                        confidence=0.82,
                    )
                ]
            return [
                Citation(
                    document_id="doc-sop",
                    document_name="01_after_sales_sop_v2.md",
                    version=1,
                    section="总则",
                    excerpt="生鲜冷链商品异常按专项标准处理。",
                    confidence=0.72,
                )
            ]

    tool = RoutingSearchTool()
    # Even if the model would otherwise emit a redundant Round 2 search, fast convergence
    # routes directly to finish with tools=[] right after Round 1 parallel fan-out.
    client = FakeClient([
        tool_turn("生鲜冷链 冰袋融化 完整处理标准"),
        {"content": "完整标准：48小时报损 [2]，基础30% [3]，VIP 1.5倍 [4]，最高200元券 [5]。"},
    ])

    result = asyncio.run(AgentRunner(client=client, tool=tool).run(q_cold, OWNER))

    assert result.status == "answered"
    assert len(client.requests) == 2
    assert client.requests[-1]["tools"] == []
    assert len(tool.queries) == 5
    assert any("报损时效" in q for q in tool.queries)
    assert any("最高无门槛券额度" in q for q in tool.queries)
    assert len(result.citations) >= 4
    assert any("XH-004" in c.excerpt for c in result.citations)
    assert result.trace[-1].note == "sufficient_evidence"


def test_agent_single_clause_high_confidence_converges_in_one_round(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 6)

    c1 = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=1,
        section="无理由退货",
        excerpt="常规标品支持7天无理由退货，退货期限自物流签收次日零时起算满168小时。",
        confidence=0.85,
    )
    c2 = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=1,
        section="退货条件",
        excerpt="常规标品无理由退货需保持商品完好且不影响二次销售。",
        confidence=0.74,
    )
    tool = FakeTool([[c1, c2]])
    # Model only gets 2 turns (Round 1 search -> finish); no redundant Round 2 call.
    client = FakeClient([
        tool_turn("星海商贸 常规标品 无理由退货期限"),
        {"content": "常规标品无理由退货期限为7天，自物流签收次日零时起算满168小时 [1]。"},
    ])

    result = asyncio.run(
        AgentRunner(client=client, tool=tool).run(
            "星海商贸常规标品的无理由退货期限是几天？从什么时候开始计算？",
            OWNER,
        )
    )

    assert result.status == "answered"
    assert len(tool.queries) == 1
    assert len(client.requests) == 2
    assert client.requests[-1]["tools"] == []
    assert result.trace[-1].note == "sufficient_evidence"


def test_early_convergence_defers_when_business_data_followup_is_needed(monkeypatch):
    from app.agent import _should_converge_early

    c1 = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=1,
        section="无理由退货",
        excerpt="常规标品支持7天无理由退货，退货期限自物流签收次日零时起算。",
        confidence=0.90,
    )
    c2 = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=1,
        section="退货条件",
        excerpt="常规标品无理由退货需保持商品完好。",
        confidence=0.82,
    )
    assert not _should_converge_early(
        "订单 A1024 购买的常规标品是否符合无理由退货期限要求？",
        round_number=1,
        order=[c1, c2],
        new_evidence=2,
        had_search_success=True,
        had_non_search_ok=False,
        executed_search_count_in_round=1,
        used_multiclause_fanout=False,
        active_tool_names={"search_knowledge", "query_business_data"},
    )
