import asyncio
from uuid import UUID

from langchain_core.messages import AIMessage

from app.agent import AgentRunner, MAX_TOOL_RESULT_TRACE_CHARS
from app.graph import _run_pipeline, run_query
from app.models import AgentStep, Citation, TokenUsage
from app.ollama import OllamaClient, estimate_tokens, extract_token_usage
from app.settings import settings

OWNER = UUID("11111111-1111-1111-1111-111111111111")


class FakeChatModel:
    def __init__(self, responses: list[AIMessage]) -> None:
        self.responses = list(responses)

    def bind_tools(self, _tools):
        return self

    async def ainvoke(self, _messages):
        return self.responses.pop(0)


def make_citation(
    text: str,
    *,
    doc_id: str = "doc-1",
    doc_name: str = "handbook.pdf",
    page: int | None = 2,
    section: str | None = "发布流程",
    score: float = 0.92,
) -> Citation:
    return Citation(
        document_id=doc_id,
        document_name=doc_name,
        version=1,
        page=page,
        section=section,
        excerpt=text,
        confidence=score,
    )


def test_extract_token_usage_from_langchain_usage_metadata():
    msg = AIMessage(
        content="答案 [1]",
        usage_metadata={"input_tokens": 120, "output_tokens": 35, "total_tokens": 155},
    )

    usage = extract_token_usage(msg, "prompt", "答案 [1]")

    assert usage == TokenUsage(input_tokens=120, output_tokens=35, total_tokens=155, estimated=False)


def test_extract_token_usage_from_ollama_response_metadata():
    msg = AIMessage(
        content="ok",
        response_metadata={"prompt_eval_count": 210, "eval_count": 48},
    )

    usage = extract_token_usage(msg, "prompt", "ok")

    assert usage == TokenUsage(input_tokens=210, output_tokens=48, total_tokens=258, estimated=False)


def test_extract_token_usage_from_openai_token_usage_metadata():
    msg = AIMessage(
        content="done",
        response_metadata={
            "token_usage": {
                "prompt_tokens": 300,
                "completion_tokens": 60,
                "total_tokens": 360,
            }
        },
    )

    usage = extract_token_usage(msg, "prompt", "done")

    assert usage == TokenUsage(input_tokens=300, output_tokens=60, total_tokens=360, estimated=False)


def test_extract_token_usage_estimates_mixed_text_when_provider_omits_usage():
    msg = AIMessage(content="发布前需要核对清单")
    usage = extract_token_usage(msg, "请问 release checklist 包含什么？", "发布前需要核对清单")

    assert usage.estimated is True
    assert usage.input_tokens == estimate_tokens("请问 release checklist 包含什么？")
    assert usage.output_tokens == estimate_tokens("发布前需要核对清单")
    assert usage.input_tokens > 0
    assert usage.output_tokens > 0
    assert usage.total_tokens == usage.input_tokens + usage.output_tokens

    empty_usage = extract_token_usage(AIMessage(content=""), "", "")
    assert empty_usage == TokenUsage(input_tokens=0, output_tokens=0, total_tokens=0, estimated=False)


def test_ollama_client_chat_and_chat_tools_record_usage_and_duration(monkeypatch):
    fake_model = FakeChatModel([
        AIMessage(
            content="基于证据的回答 [1]",
            usage_metadata={"input_tokens": 80, "output_tokens": 20, "total_tokens": 100},
        ),
        AIMessage(
            content="先检索一下",
            tool_calls=[{"name": "search_knowledge", "args": {"query": "部署检查"}, "id": "tc_1"}],
        ),
    ])
    client = OllamaClient()
    monkeypatch.setattr(client, "chat_model", lambda _model: fake_model)

    text = asyncio.run(client.chat("qwen3:4b", "system prompt", "human prompt"))
    assert text == "基于证据的回答 [1]"
    assert client.last_usage == TokenUsage(input_tokens=80, output_tokens=20, total_tokens=100, estimated=False)
    assert client.last_duration_ms >= 0

    turn = asyncio.run(client.chat_tools("qwen3:4b", [{"role": "user", "content": "怎么部署"}], []))
    assert turn["content"] == "先检索一下"
    assert turn["tool_calls"][0]["function"] == {"name": "search_knowledge", "arguments": {"query": "部署检查"}}
    assert turn["duration_ms"] >= 0
    assert turn["usage"]["estimated"] is True
    assert turn["usage"]["input_tokens"] > 0
    assert turn["usage"]["output_tokens"] > 0
    assert turn["usage"]["total_tokens"] == turn["usage"]["input_tokens"] + turn["usage"]["output_tokens"]


def test_agent_runner_records_per_round_tool_invocations_and_final_answer_usage(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 4)
    monkeypatch.setattr(settings, "agent_stop_after_empty_searches", 3)

    class ObservingClient:
        def __init__(self) -> None:
            self.turns = [
                {
                    "content": "先查发布检查项和回滚要求。",
                    "tool_calls": [
                        {
                            "id": "call-ok",
                            "function": {
                                "name": "search_knowledge",
                                "arguments": {"query": "  发布   检查表  ", "top_k": 5},
                            },
                        },
                        {
                            "id": "call-err",
                            "function": {
                                "name": "search_knowledge",
                                "arguments": {"query": "回滚方案"},
                            },
                        },
                    ],
                    "usage": {"input_tokens": 150, "output_tokens": 40, "total_tokens": 190, "estimated": False},
                    "duration_ms": 42,
                },
                {
                    "content": "发布前必须提交检查表 [1]。",
                    "tool_calls": [],
                    "usage": {"input_tokens": 260, "output_tokens": 55, "total_tokens": 315, "estimated": False},
                    "duration_ms": 63,
                },
            ]

        async def choose_chat_model(self):
            return "qwen3:8b", None

        async def chat_tools(self, _model, _messages, _tools):
            return self.turns.pop(0)

    class FlakyTool:
        async def search(self, query, _owner_id, _doc_ids=None, _strategy=None, _kb_ids=None):
            if query == "回滚方案":
                raise RuntimeError("transient search timeout")
            return [make_citation("发布前必须提交检查表")]

    result = asyncio.run(AgentRunner(client=ObservingClient(), tool=FlakyTool()).run("发布需要什么？", OWNER))

    assert result.status == "answered"
    assert len(result.trace) == 2

    round_step = result.trace[0]
    assert round_step.round == 1
    assert round_step.kind == "agent_round"
    assert round_step.title == "第 1 轮思考与检索"
    assert round_step.model == "qwen3:8b"
    assert round_step.thought == "先查发布检查项和回滚要求。"
    assert round_step.duration_ms >= 42
    assert round_step.usage == TokenUsage(input_tokens=150, output_tokens=40, total_tokens=190, estimated=False)
    assert round_step.new_evidence == 1
    assert round_step.evidence_total == 1
    assert len(round_step.tool_calls) == 2

    ok_call, err_call = round_step.tool_calls
    assert ok_call.id == "call-ok"
    assert ok_call.name == "search_knowledge"
    assert ok_call.arguments == {"query": "发布 检查表", "top_k": 5}
    assert ok_call.status == "ok"
    assert ok_call.hits == 1
    assert "[1] handbook.pdf · 第 2 页 · 发布流程" in ok_call.result
    assert "发布前必须提交检查表" in ok_call.result

    assert err_call.id == "call-err"
    assert err_call.name == "search_knowledge"
    assert err_call.arguments == {"query": "回滚方案"}
    assert err_call.status == "error"
    assert err_call.hits == 0
    assert "检索失败" in err_call.result

    final_step = result.trace[1]
    assert final_step.round == 2
    assert final_step.kind == "llm_answer"
    assert final_step.title == "生成最终回答"
    assert final_step.model == "qwen3:8b"
    assert final_step.duration_ms == 63
    assert final_step.evidence_total == 1
    assert final_step.usage == TokenUsage(input_tokens=260, output_tokens=55, total_tokens=315, estimated=False)
    assert final_step.note is None


def test_agent_runner_forced_final_answer_preserves_budget_note_and_usage(monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_calls", 1)
    monkeypatch.setattr(settings, "agent_tool_result_chars", 6000)

    long_excerpt = "详" * 5000

    class BudgetClient:
        def __init__(self) -> None:
            self.turns = [
                {
                    "content": "检索完整文档",
                    "tool_calls": [{"id": "c1", "function": {"name": "search_knowledge", "arguments": {"query": "详"}}}],
                    "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120, "estimated": False},
                    "duration_ms": 15,
                },
                {
                    "content": "总结如下 [1]",
                    "tool_calls": [],
                    "usage": {"input_tokens": 400, "output_tokens": 30, "total_tokens": 430, "estimated": False},
                    "duration_ms": 25,
                },
            ]

        async def choose_chat_model(self):
            return "deepseek-chat", None

        async def chat_tools(self, _model, _messages, _tools):
            return self.turns.pop(0)

    class LongTool:
        async def search(self, *_args, **_kwargs):
            return [make_citation(long_excerpt)]

    result = asyncio.run(AgentRunner(client=BudgetClient(), tool=LongTool()).run("总结", OWNER))

    assert result.status == "answered"
    assert len(result.trace) == 2
    assert len(result.trace[0].tool_calls[0].result) <= MAX_TOOL_RESULT_TRACE_CHARS
    final_step = result.trace[-1]
    assert final_step.kind == "llm_answer"
    assert final_step.note == "budget_exhausted"
    assert final_step.duration_ms == 25
    assert final_step.usage == TokenUsage(input_tokens=400, output_tokens=30, total_tokens=430, estimated=False)


def test_pipeline_records_rag_retrieve_and_llm_answer_trace(monkeypatch):
    async def fake_retrieve(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
        return [make_citation("上线前需完成灰度验证与回滚预案。")]

    async def fake_choose(self):
        return "qwen3:8b", None

    fake_model = FakeChatModel([
        AIMessage(
            content="上线前需完成灰度验证与回滚预案 [1]。",
            response_metadata={"prompt_eval_count": 180, "eval_count": 32},
        )
    ])

    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", fake_retrieve)
    monkeypatch.setattr("app.graph.OllamaClient.choose_chat_model", fake_choose)
    monkeypatch.setattr("app.ollama.OllamaClient.chat_model", lambda self, _model: fake_model)

    result = asyncio.run(
        _run_pipeline(
            question="上线前需要做什么？",
            owner_id=OWNER,
            document_ids=["doc-1"],
            strategy="hybrid",
            retrieval_query="上线 灰度 回滚",
            prompt_history="",
            knowledge_base_ids=["kb-1"],
        )
    )

    assert result.status == "answered"
    assert result.mode == "pipeline"
    assert len(result.trace) == 2

    retrieve_step = result.trace[0]
    assert retrieve_step.round == 1
    assert retrieve_step.kind == "rag_retrieve"
    assert retrieve_step.title == "知识库检索与证据过滤"
    assert retrieve_step.queries == ["上线 灰度 回滚"]
    assert retrieve_step.new_evidence == 1
    assert retrieve_step.evidence_total == 1
    assert len(retrieve_step.tool_calls) == 1
    inv = retrieve_step.tool_calls[0]
    assert inv.id == "rag_retrieve_1"
    assert inv.name == "rag_retrieve (hybrid)"
    assert inv.arguments == {
        "query": "上线 灰度 回滚",
        "strategy": "hybrid",
        "document_ids": ["doc-1"],
        "knowledge_base_ids": ["kb-1"],
    }
    assert inv.status == "ok"
    assert inv.hits == 1
    assert "上线前需完成灰度验证与回滚预案。" in inv.result

    answer_step = result.trace[1]
    assert answer_step.round == 2
    assert answer_step.kind == "llm_answer"
    assert answer_step.title == "基于证据生成回答"
    assert answer_step.model == "qwen3:8b"
    assert answer_step.duration_ms >= 0
    assert answer_step.evidence_total == 1
    assert answer_step.usage == TokenUsage(input_tokens=180, output_tokens=32, total_tokens=212, estimated=False)


def test_run_query_fallback_preserves_status_and_pipeline_trace(monkeypatch):
    async def broken_agent(*_args, **_kwargs):
        raise RuntimeError("tool calling unsupported")

    async def fake_retrieve(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
        return [make_citation("发布前必须提交检查表")]

    async def fake_choose(self):
        return "qwen3:8b", None

    fake_model = FakeChatModel([
        AIMessage(
            content="需要提交检查表 [1]。",
            usage_metadata={"input_tokens": 90, "output_tokens": 18, "total_tokens": 108},
        )
    ])

    monkeypatch.setattr("app.graph.AgentRunner.run", broken_agent)
    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", fake_retrieve)
    monkeypatch.setattr("app.graph.OllamaClient.choose_chat_model", fake_choose)
    monkeypatch.setattr("app.ollama.OllamaClient.chat_model", lambda self, _model: fake_model)

    result = asyncio.run(run_query("发布需要哪些材料？", OWNER, mode="agent", strategy="vector"))

    assert result.mode == "pipeline"
    assert result.status == "answered"
    assert [step.kind for step in result.trace] == ["status", "rag_retrieve", "llm_answer"]
    assert result.trace[0].round == 0
    assert result.trace[0].note == "pipeline_fallback"
    assert result.trace[1].tool_calls[0].name == "rag_retrieve (vector)"
    assert result.trace[2].usage == TokenUsage(input_tokens=90, output_tokens=18, total_tokens=108, estimated=False)


def test_agent_step_remains_backwards_compatible_with_legacy_jsonb_rows():
    legacy = {
        "round": 1,
        "thought": "先查一下",
        "queries": ["部署流程"],
        "new_evidence": 2,
        "evidence_total": 2,
        "note": None,
    }
    step = AgentStep.model_validate(legacy)
    assert step.kind == "agent_round"
    assert step.usage is None
    assert step.tool_calls == []
    assert step.duration_ms == 0
