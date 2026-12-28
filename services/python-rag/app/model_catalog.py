"""Postgres-backed model channels, model catalog and active model selection.

The env settings remain the bootstrap defaults. Until a runtime setting row is
saved from the UI, `active_ref` returns None and callers keep using the previous
`.env` behaviour, so existing installations and tests are unaffected.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel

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

_migrated_dsns: set[str] = set()

_ACTIVE_KIND_COLUMNS = {
    "chat": "chat_model_id",
    "fallback_chat": "fallback_chat_model_id",
    "embedding": "embedding_model_id",
    "rerank": "rerank_model_id",
}

_MODEL_JOIN_SQL = """SELECT m.*, c.name AS channel_name, c.provider AS channel_provider, c.enabled AS channel_enabled
                     FROM model_catalog m JOIN model_channels c ON c.id = m.channel_id"""


def _connect():
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(settings.postgres_dsn, row_factory=dict_row)


def reset_schema_cache() -> None:
    _migrated_dsns.clear()


def _ensure_schema_on(conn) -> None:
    dsn = settings.postgres_dsn
    if dsn in _migrated_dsns:
        return
    from .document_catalog import apply_migrations

    apply_migrations(conn)
    _migrated_dsns.add(dsn)


def _payload_dict(payload: Any) -> dict[str, Any]:
    """Normalize Pydantic models, mappings, and simple attribute objects at the boundary."""
    if isinstance(payload, BaseModel):
        return payload.model_dump()
    if isinstance(payload, Mapping):
        return dict(payload)
    result: dict[str, Any] = {}
    for key in dir(payload):
        if key.startswith("_"):
            continue
        value = getattr(payload, key)
        if not callable(value):
            result[key] = value
    return result


def _mask(key: str) -> str:
    if not key:
        return ""
    if len(key) < 12:
        return "****"
    return f"****{key[-4:]}"


def _normalized_origin(url: str) -> tuple[str, str, int]:
    from urllib.parse import urlparse

    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    return (scheme, hostname, port)


def _format_label(row: Mapping[str, Any]) -> str:
    display = row.get("display_name") or row["model_id"]
    return f"{row['channel_name']} / {display}"


def _build_database_settings_payload(row: Mapping[str, Any], labels: Mapping[str, str]) -> dict:
    def label_for(model_id: UUID | None) -> str:
        return labels.get(str(model_id), "") if model_id is not None else ""

    return {
        "source": "database",
        "chat_model_id": row["chat_model_id"],
        "fallback_chat_model_id": row["fallback_chat_model_id"],
        "embedding_model_id": row["embedding_model_id"],
        "rerank_model_id": row["rerank_model_id"],
        "chat_label": label_for(row["chat_model_id"]),
        "fallback_chat_label": label_for(row["fallback_chat_model_id"]),
        "embedding_label": label_for(row["embedding_model_id"]),
        "rerank_label": label_for(row["rerank_model_id"]),
    }


_openai_base = normalize_openai_base


def _provider_from_base(base_url: str) -> str:
    """Legacy OLLAMA_BASE_URL sometimes points at an OpenAI-compatible gateway."""
    url = base_url.rstrip("/")
    local = "localhost" in url or "127.0.0.1" in url or "host.docker.internal" in url
    return "ollama" if local and not url.endswith("/v1") else "openai_compatible"


_guess_capabilities = guess_capabilities


class ModelCatalog:
    @contextmanager
    def _db(self):
        with _connect() as conn:
            _ensure_schema_on(conn)
            yield conn

    # -- channels -----------------------------------------------------------

    def list_channels(self) -> list[dict]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM model_channels ORDER BY created_at, name"
            ).fetchall()
        return [{**row, "api_key": _mask(row["api_key"])} for row in rows]

    def create_channel(self, payload) -> dict:
        from .channel_probe import _validate_probe_url

        data = _payload_dict(payload)
        base_url = str(data.get("base_url") or "").rstrip("/")
        _validate_probe_url(base_url)
        row = {
            "id": uuid4(),
            "name": str(data.get("name") or "").strip(),
            "provider": data.get("provider"),
            "base_url": base_url,
            "api_key": data.get("api_key") or "",
            "enabled": bool(data.get("enabled", True)),
        }
        with self._db() as conn:
            created = conn.execute(
                """INSERT INTO model_channels (id, name, provider, base_url, api_key, enabled)
                   VALUES (%(id)s, %(name)s, %(provider)s, %(base_url)s, %(api_key)s, %(enabled)s)
                   RETURNING *""",
                row,
            ).fetchone()
        return {**created, "api_key": _mask(created["api_key"])}

    def get_channel(self, channel_id: UUID, *, reveal_key: bool = False) -> dict | None:
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM model_channels WHERE id = %s", (channel_id,)
            ).fetchone()
        if not row:
            return None
        return row if reveal_key else {**row, "api_key": _mask(row["api_key"])}

    def update_channel(self, channel_id: UUID, payload) -> dict | None:
        data = _payload_dict(payload)
        with self._db() as conn:
            current = conn.execute(
                "SELECT * FROM model_channels WHERE id = %s", (channel_id,)
            ).fetchone()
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
                incoming = data.get(field)
                if incoming is None:
                    continue
                if field == "api_key" and (
                    incoming == ""
                    or (
                        isinstance(incoming, str)
                        and incoming == _mask(current["api_key"])
                    )
                ):
                    continue
                values[field] = incoming
            from .channel_probe import _validate_probe_url

            values["base_url"] = values["base_url"].rstrip("/")
            _validate_probe_url(values["base_url"])
            values["id"] = channel_id
            updated = conn.execute(
                """UPDATE model_channels SET name=%(name)s, provider=%(provider)s,
                       base_url=%(base_url)s, api_key=%(api_key)s, enabled=%(enabled)s,
                       updated_at=NOW() WHERE id=%(id)s
                   RETURNING *""",
                values,
            ).fetchone()
        return {**updated, "api_key": _mask(updated["api_key"])}

    def delete_channel(self, channel_id: UUID) -> bool:
        with self._db() as conn:
            cursor = conn.execute("DELETE FROM model_channels WHERE id = %s", (channel_id,))
            return cursor.rowcount > 0

    async def probe_target(self, payload: TestModelChannelRequest) -> ChannelProbeResult:
        data = _payload_dict(payload)
        api_key = str(data.get("api_key") or "").strip()
        channel_id = data.get("channel_id")
        if not api_key and channel_id is not None:
            channel = self.get_channel(channel_id, reveal_key=True)
            if not channel:
                raise LookupError("渠道不存在")
            if _normalized_origin(str(data.get("base_url") or "")) != _normalized_origin(channel["base_url"]):
                raise ValueError("测试地址与已保存渠道不一致，请重新填写 API Key")
            api_key = channel["api_key"]
        target = ChannelTarget(
            provider=data.get("provider"),
            base_url=str(data.get("base_url") or ""),
            api_key=api_key,
            model_id=data.get("model_id"),
            capability=data.get("capability") or "auto",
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
        if not models:
            return []
        with self._db() as conn:
            existing_rows = conn.execute(
                "SELECT model_id FROM model_catalog WHERE channel_id = %s",
                (channel_id,),
            ).fetchall()
            existing = {row["model_id"] for row in existing_rows}
            inserted_ids: list[UUID] = []
            for raw_model_id in models:
                model_id = raw_model_id.strip()
                if not model_id or model_id in existing:
                    continue
                chat, embedding, rerank = _guess_capabilities(model_id)
                new_id = uuid4()
                conn.execute(
                    """INSERT INTO model_catalog
                           (id, channel_id, model_id, display_name, chat, embedding, rerank, enabled, priority)
                       VALUES (%s, %s, %s, '', %s, %s, %s, TRUE, 100)""",
                    (new_id, channel_id, model_id, chat, embedding, rerank),
                )
                existing.add(model_id)
                inserted_ids.append(new_id)
            if not inserted_ids:
                return []
            return conn.execute(
                f"{_MODEL_JOIN_SQL} WHERE m.id = ANY(%s) ORDER BY m.priority, m.model_id",
                (inserted_ids,),
            ).fetchall()

    # -- models -------------------------------------------------------------

    def list_models(self, channel_id: UUID | None = None) -> list[dict]:
        sql = _MODEL_JOIN_SQL
        params: tuple = ()
        if channel_id:
            sql += " WHERE m.channel_id = %s"
            params = (channel_id,)
        sql += " ORDER BY m.priority, m.model_id"
        with self._db() as conn:
            return conn.execute(sql, params).fetchall()

    def get_model(self, model_id: UUID) -> dict | None:
        with self._db() as conn:
            return conn.execute(
                f"{_MODEL_JOIN_SQL} WHERE m.id = %s",
                (model_id,),
            ).fetchone()

    def find_model(self, channel_id: UUID, model_id: str) -> dict | None:
        with self._db() as conn:
            return conn.execute(
                "SELECT * FROM model_catalog WHERE channel_id = %s AND model_id = %s",
                (channel_id, model_id),
            ).fetchone()

    def create_model(self, values: dict) -> dict:
        data = _payload_dict(values)
        model_id = str(data["model_id"]).strip()
        channel_id = data["channel_id"]
        record = {
            "id": uuid4(),
            "channel_id": channel_id,
            "model_id": model_id,
            "display_name": str(data.get("display_name") or "").strip(),
            "chat": bool(data.get("chat", True)),
            "embedding": bool(data.get("embedding", False)),
            "rerank": bool(data.get("rerank", False)),
            "enabled": bool(data.get("enabled", True)),
            "priority": int(data.get("priority", 100)),
        }
        with self._db() as conn:
            existing = conn.execute(
                "SELECT id FROM model_catalog WHERE channel_id = %s AND model_id = %s",
                (channel_id, model_id),
            ).fetchone()
            if existing:
                raise ValueError(f"模型 {model_id} 已存在于该渠道")
            conn.execute(
                """INSERT INTO model_catalog
                       (id, channel_id, model_id, display_name, chat, embedding, rerank, enabled, priority)
                   VALUES (%(id)s, %(channel_id)s, %(model_id)s, %(display_name)s, %(chat)s,
                           %(embedding)s, %(rerank)s, %(enabled)s, %(priority)s)""",
                record,
            )
            created = conn.execute(
                f"{_MODEL_JOIN_SQL} WHERE m.id = %s",
                (record["id"],),
            ).fetchone()
        return created or record

    def update_model(self, model_id: UUID, payload) -> dict | None:
        data = _payload_dict(payload)
        with self._db() as conn:
            current = conn.execute(
                "SELECT * FROM model_catalog WHERE id = %s", (model_id,)
            ).fetchone()
            if not current:
                return None
            values = {
                key: current[key]
                for key in ("model_id", "display_name", "chat", "embedding", "rerank", "enabled", "priority")
            }
            for key in values:
                incoming = data.get(key)
                if incoming is not None:
                    values[key] = incoming.strip() if isinstance(incoming, str) else incoming
            values["id"] = model_id
            conn.execute(
                """UPDATE model_catalog SET model_id=%(model_id)s, display_name=%(display_name)s,
                       chat=%(chat)s, embedding=%(embedding)s, rerank=%(rerank)s,
                       enabled=%(enabled)s, priority=%(priority)s, updated_at=NOW()
                   WHERE id=%(id)s""",
                values,
            )
            return conn.execute(
                f"{_MODEL_JOIN_SQL} WHERE m.id = %s",
                (model_id,),
            ).fetchone()

    def delete_model(self, model_id: UUID) -> bool:
        with self._db() as conn:
            cursor = conn.execute("DELETE FROM model_catalog WHERE id = %s", (model_id,))
            return cursor.rowcount > 0

    # -- active selection ---------------------------------------------------

    def settings_payload(self) -> dict:
        with self._db() as conn:
            row = conn.execute("SELECT * FROM model_runtime_settings WHERE id = TRUE").fetchone()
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
            referenced_ids = list({
                mid
                for mid in (
                    row["chat_model_id"],
                    row["fallback_chat_model_id"],
                    row["embedding_model_id"],
                    row["rerank_model_id"],
                )
                if mid is not None
            })
            labels: dict[str, str] = {}
            if referenced_ids:
                model_rows = conn.execute(
                    """SELECT m.id, m.model_id, m.display_name, c.name AS channel_name
                       FROM model_catalog m JOIN model_channels c ON c.id = m.channel_id
                       WHERE m.id = ANY(%s)""",
                    (referenced_ids,),
                ).fetchall()
                labels = {str(item["id"]): _format_label(item) for item in model_rows}
        return _build_database_settings_payload(row, labels)

    def save_settings(self, payload) -> dict:
        data = _payload_dict(payload)
        ids = {
            "chat": data.get("chat_model_id"),
            "fallback": data.get("fallback_chat_model_id"),
            "embedding": data.get("embedding_model_id"),
            "rerank": data.get("rerank_model_id"),
        }
        referenced_ids = list({mid for mid in ids.values() if mid is not None})
        with self._db() as conn:
            by_id: dict[str, dict] = {}
            if referenced_ids:
                rows = conn.execute(
                    f"{_MODEL_JOIN_SQL} WHERE m.id = ANY(%s)",
                    (referenced_ids,),
                ).fetchall()
                by_id = {str(item["id"]): item for item in rows}
            for field, model_id in ids.items():
                if not model_id:
                    continue
                row = by_id.get(str(model_id))
                if not row:
                    raise LookupError(f"{field} 模型不存在")
                expected = "embedding" if field == "embedding" else "rerank" if field == "rerank" else "chat"
                if not row.get(expected):
                    raise ValueError(f"模型 {row['model_id']} 未标记为{expected}用途")
                if not row.get("enabled", True):
                    raise ValueError(f"模型 {row['model_id']} 已禁用")
                if not row.get("channel_enabled", True):
                    raise ValueError(f"模型 {row['model_id']} 所属渠道已禁用")

            values = {
                "chat_model_id": ids["chat"],
                "fallback_chat_model_id": ids["fallback"],
                "embedding_model_id": ids["embedding"],
                "rerank_model_id": ids["rerank"],
            }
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
            labels = {key: _format_label(item) for key, item in by_id.items()}
        return _build_database_settings_payload(values, labels)

    def bootstrap_from_env(self) -> dict:
        """Copy the .env model configuration into editable database rows once."""
        current = self.settings_payload()
        if current["source"] == "database":
            return current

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
        column = _ACTIVE_KIND_COLUMNS.get(kind)
        if not column:
            return None
        try:
            with self._db() as conn:
                row = conn.execute(
                    f"""SELECT m.id, m.model_id, m.display_name, m.enabled AS model_enabled,
                               c.provider, c.base_url, c.api_key, c.enabled AS channel_enabled
                        FROM model_runtime_settings s
                        JOIN model_catalog m ON m.id = s.{column}
                        JOIN model_channels c ON c.id = m.channel_id
                        WHERE s.id = TRUE
                          AND m.enabled = TRUE
                          AND c.enabled = TRUE"""
                ).fetchone()
            if not row:
                return None
            if not row.get("model_enabled", True) or not row.get("channel_enabled", True):
                return None
            provider = row["provider"]
            base_url = (
                normalize_openai_base(row["base_url"])
                if provider == "openai_compatible"
                else normalize_ollama_base(row["base_url"])
            )
            return ModelRef(
                id=UUID(str(row["id"])),
                provider=provider,
                base_url=base_url,
                api_key=row["api_key"],
                model_id=row["model_id"],
                display_name=row.get("display_name") or "",
            )
        except Exception:
            # Catalogue failures must never take down chat; env defaults still work.
            return None
