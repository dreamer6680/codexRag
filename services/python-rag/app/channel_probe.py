"""Pure HTTP connectivity probe and model-discovery parser for model channels.

Kept free of database and FastAPI dependencies so callers and tests can probe
both draft (unsaved) and persisted channel configurations deterministically.
"""

from __future__ import annotations

import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field


class ChannelTarget(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: Literal["ollama", "openai_compatible"]
    base_url: str
    api_key: str = ""


class DiscoveredModel(BaseModel):
    model_id: str
    size_bytes: int | None = None
    family: str = ""
    parameter_size: str = ""
    chat: bool = True
    embedding: bool = False
    rerank: bool = False


class ChannelProbeResult(BaseModel):
    reachable: bool
    latency_ms: int
    endpoint: str
    status_code: int | None = None
    models: list[str] = Field(default_factory=list)
    discovered: list[DiscoveredModel] = Field(default_factory=list)
    detail: str = ""


def normalize_ollama_base(base_url: str) -> str:
    """Strip trailing slashes and accidental `/v1` or `/api` suffixes."""
    url = base_url.strip().rstrip("/")
    for suffix in ("/v1", "/api"):
        if url.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    return url


def normalize_openai_base(base_url: str) -> str:
    """Ensure OpenAI-compatible base URLs end with `/v1`."""
    url = base_url.strip().rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


def guess_capabilities(model_id: str) -> tuple[bool, bool, bool]:
    lowered = model_id.lower()
    if "rerank" in lowered or "ranker" in lowered:
        return False, False, True
    if any(hint in lowered for hint in ("embed", "bge-m3", "gte-", "text-embedding")):
        return False, True, False
    return True, False, False


def build_probe_request(target: ChannelTarget) -> tuple[str, dict[str, str]]:
    if target.provider == "ollama":
        endpoint = f"{normalize_ollama_base(target.base_url)}/api/tags"
    elif target.provider == "openai_compatible":
        endpoint = f"{normalize_openai_base(target.base_url)}/models"
    else:
        raise ValueError(f"不支持的渠道类型：{target.provider}")

    headers: dict[str, str] = {}
    api_key = target.api_key.strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return endpoint, headers


def parse_probe_payload(
    provider: Literal["ollama", "openai_compatible"],
    data: Any,
) -> list[DiscoveredModel]:
    if not isinstance(data, dict):
        raise TypeError("响应体必须是 JSON 对象")

    by_id: dict[str, DiscoveredModel] = {}

    if provider == "ollama":
        items = data.get("models", [])
        if not isinstance(items, list):
            raise TypeError("models 字段必须是列表")
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_name = item.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            model_id = raw_name.strip()
            if model_id in by_id:
                continue
            raw_size = item.get("size")
            size_bytes = (
                raw_size
                if isinstance(raw_size, int) and not isinstance(raw_size, bool) and raw_size >= 0
                else None
            )
            details = item.get("details")
            if not isinstance(details, dict):
                details = {}
            family = details.get("family") if isinstance(details.get("family"), str) else ""
            parameter_size = (
                details.get("parameter_size")
                if isinstance(details.get("parameter_size"), str)
                else ""
            )
            chat, embedding, rerank = guess_capabilities(model_id)
            by_id[model_id] = DiscoveredModel(
                model_id=model_id,
                size_bytes=size_bytes,
                family=family,
                parameter_size=parameter_size,
                chat=chat,
                embedding=embedding,
                rerank=rerank,
            )
    elif provider == "openai_compatible":
        items = data.get("data", [])
        if not isinstance(items, list):
            raise TypeError("data 字段必须是列表")
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                continue
            model_id = raw_id.strip()
            if model_id in by_id:
                continue
            chat, embedding, rerank = guess_capabilities(model_id)
            by_id[model_id] = DiscoveredModel(
                model_id=model_id,
                chat=chat,
                embedding=embedding,
                rerank=rerank,
            )
    else:
        raise ValueError(f"不支持的渠道类型：{provider}")

    return [by_id[model_id] for model_id in sorted(by_id)]


def _http_status_detail(status_code: int | None) -> str:
    if status_code in (401, 403):
        return f"认证失败（HTTP {status_code}），请检查 API Key"
    if status_code == 404:
        return "接口路径不存在（HTTP 404），请检查接口地址或渠道类型"
    if status_code is not None:
        return f"服务返回异常状态（HTTP {status_code}）"
    return "服务返回异常状态"


async def probe_channel(
    target: ChannelTarget,
    *,
    timeout: float = 10.0,
    client_factory=httpx.AsyncClient,
) -> ChannelProbeResult:
    endpoint, headers = build_probe_request(target)
    start = time.perf_counter()

    def elapsed_ms() -> int:
        return max(0, round((time.perf_counter() - start) * 1000))

    status_code: int | None = None
    try:
        async with client_factory(timeout=timeout) as client:
            response = await client.get(endpoint, headers=headers)
            response.raise_for_status()
            status_code = getattr(response, "status_code", 200)
            data = response.json()
        discovered = parse_probe_payload(target.provider, data)
        return ChannelProbeResult(
            reachable=True,
            latency_ms=elapsed_ms(),
            endpoint=endpoint,
            status_code=status_code,
            models=[item.model_id for item in discovered],
            discovered=discovered,
            detail="",
        )
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code if exc.response is not None else None
        return ChannelProbeResult(
            reachable=False,
            latency_ms=elapsed_ms(),
            endpoint=endpoint,
            status_code=code,
            models=[],
            discovered=[],
            detail=_http_status_detail(code),
        )
    except httpx.TimeoutException:
        return ChannelProbeResult(
            reachable=False,
            latency_ms=elapsed_ms(),
            endpoint=endpoint,
            status_code=None,
            models=[],
            discovered=[],
            detail="连接超时，请检查服务状态或网络连通性",
        )
    except httpx.HTTPError as exc:
        return ChannelProbeResult(
            reachable=False,
            latency_ms=elapsed_ms(),
            endpoint=endpoint,
            status_code=None,
            models=[],
            discovered=[],
            detail=f"连接失败：{exc}",
        )
    except (ValueError, KeyError, TypeError) as exc:
        return ChannelProbeResult(
            reachable=False,
            latency_ms=elapsed_ms(),
            endpoint=endpoint,
            status_code=status_code,
            models=[],
            discovered=[],
            detail=f"响应格式无效：{exc}",
        )
