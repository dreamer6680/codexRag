"""Context construction with deduplication and a hard prompt-size budget."""
from difflib import SequenceMatcher
import re

from .models import Citation

_YAML_FRONTMATTER_RE = re.compile(
    r"^\ufeff?\s*---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)",
    re.DOTALL,
)
_NEAR_DUP_OVERLAP_THRESHOLD = 0.8
_MIN_CROSS_PAGE_OVERLAP_CHARS = 16


def clean_excerpt(text: str) -> str:
    """Strip leading YAML frontmatter and collapse excess whitespace."""
    if not text:
        return ""
    match = _YAML_FRONTMATTER_RE.match(text)
    if match and len(match.group(1)) <= 1500 and (":" in match.group(1) or not match.group(1).strip()):
        text = text[match.end() :]
    return " ".join(text.split())


def is_near_duplicate_excerpt(
    candidate: str,
    existing: str,
    threshold: float = _NEAR_DUP_OVERLAP_THRESHOLD,
) -> bool:
    """Return True if candidate is identical to or >threshold covered by existing."""
    if not candidate or not existing:
        return False
    if candidate == existing or candidate in existing:
        return True
    match = SequenceMatcher(None, candidate, existing, autojunk=False).find_longest_match(
        0, len(candidate), 0, len(existing)
    )
    return (match.size / len(candidate)) > threshold


def has_near_duplicate_in_doc(
    citation: Citation,
    normalized: str,
    selected_by_doc: dict[tuple[str, int], list[tuple[int | None, str | None, str]]],
    threshold: float = _NEAR_DUP_OVERLAP_THRESHOLD,
) -> bool:
    """Check whether normalized excerpt duplicates an already-selected chunk from the same doc."""
    prev_entries = selected_by_doc.get((citation.document_id, citation.version))
    if not prev_entries:
        return False
    for prev_page, prev_section, prev_text in prev_entries:
        same_loc = prev_page == citation.page and prev_section == citation.section
        if not same_loc and min(len(normalized), len(prev_text)) < _MIN_CROSS_PAGE_OVERLAP_CHARS:
            continue
        if is_near_duplicate_excerpt(normalized, prev_text, threshold=threshold):
            return True
    return False


class ContextBuilder:
    def __init__(self, max_chars: int) -> None:
        self.max_chars = max_chars

    def build(self, citations: list[Citation]) -> tuple[str, list[Citation]]:
        blocks: list[str] = []
        selected: list[Citation] = []
        seen: set[tuple[str, int, int | None, str | None, str]] = set()
        selected_by_doc: dict[tuple[str, int], list[tuple[int | None, str | None, str]]] = {}
        used = 0
        for citation in citations:
            normalized = clean_excerpt(citation.excerpt)
            key = (
                citation.document_id,
                citation.version,
                citation.page,
                citation.section,
                normalized,
            )
            if not normalized or key in seen:
                continue
            if has_near_duplicate_in_doc(citation, normalized, selected_by_doc):
                continue
            label = len(selected) + 1
            block = f"[{label}] {normalized}"
            remaining = self.max_chars - used
            if remaining <= 4:
                break
            if len(block) > remaining:
                block = block[: remaining - 1] + "…"
            blocks.append(block)
            selected.append(citation)
            seen.add(key)
            selected_by_doc.setdefault((citation.document_id, citation.version), []).append(
                (citation.page, citation.section, normalized)
            )
            used += len(block) + 2
        return "\n\n".join(blocks), selected
