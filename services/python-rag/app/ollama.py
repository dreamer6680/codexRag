"""Ollama access through LangChain.

Model discovery still uses Ollama's REST `/api/tags` — LangChain has no
equivalent — but generation, embeddings and prompt rendering all go through
`ChatOllama` / `OllamaEmbeddings` / `ChatPromptTemplate`.

The public methods keep their original signatures so callers and tests do not
need to know which framework is behind them.
"""

import json
import time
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


class OllamaClient:
    def __init__(self) -> None:
        self.base_url = normalize_ollama_base(settings.ollama_base_url)
        self.last_usage: TokenUsage | None = None
        self.last_duration_ms: int = 0

    # -- model discovery (Ollama REST, no LangChain equivalent) -------------

    async def tags(self, base_url: str | None = None, api_key: str = "") -> set[str]:
        url = normalize_ollama_base(base_url or self.base_url)
        headers = {"Authorization": f"Bearer {api_key.strip()}"} if api_key.strip() else {}
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.get(f"{url}/api/tags", headers=headers)
            response.raise_for_status()
            return {model["name"] for model in response.json().get("models", [])}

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

    def chat_model(self, model: str | ModelRef) -> BaseChatModel:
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
        return ChatOllama(model=str(model), base_url=base_url, temperature=0, **_ollama_auth_kwargs(model))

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

    async def chat(self, model: str, system: str, prompt: str) -> str:
        messages = ChatPromptTemplate.from_messages(
            [("system", "{system}"), ("human", "{prompt}")]
        ).format_messages(system=system, prompt=prompt)
        started = time.perf_counter()
        result: AIMessage = await self.chat_model(model).ainvoke(messages)
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        content = result.content if isinstance(result.content, str) else str(result.content)
        self.last_usage = extract_token_usage(result, f"{system}\n{prompt}", content)
        self.last_duration_ms = elapsed_ms
        return content

    async def chat_tools(self, model: str, messages: list[dict], tools: list[dict]) -> dict:
        """One stateless tool-capable turn, in the same dict shape as before."""
        bound = self.chat_model(model).bind_tools(tools) if tools else self.chat_model(model)
        started = time.perf_counter()
        result: AIMessage = await bound.ainvoke(_to_langchain_messages(messages))
        elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
        calls = []
        for call in result.tool_calls or []:
            calls.append({
                "function": {"name": call.get("name", ""), "arguments": call.get("args", {})},
                "id": call.get("id"),
            })
        content = result.content if isinstance(result.content, str) else ""
        input_text = _serialize_input_for_estimate(messages, tools)
        output_parts = [content] if content else []
        if calls:
            output_parts.append(json.dumps(calls, ensure_ascii=False))
        output_text = "\n".join(output_parts)
        usage = extract_token_usage(result, input_text, output_text)
        self.last_usage = usage
        self.last_duration_ms = elapsed_ms
        return {
            "content": content,
            "tool_calls": calls,
            "usage": usage.model_dump(),
            "duration_ms": elapsed_ms,
        }

    async def summarize_conversation(self, existing_summary: str, transcript: str) -> str | None:
        model, _ = await self.choose_chat_model()
        if not model:
            return None
        instruction = (
            "把下面对话压缩成不超过 1000 个中文字符的长期记忆。"
            "只保留用户目标、已确认事实、约束、决定、未解决问题和提及的文档；删除寒暄和重复。"
            f"\n\n已有摘要：\n{existing_summary or '无'}"
        )
        chain = SUMMARY_PROMPT | self.chat_model(model) | StrOutputParser()
        summary = await chain.ainvoke({"instruction": instruction, "transcript": transcript})
        return summary.strip()[:1000]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await self.embeddings().aembed_documents(texts)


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
