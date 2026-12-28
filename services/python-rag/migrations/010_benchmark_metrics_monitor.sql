-- Persistent Benchmark & Performance Metrics Monitoring tables.
-- Tracks retrieval latency, end-to-end latency, token usage, recall/MRR,
-- accuracy, citation precision, refusal accuracy, cache hits, and zero-leak gates.

CREATE TABLE IF NOT EXISTS benchmark_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_tag text NOT NULL DEFAULT 'baseline',
    mode text NOT NULL CHECK (mode IN ('retrieval_only', 'pipeline', 'agent')),
    dataset_id text NOT NULL DEFAULT 'track_a_tuning_50',
    git_sha text NOT NULL DEFAULT '',
    sample_size integer NOT NULL DEFAULT 0,
    avg_retrieval_ms double precision NOT NULL DEFAULT 0,
    p95_retrieval_ms double precision NOT NULL DEFAULT 0,
    avg_rerank_ms double precision NOT NULL DEFAULT 0,
    avg_llm_ms double precision NOT NULL DEFAULT 0,
    avg_total_ms double precision NOT NULL DEFAULT 0,
    p95_total_ms double precision NOT NULL DEFAULT 0,
    avg_prompt_tokens double precision NOT NULL DEFAULT 0,
    avg_completion_tokens double precision NOT NULL DEFAULT 0,
    avg_total_tokens double precision NOT NULL DEFAULT 0,
    recall_at_k double precision NOT NULL DEFAULT 0,
    mrr double precision NOT NULL DEFAULT 0,
    accuracy double precision NOT NULL DEFAULT 0,
    citation_precision double precision NOT NULL DEFAULT 0,
    refusal_accuracy double precision NOT NULL DEFAULT 0,
    cache_hit_rate double precision NOT NULL DEFAULT 0,
    leak_rate double precision NOT NULL DEFAULT 0,
    config_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS benchmark_runs_tenant_created_idx
    ON benchmark_runs (tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS benchmark_runs_tenant_tag_idx
    ON benchmark_runs (tenant_id, run_tag, created_at DESC);

CREATE TABLE IF NOT EXISTS benchmark_case_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
    item_id text NOT NULL,
    question text NOT NULL DEFAULT '',
    category text NOT NULL DEFAULT '',
    answerable boolean NOT NULL DEFAULT true,
    retrieval_ms double precision NOT NULL DEFAULT 0,
    rerank_ms double precision NOT NULL DEFAULT 0,
    llm_ms double precision NOT NULL DEFAULT 0,
    total_ms double precision NOT NULL DEFAULT 0,
    prompt_tokens integer NOT NULL DEFAULT 0,
    completion_tokens integer NOT NULL DEFAULT 0,
    total_tokens integer NOT NULL DEFAULT 0,
    recall_hit boolean NOT NULL DEFAULT false,
    reciprocal_rank double precision NOT NULL DEFAULT 0,
    accuracy_score double precision NOT NULL DEFAULT 0,
    citation_precision double precision NOT NULL DEFAULT 0,
    refused boolean NOT NULL DEFAULT false,
    refusal_correct boolean NOT NULL DEFAULT true,
    cache_hit boolean NOT NULL DEFAULT false,
    leaked boolean NOT NULL DEFAULT false,
    citations_count integer NOT NULL DEFAULT 0,
    answer text NOT NULL DEFAULT '',
    error text,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS benchmark_case_results_run_idx
    ON benchmark_case_results (run_id);

CREATE INDEX IF NOT EXISTS benchmark_case_results_tenant_run_idx
    ON benchmark_case_results (tenant_id, run_id);

DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['benchmark_runs', 'benchmark_case_results']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('DROP POLICY IF EXISTS %I ON %I', tbl || '_tenant_isolation', tbl);
        EXECUTE format(
            'CREATE POLICY %I ON %I USING (
                CASE
                    WHEN current_setting(''app.rls_enforced'', true) = ''on''
                    THEN tenant_id = current_tenant_uuid()
                    ELSE true
                END
            ) WITH CHECK (
                CASE
                    WHEN current_setting(''app.rls_enforced'', true) = ''on''
                    THEN tenant_id = current_tenant_uuid()
                    ELSE true
                END
            )',
            tbl || '_tenant_isolation',
            tbl
        );
    END LOOP;
END
$$;
