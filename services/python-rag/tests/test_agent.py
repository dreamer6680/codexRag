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


def test_agent_refuses_when_it_answers_without_evidence(monkeypatch):
    client = FakeClient([{"content": "这个我知道，答案是四十二。"}])

    result = asyncio.run(AgentRunner(client=client, tool=FakeTool([])).run("问题", OWNER))

    assert result.status == "refused"
    assert result.citations == []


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
