import asyncio
from uuid import UUID

from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, require_user
from app.main import app
from app.workflow import ReportWorkflow

OWNER = UUID("11111111-1111-1111-1111-111111111111")


def write_report_call(kind: str, done: str) -> dict:
    return {
        "content": "",
        "tool_calls": [{
            "function": {
                "name": "write_report",
                "arguments": {"kind": kind, "date": "2026-11-20", "done": [done]},
            },
            "id": "call-1",
        }],
    }


class FakeClient:
    def __init__(self) -> None:
        self.finalize_calls = 0

    async def choose_chat_model(self):
        return "fake-model", None

    async def chat_tools(self, model, messages, tools):
        if len(tools) == 1 and tools[0]["function"]["name"] == "write_report":
            self.finalize_calls += 1
            return write_report_call("daily", "按反馈修订")
        return write_report_call("daily", "初稿")


def test_workflow_drafts_then_waits_for_feedback_and_resumes():
    client = FakeClient()
    workflow = ReportWorkflow(client=client)
    thread_id = ReportWorkflow.thread_id(OWNER, "conv-1")

    started = asyncio.run(workflow.start(OWNER, "daily", "2026-11-20", "整理今天的进展", thread_id))
    assert started["status"] == "awaiting_feedback"
    assert "- 初稿" in started["draft"]

    finished = asyncio.run(workflow.resume(thread_id, "把第一项改成按反馈修订"))
    assert finished["status"] == "completed"
    assert "- 按反馈修订" in finished["report"]
    assert client.finalize_calls == 1


def test_approval_skips_the_revision_model_call():
    client = FakeClient()
    workflow = ReportWorkflow(client=client)
    thread_id = ReportWorkflow.thread_id(OWNER, "conv-2")

    started = asyncio.run(workflow.start(OWNER, "daily", "2026-11-20", "整理今天的进展", thread_id))
    finished = asyncio.run(workflow.resume(thread_id, "确认"))

    assert finished["report"] == started["draft"]
    assert client.finalize_calls == 0


class FakeWorkflow:
    async def start(self, owner_id, kind, period, question, thread_id):
        return {"thread_id": thread_id, "status": "awaiting_feedback", "draft": "草案", "prompt": "确认？"}

    async def resume(self, thread_id, feedback):
        return {"thread_id": thread_id, "status": "completed", "report": "最终报告"}


def test_report_workflow_endpoints_are_owner_scoped(monkeypatch):
    monkeypatch.setattr("app.main.report_workflow", FakeWorkflow())
    monkeypatch.setattr("app.auth.require_user", lambda: AuthenticatedUser(id=OWNER))
    app.dependency_overrides[require_user] = lambda: AuthenticatedUser(id=OWNER)
    try:
        client = TestClient(app)
        started = client.post("/rag/workflows/report", json={
            "kind": "daily", "period": "2026-11-20", "question": "整理进展",
        })
        assert started.status_code == 200
        thread_id = started.json()["thread_id"]
        assert thread_id.startswith(f"{OWNER}:")

        resumed = client.post(f"/rag/workflows/{thread_id}/resume", json={"feedback": "确认"})
        assert resumed.status_code == 200
        assert resumed.json()["report"] == "最终报告"

        foreign = client.post("/rag/workflows/00000000-0000-0000-0000-000000000000:conv/resume", json={"feedback": "确认"})
        assert foreign.status_code == 404
    finally:
        app.dependency_overrides.pop(require_user, None)


def test_workflow_empty_draft_skips_review_and_resume_validates_thread():
    class NoToolClient:
        async def choose_chat_model(self):
            return "fake-model", None

        async def chat_tools(self, model, messages, tools):
            return {"content": "信息不足", "tool_calls": []}

    workflow = ReportWorkflow(client=NoToolClient())
    thread_id = ReportWorkflow.thread_id(OWNER, "conv-empty")
    started = asyncio.run(workflow.start(OWNER, "daily", "2026-11-20", "整理进展", thread_id))
    assert started["status"] == "needs_input"
    assert started["draft"] == ""

    try:
        asyncio.run(workflow.resume(thread_id, "确认"))
        raise AssertionError("resuming non-interrupted thread must raise ValueError")
    except ValueError:
        pass


def test_workflow_formats_citation_list_compactly_and_caps_length(monkeypatch):
    from app.models import Citation
    from app.settings import settings
    from app.workflow import _format_tool_outcome

    monkeypatch.setattr(settings, "agent_tool_result_chars", 220)
    citations = [
        Citation(
            document_id="doc-1",
            document_name="spec.pdf",
            version=1,
            page=3,
            excerpt="长文本" * 120,
            confidence=0.9,
        )
    ]
    formatted = _format_tool_outcome(citations)
    assert formatted.startswith("[1] spec.pdf · 第 3 页\n")
    assert '"document_id"' not in formatted
    assert len(formatted) <= 220
