import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, require_user
from app.document_catalog import DocumentCatalog
from app.knowledge_base_catalog import KnowledgeBaseCatalog, KnowledgeBaseNotFound
from app.main import app
from app.models import ChatMessage, ConversationDetail, ConversationSummary, QueryResponse
from app.retrieval import MultiStrategyRetriever


OWNER = UUID("11111111-1111-1111-1111-111111111111")
KB_A = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
KB_B = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
USER = AuthenticatedUser(id=OWNER, email="reader@example.com")


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakeConnection:
    def __init__(self, rows=None):
        self.calls = []
        self.rows = rows or []

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))
        return FakeResult(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_ready_scopes_intersect_document_and_knowledge_base_filters(monkeypatch):
    connection = FakeConnection()
    catalog = DocumentCatalog()
    monkeypatch.setattr(catalog, "ensure_schema", lambda: None)
    monkeypatch.setattr(catalog, "_connect", lambda: connection)

    catalog.ready_document_scopes(OWNER, ["doc-1"], [str(KB_A)])

    sql, params = connection.calls[-1]
    assert "document_id = ANY(%s)" in sql
    assert "knowledge_base_id = ANY(%s)" in sql
    assert params == (OWNER, ["doc-1"], [KB_A])


def test_empty_knowledge_base_list_means_no_restriction(monkeypatch):
    connection = FakeConnection()
    catalog = DocumentCatalog()
    monkeypatch.setattr(catalog, "ensure_schema", lambda: None)
    monkeypatch.setattr(catalog, "_connect", lambda: connection)

    catalog.ready_document_scopes(OWNER, [], [])

    sql, params = connection.calls[-1]
    assert "knowledge_base_id" not in sql
    assert params == (OWNER,)


def test_ensure_owned_rejects_a_knowledge_base_from_another_owner(monkeypatch):
    catalog = KnowledgeBaseCatalog()
    monkeypatch.setattr(catalog, "ensure_schema", lambda: None)
    monkeypatch.setattr(catalog, "_connect", lambda: FakeConnection([{"id": KB_A}]))

    assert catalog.ensure_owned(OWNER, [str(KB_A)]) == [KB_A]
    with pytest.raises(KnowledgeBaseNotFound):
        catalog.ensure_owned(OWNER, [str(KB_A), str(KB_B)])


def test_display_name_keeps_folder_context_without_traversal():
    from app.main import _display_name

    assert _display_name("docs/api/readme.md", "readme.md") == "docs/api/readme.md"
    assert _display_name("/docs/../secret.md", "secret.md") == "docs/secret.md"
    assert _display_name("docs\\api\\readme.md", "readme.md") == "docs/api/readme.md"
    assert _display_name(None, "readme.md") == "readme.md"
    assert _display_name("", "readme.md") == "readme.md"
    assert len(_display_name("a/" * 300 + "x.md", "x.md")) == 255


def test_retrieval_forwards_the_knowledge_base_scope(monkeypatch):
    captured = {}

    class FakeCatalog:
        def ready_document_scopes(self, owner_id, document_ids=None, knowledge_base_ids=None):
            captured["scope"] = (owner_id, document_ids, knowledge_base_ids)
            return []

    class FakeStore:
        async def search(self, *_args, **_kwargs):
            return []

    async def no_expansion(*_args, **_kwargs):
        return []

    retriever = MultiStrategyRetriever(store=FakeStore(), catalog=FakeCatalog())
    monkeypatch.setattr(retriever, "_expand", no_expansion)
    monkeypatch.setattr(retriever, "_hyde", no_expansion)

    asyncio.run(retriever.retrieve("问题", OWNER, ["doc-1"], "vector", [str(KB_A)]))

    assert captured["scope"] == (OWNER, ["doc-1"], [str(KB_A)])


class FakeKnowledgeBaseCatalog:
    def __init__(self):
        self.created = []
        self.deleted = []

    def ensure_default(self, owner_id):
        return KB_A

    def list(self, owner_id):
        return [{"id": KB_A, "name": "产品资料", "description": "", "document_count": 2}]

    def create(self, owner_id, name, description=""):
        self.created.append((name, description))
        return {
            "id": KB_B,
            "name": name,
            "description": description,
            "document_count": 0,
        }

    def update(self, knowledge_base_id, owner_id, name=None, description=None):
        return {
            "id": UUID(str(knowledge_base_id)),
            "name": name or "产品资料",
            "description": description or "",
            "document_count": 0,
        }

    def delete(self, knowledge_base_id, owner_id):
        self.deleted.append(str(knowledge_base_id))
        return True

    def ensure_owned(self, owner_id, knowledge_base_ids):
        return [UUID(str(item)) for item in knowledge_base_ids]


class FakeDocumentCatalog:
    def upsert_user(self, user):
        pass


def test_knowledge_base_endpoints_create_list_and_delete(monkeypatch):
    catalog = FakeKnowledgeBaseCatalog()
    monkeypatch.setattr("app.main.knowledge_base_catalog", catalog)
    monkeypatch.setattr("app.main.document_catalog", FakeDocumentCatalog())
    app.dependency_overrides[require_user] = lambda: USER
    try:
        client = TestClient(app)
        listed = client.get("/rag/knowledge-bases")
        assert listed.status_code == 200
        assert listed.json()["knowledge_bases"][0]["name"] == "产品资料"

        created = client.post(
            "/rag/knowledge-bases",
            json={"name": "项目资料", "description": "平台接口"},
        )
        assert created.status_code == 201
        assert created.json()["name"] == "项目资料"
        assert catalog.created == [("项目资料", "平台接口")]

        deleted = client.delete(f"/rag/knowledge-bases/{KB_B}")
        assert deleted.status_code == 204
        assert catalog.deleted == [str(KB_B)]
    finally:
        app.dependency_overrides.pop(require_user, None)


class FakeChatCatalog:
    def __init__(self, knowledge_base_ids):
        self.knowledge_base_ids = knowledge_base_ids
        self.updated = None

    def get_conversation(self, conversation_id, owner_id):
        now = datetime.now(timezone.utc)
        return ConversationDetail(
            id=conversation_id,
            title="聊天",
            created_at=now,
            updated_at=now,
            selected_document_ids=[],
            knowledge_base_ids=self.knowledge_base_ids,
            messages=[],
        )

    def update_conversation(
        self,
        conversation_id,
        owner_id,
        title=None,
        document_ids=None,
        knowledge_base_ids=None,
    ):
        self.updated = knowledge_base_ids
        self.knowledge_base_ids = knowledge_base_ids or []
        return self.get_conversation(conversation_id, owner_id)

    def start_turn(self, conversation_id, owner_id, question):
        now = datetime.now(timezone.utc)
        conversation = ConversationSummary(
            id=conversation_id, title="聊天", created_at=now, updated_at=now
        )
        user_message = ChatMessage(
            id=uuid4(),
            conversation_id=conversation_id,
            role="user",
            content=question,
            status="completed",
            created_at=now,
        )
        assistant_message = ChatMessage(
            id=uuid4(),
            conversation_id=conversation_id,
            role="assistant",
            content="",
            status="pending",
            created_at=now,
        )
        return conversation, user_message, assistant_message

    def finish_turn(self, assistant_id, owner_id, content, citations, confidence="none", trace=None):
        return ChatMessage(
            id=assistant_id,
            conversation_id=uuid4(),
            role="assistant",
            content=content,
            status="completed",
            citations=citations,
            confidence=confidence,
            created_at=datetime.now(timezone.utc),
        )

    def fail_turn(self, assistant_id, owner_id, error):
        return ChatMessage(
            id=assistant_id,
            conversation_id=uuid4(),
            role="assistant",
            content="",
            status="failed",
            error=error,
            created_at=datetime.now(timezone.utc),
        )


def test_conversation_grants_are_persisted(monkeypatch):
    catalog = FakeChatCatalog([])
    monkeypatch.setattr("app.main.chat_catalog", catalog)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).patch(
            f"/rag/conversations/{uuid4()}",
            json={"knowledge_base_ids": [str(KB_A), str(KB_B)]},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert catalog.updated == [str(KB_A), str(KB_B)]
    assert response.json()["knowledge_base_ids"] == [str(KB_A), str(KB_B)]


def test_send_message_forwards_the_conversation_grant_to_retrieval(monkeypatch):
    catalog = FakeChatCatalog([str(KB_A)])
    captured = {}

    async def fake_run_query(*_args, **kwargs):
        captured.update(kwargs)
        return QueryResponse(status="refused", answer="没有证据", reason="insufficient_evidence")

    monkeypatch.setattr("app.main.chat_catalog", catalog)
    monkeypatch.setattr("app.main.run_query", fake_run_query)
    app.dependency_overrides[require_user] = lambda: USER
    try:
        response = TestClient(app).post(
            f"/rag/conversations/{uuid4()}/messages",
            json={"question": "问题"},
        )
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert captured["knowledge_base_ids"] == [str(KB_A)]
