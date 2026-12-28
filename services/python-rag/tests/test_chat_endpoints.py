from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, require_user
from app.main import app
from app.models import (
    ChatMessage,
    Citation,
    ConversationDetail,
    ConversationSummary,
    QueryResponse,
)
from app.retrieval import CatalogUnavailableError
from app.settings import settings


OWNER = UUID("11111111-1111-1111-1111-111111111111")
USER = AuthenticatedUser(id=OWNER, email="reader@example.com")
CONVERSATION_ID = UUID("22222222-2222-2222-2222-222222222222")


def now():
    return datetime.now(timezone.utc)


def summary(title="新聊天"):
    return ConversationSummary(id=CONVERSATION_ID, title=title, created_at=now(), updated_at=now())


def message(role, status, content=""):
    return ChatMessage(
        id=uuid4(),
        conversation_id=CONVERSATION_ID,
        role=role,
        content=content,
        status=status,
        created_at=now(),
    )


class FakeChatCatalog:
    def __init__(self, exists=True):
        self.exists = exists
        self.saved_citations = None
        self.saved_confidence = None
        self.failed_error = None

    def get_conversation(self, conversation_id, owner_id):
        if not self.exists or conversation_id != CONVERSATION_ID or owner_id != OWNER:
            return None
        return ConversationDetail(**summary().model_dump(), summary="", messages=[], selected_document_ids=[])

    def start_turn(self, conversation_id, owner_id, question):
        assert owner_id == OWNER
        assert question == "发布需要哪些材料？"
        return summary("发布需要哪些材料？"), message("user", "completed", question), message("assistant", "pending")

    def finish_turn(self, assistant_id, owner_id, content, citations, confidence="none", trace=None):
        assert owner_id == OWNER
        self.saved_citations = citations
        self.saved_confidence = confidence
        self.saved_trace = trace
        return ChatMessage(
            id=assistant_id,
            conversation_id=CONVERSATION_ID,
            role="assistant",
            content=content,
            status="completed",
            citations=citations,
            confidence=confidence,
            created_at=now(),
        )

    def fail_turn(self, assistant_id, owner_id, error):
        self.failed_error = error
        return ChatMessage(
            id=assistant_id,
            conversation_id=CONVERSATION_ID,
            role="assistant",
            content="",
            status="failed",
            error=error,
            created_at=now(),
        )


def test_send_message_persists_answer_and_citation_snapshot(monkeypatch):
    catalog = FakeChatCatalog()
    citation = Citation(
        document_id="doc-1",
        document_name="发布规范.pdf",
        version=1,
        excerpt="发布前提交检查表",
        confidence=0.9,
    )

    async def fake_run_query(*_args, **_kwargs):
        return QueryResponse(status="answered", answer="需要提交检查表。[1]", citations=[citation], confidence="high")

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/messages",
            json={"question": "发布需要哪些材料？"},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert response.json()["assistant_message"]["content"] == "需要提交检查表。[1]"
    assert response.json()["assistant_message"]["confidence"] == "high"
    assert catalog.saved_citations == [citation]
    assert catalog.saved_confidence == "high"


def test_catalog_failure_marks_conversation_turn_unavailable(monkeypatch):
    catalog = FakeChatCatalog()

    async def unavailable_retrieval(*_args, **_kwargs):
        raise CatalogUnavailableError("postgres offline")

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", unavailable_retrieval)
    monkeypatch.setattr(settings, "rag_default_mode", "pipeline")
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/messages",
            json={"question": "发布需要哪些材料？"},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert response.json()["assistant_message"]["status"] == "failed"
    assert catalog.failed_error == "文档目录当前不可用。"


def test_opening_another_users_conversation_returns_not_found(monkeypatch):
    monkeypatch.setattr("app.main.chat_catalog", FakeChatCatalog(exists=False))
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).get(f"/rag/conversations/{CONVERSATION_ID}")
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 404


class TitleAwareFakeChatCatalog(FakeChatCatalog):
    def __init__(self, initial_title="新聊天"):
        super().__init__(exists=True)
        self.title = initial_title
        self.updated_titles: list[str] = []

    def get_conversation(self, conversation_id, owner_id):
        if conversation_id != CONVERSATION_ID or owner_id != OWNER:
            return None
        return ConversationDetail(**summary(self.title).model_dump(), summary="", messages=[], selected_document_ids=[])

    def start_turn(self, conversation_id, owner_id, question):
        assert owner_id == OWNER
        if self.title == "新聊天":
            self.title = question[:36]
        return summary(self.title), message("user", "completed", question), message("assistant", "pending")

    def update_title(self, conversation_id, owner_id, title):
        assert conversation_id == CONVERSATION_ID
        assert owner_id == OWNER
        self.title = title
        self.updated_titles.append(title)
        return summary(title)


def test_send_message_generates_ai_title_on_first_turn(monkeypatch):
    catalog = TitleAwareFakeChatCatalog(initial_title="新聊天")
    seen = {}

    async def fake_run_query(*_args, **_kwargs):
        return QueryResponse(status="answered", answer="需要提交发布检查表和回归测试报告。", citations=[], confidence="high")

    async def fake_summarize_title(self, question, answer=""):
        seen["question"] = question
        seen["answer"] = answer
        return "发布所需材料清单"

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    monkeypatch.setattr("app.main.OllamaClient.summarize_title", fake_summarize_title)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/messages",
            json={"question": "发布需要哪些材料？"},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert response.json()["conversation"]["title"] == "发布所需材料清单"
    assert catalog.updated_titles == ["发布所需材料清单"]
    assert seen == {
        "question": "发布需要哪些材料？",
        "answer": "需要提交发布检查表和回归测试报告。",
    }


def test_send_message_falls_back_to_default_title_when_summarize_fails(monkeypatch):
    catalog = TitleAwareFakeChatCatalog(initial_title="新聊天")

    async def fake_run_query(*_args, **_kwargs):
        return QueryResponse(status="answered", answer="需要提交发布检查表。", citations=[], confidence="high")

    async def failing_summarize_title(self, question, answer=""):
        raise RuntimeError("ollama timeout")

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    monkeypatch.setattr("app.main.OllamaClient.summarize_title", failing_summarize_title)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/messages",
            json={"question": "发布需要哪些材料？"},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert response.json()["assistant_message"]["status"] == "completed"
    assert response.json()["conversation"]["title"] == "发布需要哪些材料？"
    assert catalog.updated_titles == []


def test_send_message_does_not_regenerate_title_on_subsequent_turns(monkeypatch):
    catalog = TitleAwareFakeChatCatalog(initial_title="已有会话标题")
    called = False

    async def fake_run_query(*_args, **_kwargs):
        return QueryResponse(status="answered", answer="补充说明。", citations=[], confidence="medium")

    async def unexpected_summarize_title(self, question, answer=""):
        nonlocal called
        called = True
        return "不应被覆盖的新标题"

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    monkeypatch.setattr("app.main.OllamaClient.summarize_title", unexpected_summarize_title)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/messages",
            json={"question": "还有其他注意事项吗？"},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert response.json()["conversation"]["title"] == "已有会话标题"
    assert called is False
    assert catalog.updated_titles == []


def _parse_sse_events(raw_text: str) -> list[dict]:
    import json

    events = []
    for block in raw_text.strip().split("\n\n"):
        data_lines = [line[5:].lstrip() for line in block.splitlines() if line.startswith("data:")]
        if data_lines:
            events.append(json.loads("\n".join(data_lines)))
    return events


def test_stream_message_emits_turn_started_status_delta_and_done(monkeypatch):
    catalog = TitleAwareFakeChatCatalog(initial_title="新聊天")
    title_called = False

    async def fake_run_query(*_args, **kwargs):
        on_event = kwargs.get("on_event")
        if on_event:
            await on_event({"type": "status", "stage": "retrieving", "message": "正在检索知识库…"})
            await on_event({"type": "delta", "delta": "需要提交"})
            await on_event({"type": "delta", "delta": "检查表。"})
        return QueryResponse(status="answered", answer="需要提交检查表。", citations=[], confidence="high")

    async def fake_summarize_title(self, question, answer=""):
        nonlocal title_called
        title_called = True
        return "发布材料检查"

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    monkeypatch.setattr("app.main.OllamaClient.summarize_title", fake_summarize_title)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/messages/stream",
            json={"question": "发布需要哪些材料？"},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse_events(response.text)
    assert [e["type"] for e in events] == ["turn_started", "status", "delta", "delta", "done"]
    assert "".join(e["delta"] for e in events if e["type"] == "delta") == "需要提交检查表。"
    assert events[-1]["assistant_message"]["content"] == "需要提交检查表。"
    # `done` is emitted immediately with the default title without blocking on summarize_title.
    assert events[-1]["conversation"]["title"] == "发布需要哪些材料？"
    assert title_called is True
    assert catalog.updated_titles == ["发布材料检查"]


def test_delete_conversation_returns_204_and_404_when_missing(monkeypatch):
    class DeleteCatalog(FakeChatCatalog):
        def __init__(self):
            super().__init__()
            self.deleted: list[tuple[UUID, UUID]] = []

        def delete_conversation(self, conversation_id, owner_id):
            if conversation_id == CONVERSATION_ID and owner_id == OWNER:
                self.deleted.append((conversation_id, owner_id))
                return True
            return False

    catalog = DeleteCatalog()
    monkeypatch.setattr("app.main.chat_catalog", catalog)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        ok = TestClient(app).delete(f"/rag/conversations/{CONVERSATION_ID}")
        missing = TestClient(app).delete(f"/rag/conversations/{uuid4()}")
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert ok.status_code == 204
    assert missing.status_code == 404
    assert catalog.deleted == [(CONVERSATION_ID, OWNER)]


def test_regenerate_message_streams_replacement_answer(monkeypatch):
    assistant_id = uuid4()
    user_msg = message("user", "completed", "发布需要哪些材料？")
    pending_assistant = ChatMessage(
        id=assistant_id,
        conversation_id=CONVERSATION_ID,
        role="assistant",
        content="",
        status="pending",
        created_at=now(),
    )

    class RegenCatalog(FakeChatCatalog):
        def prepare_regenerate(self, conversation_id, target_id, owner_id):
            assert conversation_id == CONVERSATION_ID
            assert target_id == assistant_id
            assert owner_id == OWNER
            prior = ConversationDetail(
                **summary("发布材料").model_dump(),
                summary="",
                messages=[],
                selected_document_ids=[],
            )
            return prior, summary("发布材料"), user_msg, pending_assistant

    catalog = RegenCatalog()

    async def fake_run_query(*_args, **kwargs):
        on_event = kwargs.get("on_event")
        if on_event:
            await on_event({"type": "delta", "delta": "重新生成的回答"})
        return QueryResponse(status="answered", answer="重新生成的回答", citations=[], confidence="medium")

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/messages/{assistant_id}/regenerate",
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    events = _parse_sse_events(response.text)
    assert events[0]["type"] == "turn_started"
    assert events[-1]["type"] == "done"
    assert events[-1]["assistant_message"]["id"] == str(assistant_id)
    assert events[-1]["assistant_message"]["content"] == "重新生成的回答"


def test_fork_conversation_returns_branched_conversation_detail(monkeypatch):
    forked_id = uuid4()
    target_message_id = uuid4()

    class ForkCatalog(FakeChatCatalog):
        def __init__(self):
            super().__init__()
            self.fork_args = None

        def fork_conversation(self, conversation_id, owner_id, up_to_message_id=None, title=None):
            self.fork_args = (conversation_id, owner_id, up_to_message_id, title)
            return ConversationDetail(
                id=forked_id,
                title="发布规范（分支）",
                created_at=now(),
                updated_at=now(),
                summary="",
                selected_document_ids=["doc-1"],
                knowledge_base_ids=["kb-1"],
                messages=[message("user", "completed", "旧问题")],
            )

    catalog = ForkCatalog()
    monkeypatch.setattr("app.main.chat_catalog", catalog)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{CONVERSATION_ID}/fork",
            json={"up_to_message_id": str(target_message_id)},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 201
    payload = response.json()
    assert payload["id"] == str(forked_id)
    assert payload["title"] == "发布规范（分支）"
    assert payload["selected_document_ids"] == ["doc-1"]
    assert payload["knowledge_base_ids"] == ["kb-1"]
    assert catalog.fork_args == (CONVERSATION_ID, OWNER, target_message_id, None)
