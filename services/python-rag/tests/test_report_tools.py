import asyncio

from app.reports import render_report
from app.settings import settings
from app.tools import build_tools, call_api, project_platform


def test_daily_report_uses_fixed_template():
    markdown = render_report("daily", {
        "date": "2026-11-20",
        "done": ["完成任务 A"],
        "planned": ["继续任务 B"],
    })

    assert markdown.startswith("# 日报 · 2026-11-20")
    assert "## 一、今日完成" in markdown
    assert "- 完成任务 A" in markdown
    assert "## 三、明日计划" in markdown
    assert "## 五、备注" in markdown
    assert "- 无" in markdown


def test_weekly_report_uses_fixed_template():
    markdown = render_report("weekly", {
        "week": "2026-W47",
        "done": ["发布 v1"],
        "highlights": "转化率提升 3%",
    })

    assert markdown.startswith("# 周报 · 2026-W47")
    assert "## 二、关键结果与数据" in markdown
    assert "转化率提升 3%" in markdown
    assert "## 五、需要的支持" in markdown


def test_call_api_refuses_unlisted_host(monkeypatch):
    monkeypatch.setattr(settings, "agent_api_allowlist", "example.com")

    result = asyncio.run(call_api(url="https://evil.example.org/steal"))

    assert "不在允许列表" in result


def test_call_api_disabled_without_allowlist(monkeypatch):
    monkeypatch.setattr(settings, "agent_api_allowlist", "")

    result = asyncio.run(call_api(url="https://example.com"))

    assert "未启用" in result


def test_call_api_rejects_embedded_credentials(monkeypatch):
    monkeypatch.setattr(settings, "agent_api_allowlist", "example.com")

    result = asyncio.run(call_api(url="https://user:pass@example.com"))

    assert "不允许在地址中携带" in result


def test_project_platform_disabled_by_default(monkeypatch):
    monkeypatch.setattr(settings, "agent_project_platform_url", "")

    result = asyncio.run(project_platform(path="/api/tasks"))

    assert "尚未配置" in result


def test_tool_registry_exposes_all_four_tools():
    tools = build_tools()

    assert {tool.name for tool in tools} >= {"call_api", "write_report", "project_platform"}
