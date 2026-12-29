"""Bounded conversational context for retrieval and answer generation."""

from dataclasses import dataclass
import re
from uuid import UUID

from .models import ChatMessage

_CHITCHAT_CLAUSE_SPLIT_RE = re.compile(r"[，,。！？?!；;～~…\r\n]+")
_CHITCHAT_EDGE_PUNCT_RE = re.compile(r"^[\s\W_]+|[\s\W_]+$", flags=re.UNICODE)
_CHITCHAT_TRAILING_PARTICLES = "呀啊呢哦噢喔哈啦嘛吧呗"
_PURE_CHITCHAT_PHRASES: frozenset[str] = frozenset({
    "你好",
    "您好",
    "你们好",
    "大家早上好",
    "嗨",
    "哈喽",
    "早上好",
    "早安",
    "早",
    "上午好",
    "中午好",
    "下午好",
    "晚上好",
    "晚安",
    "在吗",
    "在不在",
    "有人吗",
    "有人在吗",
    "你是谁",
    "您是谁",
    "你叫什么",
    "你叫什么名字",
    "介绍一下你自己",
    "自我介绍一下",
    "你能做什么",
    "你会做什么",
    "有什么功能",
    "谢谢",
    "谢谢你",
    "谢谢您",
    "多谢",
    "非常感谢",
    "感谢",
    "辛苦了",
    "辛苦啦",
    "好的谢谢",
    "好滴谢谢",
    "明白",
    "明白了",
    "收到",
    "好的",
    "好滴",
    "再见",
    "拜拜",
    "hi",
    "hello",
    "hey",
    "hi there",
    "hello there",
    "good morning",
    "good afternoon",
    "good evening",
    "good night",
    "thanks",
    "thank you",
    "thx",
    "ty",
    "bye",
    "goodbye",
    "see you",
})


def is_chitchat_utterance(text: str) -> bool:
    """Return True only when every clause in `text` is a pure greeting or polite chitchat."""
    raw = (text or "").strip()
    if not raw or len(raw) > 40:
        return False
    clauses = [part for part in _CHITCHAT_CLAUSE_SPLIT_RE.split(raw) if part.strip()]
    if not clauses or len(clauses) > 3:
        return False
    for clause in clauses:
        normalized = _CHITCHAT_EDGE_PUNCT_RE.sub("", " ".join(clause.split()).lower())
        if not normalized:
            return False
        trimmed = normalized.rstrip(_CHITCHAT_TRAILING_PARTICLES)
        if normalized not in _PURE_CHITCHAT_PHRASES and trimmed not in _PURE_CHITCHAT_PHRASES:
            return False
    return True


@dataclass(frozen=True)
class ChatContext:
    recent_messages: list[ChatMessage]
    retrieval_query: str
    prompt_history: str
    messages_to_summarize: list[ChatMessage]


class ChatContextBuilder:
    def __init__(self, max_chars: int, recent_message_limit: int = 12) -> None:
        self.max_chars = max_chars
        self.recent_message_limit = recent_message_limit

    def build(
        self,
        summary: str,
        messages: list[ChatMessage],
        question: str,
        summarized_through_message_id: UUID | None = None,
    ) -> ChatContext:
        completed = [item for item in messages if item.status == "completed" and item.content.strip()]
        if completed and completed[-1].role == "user" and completed[-1].content.strip() == question.strip():
            completed = completed[:-1]
        recent = completed[-self.recent_message_limit :]
        unsummarized = completed
        if summarized_through_message_id:
            for index, item in enumerate(completed):
                if item.id == summarized_through_message_id:
                    unsummarized = completed[index + 1 :]
                    break
        older = unsummarized[: -self.recent_message_limit] if len(unsummarized) > self.recent_message_limit else []

        clean_question = question.strip()
        if is_chitchat_utterance(clean_question):
            retrieval_query = clean_question
        else:
            latest_user_messages: list[str] = []
            for item in completed:
                if item.role != "user":
                    continue
                text = item.content.strip()
                if not text or is_chitchat_utterance(text) or text == clean_question:
                    continue
                if text not in latest_user_messages:
                    latest_user_messages.append(text)
            latest_user_messages = latest_user_messages[-2:]

            retrieval_parts: list[str] = []
            if summary.strip():
                retrieval_parts.append(summary.strip())
            retrieval_parts.extend(latest_user_messages)
            if clean_question:
                retrieval_parts.append(clean_question)
            retrieval_query = "\n".join(retrieval_parts)

        summary_text = summary.strip()
        summary_block = f"较早对话摘要：\n{summary_text}" if summary_text else ""
        kept_recent = list(recent)
        while True:
            history_parts = []
            if summary_block:
                history_parts.append(summary_block)
            if kept_recent:
                rendered = "\n".join(
                    f"{'用户' if item.role == 'user' else '助手'}：{item.content.strip()}"
                    for item in kept_recent
                )
                history_parts.append(f"最近对话：\n{rendered}")
            prompt_history = "\n\n".join(history_parts)
            if len(prompt_history) <= self.max_chars or not kept_recent:
                break
            kept_recent.pop(0)
        if len(prompt_history) > self.max_chars:
            prompt_history = prompt_history[: self.max_chars]

        return ChatContext(
            recent_messages=recent,
            retrieval_query=retrieval_query,
            prompt_history=prompt_history,
            messages_to_summarize=older,
        )
