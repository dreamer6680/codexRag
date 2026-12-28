-- Dual-track Evaluation Lab tables: datasets, items, runs, and per-item results.

CREATE TABLE IF NOT EXISTS eval_datasets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    slug text NOT NULL,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    track text NOT NULL DEFAULT 'dual' CHECK (track IN ('rag', 'agent', 'dual')),
    version integer NOT NULL DEFAULT 1,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, slug, version)
);

CREATE INDEX IF NOT EXISTS eval_datasets_tenant_idx
    ON eval_datasets (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS eval_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    dataset_id uuid NOT NULL REFERENCES eval_datasets(id) ON DELETE CASCADE,
    item_code text NOT NULL,
    track text NOT NULL CHECK (track IN ('rag', 'agent')),
    category text NOT NULL DEFAULT 'general',
    question text NOT NULL,
    expected_answer text NOT NULL DEFAULT '',
    expected_evidence_prefixes text[] NOT NULL DEFAULT '{}',
    expected_should_refuse boolean NOT NULL DEFAULT false,
    rubric jsonb NOT NULL DEFAULT '{}'::jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dataset_id, item_code)
);

CREATE INDEX IF NOT EXISTS eval_items_dataset_idx
    ON eval_items (tenant_id, dataset_id, track);

CREATE TABLE IF NOT EXISTS eval_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    dataset_id uuid NOT NULL REFERENCES eval_datasets(id) ON DELETE CASCADE,
    agent_id uuid REFERENCES agent_profiles(id) ON DELETE SET NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
    config jsonb NOT NULL DEFAULT '{}'::jsonb,
    summary_metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
    total_items integer NOT NULL DEFAULT 0,
    completed_items integer NOT NULL DEFAULT 0,
    started_at timestamptz,
    finished_at timestamptz,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS eval_runs_tenant_idx
    ON eval_runs (tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS eval_run_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
    item_id uuid NOT NULL REFERENCES eval_items(id) ON DELETE CASCADE,
    answer text NOT NULL DEFAULT '',
    citations jsonb NOT NULL DEFAULT '[]'::jsonb,
    trace jsonb NOT NULL DEFAULT '[]'::jsonb,
    scores jsonb NOT NULL DEFAULT '{}'::jsonb,
    passed boolean NOT NULL DEFAULT false,
    refused boolean NOT NULL DEFAULT false,
    latency_ms integer NOT NULL DEFAULT 0,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, item_id)
);

CREATE INDEX IF NOT EXISTS eval_run_results_run_idx
    ON eval_run_results (tenant_id, run_id, passed);

DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['eval_datasets', 'eval_items', 'eval_runs', 'eval_run_results']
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
