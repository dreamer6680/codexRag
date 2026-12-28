"""Owner-scoped persistence for conversations and messages."""

import json
from uuid import UUID, uuid4

from .auth import AuthenticatedUser
from .document_catalog import ensure_schema_once
from .models import (
    ChatMessage,
    Citation,
    ConversationDetail,
    ConversationSummary,
)
from .settings import settings


def default_title(question: str) -> str:
    normalized = " ".join(question.split())
    return normalized[:36] if normalized else "新聊天"


class ChatCatalog:
    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(settings.postgres_dsn, row_factory=dict_row)

    def ensure_schema(self) -> None:
        ensure_schema_once(self, ChatCatalog._connect)

    def upsert_user(self, user: AuthenticatedUser) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO app_users (id, email, display_name) VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET email = EXCLUDED.email,
                display_name = COALESCE(EXCLUDED.display_name, app_users.display_name), updated_at = now()""",
                (user.id, user.email, user.display_name),
            )

    def create_conversation(self, owner_id: UUID, title: str | None = None) -> ConversationSummary:
        self.ensure_schema()
        conversation_id = uuid4()
        with self._connect() as conn:
            row = conn.execute(
                """INSERT INTO chat_conversations (id, owner_id, title) VALUES (%s, %s, %s)
                RETURNING id, title, created_at, updated_at""",
                (conversation_id, owner_id, (title or "新聊天").strip() or "新聊天"),
            ).fetchone()
        return ConversationSummary(**row)

    def list_conversations(self, owner_id: UUID) -> list[ConversationSummary]:
        self.ensure_schema()
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT id, title, created_at, updated_at FROM chat_conversations
                WHERE owner_id = %s ORDER BY updated_at DESC""",
                (owner_id,),
            ).fetchall()
        return [ConversationSummary(**row) for row in rows]

    def get_conversation(self, conversation_id: UUID, owner_id: UUID) -> ConversationDetail | None:
        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                """SELECT id, title, summary, summarized_through_message_id, created_at, updated_at FROM chat_conversations
                WHERE id = %s AND owner_id = %s""",
                (conversation_id, owner_id),
            ).fetchone()
            if not row:
                return None
            message_rows = conn.execute(
                """SELECT id, conversation_id, role, content, status, citations, confidence, trace, error, created_at
                FROM chat_messages WHERE conversation_id = %s AND owner_id = %s ORDER BY created_at, id""",
                (conversation_id, owner_id),
            ).fetchall()
            document_rows = conn.execute(
                """SELECT document_id FROM conversation_documents
                WHERE conversation_id = %s AND owner_id = %s ORDER BY document_id""",
                (conversation_id, owner_id),
            ).fetchall()
            knowledge_base_rows = conn.execute(
                """SELECT knowledge_base_id::text FROM conversation_knowledge_bases
                WHERE conversation_id = %s AND owner_id = %s ORDER BY knowledge_base_id""",
                (conversation_id, owner_id),
            ).fetchall()
        messages = [ChatMessage(**message) for message in message_rows]
        return ConversationDetail(
            **row,
            messages=messages,
            selected_document_ids=[item["document_id"] for item in document_rows],
            knowledge_base_ids=[item["knowledge_base_id"] for item in knowledge_base_rows],
        )

    def update_conversation(
        self,
        conversation_id: UUID,
        owner_id: UUID,
        title: str | None = None,
        document_ids: list[str] | None = None,
        knowledge_base_ids: list[str] | None = None,
    ) -> ConversationDetail | None:
        self.ensure_schema()
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM chat_conversations WHERE id = %s AND owner_id = %s",
                (conversation_id, owner_id),
            ).fetchone()
            if not exists:
                return None
            if title is not None:
                conn.execute(
                    "UPDATE chat_conversations SET title = %s, updated_at = now() WHERE id = %s AND owner_id = %s",
                    (title.strip(), conversation_id, owner_id),
                )
            if document_ids is not None:
                unique_ids = list(dict.fromkeys(document_ids))
                if unique_ids:
                    owned = conn.execute(
                        "SELECT document_id FROM rag_documents WHERE owner_id = %s AND document_id = ANY(%s)",
                        (owner_id, unique_ids),
                    ).fetchall()
                    if {row["document_id"] for row in owned} != set(unique_ids):
                        raise ValueError("包含无权访问的文档")
                conn.execute(
                    "DELETE FROM conversation_documents WHERE conversation_id = %s AND owner_id = %s",
                    (conversation_id, owner_id),
                )
                if unique_ids:
                    with conn.cursor() as cur:
                        cur.executemany(
                            """INSERT INTO conversation_documents (conversation_id, document_id, owner_id)
                            VALUES (%s, %s, %s)""",
                            [(conversation_id, document_id, owner_id) for document_id in unique_ids],
                        )
            if knowledge_base_ids is not None:
                unique_bases = list(dict.fromkeys(knowledge_base_ids))
                if unique_bases:
                    from uuid import UUID as _UUID

                    try:
                        requested = [_UUID(str(item)) for item in unique_bases]
                    except (TypeError, ValueError) as exc:
                        raise ValueError("包含无效的知识库") from exc
                    owned = conn.execute(
                        "SELECT id FROM knowledge_bases WHERE owner_id = %s AND id = ANY(%s)",
                        (owner_id, requested),
                    ).fetchall()
                    if {row["id"] for row in owned} != set(requested):
                        raise ValueError("包含无权访问的知识库")
                conn.execute(
                    "DELETE FROM conversation_knowledge_bases WHERE conversation_id = %s AND owner_id = %s",
                    (conversation_id, owner_id),
                )
                if unique_bases:
                    with conn.cursor() as cur:
                        cur.executemany(
                            """INSERT INTO conversation_knowledge_bases
                            (conversation_id, knowledge_base_id, owner_id) VALUES (%s, %s, %s)""",
                            [(conversation_id, kb_id, owner_id) for kb_id in unique_bases],
                        )
        return self.get_conversation(conversation_id, owner_id)

    def start_turn(self, conversation_id: UUID, owner_id: UUID, question: str) -> tuple[ConversationSummary, ChatMessage, ChatMessage] | None:
        self.ensure_schema()
        user_message_id, assistant_message_id = uuid4(), uuid4()
        with self._connect() as conn:
            conversation = conn.execute(
                "SELECT id, title, created_at, updated_at FROM chat_conversations WHERE id = %s AND owner_id = %s",
                (conversation_id, owner_id),
            ).fetchone()
            if not conversation:
                return None
            if conversation["title"] == "新聊天":
                conversation = conn.execute(
                    """UPDATE chat_conversations SET title = %s, updated_at = now()
                    WHERE id = %s AND owner_id = %s RETURNING id, title, created_at, updated_at""",
                    (default_title(question), conversation_id, owner_id),
                ).fetchone()
            user_row = conn.execute(
                """INSERT INTO chat_messages (id, conversation_id, owner_id, role, content, status)
                VALUES (%s, %s, %s, 'user', %s, 'completed')
                RETURNING id, conversation_id, role, content, status, citations, confidence, trace, error, created_at""",
                (user_message_id, conversation_id, owner_id, question),
            ).fetchone()
            assistant_row = conn.execute(
                """INSERT INTO chat_messages (id, conversation_id, owner_id, role, content, status)
                VALUES (%s, %s, %s, 'assistant', '', 'pending')
                RETURNING id, conversation_id, role, content, status, citations, confidence, trace, error, created_at""",
                (assistant_message_id, conversation_id, owner_id),
            ).fetchone()
            conversation = conn.execute(
                """UPDATE chat_conversations SET updated_at = now() WHERE id = %s AND owner_id = %s
                RETURNING id, title, created_at, updated_at""",
                (conversation_id, owner_id),
            ).fetchone()
        return ConversationSummary(**conversation), ChatMessage(**user_row), ChatMessage(**assistant_row)

    def finish_turn(
        self,
        assistant_id: UUID,
        owner_id: UUID,
        content: str,
        citations: list[Citation],
        confidence: str = "none",
        trace: list[dict] | None = None,
    ) -> ChatMessage | None:
        with self._connect() as conn:
            row = conn.execute(
                """UPDATE chat_messages SET content = %s, citations = %s::jsonb, confidence = %s,
                trace = %s::jsonb, status = 'completed', error = NULL
                WHERE id = %s AND owner_id = %s
                RETURNING id, conversation_id, role, content, status, citations, confidence, trace, error, created_at""",
                (
                    content,
                    json.dumps([item.model_dump() for item in citations]),
                    confidence,
                    json.dumps(trace or []),
                    assistant_id,
                    owner_id,
                ),
            ).fetchone()
        return ChatMessage(**row) if row else None

    def fail_turn(self, assistant_id: UUID, owner_id: UUID, error: str) -> ChatMessage | None:
        with self._connect() as conn:
            row = conn.execute(
                """UPDATE chat_messages SET status = 'failed', error = %s WHERE id = %s AND owner_id = %s
                RETURNING id, conversation_id, role, content, status, citations, confidence, trace, error, created_at""",
                (error, assistant_id, owner_id),
            ).fetchone()
        return ChatMessage(**row) if row else None

    def update_summary(self, conversation_id: UUID, owner_id: UUID, summary: str, through_message_id: UUID) -> None:
        with self._connect() as conn:
            conn.execute(
                """UPDATE chat_conversations SET summary = %s, summarized_through_message_id = %s
                WHERE id = %s AND owner_id = %s""",
                (summary[:1000], through_message_id, conversation_id, owner_id),
            )

    def update_title(self, conversation_id: UUID, owner_id: UUID, title: str) -> ConversationSummary | None:
        normalized = title.strip()
        if not normalized:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """UPDATE chat_conversations SET title = %s, updated_at = now()
                WHERE id = %s AND owner_id = %s
                RETURNING id, title, created_at, updated_at""",
                (normalized, conversation_id, owner_id),
            ).fetchone()
        return ConversationSummary(**row) if row else None

    def delete_conversation(self, conversation_id: UUID, owner_id: UUID) -> bool:
        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute(
                "DELETE FROM chat_conversations WHERE id = %s AND owner_id = %s RETURNING id",
                (conversation_id, owner_id),
            ).fetchone()
        return row is not None

    def prepare_regenerate(
        self,
        conversation_id: UUID,
        assistant_message_id: UUID,
        owner_id: UUID,
    ) -> tuple[ConversationDetail, ConversationSummary, ChatMessage, ChatMessage] | None:
        """Reset an assistant message to pending and drop any later turns so it can be regenerated."""
        detail = self.get_conversation(conversation_id, owner_id)
        if not detail:
            return None
        target_index = next(
            (idx for idx, item in enumerate(detail.messages) if item.id == assistant_message_id),
            None,
        )
        if target_index is None:
            return None
        target = detail.messages[target_index]
        if target.role != "assistant":
            raise ValueError("仅支持重新生成助手回复")
        user_index = next(
            (idx for idx in range(target_index - 1, -1, -1) if detail.messages[idx].role == "user"),
            None,
        )
        if user_index is None:
            raise ValueError("找不到对应的用户提问")

        user_message = detail.messages[user_index]
        prior_messages = detail.messages[:user_index]
        trailing_ids = [item.id for item in detail.messages[target_index + 1 :]]
        prior_ids = {item.id for item in prior_messages}
        keep_summary = (
            detail.summarized_through_message_id is not None
            and detail.summarized_through_message_id in prior_ids
        )

        with self._connect() as conn:
            if trailing_ids:
                conn.execute(
                    "DELETE FROM chat_messages WHERE conversation_id = %s AND owner_id = %s AND id = ANY(%s)",
                    (conversation_id, owner_id, trailing_ids),
                )
            assistant_row = conn.execute(
                """UPDATE chat_messages
                SET content = '', citations = '[]'::jsonb, confidence = 'none',
                    trace = '[]'::jsonb, status = 'pending', error = NULL
                WHERE id = %s AND conversation_id = %s AND owner_id = %s
                RETURNING id, conversation_id, role, content, status, citations, confidence, trace, error, created_at""",
                (assistant_message_id, conversation_id, owner_id),
            ).fetchone()
            if not keep_summary:
                conv_row = conn.execute(
                    """UPDATE chat_conversations
                    SET summary = '', summarized_through_message_id = NULL, updated_at = now()
                    WHERE id = %s AND owner_id = %s
                    RETURNING id, title, created_at, updated_at""",
                    (conversation_id, owner_id),
                ).fetchone()
            else:
                conv_row = conn.execute(
                    """UPDATE chat_conversations SET updated_at = now()
                    WHERE id = %s AND owner_id = %s
                    RETURNING id, title, created_at, updated_at""",
                    (conversation_id, owner_id),
                ).fetchone()

        prior_detail = detail.model_copy(
            update={
                "summary": detail.summary if keep_summary else "",
                "summarized_through_message_id": (
                    detail.summarized_through_message_id if keep_summary else None
                ),
                "messages": prior_messages,
            }
        )
        return (
            prior_detail,
            ConversationSummary(**conv_row),
            user_message,
            ChatMessage(**assistant_row),
        )

    def fork_conversation(
        self,
        conversation_id: UUID,
        owner_id: UUID,
        up_to_message_id: UUID | None = None,
        title: str | None = None,
    ) -> ConversationDetail | None:
        """Create a new conversation branching from the source conversation up to a given message."""
        source = self.get_conversation(conversation_id, owner_id)
        if not source:
            return None

        if up_to_message_id is not None:
            target_index = next(
                (idx for idx, item in enumerate(source.messages) if item.id == up_to_message_id),
                None,
            )
            if target_index is None:
                raise LookupError("消息不存在")
            if source.messages[target_index].status == "pending":
                raise ValueError("无法从未完成的消息切出新会话")
            sliced = [item for item in source.messages[: target_index + 1] if item.status != "pending"]
        else:
            sliced = [item for item in source.messages if item.status != "pending"]

        if title and title.strip():
            new_title = title.strip()[:120]
        else:
            base_title = source.title.strip() or "新聊天"
            if base_title.endswith("（分支）"):
                base_title = base_title[: -len("（分支）")].strip() or "新聊天"
            new_title = f"{base_title[:116]}（分支）"

        new_conversation_id = uuid4()
        id_map: dict[UUID, UUID] = {item.id: uuid4() for item in sliced}
        remapped_summary_id = (
            id_map.get(source.summarized_through_message_id)
            if source.summarized_through_message_id is not None
            else None
        )
        copied_summary = source.summary if remapped_summary_id is not None else ""

        with self._connect() as conn:
            conn.execute(
                """INSERT INTO chat_conversations (id, owner_id, title, summary, summarized_through_message_id)
                VALUES (%s, %s, %s, %s, %s)""",
                (new_conversation_id, owner_id, new_title, copied_summary, remapped_summary_id),
            )
            if sliced:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO chat_messages
                        (id, conversation_id, owner_id, role, content, status, citations, confidence, trace, error, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s)""",
                        [
                            (
                                id_map[item.id],
                                new_conversation_id,
                                owner_id,
                                item.role,
                                item.content,
                                item.status,
                                json.dumps([citation.model_dump() for citation in item.citations]),
                                item.confidence,
                                json.dumps([step.model_dump() for step in item.trace]),
                                item.error,
                                item.created_at,
                            )
                            for item in sliced
                        ],
                    )
            for document_id in source.selected_document_ids:
                conn.execute(
                    """INSERT INTO conversation_documents (conversation_id, document_id, owner_id)
                    VALUES (%s, %s, %s)""",
                    (new_conversation_id, document_id, owner_id),
                )
            for knowledge_base_id in source.knowledge_base_ids:
                conn.execute(
                    """INSERT INTO conversation_knowledge_bases (conversation_id, knowledge_base_id, owner_id)
                    VALUES (%s, %s, %s)""",
                    (new_conversation_id, knowledge_base_id, owner_id),
                )
        return self.get_conversation(new_conversation_id, owner_id)
