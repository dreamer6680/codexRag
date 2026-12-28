"""FastAPI routers for the Multi-Tenant Agent Platform."""

from .platform import get_platform_runtime, reset_platform_runtime, router as platform_router

__all__ = ["platform_router", "get_platform_runtime", "reset_platform_runtime"]
