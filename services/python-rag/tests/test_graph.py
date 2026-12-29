import asyncio
from uuid import UUID

from app.graph import answer, build_graph, evidence_gate, retrieve
from app.models import Citation
from app.settings import settings

OWNER = UUID("11111111-1111-1111-1111-111111111111")


def test_no_evidence_always_refuses():
    assert evidence_gate({"question": "不存在的内容", "citations": []}) == "refuse_answer"


def test_graph_compiles_without_state_key_collision():
    assert build_graph() is not None


def test_retrieve_drops_low_relevance_candidates_before_evidence_gate(monkeypatch):
    async def fake_retrieve(self, question, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
        return [
            Citation(
                document_id="doc-1",
                document_name="thesis.pdf",
                version=1,
                excerpt="unrelated thesis content",
                confidence=0.5038,
            )
        ]

    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", fake_retrieve)

    state = asyncio.run(retrieve({"question": "需求评审需要哪些角色", "owner_id": OWNER, "document_ids": ["doc-1"]}))

    assert state["citations"] == []
    assert state["confidence"] == "none"
    assert state["reason"] == "low_relevance"


def test_answer_recomputes_confidence_from_citations_that_fit_context(monkeypatch):
    async def fake_choose(self):
        return "chat-model", None

    async def fake_chat(self, model, system, prompt):
        return "answer [1]"

    monkeypatch.setattr("app.graph.OllamaClient.choose_chat_model", fake_choose)
    monkeypatch.setattr("app.graph.OllamaClient.chat", fake_chat)
    monkeypatch.setattr(settings, "context_max_chars", 2000)
    state = {
        "question": "question",
        "confidence": "high",
        "citations": [
            Citation(document_id="doc", document_name="doc", version=1, excerpt="weak " * 300, confidence=0.55),
            Citation(document_id="doc", document_name="doc", version=1, excerpt="strong " * 300, confidence=0.80),
        ],
    }

    result = asyncio.run(answer(state))

    assert len(result["citations"]) == 1
    assert result["confidence"] == "low"


def test_answer_refuses_if_context_builder_drops_every_citation(monkeypatch):
    async def must_not_choose_model(self):
        raise AssertionError("empty final context must refuse before model selection")

    monkeypatch.setattr("app.graph.OllamaClient.choose_chat_model", must_not_choose_model)
    state = {
        "question": "question",
        "confidence": "high",
        "citations": [
            Citation(document_id="doc", document_name="doc", version=1, excerpt="   ", confidence=0.80),
        ],
    }

    result = asyncio.run(answer(state))

    assert result["status"] == "refused"
    assert result["citations"] == []
    assert result["confidence"] == "none"
    assert result["reason"] == "empty_context"


def test_run_query_short_circuits_catalog_unavailable_without_pipeline_fallback(monkeypatch):
    from app.graph import run_query
    from app.retrieval import CatalogUnavailableError

    async def broken_agent(*_args, **_kwargs):
        raise CatalogUnavailableError("db down")

    async def must_not_fallback(*_args, **_kwargs):
        raise AssertionError("CatalogUnavailableError must not fall back to pipeline")

    monkeypatch.setattr("app.graph.AgentRunner.run", broken_agent)
    monkeypatch.setattr("app.graph._run_pipeline", must_not_fallback)

    result = asyncio.run(run_query("问题", OWNER, mode="agent"))

    assert result.status == "unavailable"
    assert result.reason == "catalog_unavailable"
    assert result.mode == "agent"


def test_pipeline_bypasses_retrieval_for_pure_greetings(monkeypatch):
    from app.graph import run_query

    async def must_not_retrieve(*_args, **_kwargs):
        raise AssertionError("pure greetings must not trigger MultiStrategyRetriever.retrieve")

    async def fake_choose(self):
        return "qwen3.5:4b", None

    async def fake_chat_stream(self, model, system, prompt, on_delta=None):
        if on_delta is not None:
            await on_delta("您好！有什么我可以帮您的吗？")
        return "您好！有什么我可以帮您的吗？"

    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", must_not_retrieve)
    monkeypatch.setattr("app.graph.OllamaClient.choose_chat_model", fake_choose)
    monkeypatch.setattr("app.graph.OllamaClient.chat_stream", fake_chat_stream)

    events: list[dict] = []

    async def on_event(ev: dict) -> None:
        events.append(ev)

    result = asyncio.run(
        run_query(
            "你好",
            OWNER,
            mode="pipeline",
            retrieval_query="最近问题：你好\n当前问题：你好",
            on_event=on_event,
        )
    )

    assert result.status == "answered"
    assert result.mode == "pipeline"
    assert result.citations == []
    assert [step.kind for step in result.trace] == ["llm_answer"]
    assert all(ev.get("type") not in {"tool_start", "tool_end"} for ev in events)


def test_agent_fallback_emits_clear_delta_and_status_before_pipeline_runs(monkeypatch):
    from app.graph import run_query

    async def broken_agent(*_args, **_kwargs):
        raise RuntimeError("stream interrupted")

    async def fake_choose(self):
        return "qwen3.5:4b", None

    async def fake_chat_stream(self, model, system, prompt, on_delta=None):
        if on_delta is not None:
            await on_delta("您好！")
        return "您好！"

    async def must_not_retrieve(*_args, **_kwargs):
        raise AssertionError("fallback on greeting must still bypass rag_retrieve")

    monkeypatch.setattr("app.graph.AgentRunner.run", broken_agent)
    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", must_not_retrieve)
    monkeypatch.setattr("app.graph.OllamaClient.choose_chat_model", fake_choose)
    monkeypatch.setattr("app.graph.OllamaClient.chat_stream", fake_chat_stream)

    events: list[dict] = []

    async def on_event(ev: dict) -> None:
        events.append(ev)

    result = asyncio.run(run_query("你好", OWNER, mode="agent", on_event=on_event))

    assert result.status == "answered"
    assert result.citations == []
    assert [step.kind for step in result.trace] == ["status", "llm_answer"]
    assert result.trace[0].note == "pipeline_fallback"
    event_types = [ev.get("type") for ev in events]
    assert event_types[:3] == ["clear_delta", "status", "step"]
