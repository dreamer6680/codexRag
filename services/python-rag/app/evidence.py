"""Evidence relevance policy applied before answer generation."""
from dataclasses import dataclass
import re
from typing import Literal

from .models import Citation
from .settings import settings

ConfidenceLevel = Literal["high", "medium", "low", "none"]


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
