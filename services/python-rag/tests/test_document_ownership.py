import asyncio
from types import SimpleNamespace
from uuid import UUID

from app.document_catalog import DocumentCatalog, is_document_visible_to
from app.models import ChunkInput, DocumentRecord, IndexRequest
from app.reranker import HybridReranker
from app.retrieval import MultiStrategyRetriever
from app.tenant_context import TenantContext
from app.vector_store import VectorStore


OWNER = UUID("11111111-1111-1111-1111-111111111111")
FINANCE_USER = UUID("22222222-2222-2222-2222-222222222222")
CS_USER = UUID("33333333-3333-3333-3333-333333333333")
ADMIN_USER = UUID("44444444-4444-4444-4444-444444444444")
OTHER_TENANT_USER = UUID("55555555-5555-5555-5555-555555555555")

TENANT_A = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
TENANT_B = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
DEPT_FINANCE = UUID("dddddddd-1111-1111-1111-111111111111")
DEPT_CS = UUID("dddddddd-2222-2222-2222-222222222222")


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


def test_list_documents_always_filters_by_owner(monkeypatch):
    connection = FakeConnection()
    catalog = DocumentCatalog()
    monkeypatch.setattr(catalog, "ensure_schema", lambda: None)
    monkeypatch.setattr(catalog, "_connect", lambda: connection)

    assert catalog.list_documents(OWNER) == []

    sql, params = connection.calls[-1]
    assert "WHERE d.owner_id = %s" in sql
    assert params == (OWNER,)


def test_get_document_requires_matching_owner(monkeypatch):
    connection = FakeConnection()
    catalog = DocumentCatalog()
    monkeypatch.setattr(catalog, "ensure_schema", lambda: None)
    monkeypatch.setattr(catalog, "_connect", lambda: connection)

    assert catalog.get("doc-1", OWNER) is None

    sql, params = connection.calls[-1]
    assert "d.document_id = %s AND d.owner_id = %s" in sql
    assert params == ("doc-1", OWNER)


def _finance_doc_row() -> dict:
    return {
        "owner_id": OWNER,
        "document_id": "doc-finance",
        "document_name": "04_finance_refund_approval.md",
        "version": 1,
        "content_type": "text/markdown",
        "parser": "plain-text",
        "status": "ready",
        "knowledge_base_id": None,
        "knowledge_base_name": None,
        "tenant_id": str(TENANT_A),
        "visibility": "department",
        "allowed_department_ids": [DEPT_FINANCE],
        "page_count": None,
        "pdf_type": None,
        "chunk_count": 2,
        "original_object_key": "k/orig",
        "markdown_object_key": "k/md",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }


def _ctx(user_id: UUID, tenant_id: UUID, role: str, dept_ids: tuple[UUID, ...] = ()) -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        tenant_slug="tenant-a" if tenant_id == TENANT_A else "tenant-b",
        tenant_name="Tenant A" if tenant_id == TENANT_A else "Tenant B",
        user_id=user_id,
        email="user@example.com",
        display_name="User",
        role=role,
        department_ids=dept_ids,
    )


def test_is_document_visible_to_enforces_department_and_tenant_boundaries():
    finance_doc = DocumentRecord(**_finance_doc_row())

    assert is_document_visible_to(
        finance_doc,
        user_id=FINANCE_USER,
        tenant_id=TENANT_A,
        role="member",
        department_ids={DEPT_FINANCE},
    )
    assert is_document_visible_to(
        finance_doc,
        user_id=ADMIN_USER,
        tenant_id=TENANT_A,
        role="tenant_admin",
        department_ids=set(),
    )
    assert is_document_visible_to(
        finance_doc,
        user_id=OWNER,
        tenant_id=TENANT_A,
        role="member",
        department_ids=set(),
    )
    assert not is_document_visible_to(
        finance_doc,
        user_id=CS_USER,
        tenant_id=TENANT_A,
        role="member",
        department_ids={DEPT_CS},
    )
    assert not is_document_visible_to(
        finance_doc,
        user_id=OTHER_TENANT_USER,
        tenant_id=TENANT_B,
        role="tenant_admin",
        department_ids={DEPT_FINANCE},
    )


def test_catalog_and_retrieval_deny_department_doc_to_other_department_and_cross_tenant(monkeypatch):
    row = _finance_doc_row()
    catalog = DocumentCatalog()
    monkeypatch.setattr(catalog, "ensure_schema", lambda: None)
    monkeypatch.setattr(catalog, "_connect", lambda: FakeConnection([row]))

    finance_ctx = _ctx(FINANCE_USER, TENANT_A, "member", (DEPT_FINANCE,))
    admin_ctx = _ctx(ADMIN_USER, TENANT_A, "tenant_admin")
    cs_ctx = _ctx(CS_USER, TENANT_A, "member", (DEPT_CS,))
    cross_tenant_ctx = _ctx(OTHER_TENANT_USER, TENANT_B, "tenant_admin", (DEPT_FINANCE,))

    assert [d.document_id for d in catalog.list_documents(FINANCE_USER, tenant_context=finance_ctx)] == ["doc-finance"]
    assert [d.document_id for d in catalog.list_documents(ADMIN_USER, tenant_context=admin_ctx)] == ["doc-finance"]
    assert catalog.list_documents(CS_USER, tenant_context=cs_ctx) == []
    assert catalog.list_documents(OTHER_TENANT_USER, tenant_context=cross_tenant_ctx) == []

    assert catalog.get_document("doc-finance", FINANCE_USER, tenant_context=finance_ctx) is not None
    assert catalog.get_document("doc-finance", CS_USER, tenant_context=cs_ctx) is None
    assert catalog.ready_document_scopes(FINANCE_USER, tenant_context=finance_ctx) == [("doc-finance", 1)]
    assert catalog.ready_document_scopes(CS_USER, tenant_context=cs_ctx) == []

    # Verify MultiStrategyRetriever + VectorStore also enforce visibility end-to-end
    finance_point = SimpleNamespace(
        score=0.92,
        payload={
            "owner_id": str(OWNER),
            "tenant_id": str(TENANT_A),
            "visibility": "department",
            "allowed_department_ids": [str(DEPT_FINANCE)],
            "document_id": "doc-finance",
            "document_name": "04_finance_refund_approval.md",
            "version": 1,
            "page": 1,
            "section": "退款审批",
            "text": "大额退款超过 5000 元需财务总监审批。",
            "confidence": 1.0,
        },
    )

    class FakeEmbedding:
        async def embed(self, _texts):
            return [[0.1, 0.2]]

    class FakeQdrant:
        def query_points(self, _collection, **_kwargs):
            return SimpleNamespace(points=[finance_point])

        def scroll(self, _collection, **_kwargs):
            return [finance_point], None

    store = VectorStore(embedding=FakeEmbedding())
    store.client = FakeQdrant()
    retriever = MultiStrategyRetriever(
        store=store,
        catalog=catalog,
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )

    cs_hits = asyncio.run(retriever.retrieve("退款审批", CS_USER, strategy="hybrid", tenant_context=cs_ctx))
    assert cs_hits == []

    finance_hits = asyncio.run(
        retriever.retrieve("退款审批", FINANCE_USER, strategy="hybrid", tenant_context=finance_ctx)
    )
    assert [hit.document_id for hit in finance_hits] == ["doc-finance"]

    # Direct VectorStore defense-in-depth without document_scope also filters out CS member
    assert asyncio.run(store.search("退款审批", CS_USER, tenant_context=cs_ctx)) == []
    assert asyncio.run(store.keyword_search("退款审批", CS_USER, tenant_context=cs_ctx)) == []


def test_vector_store_indexes_and_updates_visibility_payload():
    captured = {}

    class FakeEmbedding:
        async def embed(self, texts):
            return [[0.1, 0.2] for _ in texts]

    class FakeQdrant:
        def collection_exists(self, _collection):
            return True

        def upsert(self, collection, points, wait=True):
            captured["upsert"] = (collection, points, wait)

        def set_payload(self, collection_name, payload, points, wait=True):
            captured["set_payload"] = (collection_name, payload, points, wait)

    store = VectorStore(embedding=FakeEmbedding())
    store.client = FakeQdrant()

    req = IndexRequest(
        owner_id=OWNER,
        document_id="doc-finance",
        document_name="04_finance_refund_approval.md",
        version=1,
        tenant_id=str(TENANT_A),
        visibility="department",
        allowed_department_ids=[str(DEPT_FINANCE)],
        chunks=[ChunkInput(text="财务审批规则")],
    )
    count = asyncio.run(store.index(req))
    assert count == 1
    indexed_payload = captured["upsert"][1][0].payload
    assert indexed_payload["tenant_id"] == str(TENANT_A)
    assert indexed_payload["visibility"] == "department"
    assert indexed_payload["allowed_department_ids"] == [str(DEPT_FINANCE)]

    ok = store.update_document_visibility_payload(
        "doc-finance",
        OWNER,
        tenant_id=str(TENANT_A),
        visibility="tenant",
        allowed_department_ids=[],
    )
    assert ok is True
    _, updated_payload, filter_obj, _ = captured["set_payload"]
    assert updated_payload == {
        "visibility": "tenant",
        "allowed_department_ids": [],
        "tenant_id": str(TENANT_A),
    }
    assert any(cond.key == "document_id" and cond.match.value == "doc-finance" for cond in filter_obj.must)


def test_catalog_upsert_and_update_document_access_cast_department_uuids(monkeypatch):
    row = _finance_doc_row()
    connection = FakeConnection([row])
    catalog = DocumentCatalog()
    monkeypatch.setattr(catalog, "ensure_schema", lambda: None)
    monkeypatch.setattr(catalog, "_connect", lambda: connection)

    record = DocumentRecord(**row)
    assert record.allowed_department_ids == [str(DEPT_FINANCE)]

    catalog.upsert(record, OWNER)
    upsert_sql, upsert_params = connection.calls[-1]
    assert "tenant_id, visibility, allowed_department_ids" in upsert_sql
    assert upsert_params["tenant_id"] == TENANT_A
    assert upsert_params["visibility"] == "department"
    assert upsert_params["allowed_department_ids"] == [DEPT_FINANCE]

    admin_ctx = _ctx(ADMIN_USER, TENANT_A, "tenant_admin")
    updated = catalog.update_document_access(
        "doc-finance",
        ADMIN_USER,
        visibility="department",
        allowed_department_ids=[str(DEPT_FINANCE), str(DEPT_CS)],
        tenant_context=admin_ctx,
    )
    assert updated is not None
    # Calls: UPDATE ... RETURNING, then self.get(...)
    update_sql, update_params = connection.calls[-2]
    assert "UPDATE rag_documents SET visibility = %s, allowed_department_ids = %s" in update_sql
    assert update_params[0] == "department"
    assert update_params[1] == [DEPT_FINANCE, DEPT_CS]
