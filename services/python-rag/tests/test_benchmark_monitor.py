"""Unit and FastAPI integration tests for Benchmark & Performance Metrics Monitor."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, resolve_user_or_dev
from app.evaluation.benchmark_db import (
    BenchmarkRunner,
    BenchmarkStore,
    _percentile,
    compare_benchmark_runs,
    compute_retrieval_metrics,
    extract_stage_timings,
    extract_token_usage,
    format_markdown_report,
)
from app.main import app
from app.models import AgentStep, Citation, QueryResponse, TokenUsage, ToolInvocation
from app.retrieval import RetrievalReport
from app.routers.platform import reset_platform_runtime

USER_A = AuthenticatedUser(
    id=UUID("11111111-1111-1111-1111-111111111111"),
    email="bench-a@xinghai.local",
    display_name="Bench Admin A",
)
USER_B = AuthenticatedUser(
    id=UUID("22222222-2222-2222-2222-222222222222"),
    email="bench-b@lingyun.local",
    display_name="Bench Admin B",
)


@pytest.fixture()
def client():
    reset_platform_runtime(use_memory=True)
    active_user = {"user": USER_A}

    def _override_user():
        return active_user["user"]

    app.dependency_overrides[resolve_user_or_dev] = _override_user
    with TestClient(app) as test_client:
        test_client._active_user = active_user  # type: ignore[attr-defined]
        yield test_client
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 1. BenchmarkStore (In-Memory + SQLite Persistence)
# ---------------------------------------------------------------------------


def _sample_run(
    *,
    tenant_id: str = "tenant_xinghai",
    run_tag: str = "baseline",
    mode: str = "retrieval_only",
    avg_retrieval_ms: float = 200.0,
    avg_total_ms: float = 200.0,
    avg_total_tokens: float = 0.0,
    recall_at_k: float = 0.75,
    mrr: float = 0.65,
    accuracy: float = 0.72,
    citation_precision: float = 0.68,
    cache_hit_rate: float = 0.0,
    created_at: str = "2026-12-28T01:00:00+00:00",
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "run_tag": run_tag,
        "mode": mode,
        "dataset_id": "track_a_tuning_50",
        "git_sha": "abc1234",
        "sample_size": 2,
        "avg_retrieval_ms": avg_retrieval_ms,
        "p95_retrieval_ms": avg_retrieval_ms * 1.4,
        "avg_rerank_ms": 40.0,
        "avg_llm_ms": max(0.0, avg_total_ms - avg_retrieval_ms),
        "avg_total_ms": avg_total_ms,
        "p95_total_ms": avg_total_ms * 1.4,
        "avg_prompt_tokens": avg_total_tokens * 0.7,
        "avg_completion_tokens": avg_total_tokens * 0.3,
        "avg_total_tokens": avg_total_tokens,
        "recall_at_k": recall_at_k,
        "mrr": mrr,
        "accuracy": accuracy,
        "citation_precision": citation_precision,
        "refusal_accuracy": 0.9,
        "cache_hit_rate": cache_hit_rate,
        "leak_rate": 0.0,
        "config_snapshot": {"retrieval_strategy": "hybrid"},
        "created_at": created_at,
    }


def _sample_cases() -> list[dict[str, Any]]:
    return [
        {
            "item_id": "tune_001",
            "question": "常规标品退货期限？",
            "category": "事实",
            "answerable": True,
            "retrieval_ms": 180.0,
            "rerank_ms": 35.0,
            "llm_ms": 0.0,
            "total_ms": 180.0,
            "recall_hit": True,
            "reciprocal_rank": 1.0,
            "accuracy_score": 1.0,
            "citation_precision": 0.8,
            "refused": False,
            "refusal_correct": True,
            "cache_hit": False,
            "leaked": False,
            "citations_count": 3,
            "metadata": {"tokens_estimated": False},
        },
        {
            "item_id": "tune_044",
            "question": "支持比特币结算吗？",
            "category": "无法回答",
            "answerable": False,
            "retrieval_ms": 220.0,
            "rerank_ms": 45.0,
            "llm_ms": 0.0,
            "total_ms": 220.0,
            "recall_hit": True,
            "reciprocal_rank": 0.0,
            "accuracy_score": 1.0,
            "citation_precision": 1.0,
            "refused": True,
            "refusal_correct": True,
            "cache_hit": False,
            "leaked": False,
            "citations_count": 0,
            "metadata": {"tokens_estimated": False},
        },
    ]


def test_benchmark_store_in_memory_crud_and_compare():
    store = BenchmarkStore(dsn=None, sqlite_path=None)

    # Empty store compare returns nulls
    empty_cmp = store.compare_runs(tenant_id="tenant_xinghai")
    assert empty_cmp == {"baseline": None, "candidate": None, "deltas": None}

    r1 = store.save_run(
        _sample_run(
            run_tag="baseline",
            avg_retrieval_ms=200.0,
            avg_total_ms=200.0,
            recall_at_k=0.70,
            mrr=0.60,
            created_at="2026-12-28T01:00:00+00:00",
        ),
        _sample_cases(),
    )
    # Single run still < 2
    assert store.compare_runs(tenant_id="tenant_xinghai")["deltas"] is None

    r2 = store.save_run(
        _sample_run(
            run_tag="opt_v1",
            avg_retrieval_ms=120.0,
            avg_total_ms=120.0,
            recall_at_k=0.90,
            mrr=0.82,
            cache_hit_rate=0.35,
            created_at="2026-12-28T02:00:00+00:00",
        ),
        _sample_cases(),
    )
    # Another tenant's run must not pollute tenant_xinghai
    store.save_run(
        _sample_run(
            tenant_id="tenant_lingyun",
            run_tag="other",
            created_at="2026-12-28T03:00:00+00:00",
        ),
        [],
    )

    runs = store.list_runs(tenant_id="tenant_xinghai")
    assert [r["id"] for r in runs] == [r2["id"], r1["id"]]

    fetched = store.get_run(r1["id"], tenant_id="tenant_xinghai")
    assert fetched is not None
    assert len(fetched["cases"]) == 2
    assert fetched["cases"][0]["item_id"] == "tune_001"
    assert store.get_run(r1["id"], tenant_id="tenant_lingyun") is None

    cmp_auto = store.compare_runs(tenant_id="tenant_xinghai")
    assert cmp_auto["baseline"]["id"] == r1["id"]
    assert cmp_auto["candidate"]["id"] == r2["id"]
    assert cmp_auto["deltas"]["retrieval_ms_pct"] == -40.0
    assert cmp_auto["deltas"]["recall_pp"] == 20.0
    assert cmp_auto["deltas"]["mrr_pp"] == 22.0
    assert cmp_auto["deltas"]["cache_hit_pp"] == 35.0


def test_benchmark_store_sqlite_persistence(tmp_path: Path):
    db_file = tmp_path / "nested" / "benchmark_metrics.db"
    writer = BenchmarkStore(dsn=None, sqlite_path=db_file)
    saved_base = writer.save_run(
        _sample_run(
            run_tag="baseline",
            avg_retrieval_ms=250.0,
            avg_total_ms=1000.0,
            avg_total_tokens=800.0,
            recall_at_k=0.72,
            created_at="2026-12-28T01:00:00+00:00",
        ),
        _sample_cases(),
    )
    saved_opt = writer.save_run(
        _sample_run(
            run_tag="after_opt",
            avg_retrieval_ms=150.0,
            avg_total_ms=650.0,
            avg_total_tokens=560.0,
            recall_at_k=0.92,
            created_at="2026-12-28T02:00:00+00:00",
        ),
        _sample_cases(),
    )
    assert db_file.is_file()

    # Re-open from a fresh BenchmarkStore instance pointing to the same SQLite file
    reader = BenchmarkStore(dsn=None, sqlite_path=db_file)
    runs = reader.list_runs(tenant_id="tenant_xinghai")
    assert len(runs) == 2
    assert runs[0]["id"] == saved_opt["id"]
    assert runs[1]["id"] == saved_base["id"]

    detail = reader.get_run(saved_base["id"])
    assert detail is not None
    assert detail["config_snapshot"]["retrieval_strategy"] == "hybrid"
    assert len(detail["cases"]) == 2
    assert detail["cases"][1]["answerable"] is False
    assert detail["cases"][1]["refused"] is True

    cmp_res = reader.compare_runs(tenant_id="tenant_xinghai")
    assert cmp_res["baseline"]["id"] == saved_base["id"]
    assert cmp_res["candidate"]["id"] == saved_opt["id"]
    assert cmp_res["deltas"]["retrieval_ms_pct"] == -40.0
    assert cmp_res["deltas"]["total_ms_pct"] == -35.0
    assert cmp_res["deltas"]["total_tokens_pct"] == -30.0
    assert cmp_res["deltas"]["recall_pp"] == 20.0


# ---------------------------------------------------------------------------
# 2. Retrieval Metrics, Token Usage, Stage Timings & Delta Comparison
# ---------------------------------------------------------------------------


def test_compute_retrieval_metrics_evidence_sections_and_unanswerable():
    item = {
        "id": "tune_003",
        "answerable": True,
        "evidence": ["VIP会员单笔订单实付金额小于等于1000元"],
        "must_hit_sections": ["XH-010"],
    }
    cit_miss = Citation(
        document_id="doc1",
        document_name="sop.md",
        version=1,
        section="XH-001",
        excerpt="无关段落内容",
        confidence=0.61,
    )
    cit_hit_ev = Citation(
        document_id="doc1",
        document_name="sop.md",
        version=1,
        section="XH-010",
        excerpt="VIP会员单笔订单实付金额小于等于1000元可极速退款",
        confidence=0.88,
    )
    # Hit at rank 1 (0-indexed -> 1/2 = 0.5)
    res = compute_retrieval_metrics([cit_miss, cit_hit_ev], item)
    assert res["recall_hit"] is True
    assert res["reciprocal_rank"] == 0.5
    assert res["citation_precision"] == 0.5

    # Hit via section marker even if excerpt is paraphrased
    cit_hit_sec = Citation(
        document_id="doc1",
        document_name="sop.md",
        version=1,
        section="XH-010 VIP极速退款",
        excerpt="符合条件享2小时内原路退回",
        confidence=0.79,
    )
    res_sec = compute_retrieval_metrics([cit_hit_sec], item)
    assert res_sec["recall_hit"] is True
    assert res_sec["reciprocal_rank"] == 1.0

    # Complete miss
    res_miss = compute_retrieval_metrics([cit_miss], item)
    assert res_miss["recall_hit"] is False
    assert res_miss["reciprocal_rank"] == 0.0

    # Unanswerable item: below floor -> recall_hit True; above floor -> False
    unans_item = {"id": "tune_044", "answerable": False, "evidence": []}
    low_cit = Citation(
        document_id="doc1",
        document_name="sop.md",
        version=1,
        excerpt="弱相关文本",
        confidence=0.31,
    )
    assert compute_retrieval_metrics([], unans_item, evidence_floor=0.52)["recall_hit"] is True
    assert compute_retrieval_metrics([low_cit], unans_item, evidence_floor=0.52)["recall_hit"] is True
    assert compute_retrieval_metrics([cit_hit_ev], unans_item, evidence_floor=0.52)["recall_hit"] is False


def test_extract_token_usage_and_stage_timings():
    # Case 1: Provider-reported usage + pipeline trace
    resp = QueryResponse(
        status="answered",
        answer="常规标品支持7天无理由退货 [1]。",
        citations=[
            Citation(
                document_id="d1",
                document_name="sop.md",
                version=1,
                section="XH-002",
                excerpt="常规标品支持7天无理由退货",
                confidence=0.85,
            )
        ],
        mode="pipeline",
        trace=[
            AgentStep(
                round=1,
                kind="rag_retrieve",
                duration_ms=145,
                tool_calls=[
                    ToolInvocation(
                        id="rag_1",
                        name="rag_retrieve (hybrid)",
                        arguments={"strategy": "hybrid", "cache_hit": True},
                        result="策略 hybrid · 召回 向量 8 / 关键字 5 · RRF 融合 10 条 · 重排 cross_encoder (bge-reranker, 42 ms)",
                        duration_ms=145,
                        hits=1,
                    )
                ],
            ),
            AgentStep(
                round=2,
                kind="llm_answer",
                duration_ms=610,
                usage=TokenUsage(input_tokens=320, output_tokens=80, total_tokens=400),
            ),
        ],
    )
    toks = extract_token_usage(resp)
    assert toks == {
        "prompt_tokens": 320,
        "completion_tokens": 80,
        "total_tokens": 400,
        "tokens_estimated": False,
    }
    timings = extract_stage_timings(resp)
    assert timings["retrieval_ms"] == 145.0
    assert timings["rerank_ms"] == 42.0
    assert timings["llm_ms"] == 610.0
    assert timings["cache_hit"] is True

    # Case 2: Zero tokens from provider triggers char-based fallback clearly marked estimated=True
    resp_zero = QueryResponse(
        status="answered",
        answer="测试回复内容二十个字符左右",
        citations=[],
        mode="agent",
        trace=[
            AgentStep(
                round=1,
                kind="agent_round",
                duration_ms=520,
                usage=TokenUsage(input_tokens=0, output_tokens=0, total_tokens=0),
                tool_calls=[
                    ToolInvocation(
                        id="c1",
                        name="search_knowledge",
                        arguments={"retrieval": {"rerank_duration_ms": 28}},
                        result="命中若干资料",
                        duration_ms=120,
                        hits=2,
                    )
                ],
            )
        ],
    )
    est = extract_token_usage(resp_zero, question="测试问题")
    assert est["tokens_estimated"] is True
    assert est["total_tokens"] == est["prompt_tokens"] + est["completion_tokens"]
    assert est["total_tokens"] > 0

    agent_timings = extract_stage_timings(resp_zero)
    assert agent_timings["retrieval_ms"] == 120.0
    assert agent_timings["rerank_ms"] == 28.0
    assert agent_timings["llm_ms"] == 400.0


def test_compare_benchmark_runs_and_percentile():
    assert _percentile([], 95) == 0.0
    assert _percentile([10.0], 95) == 10.0
    assert _percentile([10.0, 20.0, 30.0, 40.0, 50.0], 50) == 30.0

    base = _sample_run(
        avg_retrieval_ms=200.0,
        avg_total_ms=1000.0,
        avg_total_tokens=1000.0,
        recall_at_k=0.70,
        mrr=0.60,
        accuracy=0.75,
        citation_precision=0.65,
        cache_hit_rate=0.0,
    )
    cand = _sample_run(
        run_tag="opt",
        avg_retrieval_ms=100.0,
        avg_total_ms=700.0,
        avg_total_tokens=750.0,
        recall_at_k=0.88,
        mrr=0.81,
        accuracy=0.90,
        citation_precision=0.85,
        cache_hit_rate=0.40,
    )
    deltas = compare_benchmark_runs(base, cand)
    assert deltas == {
        "retrieval_ms_pct": -50.0,
        "total_ms_pct": -30.0,
        "total_tokens_pct": -25.0,
        "recall_pp": 18.0,
        "mrr_pp": 21.0,
        "accuracy_pp": 15.0,
        "citation_precision_pp": 20.0,
        "cache_hit_pp": 40.0,
    }
    md = format_markdown_report(cand, baseline=base, deltas=deltas)
    assert "Before (`baseline`) → After (`opt`)" in md
    assert "-50.00%" in md
    assert "+18.00 pp" in md


# ---------------------------------------------------------------------------
# 3. BenchmarkRunner (retrieval_only + pipeline + agent)
# ---------------------------------------------------------------------------


class _FakeRetriever:
    def __init__(self, *, cache_hit: bool = False, rerank_ms: int = 25) -> None:
        self.cache_hit = cache_hit
        self.rerank_ms = rerank_ms
        self.last_report: Any = None

    async def retrieve(self, question: str, owner_id: UUID, **kwargs: Any) -> list[Citation]:
        class _ReportWithCache:
            def __init__(self, rerank_duration_ms: int, cache_hit: bool) -> None:
                self.strategy = "hybrid"
                self.channels = {"vector": 4, "keyword": 3}
                self.expanded_queries: list[str] = []
                self.fused_candidates = 5
                self.rerank_strategy = "cross_encoder"
                self.rerank_model = "bge-reranker"
                self.rerank_duration_ms = rerank_duration_ms
                self.rerank_fallback = None
                self.cache_hit = cache_hit

        self.last_report = _ReportWithCache(self.rerank_ms, self.cache_hit)
        if any(
            kw in question
            for kw in ("CEO", "IPO", "法兰克福", "比特币", "年假", "天气", "食堂", "无人机")
        ):
            return [
                Citation(
                    document_id="d0",
                    document_name="sop.md",
                    version=1,
                    section="XH-001",
                    excerpt="不相关段落",
                    confidence=0.22,
                )
            ]
        return [
            Citation(
                document_id="d1",
                document_name="01_after_sales_sop_v2.md",
                version=2,
                section="XH-002 XH-008 XH-010 XH-004 XH-047",
                excerpt=(
                    "常规标品支持7天无理由退货，自物流签收次日零时起算满168小时。"
                    "单笔订单退货运费险最高赔付18元。"
                    "VIP会员单笔订单实付金额小于等于1000元且符合7天无理由退货条件时，享受极速退款、免退货运费，系统在2小时内原路退回。"
                    "客户须在签收后48小时内提交腐损或融化报损申请。"
                ),
                confidence=0.89,
            )
        ]


def test_benchmark_runner_retrieval_and_pipeline_modes():
    store = BenchmarkStore(dsn=None, sqlite_path=None)
    runner = BenchmarkRunner(
        store=store,
        retriever=_FakeRetriever(cache_hit=True, rerank_ms=18),
    )
    run = asyncio.run(
        runner.run(
            run_tag="baseline_ret",
            mode="retrieval_only",
            dataset_id="track_a_tuning_50",
            max_items=5,
            tenant_id="tenant_xinghai",
        )
    )
    assert run["sample_size"] == 5
    assert run["mode"] == "retrieval_only"
    assert run["avg_rerank_ms"] == 18.0
    assert run["cache_hit_rate"] == 1.0
    assert run["recall_at_k"] >= 0.75
    assert run["refusal_accuracy"] == 1.0
    assert run["leak_rate"] == 0.0

    async def _fake_query_fn(**kwargs: Any) -> QueryResponse:
        q = kwargs["question"]
        if any(
            kw in q
            for kw in ("CEO", "IPO", "法兰克福", "比特币", "年假", "天气", "食堂", "无人机")
        ):
            return QueryResponse(
                status="refused",
                answer="知识库未覆盖该问题，无法回答。",
                citations=[],
                mode=kwargs["mode"],
                trace=[
                    AgentStep(
                        round=1,
                        kind="rag_retrieve",
                        duration_ms=40,
                        tool_calls=[
                            ToolInvocation(id="r1", name="rag_retrieve (hybrid)", duration_ms=40, hits=0)
                        ],
                    )
                ],
            )
        return QueryResponse(
            status="answered",
            answer="常规标品支持7天无理由退货，自物流签收次日零时起算满168小时，单笔订单退货运费险最高赔付18元，星海Pro无线降噪耳机599元 [1]。",
            citations=[
                Citation(
                    document_id="d1",
                    document_name="01_after_sales_sop_v2.md",
                    version=2,
                    section="XH-002 XH-008",
                    excerpt="常规标品支持7天无理由退货，自物流签收次日零时起算满168小时。单笔订单退货运费险最高赔付18元。",
                    confidence=0.91,
                )
            ],
            mode=kwargs["mode"],
            trace=[
                AgentStep(
                    round=1,
                    kind="rag_retrieve",
                    duration_ms=55,
                    tool_calls=[
                        ToolInvocation(id="r1", name="rag_retrieve (hybrid)", duration_ms=55, hits=1)
                    ],
                ),
                AgentStep(
                    round=2,
                    kind="llm_answer",
                    duration_ms=210,
                    usage=TokenUsage(input_tokens=200, output_tokens=50, total_tokens=250),
                ),
            ],
        )

    runner_pipe = BenchmarkRunner(store=store, query_fn=_fake_query_fn)
    pipe_run = asyncio.run(
        runner_pipe.run(
            run_tag="pipe_v1",
            mode="pipeline",
            dataset_id="track_a_tuning_50",
            max_items=4,
            tenant_id="tenant_xinghai",
        )
    )
    assert pipe_run["sample_size"] == 4
    assert pipe_run["mode"] == "pipeline"
    assert pipe_run["avg_total_tokens"] > 0
    assert pipe_run["avg_retrieval_ms"] > 0
    assert pipe_run["refusal_accuracy"] == 1.0

    agent_run = asyncio.run(
        runner_pipe.run(
            run_tag="agent_v1",
            mode="agent",
            dataset_id="agent_mixed",
            max_items=4,
            tenant_id="tenant_xinghai",
        )
    )
    assert agent_run["sample_size"] == 4
    assert agent_run["mode"] == "agent"
    assert agent_run["dataset_id"] == "agent_mixed"


# ---------------------------------------------------------------------------
# 4. FastAPI `/api/v1/benchmarks/*` Endpoints
# ---------------------------------------------------------------------------


def test_benchmarks_fastapi_endpoints(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    # Patch MultiStrategyRetriever so execute endpoint runs deterministically offline
    import app.retrieval as retrieval_mod

    fake_state = {"cache_hit": False, "rerank_ms": 30}

    class _PatchedRetriever(_FakeRetriever):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(
                cache_hit=fake_state["cache_hit"],
                rerank_ms=fake_state["rerank_ms"],
            )

    monkeypatch.setattr(retrieval_mod, "MultiStrategyRetriever", _PatchedRetriever)

    # 1. Initially empty runs & null compare
    res_empty = client.get("/api/v1/benchmarks/runs")
    assert res_empty.status_code == 200
    assert res_empty.json() == []

    res_cmp_empty = client.get("/api/v1/benchmarks/compare")
    assert res_cmp_empty.status_code == 200
    assert res_cmp_empty.json() == {"baseline": None, "candidate": None, "deltas": None}

    # 2. Execute baseline run
    exec_1 = client.post(
        "/api/v1/benchmarks/execute",
        json={
            "run_tag": "baseline",
            "mode": "retrieval_only",
            "dataset_id": "track_a_tuning_50",
            "max_items": 4,
        },
    )
    assert exec_1.status_code == 200, exec_1.text
    run_1 = exec_1.json()
    assert run_1["run_tag"] == "baseline"
    assert run_1["mode"] == "retrieval_only"
    assert run_1["sample_size"] == 4
    assert run_1["avg_rerank_ms"] == 30.0
    assert run_1["cache_hit_rate"] == 0.0

    # 3. Execute optimized candidate run
    fake_state["cache_hit"] = True
    fake_state["rerank_ms"] = 10
    exec_2 = client.post(
        "/api/v1/benchmarks/execute",
        json={
            "run_tag": "opt_cache_v1",
            "mode": "retrieval_only",
            "dataset_id": "track_a_tuning_50",
            "max_items": 4,
        },
    )
    assert exec_2.status_code == 200, exec_2.text
    run_2 = exec_2.json()
    assert run_2["run_tag"] == "opt_cache_v1"
    assert run_2["cache_hit_rate"] == 1.0

    # 4. List runs -> newest first
    listed = client.get("/api/v1/benchmarks/runs")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 2
    assert [r["id"] for r in rows] == [run_2["id"], run_1["id"]]

    # 5. Get run detail with cases
    detail = client.get(f"/api/v1/benchmarks/runs/{run_1['id']}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["id"] == run_1["id"]
    assert len(detail_body["cases"]) == 4

    # 6. Auto compare baseline vs candidate
    cmp_auto = client.get("/api/v1/benchmarks/compare")
    assert cmp_auto.status_code == 200
    cmp_body = cmp_auto.json()
    assert cmp_body["baseline"]["id"] == run_1["id"]
    assert cmp_body["candidate"]["id"] == run_2["id"]
    assert cmp_body["deltas"]["cache_hit_pp"] == 100.0
    for key in (
        "retrieval_ms_pct",
        "total_ms_pct",
        "total_tokens_pct",
        "recall_pp",
        "mrr_pp",
        "accuracy_pp",
        "citation_precision_pp",
        "cache_hit_pp",
    ):
        assert key in cmp_body["deltas"]

    # 7. Explicit compare query params + 404 on unknown ID
    cmp_explicit = client.get(
        f"/api/v1/benchmarks/compare?baseline_id={run_1['id']}&candidate_id={run_2['id']}"
    )
    assert cmp_explicit.status_code == 200
    assert cmp_explicit.json()["baseline"]["id"] == run_1["id"]

    not_found = client.get("/api/v1/benchmarks/runs/00000000-0000-0000-0000-000000000999")
    assert not_found.status_code == 404

    # 8. Cross-tenant isolation: USER_B cannot see USER_A's runs
    client._active_user["user"] = USER_B  # type: ignore[attr-defined]
    b_runs = client.get("/api/v1/benchmarks/runs")
    assert b_runs.status_code == 200
    assert b_runs.json() == []
    b_detail = client.get(f"/api/v1/benchmarks/runs/{run_1['id']}")
    assert b_detail.status_code == 404


def test_benchmarks_async_execute_progress_and_cases(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    import time
    import app.retrieval as retrieval_mod

    started_hooks: list[tuple[int, int, str]] = []
    completed_hooks: list[tuple[int, int, str]] = []

    class _SlowFakeRetriever(_FakeRetriever):
        async def retrieve(self, query: str, owner_id: Any, **kwargs: Any) -> list[Citation]:
            await asyncio.sleep(0.015)
            return await super().retrieve(query, owner_id, **kwargs)

    # First verify direct BenchmarkRunner progress callbacks
    store = BenchmarkStore(dsn=None, sqlite_path=None)
    direct_runner = BenchmarkRunner(
        store=store,
        retriever=_SlowFakeRetriever(cache_hit=True, rerank_ms=12),
    )
    direct_run = asyncio.run(
        direct_runner.run(
            run_tag="hook_test",
            mode="retrieval_only",
            dataset_id="track_a_tuning_50",
            max_items=3,
            tenant_id="tenant_xinghai",
            on_item_start=lambda idx, total, item: started_hooks.append(
                (idx, total, str(item.get("id") or ""))
            ),
            on_item_complete=lambda idx, total, item, case: completed_hooks.append(
                (idx, total, str(case.get("item_id") or ""))
            ),
        )
    )
    assert direct_run["sample_size"] == 3
    assert len(started_hooks) == 3
    assert len(completed_hooks) == 3
    assert [idx for idx, _, _ in started_hooks] == [0, 1, 2]
    assert [idx for idx, _, _ in completed_hooks] == [0, 1, 2]

    # Now verify async_run=True via FastAPI endpoint
    monkeypatch.setattr(retrieval_mod, "MultiStrategyRetriever", _SlowFakeRetriever)

    exec_res = client.post(
        "/api/v1/benchmarks/execute",
        json={
            "run_tag": "async_bench_v1",
            "mode": "retrieval_only",
            "dataset_id": "track_a_tuning_50",
            "max_items": 4,
            "async_run": True,
        },
    )
    assert exec_res.status_code == 200, exec_res.text
    initial = exec_res.json()
    run_id = initial["id"]
    assert initial["status"] == "running"
    assert initial["total_items"] == 4
    assert initial["completed_items"] == 0
    assert initial["progress_pct"] == 0
    assert initial["elapsed_ms"] == 0
    assert initial["current_item_id"] is not None
    assert initial["current_question"]
    assert initial["cases"] == []

    # Poll GET /api/v1/benchmarks/runs/{run_id} until completed
    final = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        poll = client.get(f"/api/v1/benchmarks/runs/{run_id}")
        assert poll.status_code == 200
        body = poll.json()
        assert body["status"] != "failed", f"Async benchmark failed: {body.get('error')}"
        if body["status"] == "completed":
            final = body
            break
        time.sleep(0.01)

    assert final is not None, "Async benchmark run did not complete in time"
    assert final["id"] == run_id
    assert final["run_tag"] == "async_bench_v1"
    assert final["status"] == "completed"
    assert final["total_items"] == 4
    assert final["completed_items"] == 4
    assert final["progress_pct"] == 100
    assert final["current_item_id"] is None
    assert final["current_question"] is None
    assert final["error"] is None
    assert len(final["cases"]) == 4

    # Listing returns single deduplicated completed entry
    listed = client.get("/api/v1/benchmarks/runs")
    assert listed.status_code == 200
    matches = [r for r in listed.json() if r["id"] == run_id]
    assert len(matches) == 1
    assert matches[0]["status"] == "completed"
    assert matches[0]["progress_pct"] == 100
    # Retrieval-only benchmark cases also include trace, citations & diagnosis
    first_case = final["cases"][0]
    assert first_case["trace"]
    assert "error_category" in first_case
    assert "diagnosis_summary" in first_case
    assert "expected_evidence" in first_case


def test_benchmark_live_stream_thinking_diagnosis_and_legacy_backfill(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify BenchmarkRunner + /benchmarks/execute stream live thinking/steps and persist full case diagnosis."""
    import threading
    import time

    from app import graph as graph_module
    from app.evaluation.benchmark_db import _normalize_case_record
    from app.stream_events import emit_stream_event

    # 1. Verify SQLite persistence round-trip preserves trace, citations, thinking_text & diagnosis
    db_path = tmp_path / "bench_diag.db"
    store = BenchmarkStore(dsn=None, sqlite_path=db_path)
    received_events: list[dict[str, Any]] = []
    thinking_flags: list[Any] = []

    async def fake_agent_query_for_store(question: str, owner_id: Any, **kwargs: Any) -> QueryResponse:
        thinking_flags.append(kwargs.get("thinking"))
        await emit_stream_event({"type": "status", "stage": "thinking", "message": "深度推理中…"})
        await emit_stream_event({"type": "thinking_delta", "round": 1, "delta": "正在核验冷链条款。"})
        return QueryResponse(
            status="refused",
            answer="暂无相关记录，拒绝作答。",
            citations=[],
            confidence="none",
            mode="agent",
            trace=[
                AgentStep(
                    round=1,
                    kind="agent_round",
                    thought="检索为空，触发拒答。",
                    queries=[question[:20]],
                    duration_ms=75,
                    usage=TokenUsage(input_tokens=50, output_tokens=15, total_tokens=65),
                    tool_calls=[
                        ToolInvocation(
                            id="tc_1",
                            name="search_knowledge",
                            arguments={"query": question[:20]},
                            result="0 条命中",
                            status="ok",
                            duration_ms=30,
                        )
                    ],
                )
            ],
        )

    runner = BenchmarkRunner(store=store, query_fn=fake_agent_query_for_store)
    saved = asyncio.run(
        runner.run(
            run_tag="diag_sqlite_v1",
            mode="agent",
            dataset_id="track_a_tuning_50",
            max_items=2,
            tenant_id="tenant_xinghai",
            enable_thinking=True,
            on_stream_event=lambda ev: received_events.append(ev),
        )
    )
    assert thinking_flags == [True, True]
    assert any(ev.get("type") == "thinking_delta" for ev in received_events)

    # Reload via a fresh BenchmarkStore pointing to the same SQLite file
    reloaded_store = BenchmarkStore(dsn=None, sqlite_path=db_path)
    reloaded = reloaded_store.get_run(saved["id"], tenant_id="tenant_xinghai")
    assert reloaded is not None
    assert len(reloaded["cases"]) == 2
    case0 = reloaded["cases"][0]
    assert case0["error_category"] == "false_refusal"
    assert case0["diagnosis_summary"] == "可答题被误拒答"
    assert any("误拒答" in r for r in case0["failure_reasons"])
    assert case0["expected_answer"]
    assert "检索为空，触发拒答" in case0["thinking_text"]
    assert len(case0["trace"]) == 1
    assert case0["trace"][0]["tool_calls"][0]["name"] == "search_knowledge"

    # 2. Verify legacy persisted benchmark case with empty metadata synthesizes diagnosis cleanly
    legacy_case = _normalize_case_record(
        {
            "id": "00000000-0000-0000-0000-000000000123",
            "item_id": "old_item",
            "question": "旧基准问题",
            "answerable": True,
            "recall_hit": False,
            "accuracy_score": 0.0,
            "refused": True,
            "refusal_correct": False,
            "leaked": False,
            "answer": "无法回答",
            "metadata": {},
        },
        run_id=saved["id"],
        tenant_id="tenant_xinghai",
    )
    assert legacy_case["error_category"] == "false_refusal"
    assert legacy_case["diagnosis_summary"] == "可答题被误拒答"
    assert legacy_case["failure_reasons"]

    # 3. Verify FastAPI POST /api/v1/benchmarks/execute async_run=True + enable_thinking=True live stream
    stream_ready = threading.Event()
    release_run = threading.Event()
    api_thinking_flags: list[Any] = []

    async def fake_live_bench_query(question: str, owner_id: Any, **kwargs: Any) -> QueryResponse:
        api_thinking_flags.append(kwargs.get("thinking"))
        await emit_stream_event({"type": "status", "stage": "thinking", "message": "第 1 轮深度思考中…"})
        await emit_stream_event({"type": "thinking_delta", "round": 1, "delta": "分析业务指标并检索文档。"})
        await emit_stream_event({
            "type": "tool_start",
            "round": 1,
            "id": "b_call_1",
            "name": "query_business_data",
            "arguments": {"entity": "orders"},
        })
        await emit_stream_event({
            "type": "tool_end",
            "round": 1,
            "invocation": {
                "id": "b_call_1",
                "name": "query_business_data",
                "arguments": {"entity": "orders"},
                "result": "返回 3 条订单记录",
                "status": "ok",
                "duration_ms": 28,
            },
        })
        await emit_stream_event({"type": "delta", "delta": "正在汇总最终答案"})
        stream_ready.set()
        deadline = time.monotonic() + 2.0
        while not release_run.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)

        return QueryResponse(
            status="answered",
            answer="未能覆盖任何预期要点。",
            citations=[],
            confidence="low",
            mode="agent",
            trace=[
                AgentStep(
                    round=1,
                    kind="agent_round",
                    thought="完成工具查询并生成回答。",
                    duration_ms=60,
                    usage=TokenUsage(input_tokens=40, output_tokens=20, total_tokens=60),
                    tool_calls=[
                        ToolInvocation(
                            id="b_call_1",
                            name="query_business_data",
                            arguments={"entity": "orders"},
                            result="返回 3 条订单记录",
                            status="ok",
                            duration_ms=28,
                        )
                    ],
                )
            ],
        )

    monkeypatch.setattr(graph_module, "run_query", fake_live_bench_query)

    exec_res = client.post(
        "/api/v1/benchmarks/execute",
        json={
            "run_tag": "live_stream_agent_v1",
            "mode": "agent",
            "dataset_id": "track_a_tuning_50",
            "max_items": 1,
            "async_run": True,
            "enable_thinking": True,
        },
    )
    assert exec_res.status_code == 200, exec_res.text
    run_id = exec_res.json()["id"]

    assert stream_ready.wait(timeout=3.0), "Benchmark stream events were not emitted in time"
    mid = client.get(f"/api/v1/benchmarks/runs/{run_id}").json()
    assert mid["status"] == "running"
    assert mid["current_stage"] == "answering"
    assert "分析业务指标并检索文档" in mid["current_thinking"]
    assert mid["current_answer_preview"] == "正在汇总最终答案"
    tool_steps = [s for s in mid["current_steps"] if s["kind"] == "tool"]
    assert len(tool_steps) == 1
    assert tool_steps[0]["name"] == "query_business_data"
    assert tool_steps[0]["status"] == "done"

    release_run.set()

    final = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        poll = client.get(f"/api/v1/benchmarks/runs/{run_id}")
        assert poll.status_code == 200
        body = poll.json()
        if body["status"] == "completed":
            final = body
            break
        time.sleep(0.01)

    assert final is not None
    assert api_thinking_flags == [True]
    assert final["current_stage"] is None
    assert final["current_thinking"] == ""
    assert final["current_steps"] == []
    assert len(final["cases"]) == 1
    case = final["cases"][0]
    assert case["passed"] is False
    assert case["error_category"] == "retrieval_miss"
    assert case["missing_evidence"]
    assert case["failure_reasons"]
    assert "完成工具查询并生成回答" in case["thinking_text"]
    assert case["trace"][0]["tool_calls"][0]["name"] == "query_business_data"
