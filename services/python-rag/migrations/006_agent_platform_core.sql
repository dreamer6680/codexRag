-- Agent platform core tables: profiles, connectors, action audits, memories, usage ledger, and LangGraph checkpoints.

CREATE TABLE IF NOT EXISTS agent_profiles (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    slug text NOT NULL,
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    system_prompt text NOT NULL DEFAULT '',
    enabled_capabilities text[] NOT NULL DEFAULT ARRAY['rag', 'biz_query'],
    allowed_connector_ids uuid[] NOT NULL DEFAULT '{}',
    allowed_kb_ids uuid[] NOT NULL DEFAULT '{}',
    model_override text,
    temperature double precision NOT NULL DEFAULT 0.2,
    max_tool_calls integer NOT NULL DEFAULT 6,
    is_default boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled', 'archived')),
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, slug)
);

CREATE INDEX IF NOT EXISTS agent_profiles_tenant_idx
    ON agent_profiles (tenant_id, status, is_default DESC);

ALTER TABLE chat_conversations
    ADD COLUMN IF NOT EXISTS agent_id uuid REFERENCES agent_profiles(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS tenant_connectors (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name text NOT NULL,
    connector_type text NOT NULL CHECK (connector_type IN ('http', 'mcp', 'webhook')),
    base_url text NOT NULL,
    auth_type text NOT NULL DEFAULT 'none' CHECK (auth_type IN ('none', 'bearer', 'api_key', 'basic')),
    encrypted_secret text NOT NULL DEFAULT '',
    headers_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    allowed_methods text[] NOT NULL DEFAULT ARRAY['GET'],
    timeout_seconds integer NOT NULL DEFAULT 15,
    enabled boolean NOT NULL DEFAULT true,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);

CREATE INDEX IF NOT EXISTS tenant_connectors_tenant_idx
    ON tenant_connectors (tenant_id, enabled);

CREATE TABLE IF NOT EXISTS agent_action_audits (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    conversation_id uuid REFERENCES chat_conversations(id) ON DELETE SET NULL,
    thread_id text,
    agent_id uuid REFERENCES agent_profiles(id) ON DELETE SET NULL,
    user_id uuid REFERENCES app_users(id) ON DELETE SET NULL,
    action_type text NOT NULL,
    action_name text NOT NULL,
    risk_level text NOT NULL DEFAULT 'low' CHECK (risk_level IN ('low', 'medium', 'high', 'critical')),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'executed', 'failed', 'cancelled')),
    input_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    output_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    approver_id uuid REFERENCES app_users(id) ON DELETE SET NULL,
    approval_note text,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS agent_action_audits_tenant_status_idx
    ON agent_action_audits (tenant_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS tenant_memories (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    layer text NOT NULL CHECK (layer IN ('session', 'user', 'tenant')),
    scope_id text NOT NULL,
    memory_key text NOT NULL,
    content text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    importance double precision NOT NULL DEFAULT 0.5,
    expires_at timestamptz,
    created_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, layer, scope_id, memory_key)
);

CREATE INDEX IF NOT EXISTS tenant_memories_lookup_idx
    ON tenant_memories (tenant_id, layer, scope_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS tenant_usage_ledger (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id uuid REFERENCES app_users(id) ON DELETE SET NULL,
    conversation_id uuid REFERENCES chat_conversations(id) ON DELETE SET NULL,
    model_id text NOT NULL DEFAULT '',
    operation text NOT NULL DEFAULT 'chat',
    prompt_tokens integer NOT NULL DEFAULT 0,
    completion_tokens integer NOT NULL DEFAULT 0,
    total_tokens integer NOT NULL DEFAULT 0,
    cost_usd double precision NOT NULL DEFAULT 0.0,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS tenant_usage_ledger_tenant_created_idx
    ON tenant_usage_ledger (tenant_id, created_at DESC);

-- Durable LangGraph workflow checkpoints and pending writes.
CREATE TABLE IF NOT EXISTS workflow_checkpoints (
    thread_id text NOT NULL,
    checkpoint_ns text NOT NULL DEFAULT '',
    checkpoint_id text NOT NULL,
    parent_checkpoint_id text,
    type text NOT NULL,
    checkpoint bytea NOT NULL,
    metadata bytea NOT NULL,
    tenant_id uuid REFERENCES tenants(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);

CREATE INDEX IF NOT EXISTS workflow_checkpoints_tenant_thread_idx
    ON workflow_checkpoints (tenant_id, thread_id, created_at DESC);

CREATE TABLE IF NOT EXISTS workflow_writes (
    thread_id text NOT NULL,
    checkpoint_ns text NOT NULL DEFAULT '',
    checkpoint_id text NOT NULL,
    task_id text NOT NULL,
    idx integer NOT NULL,
    channel text NOT NULL,
    type text NOT NULL,
    blob bytea NOT NULL,
    tenant_id uuid REFERENCES tenants(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);

CREATE INDEX IF NOT EXISTS workflow_writes_tenant_thread_idx
    ON workflow_writes (tenant_id, thread_id, checkpoint_id);

-- Enable fail-closed RLS on agent platform tables.
ALTER TABLE agent_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_connectors ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_action_audits ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_memories ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_usage_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_checkpoints ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_writes ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'agent_profiles',
        'tenant_connectors',
        'agent_action_audits',
        'tenant_memories',
        'tenant_usage_ledger',
        'workflow_checkpoints',
        'workflow_writes'
    ]
    LOOP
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
