import asyncio
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, require_user
from app.main import app
from app.model_catalog import ModelCatalog, _connect as model_db_connect, _provider_from_base
from app.model_ref import ModelRef
from app.models import UpdateModelSettingsRequest
from app.ollama import OllamaClient
from app.settings import settings

OWNER = UUID("22222222-2222-2222-2222-222222222222")
USER = AuthenticatedUser(id=OWNER, email="models@example.com")


@pytest.fixture
def models():
    catalog = ModelCatalog()
    with model_db_connect() as conn:
        previous_settings = conn.execute("SELECT * FROM model_runtime_settings WHERE id = TRUE").fetchone()
        conn.execute("DELETE FROM model_runtime_settings WHERE id = TRUE")
    created = []

    def track(channel_id):
        created.append(channel_id)

    yield catalog, track

    with model_db_connect() as conn:
        for channel_id in created:
            conn.execute("DELETE FROM model_channels WHERE id = %s", (channel_id,))
        conn.execute("DELETE FROM model_runtime_settings WHERE id = TRUE")
        if previous_settings is not None:
            conn.execute(
                """INSERT INTO model_runtime_settings
                       (id, chat_model_id, fallback_chat_model_id, embedding_model_id, rerank_model_id)
                   VALUES (TRUE, %(chat_model_id)s, %(fallback_chat_model_id)s,
                           %(embedding_model_id)s, %(rerank_model_id)s)""",
                previous_settings,
            )


def test_env_defaults_are_used_until_runtime_settings_exist(models):
    catalog, _ = models

    payload = catalog.settings_payload()

    assert payload["source"] == "env"
    assert payload["chat_label"] == settings.chat_model
    assert catalog.active_ref("chat") is None


def test_bootstrap_imports_env_models_into_editable_rows(models):
    catalog, track = models
    before_ids = {UUID(str(channel["id"])) for channel in catalog.list_channels()}

    payload = catalog.bootstrap_from_env()
    channels = catalog.list_channels()
    for channel in channels:
        channel_id = UUID(str(channel["id"]))
        if channel_id not in before_ids:
            track(channel_id)

    assert payload["source"] == "database"
    assert payload["chat_model_id"] is not None
    assert payload["embedding_model_id"] is not None
    chat = catalog.active_ref("chat")
    embedding = catalog.active_ref("embedding")
    assert isinstance(chat, ModelRef)
    assert isinstance(embedding, ModelRef)
    assert chat.model_id == settings.chat_model
    assert embedding.model_id == settings.embedding_model
    assert chat.provider == _provider_from_base(settings.ollama_base_url)

    # Idempotent: a second call must not duplicate channels or models.
    again = catalog.bootstrap_from_env()
    assert again["chat_model_id"] == payload["chat_model_id"]
    assert len(catalog.list_channels()) == len(channels)


def test_channel_crud_masks_the_api_key_and_empty_update_keeps_it(models):
    catalog, track = models
    from app.models import CreateModelChannelRequest, UpdateModelChannelRequest

    channel = catalog.create_channel(CreateModelChannelRequest(
        name="DeepSeek", provider="openai_compatible",
        base_url="https://api.deepseek.com/v1/", api_key="sk-abcdefgh1234",
    ))
    track(UUID(str(channel["id"])))

    assert channel["base_url"] == "https://api.deepseek.com/v1"
    assert channel["api_key"] == "****1234"
    assert "abcdefgh" not in str(catalog.list_channels())

    updated = catalog.update_channel(
        UUID(str(channel["id"])), UpdateModelChannelRequest(api_key="", enabled=False)
    )
    assert updated["enabled"] is False
    assert catalog.get_channel(channel["id"], reveal_key=True)["api_key"] == "sk-abcdefgh1234"


def test_settings_reject_a_model_with_the_wrong_capability(models):
    catalog, track = models
    channel = catalog.create_channel(type("Payload", (), {
        "name": "本地", "provider": "ollama", "base_url": "http://localhost:11434",
        "api_key": "", "enabled": True,
    })())
    track(UUID(str(channel["id"])))
    model = catalog.create_model({
        "channel_id": channel["id"], "model_id": "bge-m3", "chat": False, "embedding": True,
    })

    with pytest.raises(ValueError):
        catalog.save_settings(UpdateModelSettingsRequest(chat_model_id=model["id"]))

    saved = catalog.save_settings(UpdateModelSettingsRequest(embedding_model_id=model["id"]))
    assert saved["source"] == "database"
    assert catalog.active_ref("embedding").model_id == "bge-m3"


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeAsyncClient:
    payload = {"data": [{"id": "deepseek-chat"}, {"id": "bge-m3"}]}

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, url, headers=None):
        assert url.endswith("/v1/models")
        assert headers["Authorization"].startswith("Bearer ")
        return FakeResponse(self.payload)


def test_sync_discovers_models_and_guesses_capabilities(models, monkeypatch):
    catalog, track = models
    channel = catalog.create_channel(type("Payload", (), {
        "name": "DeepSeek", "provider": "openai_compatible",
        "base_url": "https://api.deepseek.com/v1", "api_key": "sk-key", "enabled": True,
    })())
    track(UUID(str(channel["id"])))
    monkeypatch.setattr("app.model_catalog.httpx.AsyncClient", FakeAsyncClient)

    created = asyncio.run(catalog.sync_models(UUID(str(channel["id"]))))

    assert {item["model_id"] for item in created} == {"deepseek-chat", "bge-m3"}
    by_id = {item["model_id"]: item for item in created}
    assert by_id["deepseek-chat"]["chat"] is True
    assert by_id["bge-m3"]["embedding"] is True
    assert by_id["bge-m3"]["chat"] is False
    # A second sync is a no-op instead of creating duplicates.
    assert asyncio.run(catalog.sync_models(UUID(str(channel["id"])))) == []


def test_database_chat_channel_is_used_by_the_client(models, monkeypatch):
    catalog, track = models
    channel = catalog.create_channel(type("Payload", (), {
        "name": "代理", "provider": "openai_compatible",
        "base_url": "https://gateway.example.com/v1", "api_key": "sk-key", "enabled": True,
    })())
    track(UUID(str(channel["id"])))
    model = catalog.create_model({
        "channel_id": channel["id"], "model_id": "my-chat", "chat": True,
    })
    catalog.save_settings(UpdateModelSettingsRequest(chat_model_id=model["id"]))

    client = OllamaClient()
    chosen, error = asyncio.run(client.choose_chat_model())

    assert error is None
    assert isinstance(chosen, ModelRef)
    assert chosen.provider == "openai_compatible"
    assert chosen.base_url == "https://gateway.example.com/v1"
    from langchain_openai import ChatOpenAI

    assert isinstance(client.chat_model(chosen), ChatOpenAI)


def test_model_management_endpoints_are_protected_and_work(models):
    catalog, track = models
    from app.auth import require_admin
    app.dependency_overrides[require_user] = lambda: USER
    app.dependency_overrides[require_admin] = lambda: USER
    try:
        client = TestClient(app)
        assert client.get("/rag/model-channels").status_code == 200

        created = client.post("/rag/model-channels", json={
            "name": "本地 Ollama", "provider": "ollama", "base_url": "http://localhost:11434",
        })
        assert created.status_code == 201
        channel_id = created.json()["id"]
        track(UUID(channel_id))

        added = client.post("/rag/models", json={
            "channel_id": channel_id, "model_id": "qwen3:4b", "chat": True,
        })
        assert added.status_code == 201
        model_id = added.json()["id"]

        settings_response = client.patch("/rag/model-settings", json={"chat_model_id": model_id})
        assert settings_response.status_code == 200
        assert settings_response.json()["source"] == "database"

        assert client.delete(f"/rag/models/{model_id}").status_code == 204
        assert client.delete(f"/rag/model-channels/{channel_id}").status_code == 204
    finally:
        app.dependency_overrides.pop(require_user, None)
        app.dependency_overrides.pop(require_admin, None)
