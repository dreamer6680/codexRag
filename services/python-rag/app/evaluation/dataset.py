from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .textnorm import missing_variants, normalize

VALID_TUNING_TYPES = {"事实", "同义改写", "关键词", "多轮追问", "无法回答"}
VALID_SPLITS = {"dev", "holdout"}
_SECTION_NUM_RE = re.compile(r"^[A-Z]{2}-(\d+)$")


def _repo_root() -> Path:
    # services/python-rag/app/evaluation/dataset.py -> repo root is 4 levels up
    return Path(__file__).resolve().parents[4]


def _sandbox_dir() -> Path:
    return _repo_root() / "eval" / "sandbox"


def load_sandbox_corpus(
    tenant_slug: str | None = None,
    *,
    include_superseded: bool = False,
) -> dict[str, dict[str, Any]]:
    """Load sandbox corpus markdown files keyed by relative filename."""
    base = _sandbox_dir()
    tenants = [tenant_slug] if tenant_slug else ["tenant_xinghai", "tenant_lingyun"]
    folder_map = {
        "tenant_xinghai": "xinghai",
        "tenant_lingyun": "lingyun",
        "xinghai": "xinghai",
        "lingyun": "lingyun",
    }
    docs: dict[str, dict[str, Any]] = {}
    for t in tenants:
        folder = folder_map.get(t, t)
        corpus_dir = base / folder / "corpus"
        if not corpus_dir.exists():
            continue
        for md_file in sorted(corpus_dir.glob("*.md")):
            text = md_file.read_text(encoding="utf-8")
            is_superseded = "status: superseded" in text or "_v1.md" in md_file.name
            if is_superseded and not include_superseded:
                continue
            key = f"{folder}/{md_file.name}"
            docs[key] = {
                "tenant": f"tenant_{folder}" if not folder.startswith("tenant_") else folder,
                "filename": md_file.name,
                "path": str(md_file),
                "superseded": is_superseded,
                "content": text,
            }
    return docs


def load_sandbox_questions() -> dict[str, list[dict[str, Any]]]:
    """Load Track A (`tuning_50`) and Track B (`suites_58`) sandbox evaluation sets."""
    base = _sandbox_dir()
    tuning_path = base / "questions_tuning_50.json"
    suites_path = base / "questions_suites_58.json"
    tuning_items = json.loads(tuning_path.read_text(encoding="utf-8"))
    suites_items = json.loads(suites_path.read_text(encoding="utf-8"))
    return {
        "tuning_50": tuning_items,
        "suites_58": suites_items,
        "all": [*tuning_items, *suites_items],
    }


def _extract_section_number(section_id: str) -> int | None:
    m = _SECTION_NUM_RE.match(section_id.strip())
    return int(m.group(1)) if m else None


def validate_dataset(
    items: list[dict[str, Any]],
    corpus_text: str,
    *,
    min_multihop_gap: int = 18,
) -> list[str]:
    """Validate evaluation items against structural, evidence, pairing, and multi-hop invariants."""
    errors: list[str] = []
    seen_ids: set[str] = set()
    normalized_corpus = normalize(corpus_text)
    pairs: dict[str, list[dict[str, Any]]] = {}

    for idx, item in enumerate(items):
        item_id = str(item.get("id") or f"index:{idx}")
        if item_id in seen_ids:
            errors.append(f"duplicate id: {item_id}")
        seen_ids.add(item_id)

        if not str(item.get("question") or "").strip():
            errors.append(f"{item_id}: empty question")

        split = item.get("split")
        if split is not None and split not in VALID_SPLITS:
            errors.append(f"{item_id}: invalid split '{split}'")

        qtype = item.get("type")
        if item.get("track") == "tuning" and qtype not in VALID_TUNING_TYPES:
            errors.append(f"{item_id}: invalid tuning type '{qtype}'")

        answerable = item.get("answerable", True)
        evidence = item.get("evidence") or []
        if not answerable and evidence:
            errors.append(f"{item_id}: unanswerable item must have empty evidence")
        if answerable and item.get("track") == "tuning" and not evidence:
            errors.append(f"{item_id}: answerable tuning item must have non-empty evidence")

        for ev in evidence:
            missing = missing_variants(str(ev), normalized_corpus)
            if missing:
                errors.append(f"{item_id}: evidence not found in corpus: {missing[0]!r}")

        if qtype == "多轮追问":
            history = item.get("history") or []
            if not history:
                errors.append(f"{item_id}: multi-turn item must have non-empty history")

        pair_id = item.get("pair_id")
        if pair_id:
            pairs.setdefault(str(pair_id), []).append(item)

        # Multi-hop section distance check
        if qtype == "多跳":
            scoring_items = item.get("scoring_items") or []
            sec_nums: list[int] = []
            for si in scoring_items:
                sec = str(si.get("section") or "")
                num = _extract_section_number(sec)
                if num is None:
                    errors.append(f"{item_id}: multi-hop scoring_item missing valid section '{sec}'")
                else:
                    sec_nums.append(num)
            for a, b in zip(sec_nums, sec_nums[1:]):
                if abs(b - a) < min_multihop_gap:
                    errors.append(
                        f"{item_id}: consecutive multi-hop sections {a} and {b} differ by "
                        f"{abs(b - a)} < {min_multihop_gap}"
                    )

    for pair_id, members in pairs.items():
        if len(members) != 2:
            errors.append(f"pair_id {pair_id}: expected 2 items, found {len(members)}")
            continue
        roles = {m.get("pair_role") for m in members}
        if roles != {"original", "paraphrase"}:
            errors.append(f"pair_id {pair_id}: expected roles original/paraphrase, got {roles}")
        if members[0].get("evidence") != members[1].get("evidence"):
            errors.append(f"pair_id {pair_id}: paired items must share evidence")
        if members[0].get("reference_answer") != members[1].get("reference_answer"):
            errors.append(f"pair_id {pair_id}: paired items must share reference_answer")

    return errors


def select_split(
    items: list[dict[str, Any]],
    split: str | None = None,
    *,
    require_reviewed: bool = True,
) -> list[dict[str, Any]]:
    """Select evaluation items by split, enforcing `reviewed is True` by default."""
    selected: list[dict[str, Any]] = []
    for item in items:
        if require_reviewed and item.get("reviewed") is not True:
            continue
        if split is not None and item.get("split") != split:
            continue
        selected.append(item)
    return selected


def generate_draft_items(
    corpus_text: str,
    *,
    count: int = 3,
    tenant_id: str = "tenant_xinghai",
    llm_generator: Any | None = None,
) -> list[dict[str, Any]]:
    """Create `reviewed=False, origin='ai'` draft evaluation items validated against corpus_text."""
    if llm_generator is not None:
        raw_items = list(llm_generator(corpus_text, count))
    else:
        # Deterministic template fallback extracting section headings and first sentences
        section_re = re.compile(r"^##\s+\[([A-Z]{2}-\d+)\]\s+(.+)\n([^\n]+)", re.MULTILINE)
        matches = section_re.findall(corpus_text)[:count]
        raw_items = []
        for idx, (sec_id, title, body) in enumerate(matches, start=1):
            snippet = body.strip()
            raw_items.append(
                {
                    "id": f"draft_{sec_id.lower()}_{idx}",
                    "track": "tuning",
                    "split": "dev",
                    "type": "事实",
                    "tenant_id": tenant_id,
                    "question": f"关于{title.strip()}的具体规定是什么？",
                    "reference_answer": snippet,
                    "answerable": True,
                    "evidence": [snippet],
                    "section": sec_id,
                    "reviewed": False,
                    "origin": "ai",
                }
            )

    validated: list[dict[str, Any]] = []
    normalized_corpus = normalize(corpus_text)
    for item in raw_items:
        item["reviewed"] = False
        item["origin"] = "ai"
        ev_list = item.get("evidence") or []
        if ev_list and all(not missing_variants(str(ev), normalized_corpus) for ev in ev_list):
            validated.append(item)
    return validated


class EvaluationCatalog:
    """In-memory + optional Postgres persistence for evaluation datasets, items, runs, and results."""

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url
        self._datasets: dict[str, dict[str, Any]] = {}
        self._items: dict[str, dict[str, Any]] = {}
        self._runs: dict[str, dict[str, Any]] = {}
        self._results: dict[str, list[dict[str, Any]]] = {}

    def create_dataset(
        self,
        name: str,
        *,
        tenant_id: str = "tenant_xinghai",
        track: str = "tuning",
        description: str = "",
        dataset_id: str | None = None,
    ) -> dict[str, Any]:
        ds_id = dataset_id or f"ds_{uuid.uuid4().hex[:10]}"
        record = {
            "id": ds_id,
            "tenant_id": tenant_id,
            "name": name,
            "track": track,
            "description": description,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._datasets[ds_id] = record
        return record

    def list_datasets(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        datasets = list(self._datasets.values())
        if tenant_id is not None:
            datasets = [d for d in datasets if d["tenant_id"] == tenant_id]
        return datasets

    def add_item(self, dataset_id: str, item: dict[str, Any]) -> dict[str, Any]:
        item_id = str(item.get("id") or f"item_{uuid.uuid4().hex[:10]}")
        stored = {
            **item,
            "id": item_id,
            "dataset_id": dataset_id,
            "reviewed": bool(item.get("reviewed", False)),
            "origin": str(item.get("origin") or "curated"),
        }
        self._items[item_id] = stored
        return stored

    def list_items(
        self,
        dataset_id: str,
        *,
        only_reviewed: bool = False,
        split: str | None = None,
    ) -> list[dict[str, Any]]:
        items = [it for it in self._items.values() if it["dataset_id"] == dataset_id]
        if only_reviewed:
            items = [it for it in items if it.get("reviewed") is True]
        if split is not None:
            items = [it for it in items if it.get("split") == split]
        return items

    def approve_item(self, item_id: str, *, reviewer: str = "admin") -> dict[str, Any]:
        if item_id not in self._items:
            raise KeyError(f"Unknown eval item: {item_id}")
        self._items[item_id]["reviewed"] = True
        self._items[item_id]["reviewed_by"] = reviewer
        self._items[item_id]["reviewed_at"] = datetime.now(timezone.utc).isoformat()
        return self._items[item_id]

    def save_run(self, run: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
        run_id = str(run.get("run_id") or f"run_{uuid.uuid4().hex[:10]}")
        run_record = {**run, "run_id": run_id}
        self._runs[run_id] = run_record
        self._results[run_id] = list(results)
        return run_record

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self._runs.get(run_id)

    def get_run_results(self, run_id: str) -> list[dict[str, Any]]:
        return list(self._results.get(run_id, []))

    def list_runs(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        runs = list(self._runs.values())
        if tenant_id is not None:
            runs = [r for r in runs if r.get("tenant_id") == tenant_id]
        return runs
