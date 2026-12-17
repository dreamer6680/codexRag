-- Knowledge bases group documents and are the unit of chat access control.
CREATE TABLE IF NOT EXISTS knowledge_bases (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES app_users(id),
    name text NOT NULL,
    description text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS knowledge_bases_owner_name_idx
    ON knowledge_bases (owner_id, lower(name));

CREATE INDEX IF NOT EXISTS knowledge_bases_owner_created_idx
    ON knowledge_bases (owner_id, created_at);

ALTER TABLE rag_documents
    ADD COLUMN IF NOT EXISTS knowledge_base_id uuid REFERENCES knowledge_bases(id);

CREATE INDEX IF NOT EXISTS rag_documents_knowledge_base_idx
    ON rag_documents (knowledge_base_id, updated_at DESC);

-- Every existing owner gets one default knowledge base, and their documents
-- are attached to it so retrieval behaviour is unchanged after the migration.
INSERT INTO knowledge_bases (id, owner_id, name, description)
SELECT gen_random_uuid(), d.owner_id, '默认知识库', '迁移时为已有资料自动创建'
FROM (SELECT DISTINCT owner_id FROM rag_documents WHERE owner_id IS NOT NULL) AS d
WHERE NOT EXISTS (
    SELECT 1 FROM knowledge_bases kb
    WHERE kb.owner_id = d.owner_id AND kb.name = '默认知识库'
);

UPDATE rag_documents d
SET knowledge_base_id = kb.id
FROM knowledge_bases kb
WHERE d.knowledge_base_id IS NULL
  AND kb.owner_id = d.owner_id
  AND kb.name = '默认知识库';

-- Explicit per-conversation grants. No rows means "all of the owner's bases",
-- which keeps existing conversations working. Any row narrows the scope.
CREATE TABLE IF NOT EXISTS conversation_knowledge_bases (
    conversation_id uuid NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
    knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    owner_id uuid NOT NULL REFERENCES app_users(id),
    PRIMARY KEY (conversation_id, knowledge_base_id)
);

CREATE INDEX IF NOT EXISTS conversation_knowledge_bases_owner_idx
    ON conversation_knowledge_bases (owner_id, conversation_id);
