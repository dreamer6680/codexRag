import asyncio
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx

from app.agent import AgentRunner
from app.evidence import EvidencePolicy
from app.graph import retrieve
from app.keyword_search import KeywordDoc, bm25_search, tokenize
from app.model_ref import ModelRef
from app.models import Citation, QueryRequest
from app.reranker import FusedCandidate, HybridReranker, fuse_rrf, prune_reranked_citations
from app.retrieval import (
    CatalogUnavailableError,
    MultiStrategyRetriever,
    RetrievalReport,
    format_retrieval_summary,
)
from app.settings import Settings, settings
from app.tools import KnowledgeSearchTool
from app.vector_store import VectorStore

OWNER = UUID("11111111-1111-1111-1111-111111111111")


def make_citation(
    text: str,
    *,
    doc_id: str = "doc-1",
    doc_name: str = "handbook.pdf",
    version: int = 1,
    page: int | None = 1,
    section: str | None = None,
    score: float = 0.8,
) -> Citation:
    return Citation(
        document_id=doc_id,
        document_name=doc_name,
        version=version,
        page=page,
        section=section,
        excerpt=text,
        confidence=score,
    )


def make_rerank_ref(provider: str, base_url: str, model_id: str, api_key: str = "") -> ModelRef:
    return ModelRef(
        id=uuid4(),
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        model_id=model_id,
        display_name=model_id,
    )


# ---------------------------------------------------------------------------
# 1. CJK + English tokenization & BM25 keyword search
# ---------------------------------------------------------------------------


def test_tokenize_handles_compound_ascii_cjk_bigrams_and_fillers():
    tokens = tokenize("请问 bge-m3 和 http_526 是什么？")
    assert "bge-m3" in tokens
    assert "bge" in tokens
    assert "m3" in tokens
    assert "http_526" in tokens
    assert "http" in tokens
    assert "526" in tokens
    # Single CJK character run ("和") is emitted directly.
    assert "和" in tokens
    # Question fillers ("请问", "是什么") are removed.
    assert "请问" not in tokens
    assert "是什" not in tokens
    assert "什么" not in tokens

    cjk_tokens = tokenize("智能旅游规划助手")
    assert cjk_tokens == ["智能", "能旅", "旅游", "游规", "规划", "划助", "助手"]


def test_bm25_search_matches_exact_chinese_entity_error_code_and_identifier():
    docs = [
        KeywordDoc("d1", "ops.md", 1, "网关返回 HTTP 526 Invalid SSL Certificate 错误，请检查源站证书链。"),
        KeywordDoc("d2", "arch.md", 1, "系统默认向量模型为 bge-m3，输出 1024 维余弦向量。"),
        KeywordDoc("d3", "thesis.pdf", 1, "本科毕业设计（论文）题目：智能旅游规划助手设计与实现。"),
        KeywordDoc("d4", "misc.md", 1, "普通 HTTP 请求支持重试和超时配置，与系统权限角色无关。"),
        KeywordDoc("d5", "ocr.pdf", 1, "HTTP 526 模糊扫描件内容", chunk_confidence=0.5),
    ]

    policy = EvidencePolicy(min_score=0.52, max_evidence=6)

    # Exact error code HTTP 526
    http_hits = bm25_search("HTTP 526", docs)
    assert http_hits[0].document_id == "d1"
    assert 0.70 <= http_hits[0].confidence <= 0.98
    assert policy.filter(http_hits, question="HTTP 526").citations[0].document_id == "d1"
    # Weak single-token incidental hit on "HTTP" only stays below 0.45.
    weak_http = [hit for hit in http_hits if hit.document_id == "d4"]
    assert not weak_http or weak_http[0].confidence < 0.45
    # Low-confidence OCR chunk (chunk_confidence < 0.7) is filtered out.
    assert all(hit.document_id != "d5" for hit in http_hits)

    # Compound identifier bge-m3
    id_hits = bm25_search("请问向量模型 bge-m3 是什么", docs)
    assert id_hits[0].document_id == "d2"
    assert id_hits[0].confidence >= 0.70

    # Exact Chinese entity
    zh_hits = bm25_search("请问智能旅游规划助手是什么？", docs)
    assert zh_hits[0].document_id == "d3"
    assert 0.70 <= zh_hits[0].confidence <= 0.98


def test_bm25_search_keeps_single_token_incidental_hit_below_evidence_floor():
    docs = [
        KeywordDoc("d1", "a.md", 1, "需求评审必须由产品经理、研发负责人与测试角色共同参与。"),
        KeywordDoc("d2", "b.md", 1, "后台支持多角色权限分配与菜单审计日志。"),
        KeywordDoc("d3", "c.md", 1, "缓存过期策略采用 LRU 与 TTL 结合。"),
    ]
    hits = bm25_search("需求评审需要哪些角色", docs)
    by_id = {hit.document_id: hit.confidence for hit in hits}
    assert by_id["d1"] >= 0.70
    assert by_id["d2"] < 0.45


# ---------------------------------------------------------------------------
# 2. VectorStore.keyword_search() scoping & pagination
# ---------------------------------------------------------------------------


def test_vector_store_keyword_search_empty_scope_short_circuits():
    class FailingClient:
        def scroll(self, *_args, **_kwargs):
            raise AssertionError("empty document_scope must return before scrolling Qdrant")

    store = VectorStore()
    store.client = FailingClient()

    results = asyncio.run(store.keyword_search("HTTP 526", OWNER, document_scope=[]))
    assert results == []


def test_vector_store_keyword_search_filters_scope_and_paginates():
    pages = [
        (
            [
                SimpleNamespace(
                    payload={
                        "document_id": "doc-1",
                        "document_name": "ops.md",
                        "version": 2,
                        "page": 1,
                        "section": "故障码",
                        "text": "HTTP 526 表示 Cloudflare 无法验证源站 SSL 证书。",
                        "confidence": 0.95,
                    }
                )
            ],
            "cursor-2",
        ),
        (
            [
                SimpleNamespace(
                    payload={
                        "document_id": "doc-1",
                        "document_name": "ops.md",
                        "version": 2,
                        "page": 2,
                        "section": "常规",
                        "text": "服务健康检查默认每 30 秒执行一次。",
                        "confidence": 1.0,
                    }
                )
            ],
            None,
        ),
    ]

    class PaginatingClient:
        def __init__(self) -> None:
            self.calls = []

        def scroll(self, collection, **kwargs):
            self.calls.append((collection, kwargs))
            return pages[len(self.calls) - 1]

    store = VectorStore()
    client = PaginatingClient()
    store.client = client

    hits = asyncio.run(
        store.keyword_search("HTTP 526", OWNER, document_scope=[("doc-1", 2)], limit=5)
    )

    assert len(client.calls) == 2
    assert client.calls[0][1]["offset"] is None
    assert client.calls[1][1]["offset"] == "cursor-2"
    filter_dump = client.calls[0][1]["scroll_filter"].model_dump(exclude_none=True)
    assert filter_dump["must"][0] == {"key": "owner_id", "match": {"value": str(OWNER)}}
    assert filter_dump["should"][0]["must"] == [
        {"key": "document_id", "match": {"value": "doc-1"}},
        {"key": "version", "match": {"value": 2}},
    ]
    assert len(hits) == 1
    assert hits[0].document_id == "doc-1"
    assert hits[0].version == 2
    assert hits[0].confidence >= 0.70


# ---------------------------------------------------------------------------
# 3. Weighted RRF fusion
# ---------------------------------------------------------------------------


def test_fuse_rrf_prioritizes_multi_channel_consensus_and_deduplicates():
    shared = make_citation("HTTP 526 源站证书校验失败", doc_id="d-shared", score=0.72)
    shared_kw = make_citation("HTTP 526 源站证书校验失败", doc_id="d-shared", score=0.86)
    vec_only = make_citation("证书配置概述", doc_id="d-vec", score=0.80)
    kw_only = make_citation("错误码列表包含 526", doc_id="d-kw", score=0.68)

    fused = fuse_rrf(
        {
            "vector": [vec_only, shared, vec_only],  # duplicate inside same channel
            "keyword": [shared_kw, kw_only],
        },
        weights={"vector": 1.0, "keyword": 1.0},
        k=60,
    )

    assert [c.citation.document_id for c in fused] == ["d-shared", "d-vec", "d-kw"]
    assert fused[0].sources == ("vector", "keyword")
    assert fused[0].best_score == 0.86
    assert fused[1].sources == ("vector",)


# ---------------------------------------------------------------------------
# 4. HybridReranker (OpenAI-compatible, Ollama, fallback, calibration)
# ---------------------------------------------------------------------------


def test_hybrid_reranker_calls_openai_compatible_endpoint_and_blends_scores():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.96},
                    {"index": 0, "relevance_score": 0.40},
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    ref = make_rerank_ref("openai_compatible", "https://api.example.com", "bge-reranker-v2-m3", "sk-test")
    reranker = HybridReranker(
        rerank_ref_provider=lambda: ref,
        client_factory=lambda **kw: httpx.AsyncClient(transport=transport, **kw),
    )

    c0 = FusedCandidate(make_citation("泛泛概述", doc_id="d0", score=0.75), ("vector",), 0.032, 0.75)
    c1 = FusedCandidate(make_citation("精准答案 HTTP 526", doc_id="d1", score=0.70), ("keyword",), 0.016, 0.70)

    outcome = asyncio.run(reranker.rerank("HTTP 526", [c0, c1], top_k=2))

    assert captured["url"] == "https://api.example.com/v1/rerank"
    assert captured["auth"] == "Bearer sk-test"
    assert captured["body"]["model"] == "bge-reranker-v2-m3"
    assert captured["body"]["documents"] == ["泛泛概述", "精准答案 HTTP 526"]
    assert captured["body"]["top_n"] == 2
    assert outcome.strategy == "model_rerank"
    assert outcome.model == "bge-reranker-v2-m3"
    assert outcome.fallback_reason is None
    assert [c.document_id for c in outcome.citations] == ["d1", "d0"]
    # d1: 0.75 * 0.96 + 0.25 * (0.016 / 0.032) = 0.72 + 0.125 = 0.845
    assert abs(outcome.citations[0].confidence - 0.845) < 1e-3


def test_hybrid_reranker_calls_ollama_endpoint_and_parses_data_field():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 0, "score": 0.88},
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    ref = make_rerank_ref("ollama", "http://localhost:11434/v1", "qllama/bge-reranker-v2-m3")
    reranker = HybridReranker(
        rerank_ref_provider=lambda: ref,
        client_factory=lambda **kw: httpx.AsyncClient(transport=transport, **kw),
    )

    c0 = FusedCandidate(make_citation("精确匹配段落", doc_id="d0", score=0.70), ("vector",), 0.016, 0.70)
    outcome = asyncio.run(reranker.rerank("精确匹配", [c0], top_k=5))

    assert captured["url"] == "http://localhost:11434/api/rerank"
    assert outcome.strategy == "model_rerank"
    assert outcome.model == "qllama/bge-reranker-v2-m3"
    assert len(outcome.citations) == 1
    assert outcome.citations[0].confidence == round(0.75 * 0.88 + 0.25 * 1.0, 4)


def test_hybrid_reranker_falls_back_cleanly_on_404_without_raising():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"})

    transport = httpx.MockTransport(handler)
    ref = make_rerank_ref("openai_compatible", "https://api.example.com/v1", "missing-reranker")
    reranker = HybridReranker(
        rerank_ref_provider=lambda: ref,
        client_factory=lambda **kw: httpx.AsyncClient(transport=transport, **kw),
    )

    c0 = FusedCandidate(
        make_citation("HTTP 526 证书错误排查步骤", doc_id="d0", score=0.74),
        ("vector", "keyword"),
        0.032,
        0.74,
    )
    outcome = asyncio.run(reranker.rerank("HTTP 526", [c0], top_k=3))

    assert outcome.strategy == "hybrid_lexical"
    assert outcome.model is None
    assert outcome.fallback_reason is not None
    assert "404" in outcome.fallback_reason
    assert len(outcome.citations) == 1
    assert outcome.citations[0].confidence > 0.74


def test_local_hybrid_reranker_preserves_low_relevance_floor_for_single_channel_noise():
    reranker = HybridReranker(rerank_ref_provider=lambda: None)
    weak = FusedCandidate(
        make_citation("unrelated thesis paragraph about weather", doc_id="d-noise", score=0.5038),
        ("vector",),
        1.0 / 61,
        0.5038,
    )

    outcome = asyncio.run(reranker.rerank("需求评审需要哪些角色", [weak], top_k=5))

    assert outcome.strategy == "hybrid_lexical"
    assert outcome.citations[0].confidence == 0.5038
    decision = EvidencePolicy(min_score=0.52, max_evidence=6).filter(
        outcome.citations, question="需求评审需要哪些角色"
    )
    assert decision.citations == []
    assert decision.reason == "low_relevance"


def test_local_hybrid_reranker_caps_boost_when_lexical_overlap_is_weak():
    reranker = HybridReranker(rerank_ref_provider=lambda: None)
    # Multi-source marginal cosine match with very weak lexical overlap (< 0.22)
    marginal = FusedCandidate(
        make_citation("星海商贸仓库发货规则与常规时效说明", doc_id="d-marginal", score=0.557),
        ("vector", "keyword"),
        0.032,
        0.557,
    )
    outcome = asyncio.run(
        reranker.rerank("星海商贸在欧洲德国法兰克福海外仓的截单时间是几点？", [marginal], top_k=5)
    )
    assert len(outcome.citations) == 1
    # Boost must be capped at <= 0.04 (no full +0.12 consensus inflation)
    assert outcome.citations[0].confidence <= round(0.557 + 0.04, 4)


def test_prune_reranked_citations_preserves_cross_document_diversity_and_prunes_same_doc_tail():
    citations = [
        make_citation("coldchain primary", doc_id="doc-cold", score=0.86),
        make_citation("coldchain strong 2", doc_id="doc-cold", score=0.78),
        make_citation("coldchain weak tail", doc_id="doc-cold", score=0.70),
        make_citation("after sales hit", doc_id="doc-sop", score=0.71),
        make_citation("vip rules hit", doc_id="doc-vip", score=0.69),
        make_citation("complaint hit", doc_id="doc-cmp", score=0.68),
        make_citation("fifth doc weak", doc_id="doc-5", score=0.68),
    ]

    kept = prune_reranked_citations(citations, top_k=6, min_evidence_score=0.52)

    kept_ids = [(c.document_id, c.confidence) for c in kept]
    # Rank 1 + strong same-doc chunk (>= 0.86 - 0.12 = 0.74) + top chunk from up to 4 distinct docs
    # (>= 0.86 - 0.18 = 0.68); weak same-doc tail (0.70 < 0.74) and 5th doc are pruned.
    assert kept_ids == [
        ("doc-cold", 0.86),
        ("doc-cold", 0.78),
        ("doc-sop", 0.71),
        ("doc-vip", 0.69),
        ("doc-cmp", 0.68),
    ]


# ---------------------------------------------------------------------------
# 5. MultiStrategyRetriever modes, fault tolerance & RetrievalReport
# ---------------------------------------------------------------------------


class StaticCatalog:
    def ready_document_scopes(self, owner_id, document_ids=None, knowledge_base_ids=None):
        return [("doc-1", 1)]


class FakeMultiStore:
    def __init__(
        self,
        *,
        vector_results=None,
        keyword_results=None,
        vector_error: Exception | None = None,
        keyword_error: Exception | None = None,
    ) -> None:
        self.vector_results = vector_results or []
        self.keyword_results = keyword_results or []
        self.vector_error = vector_error
        self.keyword_error = keyword_error
        self.vector_queries: list[str] = []
        self.keyword_queries: list[str] = []

    async def search(self, question, owner_id, document_scope=None):
        self.vector_queries.append(question)
        if self.vector_error is not None:
            raise self.vector_error
        return list(self.vector_results)

    async def keyword_search(self, question, owner_id, document_scope=None, limit=None):
        self.keyword_queries.append(question)
        if self.keyword_error is not None:
            raise self.keyword_error
        return list(self.keyword_results)


class FakeExpansionLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls = 0

    async def choose_chat_model(self):
        return "qwen3:4b", None

    async def chat(self, model, system, prompt):
        self.calls += 1
        return self.reply


def test_retriever_hybrid_keyword_vector_and_mqe_modes():
    shared = make_citation("bge-m3 向量维度 1024", doc_id="d-shared", score=0.72)
    vec_only = make_citation("模型配置说明", doc_id="d-vec", score=0.74)
    kw_only = make_citation("bge-m3 安装命令", doc_id="d-kw", score=0.68)

    # hybrid (default): vector + keyword, no LLM expansion call
    llm = FakeExpansionLLM("bge-m3 维度\n向量模型参数")
    store = FakeMultiStore(vector_results=[vec_only, shared], keyword_results=[shared, kw_only])
    retriever = MultiStrategyRetriever(
        store=store,
        llm=llm,
        catalog=StaticCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )

    hybrid_hits = asyncio.run(retriever.retrieve("bge-m3 向量维度", OWNER, strategy="hybrid"))
    assert store.vector_queries == ["bge-m3 向量维度"]
    assert store.keyword_queries == ["bge-m3 向量维度"]
    assert llm.calls == 0
    assert hybrid_hits[0].document_id == "d-shared"
    assert retriever.last_report is not None
    assert retriever.last_report.strategy == "hybrid"
    assert retriever.last_report.channels == {"vector": 2, "keyword": 2}
    assert retriever.last_report.fused_candidates == 3
    assert retriever.last_report.rerank_strategy == "hybrid_lexical"

    # keyword-only
    kw_store = FakeMultiStore(vector_results=[vec_only], keyword_results=[kw_only])
    kw_retriever = MultiStrategyRetriever(
        store=kw_store,
        llm=llm,
        catalog=StaticCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )
    kw_hits = asyncio.run(kw_retriever.retrieve("bge-m3", OWNER, strategy="keyword"))
    assert kw_store.vector_queries == []
    assert kw_store.keyword_queries == ["bge-m3"]
    assert [h.document_id for h in kw_hits] == ["d-kw"]
    assert kw_retriever.last_report.channels == {"keyword": 1}

    # vector-only
    vec_store = FakeMultiStore(vector_results=[vec_only], keyword_results=[kw_only])
    vec_retriever = MultiStrategyRetriever(
        store=vec_store,
        llm=llm,
        catalog=StaticCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )
    vec_hits = asyncio.run(vec_retriever.retrieve("模型配置", OWNER, strategy="vector"))
    assert vec_store.vector_queries == ["模型配置"]
    assert vec_store.keyword_queries == []
    assert [h.document_id for h in vec_hits] == ["d-vec"]
    assert vec_retriever.last_report.channels == {"vector": 1}

    # mqe mode invokes expansion and runs extra vector queries
    mqe_store = FakeMultiStore(vector_results=[shared], keyword_results=[kw_only])
    mqe_retriever = MultiStrategyRetriever(
        store=mqe_store,
        llm=llm,
        catalog=StaticCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )
    asyncio.run(mqe_retriever.retrieve("bge-m3", OWNER, strategy="mqe"))
    assert llm.calls == 1
    assert mqe_store.vector_queries == ["bge-m3", "bge-m3 维度", "向量模型参数"]
    assert mqe_store.keyword_queries == ["bge-m3"]
    assert mqe_retriever.last_report.expanded_queries == ["bge-m3 维度", "向量模型参数"]
    assert set(mqe_retriever.last_report.channels) == {"vector", "keyword", "mqe_1", "mqe_2"}


def test_retriever_tolerates_single_channel_failure_and_raises_when_all_fail():
    kw_hit = make_citation("HTTP 526 证书错误", doc_id="d-kw", score=0.82)
    partial_store = FakeMultiStore(
        vector_error=RuntimeError("embedding server down"),
        keyword_results=[kw_hit],
    )
    retriever = MultiStrategyRetriever(
        store=partial_store,
        catalog=StaticCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )

    hits = asyncio.run(retriever.retrieve("HTTP 526", OWNER, strategy="hybrid"))
    assert [h.document_id for h in hits] == ["d-kw"]
    assert retriever.last_report.channels == {"keyword": 1}

    broken_store = FakeMultiStore(
        vector_error=RuntimeError("qdrant offline"),
        keyword_error=RuntimeError("qdrant scroll offline"),
    )
    broken_retriever = MultiStrategyRetriever(
        store=broken_store,
        catalog=StaticCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )
    try:
        asyncio.run(broken_retriever.retrieve("HTTP 526", OWNER, strategy="hybrid"))
        raise AssertionError("expected error when all recall channels fail")
    except RuntimeError as exc:
        assert "qdrant offline" in str(exc)


def test_retriever_fails_closed_when_catalog_errors():
    class BrokenCatalog:
        def ready_document_scopes(self, *_args, **_kwargs):
            raise RuntimeError("db down")

    retriever = MultiStrategyRetriever(
        store=FakeMultiStore(),
        catalog=BrokenCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )
    try:
        asyncio.run(retriever.retrieve("anything", OWNER))
        raise AssertionError("expected CatalogUnavailableError")
    except CatalogUnavailableError:
        pass


# ---------------------------------------------------------------------------
# 6. Trace telemetry in graph.py, tools.py, agent.py, and QueryRequest model
# ---------------------------------------------------------------------------


def test_query_request_accepts_keyword_and_default_settings_is_hybrid():
    req = QueryRequest(question="HTTP 526", strategy="keyword")
    assert req.strategy == "keyword"
    fresh = Settings(_env_file=None)
    assert fresh.retrieval_strategy == "hybrid"
    assert fresh.retrieval_enable_query_expansion is False
    assert fresh.retrieval_rrf_k == 60
    assert fresh.retrieval_vector_weight == 1.0
    assert fresh.retrieval_keyword_weight == 1.0


def test_graph_retrieve_surfaces_multi_route_recall_and_rerank_telemetry(monkeypatch):
    async def fake_retrieve(self, query, owner_id, document_ids=None, strategy=None, knowledge_base_ids=None):
        self.last_report = RetrievalReport(
            strategy=strategy or "hybrid",
            channels={"vector": 6, "keyword": 4},
            expanded_queries=[],
            fused_candidates=7,
            rerank_strategy="model_rerank",
            rerank_model="bge-reranker-v2-m3",
            rerank_duration_ms=14,
        )
        return [make_citation("HTTP 526 表示源站 SSL 证书无效。", score=0.91)]

    monkeypatch.setattr("app.graph.MultiStrategyRetriever.retrieve", fake_retrieve)

    state = asyncio.run(
        retrieve(
            {
                "question": "HTTP 526 是什么？",
                "owner_id": OWNER,
                "document_ids": ["doc-1"],
                "strategy": "hybrid",
            }
        )
    )

    assert len(state["citations"]) == 1
    invocation = state["trace"][0].tool_calls[0]
    assert invocation.arguments["channels"] == {"vector": 6, "keyword": 4}
    assert invocation.arguments["rerank_strategy"] == "model_rerank"
    assert invocation.arguments["rerank_model"] == "bge-reranker-v2-m3"
    expected_summary = format_retrieval_summary(
        RetrievalReport(
            strategy="hybrid",
            channels={"vector": 6, "keyword": 4},
            expanded_queries=[],
            fused_candidates=7,
            rerank_strategy="model_rerank",
            rerank_model="bge-reranker-v2-m3",
            rerank_duration_ms=14,
        )
    )
    assert invocation.result.startswith(expected_summary)
    assert "HTTP 526 表示源站 SSL 证书无效。" in invocation.result


def test_agent_runner_surfaces_retrieval_telemetry_from_knowledge_search_tool():
    store = FakeMultiStore(
        vector_results=[make_citation("HTTP 526 源站证书校验失败", doc_id="d1", score=0.78)],
        keyword_results=[make_citation("HTTP 526 源站证书校验失败", doc_id="d1", score=0.84)],
    )
    retriever = MultiStrategyRetriever(
        store=store,
        catalog=StaticCatalog(),
        reranker=HybridReranker(rerank_ref_provider=lambda: None),
    )
    tool = KnowledgeSearchTool(retriever=retriever)

    class OneRoundClient:
        def __init__(self) -> None:
            self.turns = [
                {
                    "content": "先检索 HTTP 526。",
                    "tool_calls": [
                        {"id": "c1", "function": {"name": "search_knowledge", "arguments": {"query": "HTTP 526"}}}
                    ],
                },
                {"content": "HTTP 526 表示源站证书校验失败 [1]。", "tool_calls": []},
            ]

        async def choose_chat_model(self):
            return "qwen3:8b", None

        async def chat_tools(self, _model, _messages, _tools):
            return self.turns.pop(0)

    result = asyncio.run(
        AgentRunner(client=OneRoundClient(), tool=tool).run(
            "HTTP 526 是什么？", OWNER, strategy="hybrid"
        )
    )

    assert result.status == "answered"
    call = result.trace[0].tool_calls[0]
    assert call.arguments["retrieval"]["strategy"] == "hybrid"
    assert call.arguments["retrieval"]["channels"] == {"vector": 1, "keyword": 1}
    assert call.arguments["retrieval"]["rerank_strategy"] == "hybrid_lexical"
    assert "策略 hybrid" in call.result
    assert "向量 1 / 关键字 1" in call.result
