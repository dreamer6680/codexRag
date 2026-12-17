"""Postgres-backed model channels, model catalog and active model selection.

The env settings remain the bootstrap defaults. Until a runtime setting row is
saved from the UI, `active_ref` returns None and callers keep using the previous
`.env` behaviour, so existing installations and tests are unaffected.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import httpx

from .channel_probe import (
    ChannelProbeResult,
    ChannelTarget,
    guess_capabilities,
    normalize_ollama_base,
    normalize_openai_base,
    probe_channel,
)
from .model_ref import ModelRef
from .settings import settings

if TYPE_CHECKING:
    from .models import TestModelChannelRequest


def _connect():
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(settings.postgres_dsn, row_factory=dict_row)


def _ensure_schema() -> None:
    from .document_catalog import apply_migrations

    with _connect() as conn:
        apply_migrations(conn)


def _field(payload, key: str, default=None):
    """Accept both pydantic request objects and plain dicts."""
    if isinstance(payload, dict):
        return payload.get(key, default)
    return getattr(payload, key, default)


def _mask(key: str) -> str:
    return f"****{key[-4:]}" if key else ""


_openai_base = normalize_openai_base


def _provider_from_base(base_url: str) -> str:
    """Legacy OLLAMA_BASE_URL sometimes points at an OpenAI-compatible gateway."""
    url = base_url.rstrip("/")
    local = "localhost" in url or "127.0.0.1" in url or "host.docker.internal" in url
    return "ollama" if local and not url.endswith("/v1") else "openai_compatible"


_guess_capabilities = guess_capabilities


class ModelCatalog:
    # -- channels -----------------------------------------------------------

    def list_channels(self) -> list[dict]:
        _ensure_schema()
        with _connect() as conn:
            rows = conn.execute(
                "SELECT * FROM model_channels ORDER BY created_at, name"
            ).fetchall()
        return [{**row, "api_key": _mask(row["api_key"])} for row in rows]

    def create_channel(self, payload) -> dict:
        _ensure_schema()
        row = {
            "id": uuid4(),
            "name": _field(payload, "name", "").strip(),
            "provider": _field(payload, "provider"),
            "base_url": _field(payload, "base_url", "").rstrip("/"),
            "api_key": _field(payload, "api_key", "") or "",
            "enabled": _field(payload, "enabled", True),
        }
        with _connect() as conn:
            conn.execute(
                """INSERT INTO model_channels (id, name, provider, base_url, api_key, enabled)
                   VALUES (%(id)s, %(name)s, %(provider)s, %(base_url)s, %(api_key)s, %(enabled)s)""",
                row,
            )
            created = conn.execute(
                "SELECT * FROM model_channels WHERE id = %s", (row["id"],)
            ).fetchone()
        return {**created, "api_key": _mask(created["api_key"])}

    def get_channel(self, channel_id: UUID, *, reveal_key: bool = False) -> dict | None:
        _ensure_schema()
        with _connect() as conn:
            row = conn.execute(
                "SELECT * FROM model_channels WHERE id = %s", (channel_id,)
            ).fetchone()
        if not row:
            return None
        return row if reveal_key else {**row, "api_key": _mask(row["api_key"])}

    def update_channel(self, channel_id: UUID, payload) -> dict | None:
        current = self.get_channel(channel_id, reveal_key=True)
        if not current:
            return None
        values = {
            "name": current["name"],
            "provider": current["provider"],
            "base_url": current["base_url"],
            # Empty means "keep the stored key"; the UI only shows a mask.
            "api_key": current["api_key"],
            "enabled": current["enabled"],
        }
        for field in values:
            incoming = _field(payload, field)
            if incoming is None or (field == "api_key" and incoming == ""):
                continue
            values[field] = incoming
        values["base_url"] = values["base_url"].rstrip("/")
        values["id"] = channel_id
        with _connect() as conn:
            conn.execute(
                """UPDATE model_channels SET name=%(name)s, provider=%(provider)s,
                       base_url=%(base_url)s, api_key=%(api_key)s, enabled=%(enabled)s,
                       updated_at=NOW() WHERE id=%(id)s""",
                values,
            )
        return self.get_channel(channel_id)

    def delete_channel(self, channel_id: UUID) -> bool:
        _ensure_schema()
        with _connect() as conn:
            cursor = conn.execute("DELETE FROM model_channels WHERE id = %s", (channel_id,))
            return cursor.rowcount > 0

    async def probe_target(self, payload: TestModelChannelRequest) -> ChannelProbeResult:
        api_key = (_field(payload, "api_key", "") or "").strip()
        channel_id = _field(payload, "channel_id")
        if not api_key and channel_id is not None:
            channel = self.get_channel(channel_id, reveal_key=True)
            if not channel:
                raise LookupError("渠道不存在")
            api_key = channel["api_key"]
        target = ChannelTarget(
            provider=_field(payload, "provider"),
            base_url=_field(payload, "base_url", ""),
            api_key=api_key,
        )
        return await probe_channel(target, client_factory=httpx.AsyncClient)

    async def probe_channel_by_id(self, channel_id: UUID) -> ChannelProbeResult:
        channel = self.get_channel(channel_id, reveal_key=True)
        if not channel:
            raise LookupError("渠道不存在")
        target = ChannelTarget(
            provider=channel["provider"],
            base_url=channel["base_url"],
            api_key=channel["api_key"],
        )
        return await probe_channel(target, client_factory=httpx.AsyncClient)

    async def discover(self, channel_id: UUID) -> tuple[list[str], str]:
        result = await self.probe_channel_by_id(channel_id)
        return result.models, result.detail

    async def sync_models(self, channel_id: UUID) -> list[dict]:
        models, error = await self.discover(channel_id)
        if error:
            raise RuntimeError(error)
        created = []
        for model_id in models:
            existing = self.find_model(channel_id, model_id)
            if existing:
                continue
            chat, embedding, rerank = _guess_capabilities(model_id)
            created.append(self.create_model({
                "channel_id": channel_id,
                "model_id": model_id,
                "display_name": "",
                "chat": chat,
                "embedding": embedding,
                "rerank": rerank,
                "enabled": True,
                "priority": 100,
            }))
        return created

    # -- models -------------------------------------------------------------

    def list_models(self, channel_id: UUID | None = None) -> list[dict]:
        _ensure_schema()
        sql = """SELECT m.*, c.name AS channel_name, c.provider AS channel_provider
                 FROM model_catalog m JOIN model_channels c ON c.id = m.channel_id"""
        params: tuple = ()
        if channel_id:
            sql += " WHERE m.channel_id = %s"
            params = (channel_id,)
        sql += " ORDER BY m.priority, m.model_id"
        with _connect() as conn:
            return conn.execute(sql, params).fetchall()

    def get_model(self, model_id: UUID) -> dict | None:
        _ensure_schema()
        with _connect() as conn:
            return conn.execute(
                """SELECT m.*, c.name AS channel_name, c.provider AS channel_provider
                   FROM model_catalog m JOIN model_channels c ON c.id = m.channel_id
                   WHERE m.id = %s""",
                (model_id,),
            ).fetchone()

    def find_model(self, channel_id: UUID, model_id: str) -> dict | None:
        _ensure_schema()
        with _connect() as conn:
            return conn.execute(
                "SELECT * FROM model_catalog WHERE channel_id = %s AND model_id = %s",
                (channel_id, model_id),
            ).fetchone()

    def create_model(self, values: dict) -> dict:
        _ensure_schema()
        model_id = values["model_id"].strip()
        if self.find_model(values["channel_id"], model_id):
            raise ValueError(f"模型 {model_id} 已存在于该渠道")
        record = {
            "id": uuid4(),
            "channel_id": values["channel_id"],
            "model_id": model_id,
            "display_name": (values.get("display_name") or "").strip(),
            "chat": bool(values.get("chat", True)),
            "embedding": bool(values.get("embedding", False)),
            "rerank": bool(values.get("rerank", False)),
            "enabled": bool(values.get("enabled", True)),
            "priority": int(values.get("priority", 100)),
        }
        with _connect() as conn:
            conn.execute(
                """INSERT INTO model_catalog
                       (id, channel_id, model_id, display_name, chat, embedding, rerank, enabled, priority)
                   VALUES (%(id)s, %(channel_id)s, %(model_id)s, %(display_name)s, %(chat)s,
                           %(embedding)s, %(rerank)s, %(enabled)s, %(priority)s)""",
                record,
            )
        return self.get_model(record["id"]) or record

    def update_model(self, model_id: UUID, payload) -> dict | None:
        current = self.get_model(model_id)
        if not current:
            return None
        values = {
            key: current[key]
            for key in ("model_id", "display_name", "chat", "embedding", "rerank", "enabled", "priority")
        }
        for key in values:
            incoming = getattr(payload, key, None)
            if incoming is not None:
                values[key] = incoming.strip() if isinstance(incoming, str) else incoming
        values["id"] = model_id
        with _connect() as conn:
            conn.execute(
                """UPDATE model_catalog SET model_id=%(model_id)s, display_name=%(display_name)s,
                       chat=%(chat)s, embedding=%(embedding)s, rerank=%(rerank)s,
                       enabled=%(enabled)s, priority=%(priority)s, updated_at=NOW()
                   WHERE id=%(id)s""",
                values,
            )
        return self.get_model(model_id)

    def delete_model(self, model_id: UUID) -> bool:
        _ensure_schema()
        with _connect() as conn:
            cursor = conn.execute("DELETE FROM model_catalog WHERE id = %s", (model_id,))
            return cursor.rowcount > 0

    # -- active selection ---------------------------------------------------

    def _settings_row(self) -> dict | None:
        _ensure_schema()
        with _connect() as conn:
            return conn.execute("SELECT * FROM model_runtime_settings WHERE id = TRUE").fetchone()

    def _label(self, model_id: UUID | None) -> str:
        if not model_id:
            return ""
        row = self.get_model(model_id)
        if not row:
            return ""
        display = row.get("display_name") or row["model_id"]
        return f"{row['channel_name']} / {display}"

    def settings_payload(self) -> dict:
        row = self._settings_row()
        if not row:
            return {
                "source": "env",
                "chat_model_id": None,
                "fallback_chat_model_id": None,
                "embedding_model_id": None,
                "rerank_model_id": None,
                "chat_label": settings.chat_model,
                "fallback_chat_label": settings.fallback_chat_model,
                "embedding_label": settings.embedding_model,
                "rerank_label": settings.rerank_model,
            }
        return {
            "source": "database",
            "chat_model_id": row["chat_model_id"],
            "fallback_chat_model_id": row["fallback_chat_model_id"],
            "embedding_model_id": row["embedding_model_id"],
            "rerank_model_id": row["rerank_model_id"],
            "chat_label": self._label(row["chat_model_id"]),
            "fallback_chat_label": self._label(row["fallback_chat_model_id"]),
            "embedding_label": self._label(row["embedding_model_id"]),
            "rerank_label": self._label(row["rerank_model_id"]),
        }

    def save_settings(self, payload) -> dict:
        _ensure_schema()
        ids = {
            "chat": payload.chat_model_id,
            "fallback": payload.fallback_chat_model_id,
            "embedding": payload.embedding_model_id,
            "rerank": payload.rerank_model_id,
        }
        for field, model_id in ids.items():
            if not model_id:
                continue
            row = self.get_model(model_id)
            if not row:
                raise LookupError(f"{field} 模型不存在")
            expected = "embedding" if field == "embedding" else "rerank" if field == "rerank" else "chat"
            if not row.get(expected):
                raise ValueError(f"模型 {row['model_id']} 未标记为{expected}用途")

        values = {
            "chat_model_id": ids["chat"],
            "fallback_chat_model_id": ids["fallback"],
            "embedding_model_id": ids["embedding"],
            "rerank_model_id": ids["rerank"],
        }
        with _connect() as conn:
            conn.execute(
                """INSERT INTO model_runtime_settings
                       (id, chat_model_id, fallback_chat_model_id, embedding_model_id, rerank_model_id)
                   VALUES (TRUE, %(chat_model_id)s, %(fallback_chat_model_id)s,
                           %(embedding_model_id)s, %(rerank_model_id)s)
                   ON CONFLICT (id) DO UPDATE SET
                       chat_model_id=EXCLUDED.chat_model_id,
                       fallback_chat_model_id=EXCLUDED.fallback_chat_model_id,
                       embedding_model_id=EXCLUDED.embedding_model_id,
                       rerank_model_id=EXCLUDED.rerank_model_id,
                       updated_at=NOW()""",
                values,
            )
        return self.settings_payload()

    def bootstrap_from_env(self) -> dict:
        """Copy the .env model configuration into editable database rows once."""
        if self._settings_row():
            return self.settings_payload()

        base_url = settings.ollama_base_url.rstrip("/")
        provider = _provider_from_base(base_url)
        chat_channel = self.create_channel({
            "name": "问答渠道（从 .env 导入）",
            "provider": provider,
            "base_url": base_url,
            "api_key": settings.openai_api_key,
            "enabled": True,
        })
        chat_channel_id = UUID(str(chat_channel["id"]))

        # An OpenAI-compatible gateway usually has no local embedding models.
        embedding_channel_id = chat_channel_id
        if provider == "openai_compatible" and settings.embedding_model:
            embedding_channel = self.create_channel({
                "name": "本地 Ollama（从 .env 导入）",
                "provider": "ollama",
                "base_url": "http://localhost:11434",
                "api_key": "",
                "enabled": True,
            })
            embedding_channel_id = UUID(str(embedding_channel["id"]))

        created: dict[str, UUID] = {}
        seen: dict[tuple[UUID, str], UUID] = {}
        for key, model_id, capability, channel_id in (
            ("chat", settings.chat_model, "chat", chat_channel_id),
            ("fallback", settings.fallback_chat_model, "chat", chat_channel_id),
            ("embedding", settings.embedding_model, "embedding", embedding_channel_id),
        ):
            if not model_id:
                continue
            cache_key = (channel_id, model_id)
            if cache_key in seen:
                created[key] = seen[cache_key]
                continue
            record = self.create_model({
                "channel_id": channel_id,
                "model_id": model_id,
                "display_name": "",
                "chat": capability == "chat",
                "embedding": capability == "embedding",
                "enabled": True,
                "priority": 100,
            })
            created[key] = UUID(str(record["id"]))
            seen[cache_key] = created[key]

        from .models import UpdateModelSettingsRequest

        payload = UpdateModelSettingsRequest(
            chat_model_id=created.get("chat"),
            fallback_chat_model_id=created.get("fallback"),
            embedding_model_id=created.get("embedding"),
        )
        return self.save_settings(payload)

    # -- resolution used by the runtime ------------------------------------

    def active_ref(self, kind: str) -> ModelRef | None:
        """Return the active model of a kind, or None to keep using .env."""
        try:
            row = self._settings_row()
            if not row:
                return None
            key = {
                "chat": "chat_model_id",
                "fallback_chat": "fallback_chat_model_id",
                "embedding": "embedding_model_id",
                "rerank": "rerank_model_id",
            }.get(kind)
            model_id = row.get(key) if key else None
            if not model_id:
                return None
            model = self.get_model(model_id)
            if not model or not model.get("enabled"):
                return None
            channel = self.get_channel(model["channel_id"], reveal_key=True)
            if not channel or not channel.get("enabled"):
                return None
            provider = channel["provider"]
            base_url = (
                normalize_openai_base(channel["base_url"])
                if provider == "openai_compatible"
                else normalize_ollama_base(channel["base_url"])
            )
            return ModelRef(
                id=UUID(str(model["id"])),
                provider=provider,
                base_url=base_url,
                api_key=channel["api_key"],
                model_id=model["model_id"],
                display_name=model.get("display_name") or "",
            )
        except Exception:
            # Catalogue failures must never take down chat; env defaults still work.
            return None
