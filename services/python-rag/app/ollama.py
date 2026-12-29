"""Ollama access through LangChain.

Model discovery still uses Ollama's REST `/api/tags` — LangChain has no
equivalent — but generation, embeddings and prompt rendering all go through
`ChatOllama` / `OllamaEmbeddings` / `ChatPromptTemplate`.

The public methods keep their original signatures so callers and tests do not
need to know which framework is behind them.
"""

import inspect
import json
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama, OllamaEmbeddings

from .channel_probe import normalize_ollama_base
from .model_ref import ModelRef
from .models import TokenUsage
from .settings import settings

SUMMARY_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{instruction}"),
    ("human", "{transcript}"),
])

TITLE_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "请根据对话内容生成一个简短的会话标题，概括核心主题。"
        "要求：4到16个中文字符（若用户使用其他语言则保持与用户语言一致），"
        "仅输出纯文本标题本身，不要加引号、书名号、前缀（如“标题：”）、Markdown 格式或结尾标点。",
    ),
    ("human", "用户问题：{question}\n助手回复：{answer}"),
])

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*", flags=re.IGNORECASE | re.DOTALL)
_TITLE_PREFIX_RE = re.compile(r"^(?:标题|title)\s*[:：]\s*", flags=re.IGNORECASE)
_SURROUNDING_QUOTE_CHARS = "\"'`“”‘’"
_SURROUNDING_BRACKET_PAIRS = (
    ("《", "》"),
    ("「", "」"),
    ("【", "】"),
)
_TRAILING_PUNCTUATION = "。！？，；：.!?,;:"


def clean_generated_title(raw: str, max_chars: int = 24) -> str | None:
    """Sanitize LLM output into a single concise plain-text conversation title."""
    if not raw:
        return None
    cleaned, _ = _split_inline_think(raw)
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    if not lines:
        return None
    title = lines[0]
    while True:
        previous = title
        title = title.strip()
        title = _TITLE_PREFIX_RE.sub("", title).strip()
        title = title.strip(_SURROUNDING_QUOTE_CHARS).strip()
        for left, right in _SURROUNDING_BRACKET_PAIRS:
            if title.startswith(left) and title.endswith(right) and len(title) >= len(left) + len(right):
                title = title[len(left) : -len(right)].strip()
        title = title.rstrip(_TRAILING_PUNCTUATION).strip()
        if title == previous:
            break
    title = " ".join(title.split())
    if max_chars > 0 and len(title) > max_chars:
        title = title[:max_chars].strip()
    return title or None


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
    )


def estimate_tokens(text: str) -> int:
    """Estimate token count for mixed CJK/ASCII text when a provider omits usage."""
    if not text or not text.strip():
        return 0
    cjk_chars = 0
    other_chars = 0
    for ch in text:
        if _is_cjk(ch):
            cjk_chars += 1
        elif not ch.isspace():
            other_chars += 1
    return max(1, cjk_chars + (other_chars + 3) // 4)


def _non_negative_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def extract_token_usage(ai_message: AIMessage, input_text: str, output_text: str) -> TokenUsage:
    """Extract measured token usage from LangChain/OpenAI/Ollama metadata, or estimate."""
    usage_meta = getattr(ai_message, "usage_metadata", None)
    if isinstance(usage_meta, dict):
        inp = _non_negative_int(usage_meta.get("input_tokens"))
        out = _non_negative_int(usage_meta.get("output_tokens"))
        total = _non_negative_int(usage_meta.get("total_tokens")) or (inp + out)
        if total > 0:
            return TokenUsage(input_tokens=inp, output_tokens=out, total_tokens=total, estimated=False)

    response_meta = getattr(ai_message, "response_metadata", None)
    if isinstance(response_meta, dict):
        token_usage = response_meta.get("token_usage")
        if isinstance(token_usage, dict):
            inp = _non_negative_int(token_usage.get("prompt_tokens") or token_usage.get("input_tokens"))
            out = _non_negative_int(token_usage.get("completion_tokens") or token_usage.get("output_tokens"))
            total = _non_negative_int(token_usage.get("total_tokens")) or (inp + out)
            if total > 0:
                return TokenUsage(input_tokens=inp, output_tokens=out, total_tokens=total, estimated=False)

        inp = _non_negative_int(response_meta.get("prompt_eval_count"))
        out = _non_negative_int(response_meta.get("eval_count"))
        total = inp + out
        if total > 0:
            return TokenUsage(input_tokens=inp, output_tokens=out, total_tokens=total, estimated=False)

    est_in = estimate_tokens(input_text)
    est_out = estimate_tokens(output_text)
    if est_in > 0 or est_out > 0:
        return TokenUsage(input_tokens=est_in, output_tokens=est_out, total_tokens=est_in + est_out, estimated=True)
    return TokenUsage()


def _serialize_input_for_estimate(messages: list[dict], tools: list[dict]) -> str:
    parts: list[str] = []
    for item in messages:
        content = item.get("content")
        if content:
            parts.append(str(content))
        if item.get("tool_calls"):
            parts.append(json.dumps(item["tool_calls"], ensure_ascii=False))
    if tools:
        parts.append(json.dumps(tools, ensure_ascii=False))
    return "\n".join(parts)


def _ollama_auth_kwargs(ref: str | ModelRef | None) -> dict:
    if isinstance(ref, ModelRef) and ref.provider == "ollama" and ref.api_key.strip():
        return {"client_kwargs": {"headers": {"Authorization": f"Bearer {ref.api_key.strip()}"}}}
    return {}


_TAGS_CACHE_TTL_SECONDS = 30.0
_TAGS_CACHE: dict[tuple[str, str], tuple[float, set[str]]] = {}
_CAPABILITIES_CACHE: dict[tuple[str, str, str], set[str]] = {}
_THINK_MODEL_PREFIXES = ("qwen3", "deepseek-r1", "qwq", "gemma4")


def clear_tags_cache() -> None:
    """Clear the short-lived Ollama `/api/tags` discovery and capability caches."""
    _TAGS_CACHE.clear()
    _CAPABILITIES_CACHE.clear()


class OllamaClient:
    def __init__(self) -> None:
        self.base_url = normalize_ollama_base(settings.ollama_base_url)
        self.last_usage: TokenUsage | None = None
        self.last_duration_ms: int = 0

    # -- model discovery (Ollama REST, no LangChain equivalent) -------------

    async def tags(self, base_url: str | None = None, api_key: str = "", *, use_cache: bool = True) -> set[str]:
        from .channel_probe import _validate_probe_url

        url = normalize_ollama_base(base_url or self.base_url)
        _validate_probe_url(url)
        token = api_key.strip()
        cache_key = (url, token)
        now = time.monotonic()
        if use_cache:
            cached = _TAGS_CACHE.get(cache_key)
            if cached is not None and (now - cached[0]) < _TAGS_CACHE_TTL_SECONDS:
                return set(cached[1])
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(f"{url}/api/tags", headers=headers)
            response.raise_for_status()
            raw_models = response.json().get("models", [])
            models: set[str] = set()
            for model in raw_models:
                name = model.get("name")
                if not isinstance(name, str) or not name:
                    continue
                models.add(name)
                caps = model.get("capabilities")
                if isinstance(caps, list):
                    _CAPABILITIES_CACHE[(url, token, name)] = {str(c).lower() for c in caps}
        if use_cache:
            _TAGS_CACHE[cache_key] = (now, set(models))
        return models

    def _supports_thinking(self, model: str | ModelRef) -> bool | None:
        base_url = normalize_ollama_base(model.base_url if isinstance(model, ModelRef) else self.base_url)
        token = model.api_key.strip() if isinstance(model, ModelRef) else ""
        model_id = model.model_id if isinstance(model, ModelRef) else str(model)
        caps = _CAPABILITIES_CACHE.get((base_url, token, model_id))
        if caps is None and ":" not in model_id:
            caps = _CAPABILITIES_CACHE.get((base_url, token, f"{model_id}:latest"))
        if caps is not None:
            return "thinking" in caps
        lowered = model_id.lower()
        if any(lowered.startswith(prefix) for prefix in _THINK_MODEL_PREFIXES):
            return True
        return None

    @staticmethod
    def _resolve_model(requested: str, models: set[str]) -> str | None:
        if requested in models:
            return requested
        latest = f"{requested}:latest"
        return latest if ":" not in requested and latest in models else None

    def _catalog(self):
        try:
            from .model_catalog import ModelCatalog

            return ModelCatalog()
        except Exception:
            return None

    async def _resolve_ref(self, ref: ModelRef) -> tuple[ModelRef | None, str | None]:
        if ref.provider != "ollama":
            return ref, None
        try:
            models = await self.tags(ref.base_url, ref.api_key)
        except httpx.HTTPError as exc:
            return None, f"模型渠道不可用：{exc}"
        resolved = self._resolve_model(ref.model_id, models)
        if resolved:
            return ref.with_model_id(resolved), None
        return None, f"未找到模型：{ref.model_id}（渠道 {ref.base_url}）"

    async def choose_chat_model(self) -> tuple[str | None, str | None]:
        catalog = self._catalog()
        ref = catalog.active_ref("chat") if catalog else None
        if ref is None:
            return await self._env_choose_chat_model()

        chosen, primary_error = await self._resolve_ref(ref)
        if chosen is not None:
            return chosen, None

        fallback = catalog.active_ref("fallback_chat") if catalog else None
        if fallback is not None:
            fallback_chosen, _ = await self._resolve_ref(fallback)
            if fallback_chosen is not None:
                return fallback_chosen, f"{primary_error}，已降级到 {fallback_chosen.model_id}"

        return None, primary_error

    async def _env_choose_chat_model(self) -> tuple[str | None, str | None]:
        try:
            models = await self.tags()
        except httpx.HTTPError as exc:
            return None, f"Ollama 不可用：{exc}"
        primary = self._resolve_model(settings.chat_model, models)
        if primary:
            return primary, None
        fallback = self._resolve_model(settings.fallback_chat_model, models)
        if fallback:
            return fallback, f"未找到 {settings.chat_model}，已降级到 {fallback}"
        return None, f"未拉取问答模型：{settings.chat_model} 或 {settings.fallback_chat_model}"

    # -- LangChain model factories -----------------------------------------

    def chat_model(self, model: str | ModelRef, *, thinking: bool | None = None) -> BaseChatModel:
        if isinstance(model, ModelRef) and model.provider == "openai_compatible":
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(
                model=model.model_id,
                base_url=model.base_url,
                api_key=model.api_key or "EMPTY",
                temperature=0,
                timeout=120,
                max_retries=1,
            )
        base_url = normalize_ollama_base(model.base_url if isinstance(model, ModelRef) else self.base_url)
        desired = settings.ollama_enable_thinking if thinking is None else thinking
        supports = self._supports_thinking(model)
        if desired:
            # Passing reasoning=True to non-thinking models (e.g. gemma3) returns HTTP 400.
            reasoning_arg: bool | None = True if supports is True else None
        else:
            reasoning_arg = False if supports is not False else None
        extra_kwargs: dict[str, Any] = dict(_ollama_auth_kwargs(model))
        if reasoning_arg is not None:
            extra_kwargs["reasoning"] = reasoning_arg
        return ChatOllama(
            model=str(model),
            base_url=base_url,
            temperature=0,
            **extra_kwargs,
        )

    def embeddings(self):
        catalog = self._catalog()
        ref = catalog.active_ref("embedding") if catalog else None
        if ref and ref.provider == "openai_compatible":
            from langchain_openai import OpenAIEmbeddings

            return OpenAIEmbeddings(
                model=ref.model_id,
                base_url=ref.base_url,
                api_key=ref.api_key or "EMPTY",
                check_embedding_ctx_length=False,
            )
        model = ref.model_id if ref else settings.embedding_model
        base_url = normalize_ollama_base(ref.base_url if ref else self.base_url)
        return OllamaEmbeddings(model=model, base_url=base_url, **_ollama_auth_kwargs(ref))

    # -- generation ---------------------------------------------------------

    async def chat(self, model: str, system: str, prompt: str, *, thinking: bool | None = None) -> str:
        messages = ChatPromptTemplate.from_messages(
            [("system", "{system}"), ("human", "{prompt}")]
        ).format_messages(system=system, prompt=prompt)
        started = time.perf_counter()
        llm = self.chat_model(model, thinking=thinking) if thinking is not None else self.chat_model(model)
        result: AIMessage = await llm.ainvoke(messages)
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        content = result.content if isinstance(result.content, str) else str(result.content)
        self.last_usage = extract_token_usage(result, f"{system}\n{prompt}", content)
        self.last_duration_ms = elapsed_ms
        return content

    async def chat_stream(
        self,
        model: str,
        system: str,
        prompt: str,
        on_delta: Callable[[str], Awaitable[None]] | None = None,
        *,
        thinking: bool | None = None,
    ) -> str:
        messages = ChatPromptTemplate.from_messages(
            [("system", "{system}"), ("human", "{prompt}")]
        ).format_messages(system=system, prompt=prompt)
        started = time.perf_counter()
        merged: Any = None
        chunks: list[str] = []
        llm = self.chat_model(model, thinking=thinking) if thinking is not None else self.chat_model(model)
        async for chunk in llm.astream(messages):
            merged = chunk if merged is None else merged + chunk
            delta = _extract_chunk_text(chunk.content)
            if delta:
                chunks.append(delta)
                if on_delta is not None:
                    await on_delta(delta)
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        content = "".join(chunks)
        message_for_usage = merged if isinstance(merged, AIMessage) else AIMessage(content=content)
        self.last_usage = extract_token_usage(message_for_usage, f"{system}\n{prompt}", content)
        self.last_duration_ms = elapsed_ms
        return content

    async def chat_tools(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict],
        *,
        thinking: bool | None = None,
    ) -> dict:
        """One stateless tool-capable turn, in the same dict shape as before."""
        llm = self.chat_model(model, thinking=thinking) if thinking is not None else self.chat_model(model)
        bound = llm.bind_tools(tools) if tools else llm
        started = time.perf_counter()
        result: AIMessage = await bound.ainvoke(_to_langchain_messages(messages))
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        calls = []
        for call in result.tool_calls or []:
            calls.append({
                "function": {"name": call.get("name", ""), "arguments": call.get("args", {})},
                "id": call.get("id"),
            })
        raw_content = result.content if isinstance(result.content, str) else _extract_chunk_text(result.content)
        reasoning = _extract_reasoning_text(result)
        content, inline_thinking = _split_inline_think(raw_content)
        thinking_text = (reasoning or inline_thinking).strip()
        input_text = _serialize_input_for_estimate(messages, tools)
        output_parts = [part for part in (thinking_text, content) if part]
        if calls:
            output_parts.append(json.dumps(calls, ensure_ascii=False))
        output_text = "\n".join(output_parts)
        usage = extract_token_usage(result, input_text, output_text)
        self.last_usage = usage
        self.last_duration_ms = elapsed_ms
        return {
            "content": content,
            "thinking": thinking_text,
            "tool_calls": calls,
            "usage": usage.model_dump(),
            "duration_ms": elapsed_ms,
        }

    async def chat_tools_stream(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict],
        on_delta: Callable[[str], Awaitable[None]] | None = None,
        on_thinking: Callable[[str], Awaitable[None]] | None = None,
        on_promote_thinking: Callable[[str], Awaitable[None]] | None = None,
        *,
        thinking: bool | None = None,
    ) -> dict:
        """Stream one tool-capable turn; emits thinking and content deltas live."""
        llm = self.chat_model(model, thinking=thinking) if thinking is not None else self.chat_model(model)
        bound = llm.bind_tools(tools) if tools else llm
        started = time.perf_counter()
        merged: Any = None
        body_chunks: list[str] = []
        thinking_chunks: list[str] = []
        think_parser = _InlineThinkStreamParser()

        async def _dispatch_parsed(events: list[tuple[str, str]]) -> None:
            for kind, text in events:
                if not text:
                    continue
                if kind == "thinking":
                    thinking_chunks.append(text)
                    if on_thinking is not None:
                        await on_thinking(text)
                elif kind == "promote_to_thinking":
                    body_chunks.clear()
                    thinking_chunks.append(text)
                    if on_promote_thinking is not None:
                        await on_promote_thinking(text)
                    elif on_thinking is not None:
                        await on_thinking(text)
                else:
                    body_chunks.append(text)
                    if on_delta is not None:
                        await on_delta(text)

        async for chunk in bound.astream(_to_langchain_messages(messages)):
            merged = chunk if merged is None else merged + chunk
            rc = _extract_reasoning_text(chunk)
            if rc:
                thinking_chunks.append(rc)
                if on_thinking is not None:
                    await on_thinking(rc)
            delta = _extract_chunk_text(chunk.content)
            if delta:
                await _dispatch_parsed(think_parser.feed(delta))
        await _dispatch_parsed(think_parser.flush())
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        content = "".join(body_chunks).strip()
        thinking_text = "".join(thinking_chunks).strip()
        calls = []
        for call in (getattr(merged, "tool_calls", None) or []):
            calls.append({
                "function": {"name": call.get("name", ""), "arguments": call.get("args", {})},
                "id": call.get("id"),
            })
        input_text = _serialize_input_for_estimate(messages, tools)
        output_parts = [part for part in (thinking_text, content) if part]
        if calls:
            output_parts.append(json.dumps(calls, ensure_ascii=False))
        output_text = "\n".join(output_parts)
        message_for_usage = merged if isinstance(merged, AIMessage) else AIMessage(content=content)
        usage = extract_token_usage(message_for_usage, input_text, output_text)
        self.last_usage = usage
        self.last_duration_ms = elapsed_ms
        return {
            "content": content,
            "thinking": thinking_text,
            "tool_calls": calls,
            "usage": usage.model_dump(),
            "duration_ms": elapsed_ms,
        }

    async def summarize_title(self, question: str, answer: str = "") -> str | None:
        model, _ = await self.choose_chat_model()
        if not model:
            return None
        messages = TITLE_PROMPT.format_messages(
            question=question.strip(),
            answer=(answer or "").strip()[:300] or "无",
        )
        if "thinking" in inspect.signature(self.chat).parameters:
            raw = await self.chat(model, str(messages[0].content), str(messages[1].content), thinking=False)
        else:
            raw = await self.chat(model, str(messages[0].content), str(messages[1].content))
        return clean_generated_title(raw)

    async def summarize_conversation(self, existing_summary: str, transcript: str) -> str | None:
        model, _ = await self.choose_chat_model()
        if not model:
            return None
        instruction = (
            "把下面对话压缩成不超过 1000 个中文字符的长期记忆。"
            "只保留用户目标、已确认事实、约束、决定、未解决问题和提及的文档；删除寒暄和重复。"
            f"\n\n已有摘要：\n{existing_summary or '无'}"
        )
        chain = SUMMARY_PROMPT | self.chat_model(model, thinking=False) | StrOutputParser()
        summary = await chain.ainvoke({"instruction": instruction, "transcript": transcript})
        cleaned, _ = _split_inline_think(summary)
        cleaned = cleaned.strip()
        return cleaned[:1000] if cleaned else None

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await self.embeddings().aembed_documents(texts)


def _extract_reasoning_text(message: Any) -> str:
    extra = getattr(message, "additional_kwargs", None)
    if isinstance(extra, dict):
        for key in ("reasoning_content", "reasoning", "thinking"):
            value = extra.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


def _is_lone_close_think_boundary(before: str, after: str, *, eof: bool = True) -> bool:
    if before.count("```") % 2 == 1:
        return False
    if before.rstrip(" \t").endswith("`") and after.lstrip(" \t").startswith("`"):
        return False
    starts_line = not before or before.endswith("\n")
    ends_line = (eof and not after) or after.startswith(("\n", "\r"))
    return starts_line or ends_line


def _split_inline_think(raw: str) -> tuple[str, str]:
    if not raw:
        return raw, ""
    lowered = raw.lower()
    if "<think>" in lowered:
        blocks = re.findall(r"<think>(.*?)</think>", raw, flags=re.IGNORECASE | re.DOTALL)
        cleaned = _THINK_BLOCK_RE.sub("", raw)
        cleaned = _UNCLOSED_THINK_RE.sub("", cleaned).strip()
        return cleaned, "\n\n".join(part.strip() for part in blocks if part.strip())
    close_idx = lowered.find("</think>")
    if close_idx != -1:
        before = raw[:close_idx]
        after = raw[close_idx + len("</think>") :]
        if _is_lone_close_think_boundary(before, after):
            return after.strip(), before.strip()
    return raw, ""


def _partial_tag_suffix_len(text: str, tags: tuple[str, ...]) -> int:
    lowered = text.lower()
    max_len = 0
    for tag in tags:
        limit = min(len(lowered), len(tag) - 1)
        for size in range(limit, 0, -1):
            if lowered.endswith(tag[:size]):
                if size > max_len:
                    max_len = size
                break
    return max_len


class _InlineThinkStreamParser:
    """Incrementally separate `<think>...</think>` or lone `...</think>` from body chunks."""

    _OPEN = "<think>"
    _CLOSE = "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False
        self._strip_leading_ws = False
        self._emitted_body: list[str] = []

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        self._buf += chunk
        events: list[tuple[str, str]] = []
        while self._buf:
            lowered = self._buf.lower()
            if self._in_think:
                close_idx = lowered.find(self._CLOSE)
                if close_idx != -1:
                    if close_idx > 0:
                        events.append(("thinking", self._buf[:close_idx]))
                    self._buf = self._buf[close_idx + len(self._CLOSE) :]
                    self._in_think = False
                    self._strip_leading_ws = True
                    continue
                hold = _partial_tag_suffix_len(self._buf, (self._CLOSE,))
                safe_len = len(self._buf) - hold
                if safe_len > 0:
                    events.append(("thinking", self._buf[:safe_len]))
                    self._buf = self._buf[safe_len:]
                break

            if self._strip_leading_ws:
                stripped = self._buf.lstrip()
                if not stripped:
                    self._buf = ""
                    break
                self._buf = stripped
                self._strip_leading_ws = False
                lowered = self._buf.lower()

            open_idx = lowered.find(self._OPEN)
            close_idx = lowered.find(self._CLOSE)
            if open_idx != -1 and (close_idx == -1 or open_idx < close_idx):
                if open_idx > 0:
                    prefix = self._buf[:open_idx]
                    self._emitted_body.append(prefix)
                    events.append(("body", prefix))
                self._buf = self._buf[open_idx + len(self._OPEN) :]
                self._in_think = True
                continue
            if close_idx != -1:
                before = "".join(self._emitted_body) + self._buf[:close_idx]
                after = self._buf[close_idx + len(self._CLOSE) :]
                starts_line = not before or before.endswith("\n")
                if not starts_line and after.strip(" \t") == "":
                    break
                if _is_lone_close_think_boundary(before, after, eof=False):
                    promoted = before.strip()
                    self._emitted_body.clear()
                    if promoted:
                        events.append(("promote_to_thinking", promoted))
                    self._buf = after
                    self._strip_leading_ws = True
                    continue
                literal = self._buf[: close_idx + len(self._CLOSE)]
                self._emitted_body.append(literal)
                events.append(("body", literal))
                self._buf = after
                continue

            hold = _partial_tag_suffix_len(self._buf, (self._OPEN, self._CLOSE))
            safe_len = len(self._buf) - hold
            if safe_len > 0:
                safe = self._buf[:safe_len]
                self._emitted_body.append(safe)
                events.append(("body", safe))
                self._buf = self._buf[safe_len:]
            break
        return events

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        tail = self._buf
        self._buf = ""
        if self._in_think:
            return [("thinking", tail)]
        if self._strip_leading_ws:
            tail = tail.lstrip()
        if not tail:
            return []
        close_idx = tail.lower().find(self._CLOSE)
        if close_idx != -1:
            before = "".join(self._emitted_body) + tail[:close_idx]
            after = tail[close_idx + len(self._CLOSE) :]
            if _is_lone_close_think_boundary(before, after, eof=True):
                promoted = before.strip()
                self._emitted_body.clear()
                events: list[tuple[str, str]] = []
                if promoted:
                    events.append(("promote_to_thinking", promoted))
                after = after.lstrip()
                if after:
                    events.append(("body", after))
                return events
        return [("body", tail)]


def _extract_chunk_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def _to_langchain_messages(messages: list[dict]) -> list[BaseMessage]:
    converted: list[BaseMessage] = []
    for item in messages:
        role = item.get("role")
        content = item.get("content") or ""
        if role == "system":
            converted.append(SystemMessage(content=content))
        elif role == "user":
            converted.append(HumanMessage(content=content))
        elif role == "assistant":
            calls = []
            for index, call in enumerate(item.get("tool_calls") or []):
                function = call.get("function") or {}
                arguments = function.get("arguments") or {}
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except ValueError:
                        arguments = {"query": arguments}
                calls.append({
                    "name": function.get("name", ""),
                    "args": arguments,
                    "id": call.get("id") or f"call_{index}",
                })
            converted.append(AIMessage(content=content, tool_calls=calls))
        elif role == "tool":
            converted.append(ToolMessage(
                content=content,
                name=item.get("tool_name") or "tool",
                tool_call_id=item.get("tool_call_id") or "call_0",
            ))
    return converted
