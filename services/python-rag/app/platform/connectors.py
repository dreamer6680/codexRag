"""Tenant-scoped HTTP/MCP Connectors with strict SSRF protection and HITL gating.

Security invariants:
- ``validate_outbound_url`` blocks non-http(s) schemes, embedded credentials,
  loopback (127.0.0.0/8, ::1, localhost), RFC1918 private networks (10/8,
  172.16/12, 192.168/16), link-local / cloud metadata (169.254.0.0/16, fe80::/10),
  CGNAT (100.64.0.0/10), ULA (fc00::/7), unspecified, multicast, and IPv4-mapped
  IPv6 bypasses.
- Connector CRUD is strictly isolated by ``tenant_id`` and backs onto PostgreSQL
  ``tenant_connectors`` (migration 006) or an in-memory store.
- ``build_tools`` turns enabled connectors into LangChain ``StructuredTool``s;
  connectors with ``require_approval=True`` route through ``ActionApprovalService``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urljoin, urlparse
from uuid import uuid4
import base64
import hashlib
import ipaddress
import json
import re
import socket

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .approvals import ActionApprovalService
from .evidence_pool import EvidencePool

ConnectorKind = Literal["http", "mcp"]

_BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")
_SAFE_TOOL_RE = re.compile(r"[^a-zA-Z0-9_]+")


class ConnectorSecurityError(ValueError):
    """Raised when an outbound URL violates SSRF or path allowlist policies."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _check_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        _check_ip(ip_obj.ipv4_mapped)
        return
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        raise ConnectorSecurityError(f"目标地址 {ip_obj} 属于受限/私网地址，已拦截 (SSRF 防护)")
    for net in _BLOCKED_NETWORKS:
        if ip_obj.version == net.version and ip_obj in net:
            raise ConnectorSecurityError(f"目标地址 {ip_obj} 命中受限网段 {net}，已拦截 (SSRF 防护)")


def validate_outbound_url(
    url: str,
    *,
    block_private_ips: bool = True,
    resolver: Callable[[str], list[str]] | None = None,
    require_dns: bool = False,
) -> str:
    """Validate an outbound connector URL against scheme, credential, and SSRF rules."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ConnectorSecurityError("URL 不能为空")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ConnectorSecurityError(f"不支持的 URL 协议 {parsed.scheme!r}，仅允许 http/https")
    if not parsed.hostname:
        raise ConnectorSecurityError("URL 缺少有效主机名")
    if parsed.username is not None or parsed.password is not None:
        raise ConnectorSecurityError("禁止在 URL 中携带用户名或密码凭据")

    hostname = parsed.hostname.strip().lower().rstrip(".")
    if not block_private_ips:
        return cleaned

    if hostname in _BLOCKED_HOSTNAMES or any(hostname.endswith(sfx) for sfx in _BLOCKED_SUFFIXES):
        raise ConnectorSecurityError(f"主机名 {hostname!r} 指向本地或内部域名，已拦截 (SSRF 防护)")

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        _check_ip(ip_obj)
        return cleaned

    # Hostname DNS resolution check (catches DNS pointing to loopback/RFC1918/metadata)
    resolved_ips: list[str] = []
    if resolver is not None:
        resolved_ips = list(resolver(hostname))
    else:
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
            resolved_ips = [info[4][0] for info in infos if info and info[4]]
        except socket.gaierror:
            if require_dns:
                raise ConnectorSecurityError(f"无法解析目标主机 {hostname!r}，拒绝发起外联请求")
            return cleaned

    for raw_ip in resolved_ips:
        ip_text = raw_ip.split("%", 1)[0]
        try:
            parsed_ip = ipaddress.ip_address(ip_text)
        except ValueError as exc:
            raise ConnectorSecurityError(f"DNS 返回无效 IP {raw_ip!r}") from exc
        _check_ip(parsed_ip)

    return cleaned


def encrypt_connector_secret(secret: str) -> str:
    """Lightweight obfuscation wrapper so raw secrets are not persisted verbatim."""
    raw = (secret or "").strip()
    if not raw:
        return ""
    if raw.startswith("enc:v1:"):
        return raw
    encoded = base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")
    return f"enc:v1:{encoded}"


def decrypt_connector_secret(encrypted: str) -> str:
    text = (encrypted or "").strip()
    if not text:
        return ""
    if text.startswith("enc:v1:"):
        return base64.urlsafe_b64decode(text[len("enc:v1:") :].encode("ascii")).decode("utf-8")
    return text


class TenantConnector(BaseModel):
    id: str
    tenant_id: str
    kind: ConnectorKind = "http"
    name: str
    base_url: str
    allowed_paths: list[str] = Field(default_factory=list)
    auth_header: str = ""
    auth_secret_encrypted: str = ""
    tool_schemas: list[dict[str, Any]] = Field(default_factory=list)
    require_approval: bool = False
    enabled: bool = True
    allowed_methods: list[str] = Field(default_factory=lambda: ["GET"])
    timeout_seconds: int = Field(default=15, ge=1, le=60)
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)


class CreateConnectorRequest(BaseModel):
    kind: ConnectorKind = "http"
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    allowed_paths: list[str] = Field(default_factory=list)
    auth_header: str = Field(default="", max_length=120)
    auth_secret: str = Field(default="", max_length=2000)
    tool_schemas: list[dict[str, Any]] = Field(default_factory=list)
    require_approval: bool = False
    enabled: bool = True
    allowed_methods: list[str] = Field(default_factory=lambda: ["GET"])
    timeout_seconds: int = Field(default=15, ge=1, le=60)


class UpdateConnectorRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, min_length=1, max_length=500)
    allowed_paths: list[str] | None = None
    auth_header: str | None = None
    auth_secret: str | None = None
    tool_schemas: list[dict[str, Any]] | None = None
    require_approval: bool | None = None
    enabled: bool | None = None
    allowed_methods: list[str] | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=60)


class ConnectorCallArgs(BaseModel):
    path: str = Field(default="", description="目标接口路径（需匹配连接器 allowed_paths 白名单）")
    method: str = Field(default="GET", description="HTTP 方法（默认 GET）")
    payload: dict[str, Any] | None = Field(default=None, description="可选 JSON 参数或请求体")


def _path_allowed(path: str, allowed_paths: list[str]) -> bool:
    if not allowed_paths:
        return True
    norm = "/" + path.lstrip("/") if path else "/"
    for allowed in allowed_paths:
        pattern = "/" + allowed.lstrip("/")
        if pattern.endswith("*"):
            if norm.startswith(pattern[:-1]):
                return True
        elif norm == pattern or norm.startswith(pattern.rstrip("/") + "/"):
            return True
    return False


class TenantConnectorService:
    """Tenant-scoped CRUD, probing, and LangChain tool builder for HTTP/MCP connectors."""

    def __init__(
        self,
        postgres_dsn: str | None = None,
        *,
        use_memory: bool | None = None,
        block_private_ips: bool = True,
        resolver: Callable[[str], list[str]] | None = None,
    ) -> None:
        if use_memory is None:
            self._use_memory = postgres_dsn is None
        else:
            self._use_memory = use_memory
        self._postgres_dsn = postgres_dsn
        self._block_private_ips = block_private_ips
        self._resolver = resolver
        self._schema_ready = False
        # In-memory store: tenant_id -> {connector_id: TenantConnector}
        self._store: dict[str, dict[str, TenantConnector]] = {}

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        dsn = self._postgres_dsn
        if not dsn:
            from app.settings import settings

            dsn = settings.postgres_dsn
        return psycopg.connect(dsn, row_factory=dict_row)

    def ensure_schema(self) -> None:
        if self._use_memory or self._schema_ready:
            return
        from app.document_catalog import apply_migrations

        with self._connect() as conn:
            apply_migrations(conn)
        self._schema_ready = True

    @staticmethod
    def _from_pg_row(row: dict[str, Any]) -> TenantConnector:
        meta = row.get("headers_json") or {}
        if isinstance(meta, str):
            meta = json.loads(meta)
        kind_raw = row.get("connector_type") or "http"
        kind: ConnectorKind = "mcp" if kind_raw == "mcp" else "http"
        return TenantConnector(
            id=str(row["id"]),
            tenant_id=str(row["tenant_id"]),
            kind=kind,
            name=row["name"],
            base_url=row["base_url"],
            allowed_paths=list(meta.get("allowed_paths") or []),
            auth_header=str(meta.get("auth_header") or ""),
            auth_secret_encrypted=row.get("encrypted_secret") or "",
            tool_schemas=list(meta.get("tool_schemas") or []),
            require_approval=bool(meta.get("require_approval", False)),
            enabled=bool(row.get("enabled", True)),
            allowed_methods=list(row.get("allowed_methods") or ["GET"]),
            timeout_seconds=int(row.get("timeout_seconds", 15)),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create_connector(
        self,
        tenant_id: str,
        request: CreateConnectorRequest,
        *,
        created_by: str | None = None,
    ) -> TenantConnector:
        validated_url = validate_outbound_url(
            request.base_url,
            block_private_ips=self._block_private_ips,
            resolver=self._resolver,
        )
        encrypted = encrypt_connector_secret(request.auth_secret)
        methods = [m.upper() for m in request.allowed_methods] or ["GET"]

        if self._use_memory:
            bucket = self._store.setdefault(tenant_id, {})
            if any(c.name == request.name for c in bucket.values()):
                raise ValueError(f"Connector {request.name!r} already exists in tenant {tenant_id}")
            now = _utc_now()
            conn_obj = TenantConnector(
                id=str(uuid4()),
                tenant_id=tenant_id,
                kind=request.kind,
                name=request.name,
                base_url=validated_url,
                allowed_paths=list(request.allowed_paths),
                auth_header=request.auth_header.strip(),
                auth_secret_encrypted=encrypted,
                tool_schemas=list(request.tool_schemas),
                require_approval=request.require_approval,
                enabled=request.enabled,
                allowed_methods=methods,
                timeout_seconds=request.timeout_seconds,
                created_at=now,
                updated_at=now,
            )
            bucket[conn_obj.id] = conn_obj
            return deepcopy(conn_obj)

        self.ensure_schema()
        cid = str(uuid4())
        auth_type = "api_key" if request.auth_header and encrypted else "none"
        meta = {
            "allowed_paths": list(request.allowed_paths),
            "auth_header": request.auth_header.strip(),
            "tool_schemas": list(request.tool_schemas),
            "require_approval": bool(request.require_approval),
        }
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO tenant_connectors (
                    id, tenant_id, name, connector_type, base_url, auth_type,
                    encrypted_secret, headers_json, allowed_methods, timeout_seconds,
                    enabled, created_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    cid,
                    tenant_id,
                    request.name,
                    request.kind,
                    validated_url,
                    auth_type,
                    encrypted,
                    json.dumps(meta, ensure_ascii=False),
                    methods,
                    request.timeout_seconds,
                    request.enabled,
                    created_by,
                ),
            ).fetchone()
        return self._from_pg_row(row)

    def list_connectors(
        self,
        tenant_id: str,
        *,
        only_enabled: bool = False,
    ) -> list[TenantConnector]:
        if self._use_memory:
            items = [
                deepcopy(c)
                for c in self._store.get(tenant_id, {}).values()
                if not only_enabled or c.enabled
            ]
            items.sort(key=lambda c: (c.created_at, c.name))
            return items

        self.ensure_schema()
        sql = "SELECT * FROM tenant_connectors WHERE tenant_id = %s"
        if only_enabled:
            sql += " AND enabled = true"
        sql += " ORDER BY created_at ASC, name ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, (tenant_id,)).fetchall()
        return [self._from_pg_row(row) for row in rows]

    def get_connector(self, tenant_id: str, connector_id: str) -> TenantConnector | None:
        if self._use_memory:
            item = self._store.get(tenant_id, {}).get(connector_id)
            return deepcopy(item) if item is not None else None

        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tenant_connectors WHERE tenant_id = %s AND id::text = %s",
                (tenant_id, connector_id),
            ).fetchone()
        return self._from_pg_row(row) if row else None

    def update_connector(
        self,
        tenant_id: str,
        connector_id: str,
        request: UpdateConnectorRequest,
    ) -> TenantConnector | None:
        existing = self.get_connector(tenant_id, connector_id)
        if existing is None:
            return None

        patch = request.model_dump(exclude_none=True)
        if "base_url" in patch:
            patch["base_url"] = validate_outbound_url(
                patch["base_url"],
                block_private_ips=self._block_private_ips,
                resolver=self._resolver,
            )
        if "auth_secret" in patch:
            patch["auth_secret_encrypted"] = encrypt_connector_secret(patch.pop("auth_secret"))
        if "allowed_methods" in patch:
            patch["allowed_methods"] = [m.upper() for m in patch["allowed_methods"]]

        updated = existing.model_copy(update={**patch, "updated_at": _utc_now()})
        if self._use_memory:
            self._store[tenant_id][updated.id] = updated
            return deepcopy(updated)

        self.ensure_schema()
        meta = {
            "allowed_paths": list(updated.allowed_paths),
            "auth_header": updated.auth_header,
            "tool_schemas": list(updated.tool_schemas),
            "require_approval": bool(updated.require_approval),
        }
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE tenant_connectors
                SET name = %s,
                    base_url = %s,
                    encrypted_secret = %s,
                    headers_json = %s::jsonb,
                    allowed_methods = %s,
                    timeout_seconds = %s,
                    enabled = %s,
                    updated_at = now()
                WHERE tenant_id = %s AND id = %s
                RETURNING *
                """,
                (
                    updated.name,
                    updated.base_url,
                    updated.auth_secret_encrypted,
                    json.dumps(meta, ensure_ascii=False),
                    updated.allowed_methods,
                    updated.timeout_seconds,
                    updated.enabled,
                    tenant_id,
                    updated.id,
                ),
            ).fetchone()
        return self._from_pg_row(row) if row else None

    def delete_connector(self, tenant_id: str, connector_id: str) -> bool:
        if self._use_memory:
            bucket = self._store.get(tenant_id, {})
            if connector_id in bucket:
                del bucket[connector_id]
                return True
            return False

        self.ensure_schema()
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM tenant_connectors WHERE tenant_id = %s AND id::text = %s",
                (tenant_id, connector_id),
            )
            return cur.rowcount > 0

    async def probe_connector(
        self,
        tenant_id: str,
        connector_id: str,
        *,
        http_executor: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Probe connectivity and discover MCP/HTTP tool schemas safely."""
        connector = self.get_connector(tenant_id, connector_id)
        if connector is None:
            return {"ok": False, "detail": "连接器不存在", "discovered_tools": []}
        try:
            target_url = validate_outbound_url(
                connector.base_url,
                block_private_ips=self._block_private_ips,
                resolver=self._resolver,
            )
        except ConnectorSecurityError as exc:
            return {"ok": False, "detail": str(exc), "discovered_tools": []}

        headers: dict[str, str] = {}
        if connector.auth_header and connector.auth_secret_encrypted:
            headers[connector.auth_header] = decrypt_connector_secret(connector.auth_secret_encrypted)

        if http_executor is not None:
            resp = await http_executor(
                method="POST" if connector.kind == "mcp" else "GET",
                url=target_url,
                headers=headers,
                payload={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
                if connector.kind == "mcp"
                else None,
                timeout=connector.timeout_seconds,
            )
            discovered = resp.get("tools") or connector.tool_schemas
            return {
                "ok": bool(resp.get("ok", True)),
                "status_code": resp.get("status_code", 200),
                "discovered_tools": list(discovered),
                "detail": str(resp.get("detail", "探测成功")),
            }

        import httpx

        try:
            async with httpx.AsyncClient(timeout=connector.timeout_seconds, follow_redirects=False) as client:
                if connector.kind == "mcp":
                    res = await client.post(
                        target_url,
                        headers=headers,
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    )
                    data = res.json() if res.content else {}
                    tools = (data.get("result") or {}).get("tools") or []
                    return {
                        "ok": res.is_success,
                        "status_code": res.status_code,
                        "discovered_tools": tools,
                        "detail": "MCP 发现成功" if res.is_success else f"HTTP {res.status_code}",
                    }
                res = await client.get(target_url, headers=headers)
                return {
                    "ok": res.is_success,
                    "status_code": res.status_code,
                    "discovered_tools": list(connector.tool_schemas),
                    "detail": "HTTP 连接探测成功" if res.is_success else f"HTTP {res.status_code}",
                }
        except Exception as exc:
            return {
                "ok": False,
                "status_code": None,
                "discovered_tools": [],
                "detail": f"探测失败：{type(exc).__name__}: {exc}",
            }

    def build_tools(
        self,
        tenant_id: str,
        *,
        approval_service: ActionApprovalService | None = None,
        evidence_pool: EvidencePool | None = None,
        actor: str = "agent",
        conversation_id: str | None = None,
        agent_id: str | None = None,
        allowed_connector_ids: list[str] | None = None,
        http_executor: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    ) -> list[StructuredTool]:
        """Build LangChain ``StructuredTool``s for all enabled connectors of ``tenant_id``."""
        connectors = self.list_connectors(tenant_id, only_enabled=True)
        if allowed_connector_ids is not None:
            allowed_set = set(allowed_connector_ids)
            connectors = [c for c in connectors if c.id in allowed_set]

        pool = evidence_pool or EvidencePool()
        tools: list[StructuredTool] = []

        for connector in connectors:
            safe_slug = _SAFE_TOOL_RE.sub("_", connector.name.lower()).strip("_") or connector.id[:8]
            tool_name = f"connector_{safe_slug}"

            def _make_coroutine(conn: TenantConnector, t_name: str):
                async def _invoke(
                    path: str = "",
                    method: str = "GET",
                    payload: dict[str, Any] | None = None,
                ) -> str:
                    norm_method = (method or "GET").upper()
                    if conn.allowed_methods and norm_method not in conn.allowed_methods:
                        return (
                            f"连接器 {conn.name} 不允许使用 HTTP 方法 {norm_method}，"
                            f"允许方法：{', '.join(conn.allowed_methods)}。"
                        )
                    if not _path_allowed(path, conn.allowed_paths):
                        return (
                            f"路径 {path!r} 不在连接器 {conn.name} 的白名单路径中，"
                            f"允许路径：{', '.join(conn.allowed_paths)}。"
                        )
                    target_url = (
                        urljoin(conn.base_url.rstrip("/") + "/", path.lstrip("/"))
                        if path
                        else conn.base_url
                    )
                    try:
                        validate_outbound_url(
                            target_url,
                            block_private_ips=self._block_private_ips,
                            resolver=self._resolver,
                        )
                    except ConnectorSecurityError as exc:
                        return f"外联安全拦截：{exc}"

                    call_args = {
                        "connector_id": conn.id,
                        "connector_name": conn.name,
                        "url": target_url,
                        "method": norm_method,
                        "path": path,
                        "payload": payload,
                    }

                    if conn.require_approval:
                        if approval_service is None:
                            return f"连接器 {conn.name} 需要人工审批，但当前未配置审批服务，已拒绝直接执行。"
                        digest = hashlib.sha256(
                            json.dumps(call_args, sort_keys=True, ensure_ascii=False).encode("utf-8")
                        ).hexdigest()[:16]
                        idem_key = f"conn:{conn.id}:{conversation_id or 'run'}:{digest}"
                        approval = approval_service.request_approval(
                            tenant_id=tenant_id,
                            tool_name=t_name,
                            arguments=call_args,
                            summary=f"调用外部连接器 {conn.name} ({norm_method} {path or '/'})",
                            requested_by=actor,
                            idempotency_key=idem_key,
                            conversation_id=conversation_id,
                            agent_id=agent_id,
                        )
                        eid, _ = pool.add(
                            "W",
                            {
                                "approval_id": approval.id,
                                "tool_name": t_name,
                                "status": approval.status,
                                "summary": approval.summary,
                            },
                            dedup_key=f"approval:{approval.id}",
                        )
                        return (
                            f"[{eid}] 外部调用 {conn.name} 已进入人工审批队列（审批单 {approval.id}，状态：{approval.status}）。"
                            "请等待管理员审批后再执行，勿重复提交。"
                        )

                    headers: dict[str, str] = {}
                    if conn.auth_header and conn.auth_secret_encrypted:
                        headers[conn.auth_header] = decrypt_connector_secret(
                            conn.auth_secret_encrypted
                        )

                    if http_executor is not None:
                        resp = await http_executor(
                            method=norm_method,
                            url=target_url,
                            headers=headers,
                            payload=payload,
                            timeout=conn.timeout_seconds,
                        )
                        body_text = json.dumps(resp, ensure_ascii=False)
                    else:
                        import httpx

                        async with httpx.AsyncClient(
                            timeout=conn.timeout_seconds,
                            follow_redirects=False,
                        ) as client:
                            res = await client.request(
                                norm_method,
                                target_url,
                                headers=headers,
                                json=payload if norm_method in {"POST", "PUT", "PATCH"} else None,
                                params=payload if norm_method == "GET" and isinstance(payload, dict) else None,
                            )
                            body_text = res.text[:2000]

                    eid, _ = pool.add(
                        "T",
                        {
                            "connector_id": conn.id,
                            "connector_name": conn.name,
                            "url": target_url,
                            "method": norm_method,
                            "response": body_text,
                        },
                        dedup_key=f"tool:{conn.id}:{norm_method}:{target_url}:{json.dumps(payload, sort_keys=True, ensure_ascii=False)}",
                    )
                    return f"[{eid}] 外部连接器 {conn.name} 返回：{body_text}"

                return _invoke

            desc = (
                f"调用当前租户配置的外部 {connector.kind.upper()} 连接器「{connector.name}」"
                f"（允许方法：{', '.join(connector.allowed_methods)}"
                + (
                    f"，允许路径：{', '.join(connector.allowed_paths)}"
                    if connector.allowed_paths
                    else ""
                )
                + ("，执行前需人工审批" if connector.require_approval else "")
                + "）。"
            )
            tools.append(
                StructuredTool.from_function(
                    coroutine=_make_coroutine(connector, tool_name),
                    name=tool_name,
                    description=desc,
                    args_schema=ConnectorCallArgs,
                )
            )

        return tools
