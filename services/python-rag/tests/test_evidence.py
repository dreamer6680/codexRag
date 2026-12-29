from app.evidence import EvidencePolicy
from app.models import Citation


def citation(score: float, text: str) -> Citation:
    return Citation(
        document_id="doc-1",
        document_name="document.pdf",
        version=1,
        excerpt=text,
        confidence=score,
    )


def test_rejects_candidates_when_best_similarity_is_below_minimum():
    decision = EvidencePolicy(min_score=0.52, max_evidence=6).filter(
        [citation(0.5038, "generic requirements text"), citation(0.49, "other text")]
    )

    assert decision.citations == []
    assert decision.confidence == "none"
    assert decision.reason == "low_relevance"


def test_keeps_only_relevant_candidates_and_caps_final_evidence():
    candidates = [citation(0.80 - index * 0.01, f"evidence {index}") for index in range(10)]

    decision = EvidencePolicy(min_score=0.52, max_evidence=6).filter(candidates)

    assert len(decision.citations) == 6
    assert all(item.confidence >= 0.52 for item in decision.citations)
    assert decision.confidence == "high"
    assert decision.reason is None


def test_confidence_is_conservative_across_all_returned_evidence():
    decision = EvidencePolicy(min_score=0.52, max_evidence=6).filter(
        [citation(0.80, "strong"), citation(0.55, "weak")]
    )

    assert decision.confidence == "low"


def test_reports_low_confidence_for_barely_relevant_evidence():
    decision = EvidencePolicy(min_score=0.52, max_evidence=6).filter(
        [citation(0.56, "direct but weak evidence")]
    )

    assert len(decision.citations) == 1
    assert decision.confidence == "low"


def test_exact_question_terms_break_close_vector_score_ties():
    abstract = citation(0.5674, "毕业论文关键词：智能旅游规划、向量语义检索、Workflow")
    title_page = citation(0.5632, "本科毕业设计（论文） 题 目：智能旅游规划助手设计与实现")

    decision = EvidencePolicy(min_score=0.52, max_evidence=6).filter(
        [abstract, title_page], question="这篇毕业论文的题目是什么？"
    )

    assert decision.citations[0] == title_page


def test_english_lexical_overlap_respects_word_boundaries():
    # Cross-word bigrams like "wt" ("hoW To") or "od" ("tO Deploy") must not match.
    assert EvidencePolicy._lexical_overlap("how to deploy", "wtod unrelated") == 0.0
    assert EvidencePolicy._lexical_overlap("how to deploy", "deploy steps") == 1 / 3


def test_out_of_scope_refuses_unmatched_explicit_acronym_and_year():
    policy = EvidencePolicy(min_score=0.52, max_evidence=6)
    phone_chunk = Citation(
        document_id="doc-compliance",
        document_name="06_compliance_ocr_appendix.md",
        version=1,
        excerpt="# 星海商贸《合规附录》\n对外展示时客户手机号必须脱敏为前3后4格式。",
        confidence=0.68,
    )
    decision_ceo = policy.filter([phone_chunk], question="星海商贸CEO的私人手机号码是多少？")
    assert decision_ceo.citations == []
    assert decision_ceo.reason == "insufficient_evidence"

    list_chunk = Citation(
        document_id="doc-promo",
        document_name="03_promotions_vip_handbook.md",
        version=1,
        excerpt="# 星海商贸《会员手册》\n异常套利风控与黑名单冻结规则。",
        confidence=0.64,
    )
    decision_ipo = policy.filter(
        [list_chunk],
        question="星海商贸2027年上市IPO的具体承销商名单是什么？",
    )
    assert decision_ipo.citations == []
    assert decision_ipo.reason == "insufficient_evidence"

    # Matching explicit acronym (VIP) must NOT be refused.
    vip_chunk = Citation(
        document_id="doc-vip",
        document_name="03_promotions_vip_handbook.md",
        version=1,
        excerpt="# 星海商贸《会员手册》\nVIP会员享92折与全场免邮权益。",
        confidence=0.67,
    )
    decision_vip = policy.filter([vip_chunk], question="VIP会员享有哪些基础折扣和免邮权益？")
    assert len(decision_vip.citations) == 1
    assert decision_vip.reason is None


def test_out_of_scope_refuses_unmatched_subject_qualifier_before_de():
    policy = EvidencePolicy(min_score=0.52, max_evidence=6)
    domestic_cutoff = Citation(
        document_id="doc-warehouse",
        document_name="02_warehouse_coldchain_rules.md",
        version=1,
        excerpt=(
            "# 星海商贸《仓储与冷链规则》\n"
            "普通标品当日发货截单时间为16:30，生鲜冷链商品当日发货截单时间为14:00。"
        ),
        confidence=0.66,
    )
    decision = policy.filter(
        [domestic_cutoff],
        question="星海商贸在欧洲德国法兰克福海外仓的截单时间是几点？",
    )
    assert decision.citations == []
    assert decision.reason == "insufficient_evidence"


def test_out_of_scope_refuses_unmatched_coordinated_entity_pair():
    policy = EvidencePolicy(min_score=0.52, max_evidence=6)
    order_chunk = Citation(
        document_id="doc-promo",
        document_name="03_promotions_vip_handbook.md",
        version=1,
        excerpt="# 星海商贸《会员手册》\n订单结算时遵循先满减、后会员折扣、再抵扣优惠券与积分的顺序。",
        confidence=0.61,
    )
    decision = policy.filter(
        [order_chunk],
        question="星海商贸支持使用比特币或以太坊结算订单吗？",
    )
    assert decision.citations == []
    assert decision.reason == "insufficient_evidence"


def test_colloquial_paraphrases_with_real_domain_hits_pass_through():
    policy = EvidencePolicy(min_score=0.52, max_evidence=6)

    # Paraphrase 1: sliding bigrams inflate denominator (3/15 = 0.20), but hits 3 real tokens
    battery_chunk = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=2,
        excerpt=(
            "电池鼓包或过热异常严禁寄回仓库，核验照片后直接全额退款并指引就地环保处置。"
        ),
        confidence=0.574,
    )
    decision_battery = policy.filter(
        [battery_chunk],
        question="移动电源鼓包发烫了还能让买家寄回仓库吗？应该怎么赔？",
    )
    assert len(decision_battery.citations) == 1
    assert decision_battery.reason is None

    # Paraphrase 2: true hit appears at rank 3 in top_window = citations[:3]
    c1 = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=2,
        excerpt="退货运费险赔付说明与物流凭证规则。",
        confidence=0.588,
    )
    c2 = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=2,
        excerpt="单价高于39元的非生鲜商品禁止未经核实同意。",
        confidence=0.575,
    )
    c3 = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=2,
        excerpt="仅退款适用场景：未发货取消、冷链严重变质无法寄回、单价低于39元小额破损。",
        confidence=0.562,
    )
    decision_refund = policy.filter(
        [c1, c2, c3],
        question="哪些场景允许客户不用把货寄回来就直接退钱？",
    )
    assert len(decision_refund.citations) == 3
    assert decision_refund.reason is None


def test_out_of_scope_refuses_greetings_and_strips_synthetic_context_labels():
    policy = EvidencePolicy(min_score=0.52, max_evidence=6)
    sop_chunk = Citation(
        document_id="doc-sop",
        document_name="01_after_sales_sop_v2.md",
        version=2,
        excerpt="## [XH-018] 缺货换货替代方案 若换货SKU当前无可用库存，客服须在4小时内联系客户。常规售后问题处理标准。",
        confidence=0.56,
    )

    direct = policy.filter([sop_chunk], question="你好")
    assert direct.citations == []
    assert direct.reason == "insufficient_evidence"

    labeled = policy.filter([sop_chunk], question="最近问题：你好\n当前问题：你好")
    assert labeled.citations == []
    assert labeled.reason == "insufficient_evidence"

    short_irrelevant = policy.filter([sop_chunk], question="天气真好")
    assert short_irrelevant.citations == []
    assert short_irrelevant.reason == "insufficient_evidence"
