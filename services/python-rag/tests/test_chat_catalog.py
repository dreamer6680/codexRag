from datetime import datetime, timezone
from uuid import UUID

from app.chat_catalog import ChatCatalog, default_title
from app.ollama import clean_generated_title


def test_default_title_normalizes_whitespace_and_limits_length():
    title = default_title("  这是一个   很长的聊天问题，需要生成稳定标题并避免把整段问题都放进侧栏  ")

    assert title == "这是一个 很长的聊天问题，需要生成稳定标题并避免把整段问题都放进侧栏"
    assert len(title) <= 36


def test_default_title_uses_new_chat_for_empty_text():
    assert default_title("   ") == "新聊天"


def test_clean_generated_title_strips_think_tags_prefixes_quotes_and_punctuation():
    assert (
        clean_generated_title("<think>先分析一下问题\n再提炼主题</think>\n\n标题：《发布材料清单》。\n第二行说明")
        == "发布材料清单"
    )
    assert clean_generated_title('<THINK>reasoning</THINK>  "Title: Release Checklist?!"') == "Release Checklist"
    assert clean_generated_title("“发布流程   与   检查项！”") == "发布流程 与 检查项"
    assert clean_generated_title("title: 「部署排障指南」；") == "部署排障指南"
    assert clean_generated_title("【版本回滚方案】:") == "版本回滚方案"
    assert clean_generated_title("`API 权限配置`...") == "API 权限配置"


def test_clean_generated_title_truncates_and_returns_none_for_blank():
    long_title = "这是一个超过二十四个字符的对话标题用于验证最大长度截断逻辑"
    cleaned = clean_generated_title(long_title, max_chars=24)
    assert cleaned == long_title[:24]
    assert len(cleaned) == 24

    assert clean_generated_title("") is None
    assert clean_generated_title("   \n\t  ") is None
    assert clean_generated_title("<think>只有思考没有正文</think>\n   ") is None
    assert clean_generated_title('标题：""。') is None


def test_chat_catalog_update_title_persists_and_returns_summary(monkeypatch):
    conversation_id = UUID("22222222-2222-2222-2222-222222222222")
    owner_id = UUID("11111111-1111-1111-1111-111111111111")
    now = datetime.now(timezone.utc)
    executed = {}

    class FakeCursor:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class FakeConn:
        def __init__(self, row):
            self._row = row

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, sql, params):
            executed["sql"] = sql
            executed["params"] = params
            return FakeCursor(self._row)

    catalog = ChatCatalog()
    monkeypatch.setattr(
        catalog,
        "_connect",
        lambda: FakeConn(
            {
                "id": conversation_id,
                "title": "发布材料清单",
                "created_at": now,
                "updated_at": now,
            }
        ),
    )

    updated = catalog.update_title(conversation_id, owner_id, "  发布材料清单  ")
    assert updated is not None
    assert updated.id == conversation_id
    assert updated.title == "发布材料清单"
    assert "UPDATE chat_conversations SET title = %s" in executed["sql"]
    assert executed["params"] == ("发布材料清单", conversation_id, owner_id)

    monkeypatch.setattr(catalog, "_connect", lambda: FakeConn(None))
    assert catalog.update_title(conversation_id, owner_id, "不存在的会话") is None
    assert catalog.update_title(conversation_id, owner_id, "   ") is None
