"""Supabase JWT verification and the trusted application identity."""

import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .settings import settings

logger = logging.getLogger(__name__)
JWT_CLOCK_SKEW_LEEWAY_SECONDS = 60


@dataclass(frozen=True)
class AuthenticatedUser:
    id: UUID
    email: str | None = None
    display_name: str | None = None


class AuthVerifier:
    def __init__(self, supabase_url: str, audience: str) -> None:
        self.supabase_url = supabase_url.rstrip("/")
        self.audience = audience
        self.issuer = f"{self.supabase_url}/auth/v1"
        self._jwks_client = (
            jwt.PyJWKClient(f"{self.issuer}/.well-known/jwks.json")
            if self.supabase_url
            else None
        )

    def decode(self, token: str) -> dict[str, Any]:
        if self._jwks_client is None:
            raise RuntimeError("Supabase authentication is not configured")
        signing_key = self._jwks_client.get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256", "RS256"],
            audience=self.audience,
            issuer=self.issuer,
            leeway=JWT_CLOCK_SKEW_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "sub"]},
        )

    def authenticate(self, token: str) -> AuthenticatedUser:
        try:
            claims = self.decode(token)
            user_id = UUID(str(claims["sub"]))
        except RuntimeError as exc:
            raise HTTPException(
                status_code=503,
                detail="认证服务未配置",
            ) from exc
        except Exception as exc:
            logger.warning("JWT verification failed (%s): %s", type(exc).__name__, exc)
            raise HTTPException(
                status_code=401,
                detail="登录已失效，请重新登录",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        metadata = claims.get("user_metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        display_name = metadata.get("display_name") or metadata.get("full_name")
        return AuthenticatedUser(
            id=user_id,
            email=claims.get("email"),
            display_name=str(display_name) if display_name else None,
        )


bearer = HTTPBearer(auto_error=False)
verifier = AuthVerifier(settings.supabase_url, settings.supabase_jwt_audience)


def require_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    x_dev_user_id: str | None = Header(default=None, alias="X-Dev-User-Id"),
    x_dev_user_email: str | None = Header(default=None, alias="X-Dev-User-Email"),
) -> AuthenticatedUser:
    return resolve_user_or_dev(credentials, x_dev_user_id, x_dev_user_email)


def require_admin(
    user: AuthenticatedUser = Depends(require_user),
) -> AuthenticatedUser:
    allowed = {item.strip() for item in settings.admin_user_ids.split(",") if item.strip()}
    if not settings.allow_open_model_admin and str(user.id) not in allowed:
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def resolve_user_or_dev(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    x_dev_user_id: str | None = Header(default=None, alias="X-Dev-User-Id"),
    x_dev_user_email: str | None = Header(default=None, alias="X-Dev-User-Email"),
) -> AuthenticatedUser:
    """Authenticate via Supabase JWT, or via dev header only when LOCAL_DEV_AUTH_BYPASS=true."""
    if credentials is not None and credentials.scheme.lower() == "bearer":
        return verifier.authenticate(credentials.credentials)
    if settings.local_dev_auth_bypass and x_dev_user_id:
        try:
            uid = UUID(x_dev_user_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="无效的 X-Dev-User-Id") from exc
        return AuthenticatedUser(
            id=uid,
            email=x_dev_user_email or f"dev-{str(uid)[:8]}@local.test",
            display_name="Local Dev User",
        )
    raise HTTPException(
        status_code=401,
        detail="请先登录",
        headers={"WWW-Authenticate": "Bearer"},
    )
