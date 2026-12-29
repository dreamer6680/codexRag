"""Evidence relevance policy applied before answer generation."""
from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Literal

from .chat_context import is_chitchat_utterance
from .models import Citation
from .settings import settings

ConfidenceLevel = Literal["high", "medium", "low", "none"]

_SYNTHETIC_CONTEXT_LABEL_RE = re.compile(
    r"(?:^|\n)\s*(?:会话摘要|较早对话摘要|最近问题|当前问题)\s*[：:]\s*"
)

_DISTINCTIVE_FILLERS: tuple[str, ...] = (
    "是什么",
    "有哪些",
    "为什么",
    "多少钱",
    "多少天",
    "多少",
    "什么",
    "哪些",
    "请问",
    "怎么",
    "如何",
    "是否",
    "可以",
    "能否",
    "一下",
    "这篇",
    "这个",
    "那个",
    "需要",
    "应该",
    "分别",
    "具体",
    "以及",
    "或者",
    "如果",
    "还是",
    "旗下",
    "关于",
    "目前",
    "现在",
    "一般",
    "通常",
    "支持",
    "使用",
    "吗",
    "呢",
    "啊",
    "吧",
    "的",
    "了",
    "在",
    "和",
    "与",
    "或",
    "是",
    "有",
)
_DISTINCTIVE_FILLER_RE = re.compile(
    "|".join(re.escape(w) for w in sorted(_DISTINCTIVE_FILLERS, key=len, reverse=True))
)
_DISTINCTIVE_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")
_LEADING_FILLER_RE = re.compile(r"^(?:请问|关于|目前|现在|在|根据|按照)\s*")
_H1_ENTITY_RE = re.compile(r"^#\s*([\u4e00-\u9fff]{2,8})(?=[《【(\s])", re.MULTILINE)

# Explicit uppercase ASCII acronyms (>=2 letters, e.g. CEO/IPO) or 4-digit years (20xx)
_EXPLICIT_IDENTIFIER_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{2,}(?![A-Za-z0-9])|(?<!\d)20\d{2}(?!\d)"
)
_GENERIC_ACRONYMS: frozenset[str] = frozenset({"SOP", "FAQ", "PDF", "APP", "OK"})

# Subject-qualifier extraction before "的"
_QUALIFIER_LEADING_RE = re.compile(
    r"^(?:请问|关于|目前|现在|在|根据|按照|如果|若|当|针对|对于|旗下)\s*"
)
_QUALIFIER_CLAUSE_SPLIT_RE = re.compile(r"[，,。？?！!；;：:、]")
_QUALIFIER_GENERIC_TERMS: tuple[str, ...] = (
    "是什么",
    "有哪些",
    "为什么",
    "多少钱",
    "多少天",
    "多少",
    "什么",
    "哪些",
    "请问",
    "怎么",
    "如何",
    "是否",
    "可以",
    "能否",
    "常规",
    "标品",
    "商品",
    "客户",
    "买家",
    "用户",
    "订单",
    "公司",
    "企业",
    "系统",
    "平台",
    "问题",
    "情况",
    "目前",
    "现在",
    "现行",
    "一般",
    "通常",
    "所有",
    "全部",
    "每个",
    "每笔",
    "单笔",
    "一笔",
    "多件",
    "旗下",
    "使用",
    "支持",
    "或者",
    "以及",
    "关于",
    "如果",
    "这个",
    "那个",
    "这篇",
    "具体",
    "分别",
    "需要",
    "应该",
)
_QUALIFIER_GENERIC_RE = re.compile(
    "|".join(re.escape(w) for w in sorted(_QUALIFIER_GENERIC_TERMS, key=len, reverse=True))
)
_COORDINATED_ENTITY_RE = re.compile(
    r"([\u4e00-\u9fff]{2,6})(?:或者|或|和|以及)([\u4e00-\u9fff]{2,6})"
)


@dataclass(frozen=True)
class EvidenceDecision:
    citations: list[Citation]
    confidence: ConfidenceLevel
    reason: str | None = None


class EvidencePolicy:
    def __init__(
        self,
        min_score: float,
        max_evidence: int,
        medium_score: float = 0.60,
        high_score: float = 0.70,
    ) -> None:
        self.min_score = min_score
        self.max_evidence = max_evidence
        self.medium_score = medium_score
        self.high_score = high_score

    @staticmethod
    def _lexical_overlap(question: str, excerpt: str) -> float:
        lowered_q = question.lower()
        lowered_e = excerpt.lower()
        ascii_tokens = {word for word in re.findall(r"[a-z0-9]+", lowered_q) if len(word) >= 2}
        excerpt_ascii = set(re.findall(r"[a-z0-9]+", lowered_e))

        cjk_q = re.sub(r"[\W_a-z0-9]+", "", lowered_q)
        for phrase in ("请问", "这篇", "是什么", "有哪些", "需要", "哪些", "如何", "为什么", "的"):
            cjk_q = cjk_q.replace(phrase, "")
        cjk_e = re.sub(r"[\W_a-z0-9]+", "", lowered_e)
        cjk_grams = {cjk_q[index : index + 2] for index in range(max(0, len(cjk_q) - 1))}

        total = len(ascii_tokens) + len(cjk_grams)
        if not total:
            return 0.0
        hits = sum(token in excerpt_ascii for token in ascii_tokens)
        hits += sum(gram in cjk_e for gram in cjk_grams)
        return hits / total

    @staticmethod
    def _extract_shared_entity_prefix(
        question: str,
        citations: Sequence[Citation],
    ) -> str:
        """Detect a shared tenant/org prefix at the start of `question` (e.g. brand name)."""
        if not question or not citations:
            return ""
        cleaned = _LEADING_FILLER_RE.sub("", question.strip())
        match = re.match(r"^([\u4e00-\u9fff]{2,6})", cleaned)
        if not match:
            return ""
        lead = match.group(1)

        # 1) Matches a Markdown H1 document brand/org prefix (e.g. `# 星海商贸《...》`)
        h1_entities: set[str] = set()
        for item in citations:
            for h_match in _H1_ENTITY_RE.finditer(item.excerpt):
                h1_entities.add(h_match.group(1))
        for length in range(min(len(lead), 6), 1, -1):
            candidate = lead[:length]
            if candidate in h1_entities:
                return candidate

        # 2) Appears across >= 2 distinct documents (>= 50% of docs) or >= 60% of >= 4 chunks
        distinct_docs = {item.document_id for item in citations}
        if len(distinct_docs) >= 2:
            for length in range(min(len(lead), 6), 2, -1):
                candidate = lead[:length]
                matching_docs = {item.document_id for item in citations if candidate in item.excerpt}
                if len(matching_docs) >= 2 and (len(matching_docs) / len(distinct_docs)) >= 0.5:
                    return candidate
        if len(citations) >= 4:
            for length in range(min(len(lead), 6), 2, -1):
                candidate = lead[:length]
                matching_chunks = sum(1 for item in citations if candidate in item.excerpt)
                if (matching_chunks / len(citations)) >= 0.6:
                    return candidate
        return ""

    @staticmethod
    def _distinctive_tokens(question: str, shared_prefix: str = "") -> list[str]:
        q = question
        if shared_prefix and shared_prefix in q:
            q = q.replace(shared_prefix, " ")
        cleaned = _DISTINCTIVE_FILLER_RE.sub(" ", q.lower())
        tokens: list[str] = []
        for match in _DISTINCTIVE_TOKEN_RE.finditer(cleaned):
            piece = match.group(0)
            if piece[0].isascii():
                if len(piece) >= 2:
                    tokens.append(piece)
            elif len(piece) >= 2:
                tokens.extend(piece[idx : idx + 2] for idx in range(len(piece) - 1))
        return list(dict.fromkeys(tokens))

    @staticmethod
    def _distinctive_match_stats(
        tokens: Sequence[str],
        excerpt: str,
        document_name: str = "",
    ) -> tuple[float, int]:
        if not tokens or not excerpt:
            return 0.0, 0
        lowered_e = excerpt.lower()
        ex_ascii = set(re.findall(r"[a-z0-9]+", lowered_e))
        ex_name_ascii = set(re.findall(r"[a-z0-9]+", f"{lowered_e} {document_name.lower()}"))
        ex_cjk = re.sub(r"[\W_a-z0-9]+", "", lowered_e)

        hits = 0.0
        total = 0.0
        matched_count = 0
        missing_alpha_entity = False
        for token in tokens:
            is_alpha_entity = token[0].isascii() and any(ch.isalpha() for ch in token)
            weight = 1.5 if is_alpha_entity else 1.0
            total += weight
            if token[0].isascii():
                if token in ex_ascii:
                    hits += weight
                    matched_count += 1
                elif is_alpha_entity and token not in ex_name_ascii:
                    missing_alpha_entity = True
            elif token in ex_cjk:
                hits += weight
                matched_count += 1

        ratio = (hits / total) if total > 0.0 else 0.0
        if missing_alpha_entity:
            ratio *= 0.65
        return ratio, matched_count

    @classmethod
    def _distinctive_lexical_overlap(
        cls,
        tokens: Sequence[str],
        excerpt: str,
        document_name: str = "",
    ) -> float:
        ratio, _ = cls._distinctive_match_stats(tokens, excerpt, document_name)
        return ratio

    @staticmethod
    def _has_unmatched_explicit_identifier(
        question: str,
        top_window: Sequence[Citation],
    ) -> bool:
        """Return True if an explicit uppercase acronym (e.g. CEO/IPO) or 4-digit year has 0 hits."""
        identifiers = [
            ident
            for ident in _EXPLICIT_IDENTIFIER_RE.findall(question)
            if ident not in _GENERIC_ACRONYMS
        ]
        if not identifiers:
            return False
        window_text = " ".join(f"{item.excerpt} {item.document_name}" for item in top_window).lower()
        window_ascii = set(re.findall(r"[a-z0-9]+", window_text))
        return any(ident.lower() not in window_ascii for ident in identifiers)

    @staticmethod
    def _has_unmatched_subject_qualifier(
        question: str,
        shared_prefix: str,
        top_window: Sequence[Citation],
    ) -> bool:
        """Return True when a distinctive CJK subject qualifier before '的' has 0 hits in top_window."""
        q = question.strip()
        if shared_prefix and shared_prefix in q:
            q = q.replace(shared_prefix, " ", 1)
        q = _QUALIFIER_LEADING_RE.sub("", q.strip())
        if "的" not in q:
            return False

        parts = q.split("的")
        best_left = ""
        for segment in parts[:-1]:
            clause = _QUALIFIER_CLAUSE_SPLIT_RE.split(segment)[-1].strip()
            clause = _QUALIFIER_LEADING_RE.sub("", clause).strip()
            cjk_only = re.sub(r"[^\u4e00-\u9fff]+", "", clause)
            if len(cjk_only) >= 4:
                best_left = clause
                break
        if not best_left:
            return False

        cleaned = _QUALIFIER_GENERIC_RE.sub(" ", best_left.lower())
        cjk_tokens: list[str] = []
        ascii_tokens: list[str] = []
        for match in _DISTINCTIVE_TOKEN_RE.finditer(cleaned):
            piece = match.group(0)
            if piece[0].isascii():
                if len(piece) >= 2:
                    ascii_tokens.append(piece)
            elif len(piece) >= 2:
                cjk_tokens.extend(piece[idx : idx + 2] for idx in range(len(piece) - 1))

        cjk_tokens = list(dict.fromkeys(cjk_tokens))
        if len(cjk_tokens) < 2:
            return False

        window_text = " ".join(f"{item.excerpt} {item.document_name}" for item in top_window).lower()
        window_cjk = re.sub(r"[\W_a-z0-9]+", "", window_text)
        if any(token in window_cjk for token in cjk_tokens):
            return False
        if ascii_tokens:
            window_ascii = set(re.findall(r"[a-z0-9]+", window_text))
            if any(token in window_ascii for token in ascii_tokens):
                return False
        return True

    @staticmethod
    def _has_unmatched_coordinated_pair(
        question: str,
        shared_prefix: str,
        top_window: Sequence[Citation],
    ) -> bool:
        """Return True when a coordinated CJK entity pair ('X或Y' / 'X和Y') has 0 hits on both sides."""
        q = question.strip()
        if shared_prefix and shared_prefix in q:
            q = q.replace(shared_prefix, " ", 1)
        window_text = " ".join(f"{item.excerpt} {item.document_name}" for item in top_window).lower()
        window_cjk = re.sub(r"[\W_a-z0-9]+", "", window_text)

        for match in _COORDINATED_ENTITY_RE.finditer(q):
            left, right = match.group(1), match.group(2)
            l_core = left[-3:] if len(left) >= 3 else left
            r_core = right[:3] if len(right) >= 3 else right
            l_grams = [l_core[idx : idx + 2] for idx in range(len(l_core) - 1)]
            r_grams = [r_core[idx : idx + 2] for idx in range(len(r_core) - 1)]
            if (
                l_grams
                and r_grams
                and not any(gram in window_cjk for gram in l_grams)
                and not any(gram in window_cjk for gram in r_grams)
            ):
                return True
        return False

    @classmethod
    def is_out_of_scope(
        cls,
        citations: Sequence[Citation],
        question: str,
        *,
        context_citations: Sequence[Citation] | None = None,
    ) -> bool:
        """Return True when top citations fail acronym/subject guards or lack lexical & score support."""
        if not question or not citations:
            return False
        cleaned_question = _SYNTHETIC_CONTEXT_LABEL_RE.sub(" ", question).strip()
        if not cleaned_question:
            return False
        if is_chitchat_utterance(cleaned_question):
            return True

        prefix_pool = context_citations if context_citations is not None else citations
        shared_prefix = cls._extract_shared_entity_prefix(cleaned_question, prefix_pool)
        top_window = citations[:3]
        top_conf = max(item.confidence for item in top_window)

        # Check A: Unmatched explicit uppercase acronym (e.g. CEO/IPO) or 4-digit year (e.g. 2027)
        if top_conf < 0.80 and cls._has_unmatched_explicit_identifier(cleaned_question, top_window):
            return True

        # Check B: Unmatched subject qualifier before "的" (e.g. wrong location/business entity)
        if top_conf < 0.78 and cls._has_unmatched_subject_qualifier(
            cleaned_question, shared_prefix, top_window
        ):
            return True

        tokens = cls._distinctive_tokens(cleaned_question, shared_prefix)
        if not tokens:
            return top_conf < 0.72

        stats = [
            cls._distinctive_match_stats(tokens, item.excerpt, item.document_name)
            for item in top_window
        ]
        best_overlap = max(ratio for ratio, _ in stats)
        best_matched_count = max(count for _, count in stats)

        if len(tokens) < 3:
            return best_matched_count == 0 and top_conf < 0.66

        # Check C: Coordinated entity pair ("X或Y" / "X和Y") with 0 hits on both branches
        if (
            best_overlap <= 0.25
            and top_conf < 0.72
            and cls._has_unmatched_coordinated_pair(cleaned_question, shared_prefix, top_window)
        ):
            return True

        # Legitimate colloquial paraphrases hitting >= 2 real domain tokens in top-3
        # with zero unmatched acronyms/qualifiers/coordinated subjects should pass through.
        if best_matched_count >= 2 and top_conf >= 0.54:
            return False

        if best_overlap < 0.14 and top_conf < 0.62:
            return True
        if best_matched_count == 0 and top_conf < 0.66:
            return True
        return False

    def filter(self, citations: list[Citation], question: str = "") -> EvidenceDecision:
        relevant = [item for item in citations if item.confidence >= self.min_score]
        if question:
            relevant.sort(
                key=lambda item: item.confidence + 0.08 * self._lexical_overlap(question, item.excerpt),
                reverse=True,
            )
        selected = relevant[: self.max_evidence]
        if not selected:
            return EvidenceDecision([], "none", "low_relevance")

        if question and self.is_out_of_scope(selected, question, context_citations=citations):
            return EvidenceDecision([], "none", "insufficient_evidence")

        return EvidenceDecision(selected, self.confidence_for(selected))

    def confidence_for(self, citations: list[Citation]) -> ConfidenceLevel:
        if not citations:
            return "none"
        lowest_score = min(item.confidence for item in citations)
        if lowest_score >= self.high_score:
            confidence: ConfidenceLevel = "high"
        elif lowest_score >= self.medium_score:
            confidence = "medium"
        else:
            confidence = "low"
        return confidence


def policy_from_settings() -> EvidencePolicy:
    return EvidencePolicy(
        min_score=settings.retrieval_min_evidence_score,
        max_evidence=settings.retrieval_max_evidence,
        medium_score=settings.retrieval_medium_confidence_score,
        high_score=settings.retrieval_high_confidence_score,
    )
