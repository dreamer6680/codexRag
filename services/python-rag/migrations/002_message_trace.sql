-- Observable trace of the agent loop for each assistant answer.
ALTER TABLE chat_messages
    ADD COLUMN IF NOT EXISTS trace jsonb NOT NULL DEFAULT '[]'::jsonb;
