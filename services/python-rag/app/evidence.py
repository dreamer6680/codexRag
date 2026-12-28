"""Evidence relevance policy applied before answer generation."""
from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Literal

from .models import Citation
from .settings import settings

ConfidenceLevel = Literal["high", "medium", "low", "none"]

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
    def _distinctive_lexical_overlap(
        tokens: Sequence[str],
        excerpt: str,
        document_name: str = "",
    ) -> float:
        if not tokens or not excerpt:
            return 0.0
        lowered_e = excerpt.lower()
        ex_ascii = set(re.findall(r"[a-z0-9]+", lowered_e))
        ex_name_ascii = set(re.findall(r"[a-z0-9]+", f"{lowered_e} {document_name.lower()}"))
        ex_cjk = re.sub(r"[\W_a-z0-9]+", "", lowered_e)

        hits = 0.0
        total = 0.0
        missing_alpha_entity = False
        for token in tokens:
            is_alpha_entity = token[0].isascii() and any(ch.isalpha() for ch in token)
            weight = 1.5 if is_alpha_entity else 1.0
            total += weight
            if token[0].isascii():
                if token in ex_ascii:
                    hits += weight
                elif is_alpha_entity and token not in ex_name_ascii:
                    missing_alpha_entity = True
            elif token in ex_cjk:
                hits += weight

        ratio = (hits / total) if total > 0.0 else 0.0
        if missing_alpha_entity:
            ratio *= 0.65
        return ratio

    @classmethod
    def is_out_of_scope(
        cls,
        citations: Sequence[Citation],
        question: str,
        *,
        context_citations: Sequence[Citation] | None = None,
    ) -> bool:
        """Return True when top citations lack both distinctive lexical overlap and high score."""
        if not question or not citations:
            return False
        prefix_pool = context_citations if context_citations is not None else citations
        shared_prefix = cls._extract_shared_entity_prefix(question, prefix_pool)
        tokens = cls._distinctive_tokens(question, shared_prefix)
        if len(tokens) < 3:
            return False

        top_window = citations[:2]
        top_conf = max(item.confidence for item in top_window)
        best_overlap = max(
            cls._distinctive_lexical_overlap(tokens, item.excerpt, item.document_name)
            for item in top_window
        )
        if best_overlap < 0.22 and top_conf < 0.66:
            return True
        if best_overlap <= 0.25 and top_conf < 0.64:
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
