"""Human-in-the-loop report workflow.

A separate LangGraph graph (distinct from the RAG query graphs) that can gather
evidence through tools, draft a fixed-format report, pause for user feedback via
`interrupt`, and resume from the saved state.

Checkpointing uses in-process `MemorySaver`: suitable for a single local dev
process. Swap in a Postgres checkpointer before running multiple workers.
"""

import json
from typing import TypedDict
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .checkpointer import create_workflow_checkpointer
from .ollama import OllamaClient
from .settings import settings
from .tools import ToolRegistry

REPORT_SYSTEM = """你是日报/周报助理。先用工具核对资料，再调用 write_report 按固定模板生成报告。
不要凭空编造事实；信息不足时把未知项留空，并在报告中标明。"""

APPROVE = {"确认", "通过", "ok", "OK", "好的", "可以"}


def _parse_args(raw: object) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _format_tool_outcome(outcome: object) -> str:
    limit = max(200, settings.agent_tool_result_chars)
    if isinstance(outcome, str):
        text = outcome
    elif (
        isinstance(outcome, list)
        and outcome
        and all(hasattr(item, "document_name") and hasattr(item, "excerpt") for item in outcome)
    ):
        blocks: list[str] = []
        for index, item in enumerate(outcome, start=1):
            location = [str(item.document_name)]
            if getattr(item, "page", None) is not None:
                location.append(f"第 {item.page} 页")
            if getattr(item, "section", None):
                location.append(str(item.section))
            snippet = " ".join(str(item.excerpt).split())
            blocks.append(f"[{index}] {' · '.join(location)}\n{snippet}")
        text = "\n\n".join(blocks)
    else:
        text = json.dumps(outcome, ensure_ascii=False, default=str)
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


class WorkflowState(TypedDict, total=False):
    owner_id: str
    kind: str
    period: str
    question: str
    messages: list[dict]
    draft: str
    feedback: str
    report: str
    status: str


class ReportWorkflow:
    def __init__(
        self,
        client: OllamaClient | None = None,
        registry: ToolRegistry | None = None,
        checkpointer: BaseCheckpointSaver | None = None,
    ) -> None:
        self.client = client or OllamaClient()
        self.registry = registry or ToolRegistry()
        self.checkpointer = checkpointer or create_workflow_checkpointer()
        self.graph = self._build()

    def _build(self):
        async def draft(state: WorkflowState) -> dict:
            model, error = await self.client.choose_chat_model()
            if not model:
                return {
                    "draft": "",
                    "report": "",
                    "status": "unavailable",
                    "messages": [],
                }
            tools = self.registry.build(UUID(state["owner_id"]))
            by_name = {tool.name: tool for tool in tools}
            specs = ToolRegistry.specs(tools)
            messages: list[dict] = [
                {"role": "system", "content": REPORT_SYSTEM},
                {"role": "user", "content": (
                    f"报告类型：{state['kind']}\n时间范围：{state['period']}\n"
                    f"需求：{state['question']}\n\n请先用工具核对信息，然后调用 write_report。"
                )},
            ]
            saved = ""
            used = 0
            while used < settings.agent_max_tool_calls:
                turn = await self.client.chat_tools(model, messages, specs)
                content = (turn.get("content") or "").strip()
                calls = (turn.get("tool_calls") or [])[: max(0, settings.agent_max_tool_calls - used)]
                if not calls:
                    break
                used += len(calls)
                tool_messages: list[dict] = []
                for call in calls:
                    name = call.get("function", {}).get("name", "")
                    tool = by_name.get(name)
                    args = _parse_args(call.get("function", {}).get("arguments"))
                    if tool is None:
                        result = f"未知工具：{name}"
                    else:
                        outcome = await tool.ainvoke(args)
                        result = _format_tool_outcome(outcome)
                        if name == "write_report":
                            saved = outcome if isinstance(outcome, str) else result
                    tool_messages.append({
                        "role": "tool",
                        "tool_name": name,
                        "tool_call_id": call.get("id") or f"call_{used}_{len(tool_messages)}",
                        "content": result,
                    })
                messages.append({
                    "role": "assistant",
                    "content": content,
                    "tool_calls": [
                        {
                            "function": {"name": c.get("function", {}).get("name", ""), "arguments": _parse_args(c.get("function", {}).get("arguments"))},
                            "id": c.get("id") or f"call_{used}_{index}",
                        }
                        for index, c in enumerate(calls)
                    ],
                })
                messages.extend(tool_messages)
                if saved:
                    break
            if not saved:
                return {
                    "draft": "",
                    "report": "",
                    "status": "unavailable" if error else "needs_input",
                    "messages": messages,
                }
            return {"draft": saved, "messages": messages, "status": "awaiting_feedback"}

        async def review(state: WorkflowState) -> dict:
            feedback = interrupt({
                "type": "report_review",
                "draft": state["draft"],
                "prompt": "请确认报告，或给出需要修改的内容。输入“确认”表示通过。",
            })
            return {"feedback": str(feedback or "").strip()}

        async def finalize(state: WorkflowState) -> dict:
            draft = state["draft"]
            feedback = state.get("feedback", "")
            if not feedback or feedback in APPROVE:
                return {"report": draft, "status": "completed"}
            model, error = await self.client.choose_chat_model()
            if not model:
                return {"report": draft, "status": "unavailable"}
            tool = next(t for t in self.registry.build(UUID(state["owner_id"])) if t.name == "write_report")
            messages = list(state.get("messages", [])) + [{
                "role": "user",
                "content": f"请根据反馈修改报告，并重新调用 write_report。\n反馈：{feedback}",
            }]
            turn = await self.client.chat_tools(model, messages, ToolRegistry.specs([tool]))
            for call in turn.get("tool_calls") or []:
                if call.get("function", {}).get("name") == "write_report":
                    outcome = await tool.ainvoke(_parse_args(call.get("function", {}).get("arguments")))
                    return {"report": str(outcome), "status": "completed"}
            return {"report": draft, "status": "needs_input"}

        def route_after_draft(state: WorkflowState) -> str:
            if state.get("status") in ("unavailable", "needs_input") or not state.get("draft"):
                return END
            return "review"

        graph = StateGraph(WorkflowState)
        graph.add_node("draft_report", draft)
        graph.add_node("review", review)
        graph.add_node("finalize", finalize)
        graph.add_edge(START, "draft_report")
        graph.add_conditional_edges("draft_report", route_after_draft, {"review": "review", END: END})
        graph.add_edge("review", "finalize")
        graph.add_edge("finalize", END)
        return graph.compile(checkpointer=self.checkpointer)

    @staticmethod
    def thread_id(owner_id: UUID, conversation_id: str) -> str:
        return f"{owner_id}:{conversation_id}"

    async def start(
        self,
        owner_id: UUID,
        kind: str,
        period: str,
        question: str,
        thread_id: str,
    ) -> dict:
        config = {"configurable": {"thread_id": thread_id}}
        await self.graph.ainvoke({
            "owner_id": str(owner_id),
            "kind": kind,
            "period": period,
            "question": question,
            "messages": [],
            "draft": "",
            "feedback": "",
            "report": "",
            "status": "",
        }, config)
        snapshot = await self.graph.aget_state(config)
        blocks = [task.interrupts[0].value for task in snapshot.tasks if getattr(task, "interrupts", None)] if snapshot else []
        if blocks:
            return {
                "thread_id": thread_id,
                "status": "awaiting_feedback",
                "draft": blocks[0].get("draft", ""),
                "prompt": blocks[0].get("prompt", ""),
            }
        state_values = getattr(snapshot, "values", None) or {}
        return {
            "thread_id": thread_id,
            "status": state_values.get("status") or "completed",
            "draft": state_values.get("draft") or "",
        }

    async def resume(self, thread_id: str, feedback: str) -> dict:
        config = {"configurable": {"thread_id": thread_id}}
        snapshot = await self.graph.aget_state(config)
        has_interrupt = bool(
            snapshot
            and any(getattr(task, "interrupts", None) for task in (getattr(snapshot, "tasks", None) or []))
        )
        if not has_interrupt:
            raise ValueError(f"工作流不存在或当前未处于等待反馈状态：{thread_id}")
        result = await self.graph.ainvoke(Command(resume=feedback), config)
        return {
            "thread_id": thread_id,
            "status": result.get("status", "completed"),
            "report": result.get("report", ""),
        }
