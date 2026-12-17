"""Ollama access through LangChain.

Model discovery still uses Ollama's REST `/api/tags` — LangChain has no
equivalent — but generation, embeddings and prompt rendering all go through
`ChatOllama` / `OllamaEmbeddings` / `ChatPromptTemplate`.

The public methods keep their original signatures so callers and tests do not
need to know which framework is behind them.
"""

import json

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama, OllamaEmbeddings

from .channel_probe import normalize_ollama_base
from .model_ref import ModelRef
from .settings import settings

SUMMARY_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{instruction}"),
    ("human", "{transcript}"),
])


def _ollama_auth_kwargs(ref: str | ModelRef | None) -> dict:
    if isinstance(ref, ModelRef) and ref.provider == "ollama" and ref.api_key.strip():
        return {"client_kwargs": {"headers": {"Authorization": f"Bearer {ref.api_key.strip()}"}}}
    return {}


class OllamaClient:
    def __init__(self) -> None:
        self.base_url = normalize_ollama_base(settings.ollama_base_url)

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
        chain = (
            ChatPromptTemplate.from_messages([("system", "{system}"), ("human", "{prompt}")])
            | self.chat_model(model)
            | StrOutputParser()
        )
        return await chain.ainvoke({"system": system, "prompt": prompt})

    async def chat_tools(self, model: str, messages: list[dict], tools: list[dict]) -> dict:
        """One stateless tool-capable turn, in the same dict shape as before."""
        bound = self.chat_model(model).bind_tools(tools) if tools else self.chat_model(model)
        result: AIMessage = await bound.ainvoke(_to_langchain_messages(messages))
        calls = []
        for call in result.tool_calls or []:
            calls.append({
                "function": {"name": call.get("name", ""), "arguments": call.get("args", {})},
                "id": call.get("id"),
            })
        content = result.content
        return {"content": content if isinstance(content, str) else "", "tool_calls": calls}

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
