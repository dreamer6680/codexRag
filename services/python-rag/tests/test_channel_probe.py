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
from app.model_catalog import ModelCatalog, reset_schema_cache

USER = AuthenticatedUser(id=UUID("33333333-3333-3333-3333-333333333333"), email="probe@example.com")
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _client_factory(handler):
    transport = httpx.MockTransport(handler)

    def factory(*args, **kwargs):
        return _REAL_ASYNC_CLIENT(transport=transport, *args, **kwargs)

    return factory


@pytest.fixture
def api_client():
    from app.auth import require_admin
    main_module.app.dependency_overrides[require_user] = lambda: USER
    main_module.app.dependency_overrides[require_admin] = lambda: USER
    try:
        yield TestClient(main_module.app)
    finally:
        main_module.app.dependency_overrides.pop(require_user, None)
        main_module.app.dependency_overrides.pop(require_admin, None)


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
    connections: list[_FakeConn] = []

    def fake_connect():
        def responder(sql: str, params):
            if "FROM model_channels WHERE id = %s" in sql:
                return [{"id": channel_id, "name": "Ollama", "provider": "ollama", "api_key": ""}]
            if "FROM model_catalog WHERE channel_id = %s AND model_id = %s" in sql:
                assert params == (channel_id, "qwen3:4b")
                return [{"id": uuid4()}]
            raise AssertionError(f"Unexpected SQL: {sql}")

        conn = _FakeConn(responder)
        connections.append(conn)
        return conn

    monkeypatch.setattr("app.model_catalog._connect", fake_connect)
    monkeypatch.setattr("app.model_catalog._ensure_schema_on", lambda _conn: None)

    resp = api_client.post(
        "/rag/models",
        json={"channel_id": str(channel_id), "model_id": " qwen3:4b ", "chat": True},
    )
    assert resp.status_code == 409
    assert "qwen3:4b" in resp.json()["detail"]
    assert len(connections) == 2  # 1 for channel lookup in main.py + 1 for create_model


class _FakeCursor:
    def __init__(self, rows):
        self._rows = list(rows)
        self.rowcount = len(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeConn:
    def __init__(self, responder):
        self._responder = responder
        self.queries: list[tuple[str, object]] = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql: str, params=None):
        self.queries.append((sql, params))
        return _FakeCursor(self._responder(sql, params))


def test_ollama_model_specific_probe_show_success_and_404_pull_hint():
    seen = {}

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["body"] = request.content.decode("utf-8")
        return httpx.Response(
            200,
            json={
                "details": {
                    "family": "qwen3",
                    "parameter_size": "4.0B",
                }
            },
        )

    ok_result = asyncio.run(
        probe_channel(
            ChannelTarget(
                provider="ollama",
                base_url="http://localhost:11434/v1/",
                api_key="ollama-secret",
                model_id="qwen3:4b",
            ),
            client_factory=_client_factory(ok_handler),
        )
    )

    assert seen["method"] == "POST"
    assert seen["url"] == "http://localhost:11434/api/show"
    assert seen["auth"] == "Bearer ollama-secret"
    assert '"name"' in seen["body"] and "qwen3:4b" in seen["body"]
    assert ok_result.reachable is True
    assert ok_result.status_code == 200
    assert ok_result.endpoint == "http://localhost:11434/api/show"
    assert ok_result.models == ["qwen3:4b"]
    assert len(ok_result.discovered) == 1
    assert ok_result.discovered[0].family == "qwen3"
    assert ok_result.discovered[0].parameter_size == "4.0B"
    assert ok_result.discovered[0].chat is True

    def missing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"}, request=request)

    missing_result = asyncio.run(
        probe_channel(
            ChannelTarget(
                provider="ollama",
                base_url="http://localhost:11434",
                model_id="llama3:8b",
            ),
            client_factory=_client_factory(missing_handler),
        )
    )

    assert missing_result.reachable is False
    assert missing_result.status_code == 404
    assert missing_result.endpoint == "http://localhost:11434/api/show"
    assert "ollama pull llama3:8b" in missing_result.detail


def test_openai_model_specific_probe_chat_embeddings_and_auth_error():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url), request.headers.get("Authorization"), request.read()))
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2]}]})
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})
        raise AssertionError(f"Unexpected path: {request.url}")

    chat_result = asyncio.run(
        probe_channel(
            ChannelTarget(
                provider="openai_compatible",
                base_url="https://api.example.com",
                api_key="sk-chat",
                model_id="gpt-4o-mini",
            ),
            client_factory=_client_factory(handler),
        )
    )
    embed_result = asyncio.run(
        probe_channel(
            ChannelTarget(
                provider="openai_compatible",
                base_url="https://api.example.com/v1",
                api_key="sk-embed",
                model_id="text-embedding-3-small",
            ),
            client_factory=_client_factory(handler),
        )
    )
    explicit_embed_result = asyncio.run(
        probe_channel(
            ChannelTarget(
                provider="openai_compatible",
                base_url="https://api.example.com",
                api_key="sk-embed2",
                model_id="custom-vec-v1",
                capability="embedding",
            ),
            client_factory=_client_factory(handler),
        )
    )

    assert chat_result.reachable is True
    assert chat_result.endpoint == "https://api.example.com/v1/chat/completions"
    assert chat_result.models == ["gpt-4o-mini"]
    assert chat_result.discovered[0].chat is True
    assert chat_result.discovered[0].embedding is False

    assert embed_result.reachable is True
    assert embed_result.endpoint == "https://api.example.com/v1/embeddings"
    assert embed_result.models == ["text-embedding-3-small"]
    assert embed_result.discovered[0].embedding is True
    assert embed_result.discovered[0].chat is False

    assert explicit_embed_result.reachable is True
    assert explicit_embed_result.endpoint == "https://api.example.com/v1/embeddings"
    assert explicit_embed_result.discovered[0].embedding is True
    assert explicit_embed_result.discovered[0].chat is False

    assert calls[0][:3] == ("POST", "https://api.example.com/v1/chat/completions", "Bearer sk-chat")
    assert b'"max_tokens":1' in calls[0][3].replace(b" ", b"")
    assert calls[1][:3] == ("POST", "https://api.example.com/v1/embeddings", "Bearer sk-embed")
    assert b'"input":"ping"' in calls[1][3].replace(b" ", b"")

    def auth_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid api key"}, request=request)

    auth_failed = asyncio.run(
        probe_channel(
            ChannelTarget(
                provider="openai_compatible",
                base_url="https://api.example.com/v1",
                api_key="sk-bad",
                model_id="gpt-4o-mini",
            ),
            client_factory=_client_factory(auth_error_handler),
        )
    )
    assert auth_failed.reachable is False
    assert auth_failed.status_code == 401
    assert "401" in auth_failed.detail


def test_test_channel_endpoint_supports_model_probe_with_stored_secret(api_client, monkeypatch):
    channel_id = uuid4()
    seen = {}

    def fake_get_channel(cid: UUID, *, reveal_key: bool = False):
        if cid != channel_id:
            return None
        return {
            "id": channel_id,
            "name": "Gateway",
            "provider": "openai_compatible",
            "base_url": "https://gateway.example.com/v1",
            "api_key": "sk-secret-key" if reveal_key else "****-key",
            "enabled": True,
        }

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"data": [{"embedding": [0.5]}]})

    monkeypatch.setattr(main_module.model_catalog, "get_channel", fake_get_channel)
    monkeypatch.setattr("app.model_catalog.httpx.AsyncClient", _client_factory(handler))

    resp = api_client.post(
        "/rag/model-channels/test",
        json={
            "provider": "openai_compatible",
            "base_url": "https://gateway.example.com",
            "api_key": "",
            "channel_id": str(channel_id),
            "model_id": "custom-embed",
            "capability": "embedding",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["reachable"] is True
    assert body["endpoint"] == "https://gateway.example.com/v1/embeddings"
    assert body["models"] == ["custom-embed"]
    assert seen == {
        "method": "POST",
        "url": "https://gateway.example.com/v1/embeddings",
        "auth": "Bearer sk-secret-key",
    }


def test_active_ref_and_settings_payload_use_single_connection_and_cached_migrations(monkeypatch):
    reset_schema_cache()
    catalog = ModelCatalog()
    chat_id = uuid4()
    embed_id = uuid4()
    connections: list[_FakeConn] = []
    migration_runs = 0

    def fake_apply_migrations(conn):
        nonlocal migration_runs
        migration_runs += 1

    def responder(sql: str, params):
        if "FROM model_runtime_settings s" in sql:
            return [{
                "id": chat_id,
                "model_id": "qwen3:4b",
                "display_name": "Qwen 3",
                "model_enabled": True,
                "provider": "ollama",
                "base_url": "http://localhost:11434/v1/",
                "api_key": "ollama-token",
                "channel_enabled": True,
            }]
        if "SELECT * FROM model_runtime_settings" in sql:
            return [{
                "chat_model_id": chat_id,
                "fallback_chat_model_id": None,
                "embedding_model_id": embed_id,
                "rerank_model_id": None,
            }]
        if "WHERE m.id = ANY(%s)" in sql:
            return [
                {"id": chat_id, "model_id": "qwen3:4b", "display_name": "Qwen 3", "channel_name": "本地 Ollama"},
                {"id": embed_id, "model_id": "bge-m3", "display_name": "", "channel_name": "本地 Ollama"},
            ]
        raise AssertionError(f"Unexpected SQL: {sql}")

    def fake_connect():
        conn = _FakeConn(responder)
        connections.append(conn)
        return conn

    monkeypatch.setattr("app.model_catalog._connect", fake_connect)
    monkeypatch.setattr("app.document_catalog.apply_migrations", fake_apply_migrations)

    try:
        # 1. active_ref uses 1 connection, 1 SQL JOIN query, and triggers migrations once.
        ref = catalog.active_ref("chat")
        assert ref is not None
        assert ref.base_url == "http://localhost:11434"
        assert ref.api_key == "ollama-token"
        assert len(connections) == 1
        assert len(connections[0].queries) == 1
        assert migration_runs == 1

        # 2. settings_payload uses 1 connection and does NOT re-run migrations.
        payload = catalog.settings_payload()
        assert payload["source"] == "database"
        assert payload["chat_label"] == "本地 Ollama / Qwen 3"
        assert payload["embedding_label"] == "本地 Ollama / bge-m3"
        assert payload["fallback_chat_label"] == ""
        assert len(connections) == 2
        assert len(connections[1].queries) == 2
        assert migration_runs == 1

        # 3. reset_schema_cache() re-enables one migration pass for the DSN.
        reset_schema_cache()
        assert catalog.active_ref("chat") is not None
        assert len(connections) == 3
        assert migration_runs == 2
    finally:
        reset_schema_cache()
