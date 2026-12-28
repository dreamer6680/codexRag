import asyncio
from uuid import uuid4

import httpx
from langchain_ollama import ChatOllama, OllamaEmbeddings

from app.model_ref import ModelRef
from app.ollama import OllamaClient, clear_tags_cache
from app.settings import settings


def test_chat_model_name_without_tag_resolves_installed_latest_tag(monkeypatch):
    client = OllamaClient()

    async def fake_tags():
        return {"gemma3:latest", "qwen2.5:7b"}

    monkeypatch.setattr(client, "_catalog", lambda: None)
    monkeypatch.setattr(client, "tags", fake_tags)
    monkeypatch.setattr(settings, "chat_model", "gemma3")
    monkeypatch.setattr(settings, "fallback_chat_model", "qwen2.5:7b")

    model, reason = asyncio.run(client.choose_chat_model())

    assert model == "gemma3:latest"
    assert reason is None


def test_choose_chat_model_fails_over_when_primary_ollama_channel_is_unreachable(monkeypatch):
    client = OllamaClient()
    primary = ModelRef(
        id=uuid4(),
        provider="ollama",
        base_url="http://primary-ollama:11434",
        api_key="primary-key",
        model_id="qwen3:4b",
    )
    fallback_openai = ModelRef(
        id=uuid4(),
        provider="openai_compatible",
        base_url="https://backup.example.com/v1",
        api_key="sk-backup",
        model_id="deepseek-chat",
    )
    fallback_ollama = ModelRef(
        id=uuid4(),
        provider="ollama",
        base_url="http://backup-ollama:11434",
        api_key="backup-key",
        model_id="qwen2.5",
    )

    class StubCatalog:
        def __init__(self, fallback_ref):
            self.fallback_ref = fallback_ref

        def active_ref(self, kind: str):
            if kind == "chat":
                return primary
            if kind == "fallback_chat":
                return self.fallback_ref
            return None

    seen_calls: list[tuple[str | None, str]] = []

    async def fake_tags(base_url: str | None = None, api_key: str = ""):
        seen_calls.append((base_url, api_key))
        if base_url == primary.base_url:
            raise httpx.ConnectError("connection refused")
        if base_url == fallback_ollama.base_url:
            return {"qwen2.5:latest"}
        return set()

    monkeypatch.setattr(client, "tags", fake_tags)

    # 1. Fail over to OpenAI-compatible fallback when primary Ollama is unreachable.
    monkeypatch.setattr(client, "_catalog", lambda: StubCatalog(fallback_openai))
    chosen, reason = asyncio.run(client.choose_chat_model())
    assert chosen == fallback_openai
    assert reason is not None and "deepseek-chat" in reason

    # 2. Fail over to secondary Ollama channel when primary Ollama is unreachable.
    monkeypatch.setattr(client, "_catalog", lambda: StubCatalog(fallback_ollama))
    chosen_ollama, reason_ollama = asyncio.run(client.choose_chat_model())
    assert isinstance(chosen_ollama, ModelRef)
    assert chosen_ollama.model_id == "qwen2.5:latest"
    assert chosen_ollama.base_url == fallback_ollama.base_url
    assert reason_ollama is not None and "qwen2.5:latest" in reason_ollama
    assert (primary.base_url, "primary-key") in seen_calls
    assert (fallback_ollama.base_url, "backup-key") in seen_calls


def test_ollama_tags_and_model_factories_forward_auth_header_and_normalize_url(monkeypatch):
    seen = {}
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"models": [{"name": "qwen3:4b"}]})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        "app.ollama.httpx.AsyncClient",
        lambda *args, **kwargs: real_async_client(transport=transport, *args, **kwargs),
    )

    client = OllamaClient()
    tags = asyncio.run(client.tags("http://ollama.internal:11434/v1/", api_key="secret-token"))
    assert tags == {"qwen3:4b"}
    assert seen == {
        "url": "http://ollama.internal:11434/api/tags",
        "auth": "Bearer secret-token",
    }

    ollama_ref = ModelRef(
        id=uuid4(),
        provider="ollama",
        base_url="http://ollama.internal:11434/v1",
        api_key="secret-token",
        model_id="qwen3:4b",
    )
    chat = client.chat_model(ollama_ref)
    assert isinstance(chat, ChatOllama)
    assert chat.base_url == "http://ollama.internal:11434"
    assert chat.client_kwargs == {"headers": {"Authorization": "Bearer secret-token"}}

    class StubEmbedCatalog:
        def active_ref(self, kind: str):
            return ollama_ref if kind == "embedding" else None

    monkeypatch.setattr(client, "_catalog", lambda: StubEmbedCatalog())
    embed = client.embeddings()
    assert isinstance(embed, OllamaEmbeddings)
    assert embed.base_url == "http://ollama.internal:11434"
    assert embed.client_kwargs == {"headers": {"Authorization": "Bearer secret-token"}}


def test_summarize_title_cleans_model_output_and_truncates_answer(monkeypatch):
    client = OllamaClient()
    captured = {}

    async def fake_choose():
        return "qwen3:4b", None

    async def fake_chat(model, system, prompt):
        captured["model"] = model
        captured["system"] = system
        captured["prompt"] = prompt
        return "<think>思考过程</think>\n标题：《发布材料清单》。"

    monkeypatch.setattr(client, "choose_chat_model", fake_choose)
    monkeypatch.setattr(client, "chat", fake_chat)

    long_answer = "答" * 500
    title = asyncio.run(client.summarize_title("发布需要哪些材料？", long_answer))

    assert title == "发布材料清单"
    assert captured["model"] == "qwen3:4b"
    assert "发布需要哪些材料？" in captured["prompt"]
    assert ("答" * 300) in captured["prompt"]
    assert ("答" * 301) not in captured["prompt"]


def test_summarize_title_returns_none_when_no_chat_model(monkeypatch):
    client = OllamaClient()

    async def fake_choose():
        return None, "unavailable"

    monkeypatch.setattr(client, "choose_chat_model", fake_choose)

    assert asyncio.run(client.summarize_title("发布需要哪些材料？", "答案")) is None


def test_tags_uses_short_ttl_cache(monkeypatch):
    clear_tags_cache()
    calls = 0
    real_async_client = httpx.AsyncClient

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"models": [{"name": "qwen4:latest"}]})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        "app.ollama.httpx.AsyncClient",
        lambda *args, **kwargs: real_async_client(transport=transport, *args, **kwargs),
    )

    client = OllamaClient()
    first = asyncio.run(client.tags("http://cache-test:11434"))
    second = asyncio.run(client.tags("http://cache-test:11434"))
    assert first == {"qwen4:latest"}
    assert second == {"qwen4:latest"}
    assert calls == 1

    clear_tags_cache()
    third = asyncio.run(client.tags("http://cache-test:11434"))
    assert third == {"qwen4:latest"}
    assert calls == 2
    clear_tags_cache()


def test_chat_tools_stream_emits_deltas_and_merges_tool_calls_with_tools_bound(monkeypatch):
    from langchain_core.messages import AIMessageChunk

    class StreamingChatModel:
        def __init__(self, chunks):
            self.chunks = list(chunks)
            self.bound_tools = None

        def bind_tools(self, tools):
            self.bound_tools = tools
            return self

        async def astream(self, _messages):
            for chunk in self.chunks:
                yield chunk

    deltas: list[str] = []

    async def on_delta(piece: str) -> None:
        deltas.append(piece)

    fake = StreamingChatModel([
        AIMessageChunk(content="先查"),
        AIMessageChunk(
            content="一下",
            tool_call_chunks=[{"name": "search_knowledge", "args": '{"query": "部署', "id": "call-1", "index": 0}],
        ),
        AIMessageChunk(
            content="",
            tool_call_chunks=[{"name": "", "args": '规范"}', "id": None, "index": 0}],
            usage_metadata={"input_tokens": 50, "output_tokens": 12, "total_tokens": 62},
        ),
    ])
    client = OllamaClient()
    monkeypatch.setattr(client, "chat_model", lambda _model: fake)

    spec = [{"type": "function", "function": {"name": "search_knowledge"}}]
    result = asyncio.run(
        client.chat_tools_stream(
            "qwen4:latest",
            [{"role": "user", "content": "查部署规范"}],
            spec,
            on_delta=on_delta,
        )
    )

    assert fake.bound_tools == spec
    assert deltas == ["先查", "一下"]
    assert result["content"] == "先查一下"
    assert result["tool_calls"] == [
        {"function": {"name": "search_knowledge", "arguments": {"query": "部署规范"}}, "id": "call-1"}
    ]
    assert result["usage"]["total_tokens"] == 62


def test_chat_tools_stream_separates_reasoning_content_from_answer_body(monkeypatch):
    from langchain_core.messages import AIMessageChunk

    seen_thinking_flag = []

    class ReasoningModel:
        def bind_tools(self, _tools):
            return self

        async def astream(self, _messages):
            yield AIMessageChunk(content="", additional_kwargs={"reasoning_content": "先分析问题"})
            yield AIMessageChunk(content="", additional_kwargs={"reasoning_content": "再给结论"})
            yield AIMessageChunk(content="最终正文回答")

    client = OllamaClient()

    def fake_chat_model(_model, *, thinking=None):
        seen_thinking_flag.append(thinking)
        return ReasoningModel()

    monkeypatch.setattr(client, "chat_model", fake_chat_model)
    thinking_parts: list[str] = []
    body_parts: list[str] = []

    async def on_thinking(piece: str) -> None:
        thinking_parts.append(piece)

    async def on_delta(piece: str) -> None:
        body_parts.append(piece)

    result = asyncio.run(
        client.chat_tools_stream(
            "qwen3.5:4b",
            [{"role": "user", "content": "1+1等于几"}],
            [],
            on_delta=on_delta,
            on_thinking=on_thinking,
            thinking=True,
        )
    )

    assert seen_thinking_flag == [True]
    assert thinking_parts == ["先分析问题", "再给结论"]
    assert body_parts == ["最终正文回答"]
    assert result["thinking"] == "先分析问题再给结论"
    assert result["content"] == "最终正文回答"


def test_chat_tools_stream_parses_inline_think_tags_and_lone_close_tag(monkeypatch):
    from langchain_core.messages import AIMessageChunk

    class ChunkModel:
        def __init__(self, chunks):
            self.chunks = chunks

        def bind_tools(self, _tools):
            return self

        async def astream(self, _messages):
            for text in self.chunks:
                yield AIMessageChunk(content=text)

    # 1. Standard <think>...</think> split across chunk boundaries.
    client = OllamaClient()
    monkeypatch.setattr(
        client,
        "chat_model",
        lambda _model, **_kw: ChunkModel(["<thi", "nk>先判断", "意图</thi", "nk>\n\n你好！"]),
    )
    thinking_parts: list[str] = []
    body_parts: list[str] = []

    async def on_thinking(piece: str) -> None:
        thinking_parts.append(piece)

    async def on_delta(piece: str) -> None:
        body_parts.append(piece)

    res1 = asyncio.run(
        client.chat_tools_stream(
            "qwen3:4b",
            [{"role": "user", "content": "你好"}],
            [],
            on_delta=on_delta,
            on_thinking=on_thinking,
        )
    )
    assert "".join(thinking_parts) == "先判断意图"
    assert "".join(body_parts) == "你好！"
    assert res1["thinking"] == "先判断意图"
    assert res1["content"] == "你好！"

    # 2. Lone </think> (Ollama qwen3 template quirk when reasoning=False + tools).
    monkeypatch.setattr(
        client,
        "chat_model",
        lambda _model, **_kw: ChunkModel(["用户只是打招呼", "，不用查库。\n</think>\n\n", "你好！有什么我可以帮你的吗？"]),
    )
    promoted: list[str] = []
    body_parts2: list[str] = []

    async def on_promote(text: str) -> None:
        promoted.append(text)
        body_parts2.clear()

    async def on_delta2(piece: str) -> None:
        body_parts2.append(piece)

    res2 = asyncio.run(
        client.chat_tools_stream(
            "qwen3:4b",
            [{"role": "user", "content": "你好"}],
            [],
            on_delta=on_delta2,
            on_promote_thinking=on_promote,
        )
    )
    assert promoted == ["用户只是打招呼，不用查库。"]
    assert "".join(body_parts2) == "你好！有什么我可以帮你的吗？"
    assert res2["thinking"] == "用户只是打招呼，不用查库。"
    assert res2["content"] == "你好！有什么我可以帮你的吗？"
    assert "</think>" not in res2["content"]


def test_chat_model_only_enables_reasoning_for_thinking_capable_ollama_models(monkeypatch):
    clear_tags_cache()
    real_async_client = httpx.AsyncClient

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "qwen3:4b", "capabilities": ["completion", "tools", "thinking"]},
                    {"name": "gemma3:latest", "capabilities": ["completion", "vision"]},
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        "app.ollama.httpx.AsyncClient",
        lambda *args, **kwargs: real_async_client(transport=transport, *args, **kwargs),
    )
    client = OllamaClient()
    asyncio.run(client.tags("http://cap-test:11434"))
    client.base_url = "http://cap-test:11434"

    qwen = client.chat_model("qwen3:4b", thinking=True)
    gemma = client.chat_model("gemma3:latest", thinking=True)
    assert isinstance(qwen, ChatOllama) and qwen.reasoning is True
    assert isinstance(gemma, ChatOllama) and gemma.reasoning is None
    clear_tags_cache()


def test_summarize_conversation_disables_thinking_and_strips_think_blocks(monkeypatch):
    from langchain_core.runnables import RunnableLambda

    client = OllamaClient()
    seen_thinking = []

    async def fake_choose():
        return "qwen3:4b", None

    def fake_chat_model(_model, *, thinking=None):
        seen_thinking.append(thinking)
        return RunnableLambda(lambda _inp: "<think>内部推理</think>\n用户目标是验证总结功能。")

    monkeypatch.setattr(client, "choose_chat_model", fake_choose)
    monkeypatch.setattr(client, "chat_model", fake_chat_model)

    summary = asyncio.run(client.summarize_conversation("", "用户：你好"))
    assert seen_thinking == [False]
    assert summary == "用户目标是验证总结功能。"


def test_inline_think_preserves_lone_close_tag_in_ordinary_prose_and_code():
    from app.ollama import _InlineThinkStreamParser, _split_inline_think

    prose = "当模型输出 </think> 标签时不要截断正文。"
    body, thinking = _split_inline_think(prose)
    assert body == prose
    assert thinking == ""

    inline_code = "示例：`</think>` 用于结束思考。"
    body2, thinking2 = _split_inline_think(inline_code)
    assert body2 == inline_code
    assert thinking2 == ""

    parser = _InlineThinkStreamParser()
    events = parser.feed(prose) + parser.flush()
    assert all(kind == "body" for kind, _ in events)
    assert "".join(text for _, text in events) == prose
