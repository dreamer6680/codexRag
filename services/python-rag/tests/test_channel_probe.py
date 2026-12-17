import asyncio
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.auth import AuthenticatedUser, require_user
from app.channel_probe import (
    ChannelTarget,
    normalize_ollama_base,
    normalize_openai_base,
    probe_channel,
)
from app.model_catalog import ModelCatalog

USER = AuthenticatedUser(id=UUID("33333333-3333-3333-3333-333333333333"), email="probe@example.com")
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _client_factory(handler):
    transport = httpx.MockTransport(handler)

    def factory(*args, **kwargs):
        return _REAL_ASYNC_CLIENT(transport=transport, *args, **kwargs)

    return factory


@pytest.fixture
def api_client():
    main_module.app.dependency_overrides[require_user] = lambda: USER
    try:
        yield TestClient(main_module.app)
    finally:
        main_module.app.dependency_overrides.pop(require_user, None)


def test_ollama_probe_normalizes_url_parses_metadata_and_infers_capabilities():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "qwen3:4b",
                        "size": 2500000000,
                        "details": {"family": "qwen3", "parameter_size": "4.0B"},
                    },
                    {
                        "name": "bge-m3:latest",
                        "size": 1200000000,
                        "details": {"family": "bert", "parameter_size": "567M"},
                    },
                    {
                        "name": "bge-reranker-v2-m3",
                        "size": 1100000000,
                        "details": {"family": "xlm-roberta", "parameter_size": "568M"},
                    },
                    # Duplicate should be collapsed.
                    {
                        "name": "qwen3:4b",
                        "size": 2500000000,
                        "details": {"family": "qwen3", "parameter_size": "4.0B"},
                    },
                ]
            },
        )

    assert normalize_ollama_base("http://localhost:11434/v1/") == "http://localhost:11434"
    assert normalize_ollama_base("http://localhost:11434/api") == "http://localhost:11434"

    result = asyncio.run(
        probe_channel(
            ChannelTarget(provider="ollama", base_url="http://localhost:11434/v1"),
            client_factory=_client_factory(handler),
        )
    )

    assert seen["url"] == "http://localhost:11434/api/tags"
    assert seen["auth"] is None
    assert result.reachable is True
    assert result.status_code == 200
    assert result.endpoint == "http://localhost:11434/api/tags"
    assert result.latency_ms >= 0
    assert result.detail == ""
    assert result.models == ["bge-m3:latest", "bge-reranker-v2-m3", "qwen3:4b"]

    by_id = {item.model_id: item for item in result.discovered}
    assert by_id["qwen3:4b"].size_bytes == 2500000000
    assert by_id["qwen3:4b"].family == "qwen3"
    assert by_id["qwen3:4b"].parameter_size == "4.0B"
    assert (by_id["qwen3:4b"].chat, by_id["qwen3:4b"].embedding, by_id["qwen3:4b"].rerank) == (
        True,
        False,
        False,
    )
    assert (
        by_id["bge-m3:latest"].chat,
        by_id["bge-m3:latest"].embedding,
        by_id["bge-m3:latest"].rerank,
    ) == (False, True, False)
    assert (
        by_id["bge-reranker-v2-m3"].chat,
        by_id["bge-reranker-v2-m3"].embedding,
        by_id["bge-reranker-v2-m3"].rerank,
    ) == (False, False, True)


def test_openai_probe_appends_v1_and_handles_optional_auth_header():
    requests_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append((str(request.url), request.headers.get("Authorization")))
        return httpx.Response(
            200,
            json={"data": [{"id": "gpt-4o-mini"}, {"id": "text-embedding-3-small"}]},
        )

    assert normalize_openai_base("https://api.example.com/") == "https://api.example.com/v1"
    assert normalize_openai_base("https://api.example.com/v1/") == "https://api.example.com/v1"

    no_key = asyncio.run(
        probe_channel(
            ChannelTarget(provider="openai_compatible", base_url="https://api.example.com", api_key="  "),
            client_factory=_client_factory(handler),
        )
    )
    with_key = asyncio.run(
        probe_channel(
            ChannelTarget(
                provider="openai_compatible",
                base_url="https://api.example.com/v1",
                api_key="sk-test-123",
            ),
            client_factory=_client_factory(handler),
        )
    )

    assert requests_seen == [
        ("https://api.example.com/v1/models", None),
        ("https://api.example.com/v1/models", "Bearer sk-test-123"),
    ]
    assert no_key.reachable is True
    assert with_key.models == ["gpt-4o-mini", "text-embedding-3-small"]
    by_id = {item.model_id: item for item in with_key.discovered}
    assert by_id["gpt-4o-mini"].chat is True
    assert by_id["text-embedding-3-small"].embedding is True


@pytest.mark.parametrize(
    ("status_code", "expected_fragment"),
    [
        (401, "401"),
        (404, "404"),
    ],
)
def test_probe_reports_http_status_errors(status_code, expected_fragment):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": "denied"}, request=request)

    result = asyncio.run(
        probe_channel(
            ChannelTarget(provider="openai_compatible", base_url="https://api.example.com/v1", api_key="bad"),
            client_factory=_client_factory(handler),
        )
    )

    assert result.reachable is False
    assert result.status_code == status_code
    assert result.models == []
    assert result.discovered == []
    assert expected_fragment in result.detail


def test_probe_reports_timeout_connection_error_and_malformed_json():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    def malformed_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not json</html>", request=request)

    def wrong_shape_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": "not-a-list"}, request=request)

    target = ChannelTarget(provider="ollama", base_url="http://localhost:11434")

    timed_out = asyncio.run(probe_channel(target, client_factory=_client_factory(timeout_handler)))
    assert timed_out.reachable is False
    assert timed_out.status_code is None
    assert "超时" in timed_out.detail

    refused = asyncio.run(probe_channel(target, client_factory=_client_factory(connect_handler)))
    assert refused.reachable is False
    assert refused.status_code is None
    assert refused.detail

    bad_json = asyncio.run(probe_channel(target, client_factory=_client_factory(malformed_json_handler)))
    assert bad_json.reachable is False
    assert bad_json.status_code == 200
    assert bad_json.detail

    bad_shape = asyncio.run(probe_channel(target, client_factory=_client_factory(wrong_shape_handler)))
    assert bad_shape.reachable is False
    assert bad_shape.status_code == 200
    assert bad_shape.detail


def test_test_channel_endpoint_supports_draft_ollama_and_openai(api_client, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "http://localhost:11434/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen3:4b", "size": 100, "details": {"family": "qwen3", "parameter_size": "4B"}}]},
            )
        if str(request.url) == "https://gateway.example.com/v1/models":
            assert request.headers.get("Authorization") == "Bearer sk-live"
            return httpx.Response(200, json={"data": [{"id": "deepseek-chat"}]})
        raise AssertionError(f"Unexpected URL: {request.url}")

    monkeypatch.setattr("app.model_catalog.httpx.AsyncClient", _client_factory(handler))

    ollama_resp = api_client.post(
        "/rag/model-channels/test",
        json={"provider": "ollama", "base_url": "http://localhost:11434/v1"},
    )
    assert ollama_resp.status_code == 200
    ollama_body = ollama_resp.json()
    assert ollama_body["reachable"] is True
    assert ollama_body["endpoint"] == "http://localhost:11434/api/tags"
    assert ollama_body["status_code"] == 200
    assert ollama_body["models"] == ["qwen3:4b"]
    assert ollama_body["discovered"][0]["family"] == "qwen3"

    openai_resp = api_client.post(
        "/rag/model-channels/test",
        json={
            "provider": "openai_compatible",
            "base_url": "https://gateway.example.com",
            "api_key": "sk-live",
        },
    )
    assert openai_resp.status_code == 200
    openai_body = openai_resp.json()
    assert openai_body["reachable"] is True
    assert openai_body["endpoint"] == "https://gateway.example.com/v1/models"
    assert openai_body["models"] == ["deepseek-chat"]


def test_test_channel_endpoint_falls_back_to_stored_secret_for_existing_channel(api_client, monkeypatch):
    channel_id = uuid4()
    seen_auth = []

    def fake_get_channel(cid: UUID, *, reveal_key: bool = False):
        if cid != channel_id:
            return None
        return {
            "id": channel_id,
            "name": "DeepSeek",
            "provider": "openai_compatible",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-stored-secret" if reveal_key else "****cret",
            "enabled": True,
        }

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        return httpx.Response(200, json={"data": [{"id": "deepseek-chat"}]})

    monkeypatch.setattr(main_module.model_catalog, "get_channel", fake_get_channel)
    monkeypatch.setattr("app.model_catalog.httpx.AsyncClient", _client_factory(handler))

    resp = api_client.post(
        "/rag/model-channels/test",
        json={
            "provider": "openai_compatible",
            "base_url": "https://api.deepseek.com",
            "api_key": "",
            "channel_id": str(channel_id),
        },
    )
    assert resp.status_code == 200
    assert resp.json()["reachable"] is True
    assert seen_auth == ["Bearer sk-stored-secret"]

    missing_resp = api_client.post(
        "/rag/model-channels/test",
        json={
            "provider": "openai_compatible",
            "base_url": "https://api.deepseek.com",
            "api_key": "",
            "channel_id": str(uuid4()),
        },
    )
    assert missing_resp.status_code == 404


def test_test_channel_endpoint_rejects_invalid_url(api_client):
    resp = api_client.post(
        "/rag/model-channels/test",
        json={"provider": "ollama", "base_url": "ftp://localhost:11434"},
    )
    assert resp.status_code == 422


def test_discover_endpoint_returns_rich_probe_diagnostics(api_client, monkeypatch):
    channel_id = uuid4()

    def fake_get_channel(cid: UUID, *, reveal_key: bool = False):
        if cid != channel_id:
            return None
        return {
            "id": channel_id,
            "name": "Local Ollama",
            "provider": "ollama",
            "base_url": "http://localhost:11434/v1",
            "api_key": "",
            "enabled": True,
        }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "qwen3:4b",
                        "size": 2500000000,
                        "details": {"family": "qwen3", "parameter_size": "4B"},
                    }
                ]
            },
        )

    monkeypatch.setattr(main_module.model_catalog, "get_channel", fake_get_channel)
    monkeypatch.setattr("app.model_catalog.httpx.AsyncClient", _client_factory(handler))

    resp = api_client.post(f"/rag/model-channels/{channel_id}/discover")
    assert resp.status_code == 200
    body = resp.json()
    assert body["reachable"] is True
    assert body["latency_ms"] >= 0
    assert body["endpoint"] == "http://localhost:11434/api/tags"
    assert body["status_code"] == 200
    assert body["models"] == ["qwen3:4b"]
    assert body["discovered"] == [
        {
            "model_id": "qwen3:4b",
            "size_bytes": 2500000000,
            "family": "qwen3",
            "parameter_size": "4B",
            "chat": True,
            "embedding": False,
            "rerank": False,
        }
    ]


def test_create_catalog_model_returns_409_on_duplicate(api_client, monkeypatch):
    channel_id = uuid4()

    monkeypatch.setattr(
        main_module.model_catalog,
        "get_channel",
        lambda cid, *, reveal_key=False: {"id": channel_id, "name": "Ollama", "provider": "ollama"}
        if cid == channel_id
        else None,
    )
    monkeypatch.setattr("app.model_catalog._ensure_schema", lambda: None)
    monkeypatch.setattr(
        main_module.model_catalog,
        "find_model",
        lambda cid, mid: {"id": uuid4(), "channel_id": cid, "model_id": mid}
        if cid == channel_id and mid == "qwen3:4b"
        else None,
    )

    resp = api_client.post(
        "/rag/models",
        json={"channel_id": str(channel_id), "model_id": " qwen3:4b ", "chat": True},
    )
    assert resp.status_code == 409
    assert "qwen3:4b" in resp.json()["detail"]


def test_active_ref_normalizes_ollama_base_url(monkeypatch):
    catalog = ModelCatalog()
    channel_id = uuid4()
    model_id = uuid4()

    monkeypatch.setattr(catalog, "_settings_row", lambda: {"chat_model_id": model_id})
    monkeypatch.setattr(
        catalog,
        "get_model",
        lambda mid: {
            "id": model_id,
            "channel_id": channel_id,
            "model_id": "qwen3:4b",
            "display_name": "Qwen 3",
            "enabled": True,
        },
    )
    monkeypatch.setattr(
        catalog,
        "get_channel",
        lambda cid, *, reveal_key=False: {
            "id": channel_id,
            "provider": "ollama",
            "base_url": "http://localhost:11434/v1/",
            "api_key": "",
            "enabled": True,
        },
    )

    ref = catalog.active_ref("chat")
    assert ref is not None
    assert ref.base_url == "http://localhost:11434"
