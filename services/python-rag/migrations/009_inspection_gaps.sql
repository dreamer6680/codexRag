-- Offline refusal and knowledge gap inspection records.

CREATE TABLE IF NOT EXISTS inspection_gaps (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    conversation_id uuid REFERENCES chat_conversations(id) ON DELETE SET NULL,
    message_id uuid REFERENCES chat_messages(id) ON DELETE SET NULL,
    user_id uuid REFERENCES app_users(id) ON DELETE SET NULL,
    question text NOT NULL,
    assistant_answer text NOT NULL DEFAULT '',
    gap_type text NOT NULL DEFAULT 'refusal' CHECK (gap_type IN ('refusal', 'low_confidence', 'missing_evidence', 'permission_denied', 'tool_failure')),
    confidence text NOT NULL DEFAULT 'none',
    reason text NOT NULL DEFAULT '',
    suggested_action text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_review', 'resolved', 'dismissed')),
    resolved_by uuid REFERENCES app_users(id) ON DELETE SET NULL,
    resolution_note text,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS inspection_gaps_tenant_status_idx
    ON inspection_gaps (tenant_id, status, created_at DESC);

ALTER TABLE inspection_gaps ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    DROP POLICY IF EXISTS inspection_gaps_tenant_isolation ON inspection_gaps;
    CREATE POLICY inspection_gaps_tenant_isolation ON inspection_gaps
        USING (
            CASE
                WHEN current_setting('app.rls_enforced', true) = 'on'
                THEN tenant_id = current_tenant_uuid()
                ELSE true
            END
        )
        WITH CHECK (
            CASE
                WHEN current_setting('app.rls_enforced', true) = 'on'
                THEN tenant_id = current_tenant_uuid()
                ELSE true
            END
        );
END
$$;
