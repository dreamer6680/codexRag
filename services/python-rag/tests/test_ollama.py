import asyncio
from uuid import uuid4

import httpx
from langchain_ollama import ChatOllama, OllamaEmbeddings

from app.model_ref import ModelRef
from app.ollama import OllamaClient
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
