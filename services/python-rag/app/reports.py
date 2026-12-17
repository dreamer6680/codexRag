"""Fixed daily/weekly report templates.

The model fills structured fields; this module guarantees the final Markdown
always follows the same layout, so reports stay comparable across weeks.
"""

from enum import Enum

from pydantic import BaseModel, Field


class ReportKind(str, Enum):
    daily = "daily"
    weekly = "weekly"


class DailyReport(BaseModel):
    date: str = Field(description="日期，例如 2026-11-20")
    done: list[str] = Field(default_factory=list, description="今日完成的事项")
    progress: str = Field(default="", description="进展、指标或数据")
    planned: list[str] = Field(default_factory=list, description="明日计划")
    blockers: list[str] = Field(default_factory=list, description="风险与阻塞")
    notes: str = Field(default="", description="其他备注")


class WeeklyReport(BaseModel):
    week: str = Field(description="周次或日期范围，例如 2026-W47")
    done: list[str] = Field(default_factory=list, description="本周完成的事项")
    highlights: str = Field(default="", description="关键结果与数据")
    next_week: list[str] = Field(default_factory=list, description="下周计划")
    blockers: list[str] = Field(default_factory=list, description="风险与阻塞")
    support: str = Field(default="", description="需要的支持")


DAILY_TEMPLATE = """# 日报 · {date}

## 一、今日完成
{done}

## 二、进展与数据
{progress}

## 三、明日计划
{planned}

## 四、风险与阻塞
{blockers}

## 五、备注
{notes}
"""

WEEKLY_TEMPLATE = """# 周报 · {week}

## 一、本周完成
{done}

## 二、关键结果与数据
{highlights}

## 三、下周计划
{next_week}

## 四、风险与阻塞
{blockers}

## 五、需要的支持
{support}
"""


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items) if items else "- 无"


def render_report(kind: str, payload: dict) -> str:
    """Validate structured fields and render the fixed Markdown template."""
    if kind == ReportKind.daily.value:
        report = DailyReport.model_validate(payload)
        return DAILY_TEMPLATE.format(
            date=report.date,
            done=_bullets(report.done),
            progress=report.progress or "无",
            planned=_bullets(report.planned),
            blockers=_bullets(report.blockers),
            notes=report.notes or "无",
        ).strip() + "\n"
    if kind == ReportKind.weekly.value:
        report = WeeklyReport.model_validate(payload)
        return WEEKLY_TEMPLATE.format(
            week=report.week,
            done=_bullets(report.done),
            highlights=report.highlights or "无",
            next_week=_bullets(report.next_week),
            blockers=_bullets(report.blockers),
            support=report.support or "无",
        ).strip() + "\n"
    raise ValueError(f"unsupported report kind: {kind}")
