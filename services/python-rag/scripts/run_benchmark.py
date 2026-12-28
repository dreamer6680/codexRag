#!/usr/bin/env python3
"""CLI runner for the Benchmark & Performance Metrics Monitoring Database.

Usage:
    cd services/python-rag && PYTHONPATH=. .venv/bin/python scripts/run_benchmark.py \
        --tag baseline --mode retrieval_only --dataset track_a_tuning_50 --max-items 30

    # Compare against an earlier baseline tag:
    cd services/python-rag && PYTHONPATH=. .venv/bin/python scripts/run_benchmark.py \
        --tag opt_v1 --mode retrieval_only --dataset track_a_tuning_50 --max-items 30 \
        --compare-tag baseline
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path
from typing import Any
from uuid import UUID

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.evaluation.benchmark_db import (
    BenchmarkRunner,
    BenchmarkStore,
    compare_benchmark_runs,
    default_sqlite_path,
    format_markdown_report,
)
from app.platform.agent_profiles import AgentProfileService
from app.platform.approvals import ActionApprovalService
from app.platform.business_service import BusinessDataService
from app.platform.connectors import TenantConnectorService
from app.platform.data_query import DataQueryTool
from app.platform.memory_service import MemoryService
from app.settings import settings
from app.tenant_context import TenantContext


def _resolve_pg_actor(
    dsn: str | None,
    requested_tenant: str,
    requested_owner_id: str | None,
) -> tuple[UUID, UUID, str]:
    """Discover `(tenant_uuid, owner_uuid, tenant_slug)` with ready documents in Postgres."""
    fallback_tenant = uuid.uuid5(uuid.NAMESPACE_DNS, f"tenant:{requested_tenant}")
    fallback_owner = (
        UUID(requested_owner_id)
        if requested_owner_id
        else UUID("00000000-0000-0000-0000-000000000001")
    )
    if not dsn:
        return fallback_tenant, fallback_owner, requested_tenant

    try:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            tenant_row = None
            try:
                UUID(requested_tenant)
                tenant_row = conn.execute(
                    "SELECT id, slug FROM tenants WHERE id = %s LIMIT 1",
                    (requested_tenant,),
                ).fetchone()
            except ValueError:
                tenant_row = conn.execute(
                    "SELECT id, slug FROM tenants WHERE slug = %s LIMIT 1",
                    (requested_tenant,),
                ).fetchone()

            if tenant_row is not None:
                tenant_uuid = UUID(str(tenant_row["id"]))
                tenant_slug = str(tenant_row["slug"])
            else:
                tenant_uuid = fallback_tenant
                tenant_slug = requested_tenant

            if requested_owner_id:
                return tenant_uuid, UUID(requested_owner_id), tenant_slug

            # Prefer an owner with ready documents in the requested tenant
            doc_row = conn.execute(
                """
                SELECT owner_id, tenant_id
                FROM rag_documents
                WHERE status = 'ready' AND tenant_id = %s
                GROUP BY owner_id, tenant_id
                ORDER BY count(*) DESC
                LIMIT 1
                """,
                (tenant_uuid,),
            ).fetchone()
            if doc_row is not None and doc_row.get("owner_id"):
                return tenant_uuid, UUID(str(doc_row["owner_id"])), tenant_slug

            # Otherwise fall back to whichever owner/tenant currently holds the indexed corpus
            any_doc = conn.execute(
                """
                SELECT owner_id, tenant_id
                FROM rag_documents
                WHERE status = 'ready'
                GROUP BY owner_id, tenant_id
                ORDER BY count(*) DESC
                LIMIT 1
                """
            ).fetchone()
            if any_doc is not None and any_doc.get("owner_id"):
                owner_uuid = UUID(str(any_doc["owner_id"]))
                if any_doc.get("tenant_id"):
                    doc_tid = UUID(str(any_doc["tenant_id"]))
                    slug_row = conn.execute(
                        "SELECT slug FROM tenants WHERE id = %s LIMIT 1",
                        (doc_tid,),
                    ).fetchone()
                    return (
                        doc_tid,
                        owner_uuid,
                        str(slug_row["slug"]) if slug_row else tenant_slug,
                    )
                return tenant_uuid, owner_uuid, tenant_slug

            user_row = conn.execute(
                "SELECT id FROM app_users ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if user_row is not None:
                return tenant_uuid, UUID(str(user_row["id"])), tenant_slug
    except Exception:
        pass

    return fallback_tenant, fallback_owner, requested_tenant


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run RAG/Agent performance benchmarks and persist metrics to Postgres & SQLite."
    )
    parser.add_argument(
        "--tag",
        default="baseline",
        help="Run tag label (e.g. baseline, opt_v1, after_cache).",
    )
    parser.add_argument(
        "--mode",
        choices=["retrieval_only", "pipeline", "agent"],
        default="retrieval_only",
        help="Benchmark execution mode.",
    )
    parser.add_argument(
        "--dataset",
        default=None,
        help="Dataset id (default: track_a_tuning_50, or agent_mixed for agent mode).",
    )
    parser.add_argument(
        "--max-items",
        type=int,
        default=None,
        help="Maximum questions to evaluate (default: 30 for retrieval_only, 10 for pipeline/agent).",
    )
    parser.add_argument(
        "--tenant",
        default="tenant_xinghai",
        help="Tenant slug or UUID (default: tenant_xinghai).",
    )
    parser.add_argument(
        "--owner-id",
        default=None,
        help="Explicit owner UUID for document scope (auto-discovered from Postgres if omitted).",
    )
    parser.add_argument(
        "--compare-tag",
        default=None,
        help="Compare this run against the latest stored run with the given tag.",
    )
    parser.add_argument(
        "--sqlite-path",
        default=str(default_sqlite_path()),
        help="SQLite mirror database path (default: eval/benchmark_metrics.db).",
    )
    parser.add_argument(
        "--no-postgres",
        action="store_true",
        help="Disable PostgreSQL persistence and write only to SQLite.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print JSON output instead of Markdown.",
    )
    return parser


async def _run_cli(args: argparse.Namespace) -> int:
    dsn = None if args.no_postgres else settings.postgres_dsn
    sqlite_path = Path(args.sqlite_path) if args.sqlite_path else None
    store = BenchmarkStore(dsn=dsn, sqlite_path=sqlite_path)

    tenant_uuid, owner_uuid, tenant_slug = _resolve_pg_actor(
        dsn,
        args.tenant,
        args.owner_id,
    )
    tenant_ctx = TenantContext(
        tenant_id=tenant_uuid,
        tenant_slug=tenant_slug,
        tenant_name=tenant_slug,
        user_id=owner_uuid,
        email="benchmark@local.test",
        display_name="Benchmark Runner",
        role="tenant_admin",
    )

    agent_profile = None
    data_query_tool = None
    approval_service = None
    connector_service = None
    memory_service = None
    if args.mode == "agent":
        use_mem = not store.is_postgres_active
        business_service = BusinessDataService(use_memory=use_mem)
        data_query_tool = DataQueryTool(business_service)
        approval_service = ActionApprovalService(use_memory=use_mem)
        connector_service = TenantConnectorService(use_memory=use_mem)
        memory_service = MemoryService(use_memory=use_mem)
        agent_service = AgentProfileService(use_memory=use_mem)
        profiles = agent_service.ensure_defaults(str(tenant_uuid))
        agent_profile = next(
            (p for p in profiles if p.is_default),
            profiles[0] if profiles else None,
        )

    runner = BenchmarkRunner(
        store=store,
        owner_id=owner_uuid,
        tenant_context=tenant_ctx,
        agent_profile=agent_profile,
        data_query_tool=data_query_tool,
        approval_service=approval_service,
        connector_service=connector_service,
        memory_service=memory_service,
    )
    run_record = await runner.run(
        run_tag=args.tag,
        mode=args.mode,
        dataset_id=args.dataset,
        max_items=args.max_items,
        tenant_id=str(tenant_uuid),
    )

    baseline: dict[str, Any] | None = None
    deltas: dict[str, float] | None = None
    if args.compare_tag:
        matches = store.list_runs(
            tenant_id=run_record["tenant_id"],
            limit=20,
            run_tag=args.compare_tag,
        )
        baseline = next((r for r in matches if r["id"] != run_record["id"]), None)
        if baseline is None:
            # Also try across all tenants in case the baseline was recorded under another tenant label
            all_matches = store.list_runs(limit=20, run_tag=args.compare_tag)
            baseline = next((r for r in all_matches if r["id"] != run_record["id"]), None)
        if baseline is not None:
            deltas = compare_benchmark_runs(baseline, run_record)

    if args.json:
        payload: dict[str, Any] = {
            "run": run_record,
            "postgres_persisted": store.is_postgres_active,
            "sqlite_path": str(sqlite_path) if sqlite_path else None,
        }
        if baseline is not None and deltas is not None:
            payload["baseline"] = baseline
            payload["deltas"] = deltas
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_markdown_report(run_record, baseline=baseline, deltas=deltas))
        print()
        backends: list[str] = []
        if store.is_postgres_active:
            backends.append("PostgreSQL (`benchmark_runs`)")
        if sqlite_path is not None:
            backends.append(f"SQLite (`{sqlite_path}`)")
        print(f"Saved to: {', '.join(backends) if backends else 'memory'}")
        if args.compare_tag and baseline is None:
            print(f"[warn] No earlier run found with --compare-tag '{args.compare_tag}'.")

    return 0


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
