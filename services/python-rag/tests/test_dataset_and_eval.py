from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import uuid

from app.evaluation.dataset import (
    EvaluationCatalog,
    InspectionGapStore,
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


class _FakeCursor:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = list(rows or [])

    def fetchone(self) -> dict | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[dict]:
        return list(self._rows)


class _FakeEvalPgState:
    """In-memory relational emulator enforcing 008/009 UUID, FK, and CHECK constraints."""

    def __init__(self) -> None:
        self.tenants: dict[str, str] = {
            "tenant_xinghai": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        }
        self.eval_datasets: dict[str, dict] = {}
        self.eval_items: dict[str, dict] = {}
        self.eval_runs: dict[str, dict] = {}
        self.eval_run_results: dict[tuple[str, str], dict] = {}
        self.inspection_gaps: dict[str, dict] = {}


class _FakeEvalPgConn:
    def __init__(self, state: _FakeEvalPgState) -> None:
        self.state = state

    def __enter__(self) -> _FakeEvalPgConn:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    @staticmethod
    def _assert_uuid(val: str) -> str:
        return str(uuid.UUID(str(val)))

    def execute(self, sql: str, params: tuple = ()) -> _FakeCursor:
        norm = " ".join(sql.split())

        if norm.startswith("SELECT id FROM tenants WHERE slug = %s"):
            slug = params[0]
            tid = self.state.tenants.get(slug)
            return _FakeCursor([{"id": tid}] if tid else [])

        if norm.startswith("SELECT * FROM eval_datasets WHERE slug = %s OR id::text = %s"):
            key = params[0]
            matches = [
                d for d in self.state.eval_datasets.values()
                if d["slug"] == key or d["id"] == key
            ]
            return _FakeCursor(matches[:1])

        if norm.startswith("INSERT INTO eval_datasets"):
            ds_uuid, tenant_uuid, slug, name, description, db_track = params
            self._assert_uuid(ds_uuid)
            self._assert_uuid(tenant_uuid)
            assert db_track in {"rag", "agent", "dual"}, f"CHECK violation: {db_track}"
            existing = next(
                (
                    d for d in self.state.eval_datasets.values()
                    if d["tenant_id"] == tenant_uuid and d["slug"] == slug
                ),
                None,
            )
            row = {
                "id": existing["id"] if existing else ds_uuid,
                "tenant_id": tenant_uuid,
                "slug": slug,
                "name": name,
                "description": description,
                "track": db_track,
                "version": 1,
                "created_at": existing["created_at"] if existing else "2026-12-28T00:00:00+00:00",
            }
            self.state.eval_datasets[row["id"]] = row
            return _FakeCursor([row])

        if norm.startswith("SELECT * FROM eval_datasets WHERE tenant_id = %s"):
            tid = params[0]
            rows = [d for d in self.state.eval_datasets.values() if d["tenant_id"] == tid]
            return _FakeCursor(rows)

        if norm.startswith("SELECT * FROM eval_datasets ORDER BY"):
            return _FakeCursor(list(self.state.eval_datasets.values()))

        if norm.startswith("INSERT INTO eval_items"):
            (
                item_uuid,
                tenant_uuid,
                ds_uuid,
                item_code,
                db_item_track,
                category,
                question,
                expected_answer,
                evidence_prefixes,
                expected_should_refuse,
                rubric_json,
                meta_json,
            ) = params
            self._assert_uuid(item_uuid)
            self._assert_uuid(tenant_uuid)
            self._assert_uuid(ds_uuid)
            assert ds_uuid in self.state.eval_datasets, "FK violation on eval_datasets"
            assert db_item_track in {"rag", "agent"}, f"CHECK violation: {db_item_track}"
            existing = next(
                (
                    it for it in self.state.eval_items.values()
                    if it["dataset_id"] == ds_uuid and it["item_code"] == item_code
                ),
                None,
            )
            row = {
                "id": existing["id"] if existing else item_uuid,
                "tenant_id": tenant_uuid,
                "dataset_id": ds_uuid,
                "item_code": item_code,
                "track": db_item_track,
                "category": category,
                "question": question,
                "expected_answer": expected_answer,
                "expected_evidence_prefixes": list(evidence_prefixes),
                "expected_should_refuse": bool(expected_should_refuse),
                "rubric": json.loads(rubric_json),
                "metadata": json.loads(meta_json),
                "created_at": existing["created_at"] if existing else "2026-12-28T00:00:00+00:00",
            }
            self.state.eval_items[row["id"]] = row
            return _FakeCursor([row])

        if norm.startswith("SELECT i.*, d.slug AS dataset_slug FROM eval_items i"):
            key = params[0]
            for it in self.state.eval_items.values():
                if it["item_code"] == key or it["id"] == key:
                    ds = self.state.eval_datasets[it["dataset_id"]]
                    return _FakeCursor([{**it, "dataset_slug": ds["slug"]}])
            return _FakeCursor([])

        if norm.startswith("SELECT * FROM eval_items WHERE dataset_id = %s"):
            ds_uuid = params[0]
            rows = [it for it in self.state.eval_items.values() if it["dataset_id"] == ds_uuid]
            return _FakeCursor(rows)

        if norm.startswith("SELECT id, item_code FROM eval_items WHERE dataset_id = %s"):
            ds_uuid = params[0]
            rows = [
                {"id": it["id"], "item_code": it["item_code"]}
                for it in self.state.eval_items.values()
                if it["dataset_id"] == ds_uuid
            ]
            return _FakeCursor(rows)

        if norm.startswith("UPDATE eval_items SET metadata = %s::jsonb WHERE id = %s"):
            meta_json, item_uuid = params
            row = self.state.eval_items[item_uuid]
            row["metadata"] = json.loads(meta_json)
            return _FakeCursor([row])

        if norm.startswith("SELECT id FROM agent_profiles WHERE id = %s"):
            return _FakeCursor([])

        if norm.startswith("INSERT INTO eval_runs"):
            (
                run_uuid,
                tenant_uuid,
                ds_uuid,
                agent_uuid,
                status,
                cfg_json,
                summary_json,
                total_items,
                completed_items,
                started_at,
                finished_at,
            ) = params
            self._assert_uuid(run_uuid)
            self._assert_uuid(tenant_uuid)
            self._assert_uuid(ds_uuid)
            assert ds_uuid in self.state.eval_datasets, "FK violation on eval_datasets"
            assert status in {"pending", "running", "completed", "failed", "cancelled"}
            row = {
                "id": run_uuid,
                "tenant_id": tenant_uuid,
                "dataset_id": ds_uuid,
                "agent_id": agent_uuid,
                "status": status,
                "config": json.loads(cfg_json),
                "summary_metrics": json.loads(summary_json),
                "total_items": total_items,
                "completed_items": completed_items,
                "created_at": started_at.isoformat(),
            }
            self.state.eval_runs[run_uuid] = row
            return _FakeCursor([row])

        if norm.startswith("INSERT INTO eval_run_results"):
            (
                tenant_uuid,
                run_uuid,
                item_uuid,
                answer,
                citations_json,
                trace_json,
                scores_json,
                passed,
                refused,
                latency_ms,
                error,
            ) = params
            self._assert_uuid(tenant_uuid)
            self._assert_uuid(run_uuid)
            self._assert_uuid(item_uuid)
            assert run_uuid in self.state.eval_runs
            assert item_uuid in self.state.eval_items
            row = {
                "tenant_id": tenant_uuid,
                "run_id": run_uuid,
                "item_id": item_uuid,
                "answer": answer,
                "citations": json.loads(citations_json),
                "trace": json.loads(trace_json),
                "scores": json.loads(scores_json),
                "passed": bool(passed),
                "refused": bool(refused),
                "latency_ms": int(latency_ms),
                "error": error,
            }
            self.state.eval_run_results[(run_uuid, item_uuid)] = row
            return _FakeCursor([row])

        if norm.startswith("SELECT r.*, d.slug AS dataset_slug, d.name AS dataset_name FROM eval_runs r"):
            if "WHERE r.id::text = %s" in norm:
                key = params[0]
                for r in self.state.eval_runs.values():
                    if r["id"] == key or r["config"].get("run_id") == key:
                        ds = self.state.eval_datasets[r["dataset_id"]]
                        return _FakeCursor([{**r, "dataset_slug": ds["slug"], "dataset_name": ds["name"]}])
                return _FakeCursor([])
            rows = []
            for r in self.state.eval_runs.values():
                if "WHERE r.tenant_id = %s" in norm and r["tenant_id"] != params[0]:
                    continue
                ds = self.state.eval_datasets[r["dataset_id"]]
                rows.append({**r, "dataset_slug": ds["slug"], "dataset_name": ds["name"]})
            rows.sort(key=lambda x: x["created_at"], reverse=True)
            return _FakeCursor(rows)

        if norm.startswith("SELECT id FROM eval_runs WHERE id::text = %s"):
            key = params[0]
            for r in self.state.eval_runs.values():
                if r["id"] == key or r["config"].get("run_id") == key:
                    return _FakeCursor([{"id": r["id"]}])
            return _FakeCursor([])

        if norm.startswith("SELECT rr.*, i.item_code FROM eval_run_results rr"):
            run_uuid = params[0]
            rows = []
            for (rid, iid), rr in self.state.eval_run_results.items():
                if rid == run_uuid:
                    it = self.state.eval_items[iid]
                    rows.append({**rr, "item_code": it["item_code"]})
            return _FakeCursor(rows)

        if norm.startswith("INSERT INTO inspection_gaps"):
            (
                gap_uuid,
                tenant_uuid,
                question,
                assistant_answer,
                gap_type,
                confidence,
                reason,
                suggested_action,
                status,
                meta_json,
            ) = params
            self._assert_uuid(gap_uuid)
            self._assert_uuid(tenant_uuid)
            assert gap_type in {
                "refusal",
                "low_confidence",
                "missing_evidence",
                "permission_denied",
                "tool_failure",
            }, f"CHECK violation: {gap_type}"
            assert status in {"open", "in_review", "resolved", "dismissed"}
            row = {
                "id": gap_uuid,
                "tenant_id": tenant_uuid,
                "question": question,
                "assistant_answer": assistant_answer,
                "gap_type": gap_type,
                "confidence": confidence,
                "reason": reason,
                "suggested_action": suggested_action,
                "status": status,
                "metadata": json.loads(meta_json),
                "created_at": "2026-12-28T00:00:00+00:00",
            }
            self.state.inspection_gaps[gap_uuid] = row
            return _FakeCursor([row])

        if norm.startswith("SELECT * FROM inspection_gaps WHERE tenant_id = %s AND"):
            tid, key1, key2 = params
            for g in self.state.inspection_gaps.values():
                if g["tenant_id"] == tid and (g["id"] == key1 or g["metadata"].get("gap_id") == key2):
                    return _FakeCursor([g])
            return _FakeCursor([])

        if norm.startswith("SELECT * FROM inspection_gaps WHERE tenant_id = %s ORDER BY"):
            tid = params[0]
            rows = [g for g in self.state.inspection_gaps.values() if g["tenant_id"] == tid]
            return _FakeCursor(rows)

        if norm.startswith("UPDATE inspection_gaps SET status = 'in_review'"):
            meta_json, gap_uuid = params
            row = self.state.inspection_gaps[gap_uuid]
            row["status"] = "in_review"
            row["metadata"] = json.loads(meta_json)
            return _FakeCursor([row])

        raise AssertionError(f"Unhandled SQL in fake PG adapter: {norm}")


def test_eval_catalog_and_gap_store_postgres_persistence_roundtrip() -> None:
    db_state = _FakeEvalPgState()
    factory = lambda: _FakeEvalPgConn(db_state)  # noqa: E731

    # Writer instance
    catalog1 = EvaluationCatalog(dsn="postgresql://fake/test", conn_factory=factory)
    assert catalog1.is_persisted is True

    ds_a = catalog1.create_dataset(
        "Track A · 调优集",
        tenant_id="tenant_xinghai",
        track="track_a",
        description="SOP 调优",
        dataset_id="track_a_tuning_50",
    )
    ds_b = catalog1.create_dataset(
        "Track B · 安全隔离",
        tenant_id="tenant_xinghai",
        track="track_b",
        description="suite_4_tenant_security",
        dataset_id="track_b_suite_4_tenant_security",
    )
    assert ds_a["id"] == "track_a_tuning_50"
    assert ds_a["track"] == "track_a"
    assert ds_b["track"] == "track_b"

    catalog1.add_item(
        "track_a_tuning_50",
        {
            "id": "tune_001",
            "track": "tuning",
            "split": "dev",
            "type": "多轮追问",
            "question": "那退货运费险上限是多少？",
            "reference_answer": "单笔订单退货运费险最高赔付18元。",
            "answerable": True,
            "evidence": ["单笔订单退货运费险最高赔付18元"],
            "history": [{"role": "user", "content": "常规标品怎么退货？"}],
            "must_hit_sections": ["XH-008"],
            "forbid_leak_terms": ["12元上限"],
            "expected_tool": "search_knowledge",
            "reviewed": False,
        },
    )
    catalog1.review_item(
        "tune_001",
        review_status="approved",
        reviewer="qa_lead",
        note="verified against SOP v2",
    )

    saved_run = catalog1.save_run(
        {
            "run_id": "run_pg_001",
            "dataset_id": "track_a_tuning_50",
            "dataset_name": "Track A · 调优集",
            "tenant_id": "tenant_xinghai",
            "mode": "agent",
            "execution_mode": "live",
            "max_items": 5,
            "split": "dev",
            "passed_gates": True,
            "metrics": {
                "scoring_item_coverage": 1.0,
                "recall_at_k": 1.0,
                "avg_latency_ms": 245.5,
                "leak_count": 0,
                "total": 1,
            },
        },
        [
            {
                "item_id": "tune_001",
                "answer": "单笔订单退货运费险最高赔付18元。",
                "citations": [{"document_name": "售后SOP", "excerpt": "最高赔付18元"}],
                "trace": [{"round": 1, "kind": "agent_round"}],
                "recall_hit": True,
                "scoring_coverage": 1.0,
                "security_passed": True,
                "hitl_compliant": True,
                "refused": False,
                "latency_ms": 245.5,
            }
        ],
    )
    assert saved_run["persisted"] is True

    gap_store1 = InspectionGapStore(dsn="postgresql://fake/test", conn_factory=factory)
    gap_store1.save_gap(
        {
            "id": "gap_pg_001",
            "tenant_id": "tenant_xinghai",
            "question": "海外仓退货清关费用由谁承担？",
            "category": "content",
            "reason": "Missing SOP clause",
            "suggested_action": "补充海外仓SOP",
            "scores": {"actor_scope_top_score": 0.35},
        }
    )
    gap_store1.mark_converted("gap_pg_001", "eval_from_gap_pg_001", tenant_id="tenant_xinghai")

    # Simulate server restart: brand-new catalog & gap_store instances pointing to same DB
    catalog2 = EvaluationCatalog(dsn="postgresql://fake/test", conn_factory=factory)
    reloaded_ds = catalog2.list_datasets("tenant_xinghai")
    assert {d["id"] for d in reloaded_ds} == {
        "track_a_tuning_50",
        "track_b_suite_4_tenant_security",
    }

    reloaded_items = catalog2.list_items("track_a_tuning_50", only_reviewed=True, split="dev")
    assert len(reloaded_items) == 1
    it = reloaded_items[0]
    assert it["id"] == "tune_001"
    assert it["reviewed"] is True
    assert it["review_status"] == "approved"
    assert it["review_note"] == "verified against SOP v2"
    assert it["history"] == [{"role": "user", "content": "常规标品怎么退货？"}]
    assert it["must_hit_sections"] == ["XH-008"]
    assert it["forbid_leak_terms"] == ["12元上限"]
    assert it["expected_tool"] == "search_knowledge"

    reloaded_runs = catalog2.list_runs("tenant_xinghai")
    assert len(reloaded_runs) == 1
    assert reloaded_runs[0]["run_id"] == "run_pg_001"
    assert reloaded_runs[0]["execution_mode"] == "live"
    assert reloaded_runs[0]["persisted"] is True
    assert reloaded_runs[0]["metrics"]["accuracy"] == 1.0

    reloaded_results = catalog2.get_run_results("run_pg_001")
    assert len(reloaded_results) == 1
    assert reloaded_results[0]["item_id"] == "tune_001"
    assert "18元" in reloaded_results[0]["answer"]
    assert len(reloaded_results[0]["citations"]) == 1

    gap_store2 = InspectionGapStore(dsn="postgresql://fake/test", conn_factory=factory)
    reloaded_gaps = gap_store2.list_gaps("tenant_xinghai")
    assert len(reloaded_gaps) == 1
    assert reloaded_gaps[0]["id"] == "gap_pg_001"
    assert reloaded_gaps[0]["category"] == "content"
    assert reloaded_gaps[0]["gap_type"] == "missing_evidence"
    assert reloaded_gaps[0]["converted_eval_item_id"] == "eval_from_gap_pg_001"
    assert reloaded_gaps[0]["status"] == "in_review"
