"""Continuous evidence numbering and anti-loop notices for multi-capability agent runs.

Prefix conventions (shared across platform):
- S: Knowledge base / RAG chunks (S1, S2, ...)
- D: Structured business data rows / aggregations (D1, D2, ...)
- T: External connector / MCP / HTTP tool outputs (T1, T2, ...)
- W: Workflow / HITL action records (W1, W2, ...)
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

EvidencePrefix = Literal["S", "D", "T", "W"]
VALID_PREFIXES: frozenset[str] = frozenset({"S", "D", "T", "W"})


@dataclass(frozen=True, slots=True)
class EvidenceEntry:
    id: str
    prefix: EvidencePrefix
    item: Any
    dedup_key: str | None = None


def format_no_new_notice(repeated_ids: Sequence[str] = ()) -> str:
    """Return an anti-loop notice when a tool call yields only previously seen evidence."""
    cleaned = [str(eid).strip() for eid in repeated_ids if str(eid).strip()]
    if cleaned:
        refs = "、".join(f"[{eid}]" for eid in cleaned[:8])
        suffix = f" 等共 {len(cleaned)} 条" if len(cleaned) > 8 else ""
        return (
            f"本次查询未获得新证据（仅重复命中已有证据 {refs}{suffix}）。"
            "请勿重复执行相同查询；请直接基于已有证据作答、切换检索/筛选角度，或明确说明证据不足。"
        )
    return (
        "本次查询未获得任何新证据。"
        "请勿重复执行相同查询；请基于已有证据作答、调整查询条件，或明确说明当前数据/文档中未找到相关信息。"
    )


def format_truncation_notice(
    requested: int,
    returned: int,
    cap: int,
    hidden: int,
) -> str:
    """Return a clear truncation notice so the agent refines filters instead of looping."""
    hidden_count = max(0, hidden)
    return (
        f"结果已按上限截断：匹配/请求 {requested} 条，已返回 {returned} 条（单次上限 {cap} 条），"
        f"另有 {hidden_count} 条未展开。如需统计总量请使用聚合查询（count/sum/avg），"
        "或增加过滤条件缩小范围，勿盲目重复拉取。"
    )


@dataclass
class EvidencePool:
    """Per-run evidence registry maintaining continuous prefix counters and deduplication."""

    _counters: dict[str, int] = field(default_factory=lambda: {p: 0 for p in VALID_PREFIXES})
    _entries: dict[str, EvidenceEntry] = field(default_factory=dict)
    _order: list[str] = field(default_factory=list)
    _dedup_index: dict[tuple[str, str], str] = field(default_factory=dict)

    def add(
        self,
        prefix: str,
        item: Any,
        dedup_key: str | None = None,
    ) -> tuple[str, bool]:
        """Register an evidence item under ``prefix`` and return ``(evidence_id, is_new)``."""
        norm_prefix = prefix.strip().upper()
        if norm_prefix not in VALID_PREFIXES:
            raise ValueError(
                f"Invalid evidence prefix {prefix!r}; expected one of {sorted(VALID_PREFIXES)}"
            )

        norm_key: str | None = None
        if dedup_key is not None:
            norm_key = str(dedup_key)
            existing = self._dedup_index.get((norm_prefix, norm_key))
            if existing is not None:
                return existing, False

        self._counters[norm_prefix] += 1
        evidence_id = f"{norm_prefix}{self._counters[norm_prefix]}"
        entry = EvidenceEntry(
            id=evidence_id,
            prefix=norm_prefix,  # type: ignore[arg-type]
            item=item,
            dedup_key=norm_key,
        )
        self._entries[evidence_id] = entry
        self._order.append(evidence_id)
        if norm_key is not None:
            self._dedup_index[(norm_prefix, norm_key)] = evidence_id
        return evidence_id, True

    def add_batch(
        self,
        prefix: str,
        items: Iterable[Any],
        key_fn: Callable[[Any], str | None] | None = None,
    ) -> tuple[list[tuple[str, Any]], list[str]]:
        """Register multiple items, returning ``(new_items, repeated_ids)``."""
        new_items: list[tuple[str, Any]] = []
        repeated_ids: list[str] = []
        for item in items:
            key = key_fn(item) if key_fn is not None else None
            eid, is_new = self.add(prefix, item, dedup_key=key)
            if is_new:
                new_items.append((eid, item))
            else:
                repeated_ids.append(eid)
        return new_items, repeated_ids

    def get(self, evidence_id: str) -> EvidenceEntry | None:
        return self._entries.get(evidence_id)

    def items(self, prefix: str | None = None) -> list[EvidenceEntry]:
        if prefix is None:
            return [self._entries[eid] for eid in self._order]
        norm_prefix = prefix.strip().upper()
        return [
            self._entries[eid]
            for eid in self._order
            if self._entries[eid].prefix == norm_prefix
        ]

    def count(self, prefix: str | None = None) -> int:
        if prefix is None:
            return len(self._order)
        norm_prefix = prefix.strip().upper()
        return self._counters.get(norm_prefix, 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "counts": dict(self._counters),
            "entries": [
                {
                    "id": self._entries[eid].id,
                    "prefix": self._entries[eid].prefix,
                    "item": self._entries[eid].item,
                }
                for eid in self._order
            ],
        }

    @staticmethod
    def format_no_new_notice(repeated_ids: Sequence[str] = ()) -> str:
        return format_no_new_notice(repeated_ids)

    @staticmethod
    def format_truncation_notice(
        requested: int,
        returned: int,
        cap: int,
        hidden: int,
    ) -> str:
        return format_truncation_notice(requested, returned, cap, hidden)
