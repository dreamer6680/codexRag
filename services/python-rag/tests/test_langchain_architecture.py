"""Guard the framework boundaries so the orchestration does not drift back
into hand-written loops / raw HTTP calls."""

import asyncio

from langchain_core.messages import AIMessage

from app.agent import AgentRunner
from app.ollama import OllamaClient
from app.tools import KnowledgeSearchTool, make_search_tool


class RecordingModel:
    def __init__(self, result: AIMessage) -> None:
        self.result = result
        self.messages = None
        self.bound_tools = None

    async def __call__(self, *args):
        value = args[0]
        if isinstance(value, tuple):
            value = value[0]
        return await self.ainvoke(value)

    async def ainvoke(self, messages):
        self.messages = messages
        return self.result

    def bind_tools(self, tools):
        self.bound_tools = tools
        return self


def test_agent_loop_is_a_langgraph_state_graph():
    graph = AgentRunner(client=object(), tool=object())._graph()

    assert {"__start__", "call_model", "run_tools", "finish", "__end__"} <= set(graph.get_graph().nodes)
    assert graph.get_graph().edges


def test_chat_uses_langchain_prompts_without_interpreting_braces(monkeypatch):
    fake = RecordingModel(AIMessage(content="ok"))
    monkeypatch.setattr(OllamaClient, "chat_model", lambda self, model: fake)

    result = asyncio.run(OllamaClient().chat("model", "系统提示", "原文含 {braces} 不应被解析"))

    assert result == "ok"
    rendered = getattr(fake.messages, "messages", fake.messages)
    assert [message.content for message in rendered] == ["系统提示", "原文含 {braces} 不应被解析"]


def test_chat_tools_round_trips_langchain_tool_calls(monkeypatch):
    fake = RecordingModel(AIMessage(
        content="",
        tool_calls=[{"name": "search_knowledge", "args": {"query": "流程"}, "id": "call-1"}],
    ))
    monkeypatch.setattr(OllamaClient, "chat_model", lambda self, model: fake)
    spec = [{"type": "function", "function": {"name": "search_knowledge"}}]

    result = asyncio.run(OllamaClient().chat_tools("model", [
        {"role": "system", "content": "系统"},
        {"role": "user", "content": "查流程"},
    ], spec))

    assert fake.bound_tools == spec
    assert result["content"] == ""
    assert result["tool_calls"][0]["function"] == {"name": "search_knowledge", "arguments": {"query": "流程"}}


def test_search_tool_is_a_langchain_structured_tool():
    async def search(query: str) -> list:
        return []

    tool = make_search_tool(search)
    schema = tool.args

    assert tool.name == "search_knowledge"
    assert "query" in schema
    assert asyncio.run(tool.ainvoke({"query": "流程"})) == []
    assert KnowledgeSearchTool.__name__ == "KnowledgeSearchTool"
