-- Multi-tenant RBAC, department hierarchy, visibility controls, and fail-closed RLS.

CREATE TABLE IF NOT EXISTS tenants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    plan text NOT NULL DEFAULT 'standard',
    token_quota_monthly bigint NOT NULL DEFAULT 10000000,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'archived')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS departments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    code text NOT NULL,
    name text NOT NULL,
    parent_id uuid REFERENCES departments(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, code)
);

CREATE INDEX IF NOT EXISTS departments_tenant_idx
    ON departments (tenant_id, code);

CREATE TABLE IF NOT EXISTS tenant_members (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('platform_admin', 'tenant_admin', 'dept_editor', 'member', 'auditor')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'invited', 'disabled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, user_id)
);

CREATE INDEX IF NOT EXISTS tenant_members_user_idx
    ON tenant_members (user_id, status);

CREATE TABLE IF NOT EXISTS department_members (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    PRIMARY KEY (tenant_id, department_id, user_id)
);

CREATE INDEX IF NOT EXISTS department_members_user_idx
    ON department_members (tenant_id, user_id);

-- Add tenant_id to existing core tables.
ALTER TABLE knowledge_bases
    ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants(id);

ALTER TABLE rag_documents
    ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants(id);

ALTER TABLE chat_conversations
    ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants(id);

ALTER TABLE chat_messages
    ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants(id);

ALTER TABLE model_channels
    ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants(id);

ALTER TABLE model_runtime_settings
    ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants(id);

-- Add visibility and department access controls to knowledge_bases and rag_documents.
ALTER TABLE knowledge_bases
    ADD COLUMN IF NOT EXISTS visibility text NOT NULL DEFAULT 'private',
    ADD COLUMN IF NOT EXISTS allowed_department_ids uuid[] NOT NULL DEFAULT '{}';

ALTER TABLE rag_documents
    ADD COLUMN IF NOT EXISTS visibility text NOT NULL DEFAULT 'private',
    ADD COLUMN IF NOT EXISTS allowed_department_ids uuid[] NOT NULL DEFAULT '{}';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'knowledge_bases_visibility_check'
    ) THEN
        ALTER TABLE knowledge_bases
            ADD CONSTRAINT knowledge_bases_visibility_check
            CHECK (visibility IN ('private', 'department', 'tenant'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'rag_documents_visibility_check'
    ) THEN
        ALTER TABLE rag_documents
            ADD CONSTRAINT rag_documents_visibility_check
            CHECK (visibility IN ('private', 'department', 'tenant'));
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS knowledge_bases_tenant_idx
    ON knowledge_bases (tenant_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS rag_documents_tenant_idx
    ON rag_documents (tenant_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS chat_conversations_tenant_idx
    ON chat_conversations (tenant_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS chat_messages_tenant_idx
    ON chat_messages (tenant_id, conversation_id, created_at);

CREATE INDEX IF NOT EXISTS model_channels_tenant_idx
    ON model_channels (tenant_id, enabled);

-- Idempotent backfill: ensure every existing user has a personal tenant and tenant_admin membership.
INSERT INTO tenants (id, slug, name, plan, status)
SELECT
    gen_random_uuid(),
    'personal-' || left(u.id::text, 8),
    COALESCE(NULLIF(u.display_name, ''), NULLIF(u.email, ''), '个人空间'),
    'personal',
    'active'
FROM app_users u
WHERE NOT EXISTS (
    SELECT 1 FROM tenants t
    WHERE t.slug = 'personal-' || left(u.id::text, 8)
)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO tenant_members (tenant_id, user_id, role, status)
SELECT t.id, u.id, 'tenant_admin', 'active'
FROM app_users u
JOIN tenants t ON t.slug = 'personal-' || left(u.id::text, 8)
WHERE NOT EXISTS (
    SELECT 1 FROM tenant_members tm
    WHERE tm.tenant_id = t.id AND tm.user_id = u.id
)
ON CONFLICT (tenant_id, user_id) DO NOTHING;

UPDATE knowledge_bases kb
SET tenant_id = t.id
FROM tenants t
WHERE kb.tenant_id IS NULL
  AND t.slug = 'personal-' || left(kb.owner_id::text, 8);

UPDATE rag_documents d
SET tenant_id = t.id
FROM tenants t
WHERE d.tenant_id IS NULL
  AND d.owner_id IS NOT NULL
  AND t.slug = 'personal-' || left(d.owner_id::text, 8);

UPDATE chat_conversations c
SET tenant_id = t.id
FROM tenants t
WHERE c.tenant_id IS NULL
  AND t.slug = 'personal-' || left(c.owner_id::text, 8);

UPDATE chat_messages m
SET tenant_id = c.tenant_id
FROM chat_conversations c
WHERE m.tenant_id IS NULL
  AND m.conversation_id = c.id
  AND c.tenant_id IS NOT NULL;

-- Helper function for PostgreSQL Row-Level Security.
CREATE OR REPLACE FUNCTION current_tenant_uuid()
RETURNS uuid LANGUAGE sql STABLE AS $$
    SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;
$$;

-- Enable fail-closed RLS on new multi-tenant tables when app.rls_enforced = 'on'.
ALTER TABLE departments ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE department_members ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['departments', 'tenant_members', 'department_members']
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
