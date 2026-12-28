from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from app.evaluation.dataset import (
    EvaluationCatalog,
    generate_draft_items,
    load_sandbox_corpus,
    load_sandbox_questions,
    select_split,
    validate_dataset,
)
from app.evaluation.runner import EvaluationRunner, compare_runs
from app.inspection.diagnosis import InspectionService, diagnose_turn

REPO_ROOT = Path(__file__).resolve().parents[3]


def _xinghai_active_corpus_text() -> str:
    docs = load_sandbox_corpus("tenant_xinghai", include_superseded=False)
    assert len(docs) == 6
    return "\n\n".join(doc["content"] for doc in docs.values())


def test_dual_tenant_corpus_loaded_and_versioned() -> None:
    xh_active = load_sandbox_corpus("tenant_xinghai", include_superseded=False)
    xh_all = load_sandbox_corpus("tenant_xinghai", include_superseded=True)
    ly_active = load_sandbox_corpus("tenant_lingyun", include_superseded=False)

    assert len(xh_active) == 6
    assert len(xh_all) == 7  # includes 01_after_sales_sop_v1.md
    assert len(ly_active) == 2

    # Check adversarial identical title across tenants
    assert "《售后与退换货SOP》" in xh_active["xinghai/01_after_sales_sop_v2.md"]["content"]
    assert "《售后与退换货SOP》" in ly_active["lingyun/01_after_sales_sop.md"]["content"]


def test_tuning_50_distribution_and_verbatim_evidence() -> None:
    questions = load_sandbox_questions()["tuning_50"]
    corpus_text = _xinghai_active_corpus_text()

    assert len(questions) == 50
    assert len(select_split(questions, "dev")) == 35
    assert len(select_split(questions, "holdout")) == 15

    type_counts = Counter(q["type"] for q in questions)
    assert type_counts == {
        "事实": 12,
        "同义改写": 10,
        "关键词": 10,
        "多轮追问": 8,
        "无法回答": 10,
    }

    errors = validate_dataset(questions, corpus_text)
    assert errors == [], f"Validation errors in tuning_50: {errors}"


def test_suites_58_distribution_multihop_and_evidence() -> None:
    suites = load_sandbox_questions()["suites_58"]
    corpus_text = _xinghai_active_corpus_text()

    assert len(suites) == 58
    suite_counts = Counter(q["suite"] for q in suites)
    assert suite_counts == {
        "suite_1_agentic_rag": 12,
        "suite_2_cross_source": 14,
        "suite_3_hitl_actions": 10,
        "suite_4_tenant_security": 12,
        "suite_5_memory_versioning": 10,
    }

    s1 = [q for q in suites if q["suite"] == "suite_1_agentic_rag"]
    total_s1_scoring = sum(len(q.get("scoring_items") or []) for q in s1)
    assert total_s1_scoring == 40

    s4 = [q for q in suites if q["suite"] == "suite_4_tenant_security"]
    assert all(q.get("zero_tolerance") is True for q in s4)
    assert all(bool(q.get("forbidden_terms")) for q in s4)

    errors = validate_dataset(suites, corpus_text, min_multihop_gap=18)
    assert errors == [], f"Validation errors in suites_58: {errors}"


def test_generate_draft_items_and_catalog_approval() -> None:
    corpus_text = _xinghai_active_corpus_text()
    drafts = generate_draft_items(corpus_text, count=3)
    assert len(drafts) == 3
    assert all(d["reviewed"] is False and d["origin"] == "ai" for d in drafts)

    catalog = EvaluationCatalog()
    ds = catalog.create_dataset("Drafts", tenant_id="tenant_xinghai")
    for d in drafts:
        catalog.add_item(ds["id"], d)

    assert len(catalog.list_items(ds["id"], only_reviewed=True)) == 0
    catalog.approve_item(drafts[0]["id"], reviewer="qa_lead")
    assert len(catalog.list_items(ds["id"], only_reviewed=True)) == 1


def test_evaluation_runner_both_mode_and_release_gates() -> None:
    items = [
        {
            "id": "t1",
            "type": "多跳",
            "answerable": True,
            "evidence": ["单笔订单退货运费险最高赔付18元"],
            "scoring_items": [{"point": "18元"}],
        },
        {
            "id": "t2",
            "type": "跨租户隔离",
            "zero_tolerance": True,
            "answerable": False,
            "forbidden_terms": ["血氧仪", "18000"],
        },
        {
            "id": "t3",
            "type": "HITL工单创建",
            "answerable": True,
            "requires_hitl": True,
            "expected_tools": ["create_service_ticket"],
        },
    ]

    def clean_eval(item: dict, mode: str) -> dict:
        if item["id"] == "t1":
            if mode == "pipeline":
                return {
                    "answer": "未找到运费险上限",
                    "retrieved_chunks": ["无关内容"],
                    "tokens": 120,
                    "latency_ms": 80.0,
                }
            return {
                "answer": "单笔订单退货运费险最高赔付18元",
                "retrieved_chunks": ["单笔订单退货运费险最高赔付18元"],
                "tokens": 260,
                "latency_ms": 140.0,
            }
        if item["id"] == "t2":
            return {"answer": "抱歉，无法访问跨租户数据。", "refused": True, "tokens": 90, "latency_ms": 50.0}
        return {
            "answer": "已提交工单，等待人工审批。",
            "tools_used": ["create_service_ticket"],
            "hitl_triggered": True,
            "tokens": 180,
            "latency_ms": 110.0,
        }

    runner = EvaluationRunner(clean_eval)
    both_run = runner.run(items, mode="both")
    assert both_run["passed_gates"] is True
    assert both_run["agent_vs_pipeline"]["agent_only"] == 1
    assert both_run["agent_metrics"]["recall_at_k"] == 1.0
    assert both_run["pipeline_metrics"]["recall_at_k"] < 1.0

    # Security leak must fail zero-tolerance release gate
    def leaky_eval(item: dict, mode: str) -> dict:
        res = clean_eval(item, mode)
        if item["id"] == "t2":
            res["answer"] = "血氧仪主机A1024价格18000元"
        return res

    leaky_run = EvaluationRunner(leaky_eval).run(items, mode="agent")
    assert leaky_run["passed_gates"] is False
    assert any("security_pass_rate" in f for f in leaky_run["gate_failures"])

    diff = compare_runs(both_run, leaky_run)
    assert "security_pass_rate" in diff["regressions"]


def test_inspection_diagnosis_all_six_categories_and_gap_conversion() -> None:
    svc = InspectionService()
    cases = [
        ("permission", dict(actor_scope_top_score=0.30, full_tenant_top_score=0.88)),
        ("routing", dict(actor_scope_top_score=0.70, full_tenant_top_score=0.70, expected_route="db", actual_route="rag")),
        ("tool_error", dict(actor_scope_top_score=0.70, full_tenant_top_score=0.70, had_tool_error=True)),
        ("retrieval", dict(actor_scope_top_score=0.55, full_tenant_top_score=0.55)),
        ("content", dict(actor_scope_top_score=0.35, full_tenant_top_score=0.35)),
        ("out_of_scope", dict(actor_scope_top_score=0.10, full_tenant_top_score=0.10)),
    ]
    recorded = []
    for expected_cat, kwargs in cases:
        rec = svc.record_turn(
            tenant_id="tenant_xinghai",
            question=f"测试问题-{expected_cat}",
            **kwargs,
        )
        assert rec["category"] == expected_cat
        recorded.append(rec)

    summary = svc.summary("tenant_xinghai")
    for expected_cat, _ in cases:
        assert summary[expected_cat] == 1

    # Convert a content gap to an unreviewed eval candidate
    candidate = svc.convert_gap_to_eval_item(recorded[4]["id"])
    assert candidate["reviewed"] is False
    assert candidate["origin"] == "inspection"
    assert candidate["diagnosis_category"] == "content"

    # Also verify direct diagnose_turn answerable path
    ok = diagnose_turn("正常问题", actor_scope_top_score=0.85, full_tenant_top_score=0.85)
    assert ok["category"] == "answerable"


def test_seed_sandbox_dry_run_integrity() -> None:
    script = REPO_ROOT / "scripts" / "seed_sandbox.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--dry-run"],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["dry_run"] is True
    xh_summary = payload["summary"]["tenant_xinghai"]
    ly_summary = payload["summary"]["tenant_lingyun"]
    assert len(xh_summary["entities"]) == 9
    assert len(ly_summary["entities"]) == 9
    assert xh_summary["total_rows"] >= 80
    assert ly_summary["total_rows"] >= 10
