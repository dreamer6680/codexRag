from types import SimpleNamespace
from fastapi.testclient import TestClient

from app.document_catalog import is_document_visible_to
from app.main import app
from app.auth import AuthenticatedUser, require_user
from app.models import DocumentRecord
from app.tenant_context import TenantContext
from app.vector_store import VectorStore
from uuid import UUID


USER = AuthenticatedUser(id=UUID("11111111-1111-1111-1111-111111111111"), email="reader@example.com")
CS_USER = AuthenticatedUser(id=UUID("33333333-3333-3333-3333-333333333333"), email="cs@example.com")
FINANCE_USER = AuthenticatedUser(id=UUID("22222222-2222-2222-2222-222222222222"), email="fin@example.com")
TENANT_A = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
DEPT_FINANCE = UUID("dddddddd-1111-1111-1111-111111111111")
DEPT_CS = UUID("dddddddd-2222-2222-2222-222222222222")


class FakeStorage:
    def __init__(self):
        self.objects = {}

    def put_bytes(self, key, data, content_type):
        self.objects[key] = (data, content_type)

    def get_bytes(self, key):
        return self.objects[key][0]

    def stream(self, key):
        return self.objects[key]


class FakeCatalog:
    def __init__(self):
        self.records = {}

    def upsert_user(self, user):
        assert user == USER

    def upsert(self, record, owner_id):
        assert owner_id == USER.id
        self.records[record.document_id] = record

    def list_documents(self, owner_id):
        return list(self.records.values())

    def get(self, document_id, owner_id):
        record = self.records.get(document_id)
        return record if record and owner_id == USER.id else None


def test_upload_persists_artifacts_and_detail(monkeypatch):
    storage = FakeStorage()
    catalog = FakeCatalog()

    async def fake_index(self, request):
        self.last_request = request
        return len(request.chunks)

    def fake_chunks_for_document(self, document_id, owner_id, version=None):
        assert owner_id == USER.id
        return [
            {
                "index": 0,
                "page": None,
                "section": "chars:0-11",
                "text": "# Hello RAG",
                "char_start": 0,
                "char_end": 11,
                "confidence": 1,
            }
        ]

    monkeypatch.setattr("app.main.object_storage", storage)
    monkeypatch.setattr("app.main.document_catalog", catalog)
    monkeypatch.setattr(VectorStore, "index", fake_index)
    monkeypatch.setattr(VectorStore, "chunks_for_document", fake_chunks_for_document)
    app.dependency_overrides[require_user] = lambda: USER

    client = TestClient(app)
    upload = client.post(
        "/rag/upload",
        files={"file": ("notes.md", b"# Hello RAG", "text/markdown")},
    )

    assert upload.status_code == 200
    document_id = upload.json()["document_id"]
    detail = client.get(f"/rag/documents/{document_id}")

    assert detail.status_code == 200
    payload = detail.json()
    assert payload["document_name"] == "notes.md"
    assert payload["markdown"] == "# Hello RAG"
    assert payload["chunks"][0]["text"] == "# Hello RAG"
    assert storage.objects[f"users/{USER.id}/documents/{document_id}/v1/parsed.md"][0] == b"# Hello RAG"
    app.dependency_overrides.pop(require_user, None)


def test_patch_document_updates_visibility_and_syncs_qdrant_payload(monkeypatch):
    storage = FakeStorage()
    synced = {}

    class VisibilityCatalog:
        def __init__(self):
            self.records: dict[str, DocumentRecord] = {}

        def upsert_user(self, _user):
            pass

        def upsert(self, record: DocumentRecord, _owner_id: UUID):
            self.records[record.document_id] = record

        def list_documents(self, owner_id: UUID, _kb_id=None, *, tenant_context=None):
            if tenant_context is None:
                return [r for r in self.records.values() if r.owner_id == owner_id]
            return [
                r
                for r in self.records.values()
                if is_document_visible_to(
                    r,
                    user_id=tenant_context.user_id,
                    tenant_id=tenant_context.tenant_id,
                    role=tenant_context.role,
                    department_ids=tenant_context.department_ids,
                )
            ]

        def get(self, document_id: str, owner_id: UUID, *, tenant_context=None):
            rec = self.records.get(document_id)
            if not rec:
                return None
            if tenant_context is None:
                return rec if rec.owner_id == owner_id else None
            return (
                rec
                if is_document_visible_to(
                    rec,
                    user_id=tenant_context.user_id,
                    tenant_id=tenant_context.tenant_id,
                    role=tenant_context.role,
                    department_ids=tenant_context.department_ids,
                )
                else None
            )

        def update_document_access(
            self,
            document_id: str,
            owner_id: UUID,
            *,
            visibility=None,
            allowed_department_ids=None,
            tenant_context=None,
        ):
            rec = self.records.get(document_id)
            if not rec:
                return None
            updated = rec.model_copy(
                update={
                    "visibility": visibility or rec.visibility,
                    "allowed_department_ids": (
                        list(allowed_department_ids)
                        if allowed_department_ids is not None
                        else ([] if visibility in ("private", "tenant") else rec.allowed_department_ids)
                    ),
                    "tenant_id": rec.tenant_id
                    or (str(tenant_context.tenant_id) if tenant_context is not None else None),
                }
            )
            self.records[document_id] = updated
            return updated

    catalog = VisibilityCatalog()
    indexed_requests = []

    async def fake_index(self, request):
        indexed_requests.append(request)
        return len(request.chunks)

    def fake_update_visibility_payload(
        self,
        document_id,
        owner_id,
        *,
        tenant_id,
        visibility,
        allowed_department_ids,
    ):
        synced["call"] = {
            "document_id": document_id,
            "owner_id": owner_id,
            "tenant_id": tenant_id,
            "visibility": visibility,
            "allowed_department_ids": allowed_department_ids,
        }
        return True

    def fake_chunks_for_document(self, _document_id, _owner_id, _version=None):
        return [
            {
                "index": 0,
                "page": None,
                "section": "s1",
                "text": "财务退款审批流程",
                "char_start": 0,
                "char_end": 8,
                "confidence": 1,
            }
        ]

    contexts = {
        USER.id: TenantContext(
            tenant_id=TENANT_A,
            tenant_slug="tenant-a",
            tenant_name="Tenant A",
            user_id=USER.id,
            email=USER.email,
            display_name="Admin",
            role="tenant_admin",
            department_ids=(),
        ),
        FINANCE_USER.id: TenantContext(
            tenant_id=TENANT_A,
            tenant_slug="tenant-a",
            tenant_name="Tenant A",
            user_id=FINANCE_USER.id,
            email=FINANCE_USER.email,
            display_name="Finance",
            role="member",
            department_ids=(DEPT_FINANCE,),
        ),
        CS_USER.id: TenantContext(
            tenant_id=TENANT_A,
            tenant_slug="tenant-a",
            tenant_name="Tenant A",
            user_id=CS_USER.id,
            email=CS_USER.email,
            display_name="CS",
            role="member",
            department_ids=(DEPT_CS,),
        ),
    }

    fake_runtime = SimpleNamespace(
        tenant_catalog=SimpleNamespace(
            resolve_context=lambda user, _tenant: contexts[user.id]
        )
    )

    monkeypatch.setattr("app.main.object_storage", storage)
    monkeypatch.setattr("app.main.document_catalog", catalog)
    monkeypatch.setattr("app.main.get_platform_runtime", lambda: fake_runtime)
    monkeypatch.setattr(VectorStore, "index", fake_index)
    monkeypatch.setattr(VectorStore, "update_document_visibility_payload", fake_update_visibility_payload)
    monkeypatch.setattr(VectorStore, "chunks_for_document", fake_chunks_for_document)

    current_user = {"user": USER}
    app.dependency_overrides[require_user] = lambda: current_user["user"]
    try:
        client = TestClient(app)

        # 1. Upload with visibility="department" and comma-separated allowed_department_ids
        up = client.post(
            "/rag/upload",
            headers={"X-Tenant-Id": str(TENANT_A)},
            files={"file": ("04_finance_refund_approval.md", b"# Finance Policy", "text/markdown")},
            data={
                "visibility": "department",
                "allowed_department_ids": f"{DEPT_FINANCE}, {DEPT_CS}",
            },
        )
        assert up.status_code == 200
        doc_id = up.json()["document_id"]
        assert indexed_requests[-1].tenant_id == str(TENANT_A)
        assert indexed_requests[-1].visibility == "department"
        assert indexed_requests[-1].allowed_department_ids == [str(DEPT_FINANCE), str(DEPT_CS)]

        # 2. PATCH visibility to department=[DEPT_FINANCE] -> updates record & syncs Qdrant payload
        patch_resp = client.patch(
            f"/rag/documents/{doc_id}",
            headers={"X-Tenant-Id": str(TENANT_A)},
            json={
                "visibility": "department",
                "allowed_department_ids": [str(DEPT_FINANCE)],
            },
        )
        assert patch_resp.status_code == 200
        patched = patch_resp.json()
        assert patched["visibility"] == "department"
        assert patched["allowed_department_ids"] == [str(DEPT_FINANCE)]
        assert patched["tenant_id"] == str(TENANT_A)
        assert synced["call"] == {
            "document_id": doc_id,
            "owner_id": USER.id,
            "tenant_id": str(TENANT_A),
            "visibility": "department",
            "allowed_department_ids": [str(DEPT_FINANCE)],
        }

        # 3. Finance member CAN list and view the document
        current_user["user"] = FINANCE_USER
        fin_list = client.get("/rag/documents", headers={"X-Tenant-Id": str(TENANT_A)})
        assert fin_list.status_code == 200
        assert [d["document_id"] for d in fin_list.json()["documents"]] == [doc_id]
        fin_detail = client.get(f"/rag/documents/{doc_id}", headers={"X-Tenant-Id": str(TENANT_A)})
        assert fin_detail.status_code == 200

        # 4. CS member CANNOT list or view the finance department document
        current_user["user"] = CS_USER
        cs_list = client.get("/rag/documents", headers={"X-Tenant-Id": str(TENANT_A)})
        assert cs_list.status_code == 200
        assert cs_list.json()["documents"] == []
        cs_detail = client.get(f"/rag/documents/{doc_id}", headers={"X-Tenant-Id": str(TENANT_A)})
        assert cs_detail.status_code == 404
    finally:
        app.dependency_overrides.pop(require_user, None)
