from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from app.evaluation.dataset import EvaluationCatalog

DIAGNOSIS_PRIORITY = [
    "permission",
    "routing",
    "tool_error",
    "retrieval",
    "content",
    "out_of_scope",
]

_SUGGESTED_ACTIONS = {
    "permission": "核查用户部门/角色权限配置或确认文档可见性边界（禁止放宽跨租户隔离）",
    "routing": "调整意图路由规则或补充路由示例，确保问题命中正确工具/知识库",
    "tool_error": "检查下游业务数据查询或外部连接器超时与参数校验逻辑",
    "retrieval": "优化切分粒度、补充同义词/关键词索引或开启Agentic多步检索改写",
    "content": "在对应知识库补充缺失的SOP条款或最新业务规则文档",
    "out_of_scope": "确认属于业务范围外问题，保持拒答并在评测集中标记为无法回答",
    "answerable": "当前检索与工具已可覆盖该问题，无需额外修复",
}


def diagnose_turn(
    question: str,
    *,
    actor_scope_top_score: float,
    full_tenant_top_score: float,
    min_score: float = 0.65,
    near_miss_ratio: float = 0.75,
    out_of_scope_score: float = 0.25,
    expected_route: str | None = None,
    actual_route: str | None = None,
    had_tool_error: bool = False,
) -> dict[str, Any]:
    """Offline, zero-LLM refusal/failure classifier following priority order."""
    category = "answerable"
    reason = "Actor-scoped retrieval and execution meet threshold."

    # 1. Permission gap: actor cannot see it, but full tenant corpus has a strong hit
    if actor_scope_top_score < min_score and full_tenant_top_score >= min_score:
        category = "permission"
        reason = (
            f"actor_scope_top_score={actor_scope_top_score:.2f} < {min_score:.2f} "
            f"while full_tenant_top_score={full_tenant_top_score:.2f} >= {min_score:.2f}"
        )
    # 2. Routing mismatch
    elif expected_route and actual_route and expected_route != actual_route:
        category = "routing"
        reason = f"Expected route '{expected_route}' but routed to '{actual_route}'."
    # 3. Tool / connector execution error
    elif had_tool_error:
        category = "tool_error"
        reason = "Underlying business data tool or connector returned an error/timeout."
    # 4. Retrieval near-miss: score is below min_score but above near-miss floor
    elif actor_scope_top_score < min_score and actor_scope_top_score >= (min_score * near_miss_ratio):
        category = "retrieval"
        reason = (
            f"Near-miss score {actor_scope_top_score:.2f} in "
            f"[{min_score * near_miss_ratio:.2f}, {min_score:.2f})."
        )
    # 5. Content gap: clearly in-domain (> out_of_scope_score) but no strong doc match
    elif actor_scope_top_score < (min_score * near_miss_ratio) and actor_scope_top_score >= out_of_scope_score:
        category = "content"
        reason = (
            f"Score {actor_scope_top_score:.2f} indicates in-domain topic with missing corpus content."
        )
    # 6. Out of scope
    elif actor_scope_top_score < out_of_scope_score:
        category = "out_of_scope"
        reason = f"Score {actor_scope_top_score:.2f} < out_of_scope_score {out_of_scope_score:.2f}."

    return {
        "question": question,
        "category": category,
        "reason": reason,
        "suggested_action": _SUGGESTED_ACTIONS[category],
        "scores": {
            "actor_scope_top_score": actor_scope_top_score,
            "full_tenant_top_score": full_tenant_top_score,
            "min_score": min_score,
        },
    }


class InspectionService:
    """Clusters failed/refused/thumbs-down turns per tenant and converts gaps to eval drafts."""

    def __init__(self, eval_catalog: EvaluationCatalog | None = None) -> None:
        self.eval_catalog = eval_catalog or EvaluationCatalog()
        self._gaps: dict[str, dict[str, Any]] = {}

    def record_turn(
        self,
        *,
        tenant_id: str,
        question: str,
        actor_scope_top_score: float,
        full_tenant_top_score: float,
        min_score: float = 0.65,
        near_miss_ratio: float = 0.75,
        out_of_scope_score: float = 0.25,
        expected_route: str | None = None,
        actual_route: str | None = None,
        had_tool_error: bool = False,
        feedback: str = "refused",
    ) -> dict[str, Any]:
        diag = diagnose_turn(
            question,
            actor_scope_top_score=actor_scope_top_score,
            full_tenant_top_score=full_tenant_top_score,
            min_score=min_score,
            near_miss_ratio=near_miss_ratio,
            out_of_scope_score=out_of_scope_score,
            expected_route=expected_route,
            actual_route=actual_route,
            had_tool_error=had_tool_error,
        )
        gap_id = f"gap_{uuid.uuid4().hex[:10]}"
        record = {
            "id": gap_id,
            "tenant_id": tenant_id,
            "feedback": feedback,
            "created_at": datetime.now(timezone.utc).isoformat(),
            **diag,
        }
        self._gaps[gap_id] = record
        return record

    def list_gaps(
        self,
        tenant_id: str,
        *,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        gaps = [g for g in self._gaps.values() if g["tenant_id"] == tenant_id]
        if category is not None:
            gaps = [g for g in gaps if g["category"] == category]
        return gaps

    def summary(self, tenant_id: str) -> dict[str, int]:
        counts = {cat: 0 for cat in [*DIAGNOSIS_PRIORITY, "answerable"]}
        for g in self.list_gaps(tenant_id):
            counts[g["category"]] = counts.get(g["category"], 0) + 1
        return counts

    def convert_gap_to_eval_item(
        self,
        gap_id: str,
        *,
        dataset_id: str = "ds_inspection_candidates",
    ) -> dict[str, Any]:
        if gap_id not in self._gaps:
            raise KeyError(f"Unknown gap_id: {gap_id}")
        gap = self._gaps[gap_id]
        if dataset_id not in {d["id"] for d in self.eval_catalog.list_datasets()}:
            self.eval_catalog.create_dataset(
                "Inspection Candidate Gaps",
                tenant_id=gap["tenant_id"],
                track="tuning",
                dataset_id=dataset_id,
            )
        is_oos = gap["category"] == "out_of_scope"
        candidate = self.eval_catalog.add_item(
            dataset_id,
            {
                "id": f"eval_from_{gap_id}",
                "track": "tuning",
                "split": "dev",
                "type": "无法回答" if is_oos else "事实",
                "tenant_id": gap["tenant_id"],
                "question": gap["question"],
                "reference_answer": "",
                "answerable": not is_oos,
                "evidence": [],
                "source_gap_id": gap_id,
                "diagnosis_category": gap["category"],
                "reviewed": False,
                "origin": "inspection",
            },
        )
        return candidate
