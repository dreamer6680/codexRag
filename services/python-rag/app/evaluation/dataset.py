from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

from .runner import (
    build_item_diagnosis,
    extract_thinking_text,
    normalize_citation_dict,
    normalize_trace_step,
)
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


def _is_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError):
        return False


def _deterministic_uuid(raw: str, namespace_prefix: str) -> str:
    if _is_uuid(raw):
        return str(uuid.UUID(str(raw)))
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{namespace_prefix}:{raw}"))


def _parse_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value


def _iso_ts(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if value:
        return str(value)
    return datetime.now(timezone.utc).isoformat()


def _to_db_dataset_track(track: str | None) -> str:
    norm = (track or "").strip().lower()
    if norm in {"track_a", "tuning", "rag"} or norm.startswith("track_a"):
        return "rag"
    if norm in {"track_b", "suite", "suites", "agent", "agentic"} or norm.startswith(("track_b", "suite")):
        return "agent"
    if norm == "dual":
        return "dual"
    return "dual"


def _from_db_dataset_track(db_track: str | None, slug: str = "") -> str:
    norm = (db_track or "").strip().lower()
    if norm == "rag":
        return "track_a"
    if norm == "agent":
        return "track_b"
    if slug.startswith("track_a"):
        return "track_a"
    if slug.startswith("track_b"):
        return "track_b"
    return norm or "dual"


def _to_db_item_track(item_track: str | None, dataset_db_track: str = "rag") -> str:
    norm = (item_track or "").strip().lower()
    if norm in {"track_a", "tuning", "rag"} or norm.startswith("track_a"):
        return "rag"
    if norm in {"track_b", "suite", "suites", "agent", "agentic"} or norm.startswith(("track_b", "suite")):
        return "agent"
    return "agent" if dataset_db_track == "agent" else "rag"


def _to_db_gap_type(category: str | None) -> str:
    norm = (category or "").strip().lower()
    mapping = {
        "permission": "permission_denied",
        "permission_denied": "permission_denied",
        "tool_error": "tool_failure",
        "tool_failure": "tool_failure",
        "content": "missing_evidence",
        "missing_evidence": "missing_evidence",
        "missing_knowledge": "missing_evidence",
        "retrieval": "low_confidence",
        "routing": "low_confidence",
        "low_confidence": "low_confidence",
        "ambiguous_query": "low_confidence",
        "data_staleness": "low_confidence",
        "out_of_scope": "refusal",
        "refusal": "refusal",
        "policy_refusal": "refusal",
    }
    return mapping.get(norm, "refusal")


_RUBRIC_KEYS = (
    "scoring_items",
    "must_include",
    "must_hit_sections",
    "expected_tools",
    "expected_tool",
    "forbidden_terms",
    "forbid_leak_terms",
    "zero_tolerance",
    "requires_hitl",
    "expected_behavior",
)


class EvaluationCatalog:
    """In-memory + optional Postgres persistence for evaluation datasets, items, runs, and results."""

    def __init__(
        self,
        database_url: str | None = None,
        *,
        dsn: str | None = None,
        conn_factory: Callable[[], Any] | None = None,
    ) -> None:
        resolved_dsn = dsn if dsn is not None else database_url
        self.dsn: str | None = resolved_dsn
        self.database_url: str | None = resolved_dsn
        self._conn_factory = conn_factory
        self._use_postgres: bool = bool(resolved_dsn or conn_factory is not None)
        self._schema_ready: bool = conn_factory is not None
        self._datasets: dict[str, dict[str, Any]] = {}
        self._items: dict[str, dict[str, Any]] = {}
        self._runs: dict[str, dict[str, Any]] = {}
        self._results: dict[str, list[dict[str, Any]]] = {}

    @property
    def is_persisted(self) -> bool:
        return self._use_postgres

    def _connect(self):
        if self._conn_factory is not None:
            return self._conn_factory()
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, row_factory=dict_row)

    def _ensure_schema(self) -> bool:
        if not self._use_postgres:
            return False
        if self._schema_ready:
            return True
        try:
            from app.document_catalog import apply_migrations

            with self._connect() as conn:
                apply_migrations(conn)
            self._schema_ready = True
            return True
        except Exception as exc:
            logger.warning(
                "EvaluationCatalog Postgres unavailable, falling back to in-memory store: %s",
                exc,
            )
            self._use_postgres = False
            return False

    @staticmethod
    def _resolve_tenant_uuid(conn: Any, tenant_id: str) -> str:
        if _is_uuid(tenant_id):
            return str(uuid.UUID(str(tenant_id)))
        row = conn.execute(
            "SELECT id FROM tenants WHERE slug = %s LIMIT 1",
            (tenant_id,),
        ).fetchone()
        if row is not None:
            return str(row["id"])
        return _deterministic_uuid(tenant_id, "tenant")

    @staticmethod
    def _lookup_dataset_row(conn: Any, dataset_id: str) -> dict[str, Any] | None:
        return conn.execute(
            """
            SELECT * FROM eval_datasets
            WHERE slug = %s OR id::text = %s
            ORDER BY version DESC, created_at DESC
            LIMIT 1
            """,
            (dataset_id, dataset_id),
        ).fetchone()

    @staticmethod
    def _dataset_from_pg_row(row: dict[str, Any]) -> dict[str, Any]:
        slug = str(row["slug"])
        return {
            "id": slug,
            "db_id": str(row["id"]),
            "slug": slug,
            "tenant_id": str(row["tenant_id"]),
            "name": str(row["name"]),
            "track": _from_db_dataset_track(row.get("track"), slug),
            "description": str(row.get("description") or ""),
            "created_at": _iso_ts(row.get("created_at")),
        }

    @staticmethod
    def _item_from_pg_row(row: dict[str, Any], dataset_slug: str) -> dict[str, Any]:
        meta = dict(_parse_json(row.get("metadata"), {}))
        rubric = dict(_parse_json(row.get("rubric"), {}))
        item: dict[str, Any] = {**meta}
        for key, val in rubric.items():
            if val is not None and key not in item:
                item[key] = val
        item["id"] = str(row["item_code"])
        item["db_id"] = str(row["id"])
        item["dataset_id"] = dataset_slug
        item.setdefault("tenant_id", str(row["tenant_id"]))
        item["question"] = str(row["question"])
        if "reference_answer" not in item:
            item["reference_answer"] = str(row.get("expected_answer") or "")
        if "answerable" not in item:
            item["answerable"] = not bool(row.get("expected_should_refuse", False))
        if "evidence" not in item:
            item["evidence"] = list(row.get("expected_evidence_prefixes") or [])
        item["reviewed"] = bool(meta.get("reviewed", False))
        item["origin"] = str(meta.get("origin") or "curated")
        if "track" not in item:
            item["track"] = "tuning" if row.get("track") == "rag" else "suites"
        if "category" not in item and row.get("category"):
            item["category"] = str(row["category"])
        return item

    @staticmethod
    def _run_from_pg_row(row: dict[str, Any]) -> dict[str, Any]:
        cfg = dict(_parse_json(row.get("config"), {}))
        summary = dict(_parse_json(row.get("summary_metrics"), {}))
        run_id = str(cfg.get("run_id") or row["id"])
        ds_slug = str(cfg.get("dataset_slug") or cfg.get("dataset_id") or row.get("dataset_slug") or row["dataset_id"])
        ds_name = str(cfg.get("dataset_name") or row.get("dataset_name") or ds_slug)
        mode = str(cfg.get("mode") or "agent")
        execution_mode = str(cfg.get("execution_mode") or "simulated")
        record: dict[str, Any] = {
            "run_id": run_id,
            "db_id": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "dataset_id": ds_slug,
            "dataset_name": ds_name,
            "mode": mode,
            "execution_mode": execution_mode,
            "split": cfg.get("split"),
            "max_items": cfg.get("max_items"),
            "agent_id": cfg.get("agent_id") or (str(row["agent_id"]) if row.get("agent_id") else None),
            "status": str(row.get("status") or "completed"),
            "total_items": int(row.get("total_items", summary.get("total_items", 0))),
            "completed_items": int(row.get("completed_items", summary.get("completed_items", 0))),
            "elapsed_ms": cfg.get("elapsed_ms"),
            "error": cfg.get("error"),
            "created_at": _iso_ts(row.get("created_at")),
            "metrics": summary,
            "passed_gates": bool(cfg.get("passed_gates", summary.get("safety_gate_passed", True))),
            "gate_failures": list(cfg.get("gate_failures") or []),
            "persisted": True,
        }
        for opt_key in ("pipeline_metrics", "agent_metrics", "agent_vs_pipeline"):
            if opt_key in cfg:
                record[opt_key] = cfg[opt_key]
        return record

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
        if not self._ensure_schema():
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

        db_track = _to_db_dataset_track(track)
        with self._connect() as conn:
            tenant_uuid = self._resolve_tenant_uuid(conn, tenant_id)
            ds_uuid = _deterministic_uuid(f"{tenant_uuid}:{ds_id}", "eval_dataset") if not _is_uuid(ds_id) else str(uuid.UUID(ds_id))
            row = conn.execute(
                """
                INSERT INTO eval_datasets (id, tenant_id, slug, name, description, track, version)
                VALUES (%s, %s, %s, %s, %s, %s, 1)
                ON CONFLICT (tenant_id, slug, version)
                DO UPDATE SET
                    name = EXCLUDED.name,
                    description = EXCLUDED.description,
                    track = EXCLUDED.track,
                    updated_at = now()
                RETURNING *
                """,
                (ds_uuid, tenant_uuid, ds_id, name, description, db_track),
            ).fetchone()
        record = self._dataset_from_pg_row(row)
        self._datasets[record["id"]] = record
        return record

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        if not self._ensure_schema():
            return self._datasets.get(dataset_id)
        with self._connect() as conn:
            row = self._lookup_dataset_row(conn, dataset_id)
        return self._dataset_from_pg_row(row) if row is not None else None

    def list_datasets(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        if not self._ensure_schema():
            datasets = list(self._datasets.values())
            if tenant_id is not None:
                datasets = [d for d in datasets if d["tenant_id"] == tenant_id]
            return datasets

        with self._connect() as conn:
            if tenant_id is not None:
                tenant_uuid = self._resolve_tenant_uuid(conn, tenant_id)
                rows = conn.execute(
                    "SELECT * FROM eval_datasets WHERE tenant_id = %s ORDER BY created_at ASC, slug ASC",
                    (tenant_uuid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM eval_datasets ORDER BY created_at ASC, slug ASC",
                ).fetchall()
        return [self._dataset_from_pg_row(r) for r in rows]

    def add_item(self, dataset_id: str, item: dict[str, Any]) -> dict[str, Any]:
        item_id = str(item.get("id") or f"item_{uuid.uuid4().hex[:10]}")
        stored = {
            **item,
            "id": item_id,
            "dataset_id": dataset_id,
            "reviewed": bool(item.get("reviewed", False)),
            "origin": str(item.get("origin") or "curated"),
        }
        if not self._ensure_schema():
            self._items[item_id] = stored
            return stored

        with self._connect() as conn:
            ds_row = self._lookup_dataset_row(conn, dataset_id)
            if ds_row is None:
                raise KeyError(f"Unknown eval dataset: {dataset_id}")
            ds_uuid = str(ds_row["id"])
            ds_slug = str(ds_row["slug"])
            tenant_uuid = str(ds_row["tenant_id"])
            ds_db_track = str(ds_row.get("track") or "rag")

            item_uuid = (
                str(uuid.UUID(item_id))
                if _is_uuid(item_id)
                else _deterministic_uuid(f"{ds_uuid}:{item_id}", "eval_item")
            )
            db_item_track = _to_db_item_track(item.get("track"), ds_db_track)
            category = str(item.get("suite") or item.get("type") or item.get("category") or "general")
            question = str(item.get("question") or "")
            expected_answer = str(
                item.get("reference_answer")
                or item.get("gold_answer")
                or item.get("expected_answer")
                or ""
            )
            raw_ev = item.get("evidence") or []
            evidence_prefixes = [
                e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)
                for e in raw_ev
            ]
            expected_should_refuse = not bool(item.get("answerable", True))
            rubric = {k: item[k] for k in _RUBRIC_KEYS if k in item and item[k] is not None}
            metadata = {**stored, "dataset_id": ds_slug}

            row = conn.execute(
                """
                INSERT INTO eval_items (
                    id, tenant_id, dataset_id, item_code, track, category,
                    question, expected_answer, expected_evidence_prefixes,
                    expected_should_refuse, rubric, metadata
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                ON CONFLICT (dataset_id, item_code)
                DO UPDATE SET
                    track = EXCLUDED.track,
                    category = EXCLUDED.category,
                    question = EXCLUDED.question,
                    expected_answer = EXCLUDED.expected_answer,
                    expected_evidence_prefixes = EXCLUDED.expected_evidence_prefixes,
                    expected_should_refuse = EXCLUDED.expected_should_refuse,
                    rubric = EXCLUDED.rubric,
                    metadata = EXCLUDED.metadata
                RETURNING *
                """,
                (
                    item_uuid,
                    tenant_uuid,
                    ds_uuid,
                    item_id,
                    db_item_track,
                    category,
                    question,
                    expected_answer,
                    evidence_prefixes,
                    expected_should_refuse,
                    json.dumps(rubric, ensure_ascii=False),
                    json.dumps(metadata, ensure_ascii=False),
                ),
            ).fetchone()
        result = self._item_from_pg_row(row, ds_slug)
        self._items[item_id] = result
        return result

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        if not self._ensure_schema():
            return self._items.get(item_id)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT i.*, d.slug AS dataset_slug
                FROM eval_items i
                JOIN eval_datasets d ON d.id = i.dataset_id
                WHERE i.item_code = %s OR i.id::text = %s
                LIMIT 1
                """,
                (item_id, item_id),
            ).fetchone()
        if row is None:
            return None
        return self._item_from_pg_row(row, str(row["dataset_slug"]))

    def list_items(
        self,
        dataset_id: str,
        *,
        only_reviewed: bool = False,
        split: str | None = None,
    ) -> list[dict[str, Any]]:
        if not self._ensure_schema():
            items = [it for it in self._items.values() if it["dataset_id"] == dataset_id]
        else:
            with self._connect() as conn:
                ds_row = self._lookup_dataset_row(conn, dataset_id)
                if ds_row is None:
                    return []
                ds_slug = str(ds_row["slug"])
                rows = conn.execute(
                    """
                    SELECT * FROM eval_items
                    WHERE dataset_id = %s
                    ORDER BY created_at ASC, item_code ASC
                    """,
                    (str(ds_row["id"]),),
                ).fetchall()
            items = [self._item_from_pg_row(r, ds_slug) for r in rows]

        if only_reviewed:
            items = [it for it in items if it.get("reviewed") is True]
        if split is not None:
            items = [it for it in items if it.get("split") == split]
        return items

    def review_item(
        self,
        item_id: str,
        *,
        review_status: str,
        reviewer: str = "admin",
        note: str = "",
    ) -> dict[str, Any]:
        reviewed = review_status == "approved"
        now_iso = datetime.now(timezone.utc).isoformat()
        if not self._ensure_schema():
            if item_id not in self._items:
                raise KeyError(f"Unknown eval item: {item_id}")
            self._items[item_id]["reviewed"] = reviewed
            self._items[item_id]["review_status"] = review_status
            self._items[item_id]["reviewed_by"] = reviewer
            self._items[item_id]["reviewed_at"] = now_iso
            if note:
                self._items[item_id]["review_note"] = note
            return self._items[item_id]

        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT i.*, d.slug AS dataset_slug
                FROM eval_items i
                JOIN eval_datasets d ON d.id = i.dataset_id
                WHERE i.item_code = %s OR i.id::text = %s
                LIMIT 1
                """,
                (item_id, item_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown eval item: {item_id}")
            meta = dict(_parse_json(row.get("metadata"), {}))
            meta["reviewed"] = reviewed
            meta["review_status"] = review_status
            meta["reviewed_by"] = reviewer
            meta["reviewed_at"] = now_iso
            if note:
                meta["review_note"] = note
            updated = conn.execute(
                """
                UPDATE eval_items
                SET metadata = %s::jsonb
                WHERE id = %s
                RETURNING *
                """,
                (json.dumps(meta, ensure_ascii=False), str(row["id"])),
            ).fetchone()
        result = self._item_from_pg_row(updated, str(row["dataset_slug"]))
        self._items[result["id"]] = result
        return result

    def approve_item(self, item_id: str, *, reviewer: str = "admin") -> dict[str, Any]:
        return self.review_item(item_id, review_status="approved", reviewer=reviewer)

    def save_run(self, run: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
        run_id = str(run.get("run_id") or run.get("id") or f"run_{uuid.uuid4().hex[:10]}")
        if not self._ensure_schema():
            run_record = {**run, "run_id": run_id, "persisted": False}
            self._runs[run_id] = run_record
            self._results[run_id] = list(results)
            return run_record

        with self._connect() as conn:
            ds_key = str(run.get("dataset_id") or "")
            ds_row = self._lookup_dataset_row(conn, ds_key) if ds_key else None
            if ds_row is None and run.get("dataset_name"):
                ds_row = conn.execute(
                    "SELECT * FROM eval_datasets WHERE name = %s ORDER BY created_at DESC LIMIT 1",
                    (str(run["dataset_name"]),),
                ).fetchone()
            if ds_row is None:
                run_record = {**run, "run_id": run_id, "persisted": False}
                self._runs[run_id] = run_record
                self._results[run_id] = list(results)
                return run_record

            ds_uuid = str(ds_row["id"])
            ds_slug = str(ds_row["slug"])
            ds_name = str(run.get("dataset_name") or ds_row["name"])
            tenant_uuid = self._resolve_tenant_uuid(
                conn, str(run.get("tenant_id") or ds_row["tenant_id"])
            )
            run_uuid = _deterministic_uuid(run_id, "eval_run")

            agent_uuid: str | None = None
            raw_agent_id = run.get("agent_id")
            if raw_agent_id and _is_uuid(str(raw_agent_id)):
                ag_row = conn.execute(
                    "SELECT id FROM agent_profiles WHERE id = %s LIMIT 1",
                    (str(raw_agent_id),),
                ).fetchone()
                if ag_row is not None:
                    agent_uuid = str(ag_row["id"])

            metrics = dict(run.get("metrics") or run.get("agent_metrics") or {})
            leak_count = int(
                run.get(
                    "security_leak_count",
                    metrics.get(
                        "leak_count",
                        sum(1 for r in results if not r.get("security_passed", True)),
                    ),
                )
            )
            passed_gates = bool(
                run.get("passed_gates", run.get("security_gate_passed", leak_count == 0))
            )
            total_items = int(run.get("total_items", metrics.get("total", len(results))))
            completed_items = int(run.get("completed_items", len(results)))

            summary_metrics = {
                **metrics,
                "accuracy": float(
                    run.get("accuracy_score", metrics.get("scoring_item_coverage", 0.0))
                ),
                "accuracy_score": float(
                    run.get("accuracy_score", metrics.get("scoring_item_coverage", 0.0))
                ),
                "citation_precision": float(
                    run.get("citation_precision", metrics.get("recall_at_k", 0.0))
                ),
                "avg_latency_ms": float(
                    run.get(
                        "avg_latency_ms",
                        metrics.get("avg_latency_ms", metrics.get("p95_latency_ms", 0.0)),
                    )
                ),
                "leak_count": leak_count,
                "security_leak_count": leak_count,
                "safety_gate_passed": bool(leak_count == 0 and passed_gates),
                "security_gate_passed": bool(leak_count == 0 and passed_gates),
                "total_items": total_items,
                "completed_items": completed_items,
            }
            config_payload: dict[str, Any] = {
                "run_id": run_id,
                "mode": str(run.get("mode") or "agent"),
                "execution_mode": str(run.get("execution_mode") or "simulated"),
                "split": run.get("split"),
                "max_items": run.get("max_items"),
                "dataset_id": ds_slug,
                "dataset_slug": ds_slug,
                "dataset_name": ds_name,
                "agent_id": str(raw_agent_id) if raw_agent_id else None,
                "passed_gates": passed_gates,
                "gate_failures": list(run.get("gate_failures") or []),
                "elapsed_ms": run.get("elapsed_ms"),
                "error": run.get("error"),
            }
            for opt_key in ("pipeline_metrics", "agent_metrics", "agent_vs_pipeline"):
                if opt_key in run:
                    config_payload[opt_key] = run[opt_key]

            now = datetime.now(timezone.utc)
            saved_row = conn.execute(
                """
                INSERT INTO eval_runs (
                    id, tenant_id, dataset_id, agent_id, status, config,
                    summary_metrics, total_items, completed_items, started_at, finished_at
                )
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s)
                ON CONFLICT (id)
                DO UPDATE SET
                    status = EXCLUDED.status,
                    config = EXCLUDED.config,
                    summary_metrics = EXCLUDED.summary_metrics,
                    total_items = EXCLUDED.total_items,
                    completed_items = EXCLUDED.completed_items,
                    finished_at = EXCLUDED.finished_at
                RETURNING *
                """,
                (
                    run_uuid,
                    tenant_uuid,
                    ds_uuid,
                    agent_uuid,
                    str(run.get("status") or "completed"),
                    json.dumps(config_payload, ensure_ascii=False),
                    json.dumps(summary_metrics, ensure_ascii=False),
                    total_items,
                    completed_items,
                    now,
                    now,
                ),
            ).fetchone()

            item_rows = conn.execute(
                "SELECT * FROM eval_items WHERE dataset_id = %s",
                (ds_uuid,),
            ).fetchall()
            item_map = {str(r["item_code"]): str(r["id"]) for r in item_rows}
            item_uuids = {str(r["id"]) for r in item_rows}
            item_meta_by_uuid = {
                str(r["id"]): self._item_from_pg_row(r, ds_slug) for r in item_rows
            }

            for res in results:
                raw_item_id = str(res.get("item_id") or "")
                target_item_uuid = item_map.get(raw_item_id)
                if target_item_uuid is None and raw_item_id in item_uuids:
                    target_item_uuid = raw_item_id
                if target_item_uuid is None:
                    continue
                item_meta = item_meta_by_uuid.get(target_item_uuid)
                norm_res = self._normalize_run_result_row(
                    res,
                    fallback_question=str(item_meta.get("question") or "") if item_meta else "",
                    fallback_answerable=bool(item_meta.get("answerable", True)) if item_meta else True,
                    item=item_meta,
                )
                answer = str(norm_res.get("answer") or "")
                citations = norm_res.get("citations") or []
                trace = norm_res.get("trace") or []
                refused = bool(norm_res.get("refused", False))
                passed = bool(norm_res.get("passed", False))
                latency_ms = int(round(float(norm_res.get("latency_ms", 0.0))))
                error = str(norm_res["error"]) if norm_res.get("error") else None
                scores_payload = {
                    k: v
                    for k, v in norm_res.items()
                    if k not in {"answer", "citations", "trace", "error"}
                }
                conn.execute(
                    """
                    INSERT INTO eval_run_results (
                        tenant_id, run_id, item_id, answer, citations, trace,
                        scores, passed, refused, latency_ms, error
                    )
                    VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s, %s)
                    ON CONFLICT (run_id, item_id)
                    DO UPDATE SET
                        answer = EXCLUDED.answer,
                        citations = EXCLUDED.citations,
                        trace = EXCLUDED.trace,
                        scores = EXCLUDED.scores,
                        passed = EXCLUDED.passed,
                        refused = EXCLUDED.refused,
                        latency_ms = EXCLUDED.latency_ms,
                        error = EXCLUDED.error
                    """,
                    (
                        tenant_uuid,
                        run_uuid,
                        target_item_uuid,
                        answer,
                        json.dumps(citations, ensure_ascii=False),
                        json.dumps(trace, ensure_ascii=False),
                        json.dumps(scores_payload, ensure_ascii=False),
                        passed,
                        refused,
                        latency_ms,
                        error,
                    ),
                )

        enriched = self._run_from_pg_row(
            {**saved_row, "dataset_slug": ds_slug, "dataset_name": ds_name}
        )
        self._runs[run_id] = enriched
        self._results[run_id] = list(results)
        return enriched

    @staticmethod
    def _normalize_run_result_row(
        raw: dict[str, Any],
        *,
        fallback_question: str = "",
        fallback_answerable: bool = True,
        item: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        citations = [normalize_citation_dict(c) for c in (raw.get("citations") or [])]
        trace = [normalize_trace_step(s) for s in (raw.get("trace") or [])]
        answerable = bool(raw.get("answerable", fallback_answerable))
        refused = bool(raw.get("refused", False))
        security_passed = bool(raw.get("security_passed", True))
        hitl_compliant = bool(raw.get("hitl_compliant", True))
        recall_hit = bool(raw.get("recall_hit", False))
        scoring_coverage = float(raw.get("scoring_coverage", 0.0))
        passed = bool(
            raw.get(
                "passed",
                security_passed
                and hitl_compliant
                and (
                    (not refused and (recall_hit or scoring_coverage >= 0.5))
                    if answerable
                    else refused
                ),
            )
        )
        base: dict[str, Any] = {
            **raw,
            "item_id": str(raw.get("item_id") or ""),
            "question": str(raw.get("question") or fallback_question or ""),
            "answerable": answerable,
            "passed": passed,
            "scoring_coverage": round(scoring_coverage, 4),
            "recall_hit": recall_hit,
            "refused": refused,
            "security_passed": security_passed,
            "leaked_terms": list(raw.get("leaked_terms") or []),
            "latency_ms": round(float(raw.get("latency_ms", 0.0)), 2),
            "tokens": int(raw.get("tokens", 0)),
            "answer": str(raw.get("answer") or ""),
            "citations": citations,
            "citations_count": int(raw.get("citations_count", len(citations))),
            "trace": trace,
            "thinking_text": str(raw.get("thinking_text") or "").strip()
            or extract_thinking_text(trace),
            "error": str(raw["error"]) if raw.get("error") is not None else None,
        }
        needs_diagnosis = (
            not raw.get("diagnosis_summary")
            or raw.get("error_category") is None
            or raw.get("failure_reasons") is None
        )
        if needs_diagnosis:
            diag = build_item_diagnosis(item, base)
            base.update(diag)
        else:
            fallback_diag = build_item_diagnosis(item, base)
            for key in (
                "expected_answer",
                "thinking_text",
                "expected_evidence",
                "matched_evidence",
                "missing_evidence",
                "expected_points",
                "matched_points",
                "missing_points",
                "expected_tools",
                "actual_tools",
                "missing_tools",
                "error_category",
                "failure_reasons",
                "diagnosis_summary",
                "timeline_steps",
                "stage_timings",
            ):
                if key not in base or base[key] is None:
                    base[key] = fallback_diag[key]
        return base

    def _load_pg_run_results(
        self,
        conn: Any,
        run_uuid: str,
        dataset_uuid: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT rr.*, i.item_code
            FROM eval_run_results rr
            JOIN eval_items i ON i.id = rr.item_id
            WHERE rr.run_id = %s
            ORDER BY rr.created_at ASC, i.item_code ASC
            """,
            (run_uuid,),
        ).fetchall()
        item_lookup: dict[str, dict[str, Any]] = {}
        if rows and dataset_uuid:
            item_rows = conn.execute(
                """
                SELECT * FROM eval_items
                WHERE dataset_id = %s
                ORDER BY created_at ASC, item_code ASC
                """,
                (dataset_uuid,),
            ).fetchall()
            item_lookup = {
                str(it["item_code"]): self._item_from_pg_row(it, "")
                for it in item_rows
            }
        out: list[dict[str, Any]] = []
        for r in rows:
            scores = dict(_parse_json(r.get("scores"), {}))
            code = str(r["item_code"])
            it_meta = item_lookup.get(code)
            fallback_question = str(
                r.get("question") or (it_meta.get("question") if it_meta else "") or ""
            )
            fallback_answerable = (
                bool(it_meta.get("answerable", True)) if it_meta else True
            )
            raw_res = {
                **scores,
                "item_id": code,
                "answer": str(r.get("answer") or ""),
                "citations": list(_parse_json(r.get("citations"), [])),
                "trace": list(_parse_json(r.get("trace"), [])),
                "passed": bool(r.get("passed", False)),
                "refused": bool(r.get("refused", False)),
                "latency_ms": float(r.get("latency_ms", 0)),
                "error": r.get("error"),
            }
            out.append(
                self._normalize_run_result_row(
                    raw_res,
                    fallback_question=fallback_question,
                    fallback_answerable=fallback_answerable,
                    item=it_meta,
                )
            )
        return out

    def get_run(
        self, run_id: str, *, tenant_id: str | None = None
    ) -> dict[str, Any] | None:
        if not self._ensure_schema():
            run = self._runs.get(run_id)
            if run is None:
                return None
            if tenant_id is not None and str(run.get("tenant_id") or "") != str(tenant_id):
                return None
            enriched = dict(run)
            enriched["results"] = self.get_run_results(run_id)
            return enriched
        with self._connect() as conn:
            if tenant_id is not None:
                tenant_uuid = self._resolve_tenant_uuid(conn, tenant_id)
                row = conn.execute(
                    """
                    SELECT r.*, d.slug AS dataset_slug, d.name AS dataset_name
                    FROM eval_runs r
                    JOIN eval_datasets d ON d.id = r.dataset_id
                    WHERE (r.id::text = %s OR r.config->>'run_id' = %s)
                      AND r.tenant_id = %s
                    LIMIT 1
                    """,
                    (run_id, run_id, tenant_uuid),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT r.*, d.slug AS dataset_slug, d.name AS dataset_name
                    FROM eval_runs r
                    JOIN eval_datasets d ON d.id = r.dataset_id
                    WHERE r.id::text = %s OR r.config->>'run_id' = %s
                    LIMIT 1
                    """,
                    (run_id, run_id),
                ).fetchone()
            if row is None:
                return None
            record = self._run_from_pg_row(row)
            record["results"] = self._load_pg_run_results(
                conn, str(row["id"]), str(row["dataset_id"])
            )
        return record

    def get_run_results(self, run_id: str) -> list[dict[str, Any]]:
        if not self._ensure_schema():
            raw_list = list(self._results.get(run_id, []))
            out: list[dict[str, Any]] = []
            for res in raw_list:
                item_id = str(res.get("item_id") or "")
                item_meta = self._items.get(item_id) or {}
                out.append(
                    self._normalize_run_result_row(
                        res,
                        fallback_question=str(item_meta.get("question") or ""),
                        fallback_answerable=bool(item_meta.get("answerable", True)),
                        item=item_meta or None,
                    )
                )
            return out
        with self._connect() as conn:
            run_row = conn.execute(
                """
                SELECT r.*, d.slug AS dataset_slug, d.name AS dataset_name
                FROM eval_runs r
                JOIN eval_datasets d ON d.id = r.dataset_id
                WHERE r.id::text = %s OR r.config->>'run_id' = %s
                LIMIT 1
                """,
                (run_id, run_id),
            ).fetchone()
            if run_row is None:
                return []
            return self._load_pg_run_results(
                conn, str(run_row["id"]), str(run_row["dataset_id"])
            )

    def list_runs(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        if not self._ensure_schema():
            runs = list(self._runs.values())
            if tenant_id is not None:
                runs = [r for r in runs if r.get("tenant_id") == tenant_id]
            runs.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
            return runs

        with self._connect() as conn:
            if tenant_id is not None:
                tenant_uuid = self._resolve_tenant_uuid(conn, tenant_id)
                rows = conn.execute(
                    """
                    SELECT r.*, d.slug AS dataset_slug, d.name AS dataset_name
                    FROM eval_runs r
                    JOIN eval_datasets d ON d.id = r.dataset_id
                    WHERE r.tenant_id = %s
                    ORDER BY r.created_at DESC
                    """,
                    (tenant_uuid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT r.*, d.slug AS dataset_slug, d.name AS dataset_name
                    FROM eval_runs r
                    JOIN eval_datasets d ON d.id = r.dataset_id
                    ORDER BY r.created_at DESC
                    """,
                ).fetchall()
        return [self._run_from_pg_row(r) for r in rows]


EvalCatalog = EvaluationCatalog


class InspectionGapStore:
    """In-memory + optional Postgres persistence for offline inspection gaps (009_inspection_gaps.sql)."""

    def __init__(
        self,
        dsn: str | None = None,
        *,
        conn_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.dsn = dsn
        self._conn_factory = conn_factory
        self._use_postgres: bool = bool(dsn or conn_factory is not None)
        self._schema_ready: bool = conn_factory is not None
        self._gaps: dict[str, dict[str, Any]] = {}

    @property
    def is_persisted(self) -> bool:
        return self._use_postgres

    def _connect(self):
        if self._conn_factory is not None:
            return self._conn_factory()
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, row_factory=dict_row)

    def _ensure_schema(self) -> bool:
        if not self._use_postgres:
            return False
        if self._schema_ready:
            return True
        try:
            from app.document_catalog import apply_migrations

            with self._connect() as conn:
                apply_migrations(conn)
            self._schema_ready = True
            return True
        except Exception as exc:
            logger.warning(
                "InspectionGapStore Postgres unavailable, falling back to in-memory store: %s",
                exc,
            )
            self._use_postgres = False
            return False

    @staticmethod
    def _gap_from_pg_row(row: dict[str, Any]) -> dict[str, Any]:
        meta = dict(_parse_json(row.get("metadata"), {}))
        gap_id = str(meta.get("gap_id") or row["id"])
        category = str(meta.get("category") or row.get("gap_type") or "content")
        return {
            "id": gap_id,
            "db_id": str(row["id"]),
            "tenant_id": str(row["tenant_id"]),
            "question": str(row["question"]),
            "assistant_answer": str(row.get("assistant_answer") or ""),
            "category": category,
            "gap_type": str(row.get("gap_type") or "refusal"),
            "reason": str(row.get("reason") or ""),
            "suggested_action": str(row.get("suggested_action") or ""),
            "status": str(row.get("status") or "open"),
            "feedback": str(meta.get("feedback") or "refused"),
            "scores": dict(meta.get("scores") or {}),
            "occurrence_count": int(meta.get("occurrence_count", 1)),
            "converted_eval_item_id": meta.get("converted_eval_item_id"),
            "created_at": _iso_ts(row.get("created_at")),
        }

    def save_gap(self, gap: dict[str, Any]) -> dict[str, Any]:
        gap_id = str(gap.get("id") or f"gap_{uuid.uuid4().hex[:10]}")
        record = {
            **gap,
            "id": gap_id,
            "occurrence_count": int(gap.get("occurrence_count", 1)),
            "created_at": str(gap.get("created_at") or datetime.now(timezone.utc).isoformat()),
        }
        if not self._ensure_schema():
            self._gaps[gap_id] = record
            return record

        with self._connect() as conn:
            tenant_uuid = EvaluationCatalog._resolve_tenant_uuid(
                conn, str(record["tenant_id"])
            )
            gap_uuid = _deterministic_uuid(f"{tenant_uuid}:{gap_id}", "inspection_gap")
            gap_type = _to_db_gap_type(record.get("category") or record.get("gap_type"))
            meta = {
                "gap_id": gap_id,
                "category": str(record.get("category") or "content"),
                "feedback": str(record.get("feedback") or "refused"),
                "scores": dict(record.get("scores") or {}),
                "occurrence_count": int(record.get("occurrence_count", 1)),
                "converted_eval_item_id": record.get("converted_eval_item_id"),
            }
            row = conn.execute(
                """
                INSERT INTO inspection_gaps (
                    id, tenant_id, question, assistant_answer, gap_type,
                    confidence, reason, suggested_action, status, metadata
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (id)
                DO UPDATE SET
                    gap_type = EXCLUDED.gap_type,
                    reason = EXCLUDED.reason,
                    suggested_action = EXCLUDED.suggested_action,
                    status = EXCLUDED.status,
                    metadata = EXCLUDED.metadata,
                    updated_at = now()
                RETURNING *
                """,
                (
                    gap_uuid,
                    tenant_uuid,
                    str(record.get("question") or ""),
                    str(record.get("assistant_answer") or record.get("reason") or ""),
                    gap_type,
                    str(record.get("confidence") or "none"),
                    str(record.get("reason") or ""),
                    str(record.get("suggested_action") or ""),
                    str(record.get("status") or "open"),
                    json.dumps(meta, ensure_ascii=False),
                ),
            ).fetchone()
        saved = self._gap_from_pg_row(row)
        self._gaps[saved["id"]] = saved
        return saved

    def get_gap(self, gap_id: str, *, tenant_id: str | None = None) -> dict[str, Any] | None:
        if not self._ensure_schema():
            gap = self._gaps.get(gap_id)
            if gap is None:
                return None
            if tenant_id is not None and gap.get("tenant_id") != tenant_id:
                return None
            return gap

        with self._connect() as conn:
            if tenant_id is not None:
                tenant_uuid = EvaluationCatalog._resolve_tenant_uuid(conn, tenant_id)
                row = conn.execute(
                    """
                    SELECT * FROM inspection_gaps
                    WHERE tenant_id = %s AND (id::text = %s OR metadata->>'gap_id' = %s)
                    LIMIT 1
                    """,
                    (tenant_uuid, gap_id, gap_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM inspection_gaps
                    WHERE id::text = %s OR metadata->>'gap_id' = %s
                    LIMIT 1
                    """,
                    (gap_id, gap_id),
                ).fetchone()
        return self._gap_from_pg_row(row) if row is not None else None

    def list_gaps(
        self,
        tenant_id: str,
        *,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        if not self._ensure_schema():
            gaps = [g for g in self._gaps.values() if g.get("tenant_id") == tenant_id]
        else:
            with self._connect() as conn:
                tenant_uuid = EvaluationCatalog._resolve_tenant_uuid(conn, tenant_id)
                rows = conn.execute(
                    """
                    SELECT * FROM inspection_gaps
                    WHERE tenant_id = %s
                    ORDER BY created_at DESC
                    """,
                    (tenant_uuid,),
                ).fetchall()
            gaps = [self._gap_from_pg_row(r) for r in rows]

        if category is not None:
            gaps = [g for g in gaps if g.get("category") == category]
        return gaps

    def mark_converted(
        self,
        gap_id: str,
        eval_item_id: str,
        *,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        if not self._ensure_schema():
            gap = self._gaps.get(gap_id)
            if gap is None:
                return None
            if tenant_id is not None and gap.get("tenant_id") != tenant_id:
                return None
            gap["converted_eval_item_id"] = eval_item_id
            gap["status"] = "in_review"
            return gap

        with self._connect() as conn:
            if tenant_id is not None:
                tenant_uuid = EvaluationCatalog._resolve_tenant_uuid(conn, tenant_id)
                row = conn.execute(
                    """
                    SELECT * FROM inspection_gaps
                    WHERE tenant_id = %s AND (id::text = %s OR metadata->>'gap_id' = %s)
                    LIMIT 1
                    """,
                    (tenant_uuid, gap_id, gap_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM inspection_gaps
                    WHERE id::text = %s OR metadata->>'gap_id' = %s
                    LIMIT 1
                    """,
                    (gap_id, gap_id),
                ).fetchone()
            if row is None:
                return None
            meta = dict(_parse_json(row.get("metadata"), {}))
            meta["converted_eval_item_id"] = eval_item_id
            updated = conn.execute(
                """
                UPDATE inspection_gaps
                SET status = 'in_review', metadata = %s::jsonb, updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (json.dumps(meta, ensure_ascii=False), str(row["id"])),
            ).fetchone()
        saved = self._gap_from_pg_row(updated)
        self._gaps[saved["id"]] = saved
        return saved
