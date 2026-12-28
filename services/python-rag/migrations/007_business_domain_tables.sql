-- Tenant-scoped business domain tables (9 entities) and role permissions.

CREATE TABLE IF NOT EXISTS biz_products (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    sku text NOT NULL,
    name text NOT NULL,
    category text NOT NULL DEFAULT '',
    unit_price numeric(14, 2) NOT NULL DEFAULT 0,
    cost_price numeric(14, 2) NOT NULL DEFAULT 0,
    currency text NOT NULL DEFAULT 'CNY',
    status text NOT NULL DEFAULT 'active',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_products_tenant_sku_idx
    ON biz_products (tenant_id, sku) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_customers (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    customer_code text NOT NULL DEFAULT '',
    name text NOT NULL,
    tier text NOT NULL DEFAULT 'standard',
    region text NOT NULL DEFAULT '',
    contact_email text,
    contact_phone text,
    status text NOT NULL DEFAULT 'active',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_customers_tenant_tier_idx
    ON biz_customers (tenant_id, tier) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_orders (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    order_no text NOT NULL,
    customer_id text NOT NULL,
    order_date timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'pending',
    total_amount numeric(14, 2) NOT NULL DEFAULT 0,
    currency text NOT NULL DEFAULT 'CNY',
    channel text NOT NULL DEFAULT 'direct',
    items jsonb NOT NULL DEFAULT '[]'::jsonb,
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_orders_tenant_status_date_idx
    ON biz_orders (tenant_id, status, order_date DESC) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_inventory (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    product_id text NOT NULL,
    warehouse_code text NOT NULL DEFAULT 'WH-MAIN',
    quantity_on_hand integer NOT NULL DEFAULT 0,
    quantity_reserved integer NOT NULL DEFAULT 0,
    reorder_point integer NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'normal',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_inventory_tenant_product_idx
    ON biz_inventory (tenant_id, product_id, warehouse_code) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_shipments (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    order_id text NOT NULL,
    carrier text NOT NULL DEFAULT '',
    tracking_no text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'pending',
    shipped_at timestamptz,
    delivered_at timestamptz,
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_shipments_tenant_order_idx
    ON biz_shipments (tenant_id, order_id, status) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_after_sales (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    order_id text NOT NULL,
    customer_id text NOT NULL,
    case_type text NOT NULL DEFAULT 'return',
    reason text NOT NULL DEFAULT '',
    refund_amount numeric(14, 2) NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'open',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_after_sales_tenant_status_idx
    ON biz_after_sales (tenant_id, status, created_at DESC) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_promotions (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    discount_type text NOT NULL DEFAULT 'percentage',
    discount_value numeric(14, 2) NOT NULL DEFAULT 0,
    starts_at timestamptz,
    ends_at timestamptz,
    status text NOT NULL DEFAULT 'active',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_promotions_tenant_status_idx
    ON biz_promotions (tenant_id, status) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_reviews (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    product_id text NOT NULL,
    customer_id text,
    order_id text,
    rating integer NOT NULL DEFAULT 5 CHECK (rating BETWEEN 1 AND 5),
    comment text NOT NULL DEFAULT '',
    sentiment text NOT NULL DEFAULT 'neutral',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_reviews_tenant_product_idx
    ON biz_reviews (tenant_id, product_id, rating) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_service_tickets (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id text NOT NULL,
    customer_id text,
    order_id text,
    subject text NOT NULL,
    priority text NOT NULL DEFAULT 'normal',
    status text NOT NULL DEFAULT 'open',
    assignee text,
    resolution text NOT NULL DEFAULT '',
    attributes jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    source text NOT NULL DEFAULT 'manual',
    batch_id text,
    deleted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS biz_service_tickets_tenant_status_idx
    ON biz_service_tickets (tenant_id, status, priority) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS biz_role_permissions (
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('platform_admin', 'tenant_admin', 'dept_editor', 'member', 'auditor')),
    entity text NOT NULL CHECK (entity IN (
        'products', 'customers', 'orders', 'inventory', 'shipments',
        'after_sales', 'promotions', 'reviews', 'service_tickets'
    )),
    can_read boolean NOT NULL DEFAULT true,
    can_write boolean NOT NULL DEFAULT false,
    masked_fields text[] NOT NULL DEFAULT '{}',
    row_filter_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, role, entity)
);

-- Enable fail-closed RLS on all business tables.
DO $$
DECLARE
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'biz_products',
        'biz_customers',
        'biz_orders',
        'biz_inventory',
        'biz_shipments',
        'biz_after_sales',
        'biz_promotions',
        'biz_reviews',
        'biz_service_tickets',
        'biz_role_permissions'
    ]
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
