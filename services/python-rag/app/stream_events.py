"""Request-scoped async event hook for streaming RAG progress and answer tokens."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from typing import Any

StreamEventCallback = Callable[[dict[str, Any]], Awaitable[None]]

_event_callback: ContextVar[StreamEventCallback | None] = ContextVar(
    "rag_stream_event_callback",
    default=None,
)


def set_stream_callback(callback: StreamEventCallback | None) -> Token[StreamEventCallback | None]:
    return _event_callback.set(callback)


def reset_stream_callback(token: Token[StreamEventCallback | None]) -> None:
    _event_callback.reset(token)


def get_stream_callback() -> StreamEventCallback | None:
    return _event_callback.get()


async def emit_stream_event(event: dict[str, Any]) -> None:
    callback = _event_callback.get()
    if callback is not None:
        await callback(event)
