-- Model channels and models are runtime configuration stored in Postgres.
-- The .env values remain the bootstrap defaults until a channel is configured
-- and saved from the UI; see model_runtime_settings.source semantics in code.

CREATE TABLE IF NOT EXISTS model_channels (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT NOT NULL CHECK (provider IN ('ollama', 'openai_compatible')),
    base_url TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT '',
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS model_catalog (
    id UUID PRIMARY KEY,
    channel_id UUID NOT NULL REFERENCES model_channels(id) ON DELETE CASCADE,
    model_id TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    chat BOOLEAN NOT NULL DEFAULT TRUE,
    embedding BOOLEAN NOT NULL DEFAULT FALSE,
    rerank BOOLEAN NOT NULL DEFAULT FALSE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    priority INTEGER NOT NULL DEFAULT 100,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (channel_id, model_id)
);

CREATE INDEX IF NOT EXISTS idx_model_catalog_channel ON model_catalog(channel_id);

CREATE TABLE IF NOT EXISTS model_runtime_settings (
    id BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
    chat_model_id UUID REFERENCES model_catalog(id) ON DELETE SET NULL,
    fallback_chat_model_id UUID REFERENCES model_catalog(id) ON DELETE SET NULL,
    embedding_model_id UUID REFERENCES model_catalog(id) ON DELETE SET NULL,
    rerank_model_id UUID REFERENCES model_catalog(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
