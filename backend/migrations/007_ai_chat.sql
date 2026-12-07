-- Server-side AI chat: encrypted conversation history and durable usage accounting
-- (additive; 000-006 are unchanged).
-- Applied only with --approve-ai-chat-schema (APPROVE_AI_CHAT_SCHEMA=1) and only after 006.
BEGIN;

-- Titles and message bodies are AES-256-GCM ciphertext (nonce || ciphertext || tag) bound to
-- app, subject and id. Every row is scoped by (app, subject), so the app areas never share history.
CREATE TABLE ai_conversations (
    id UUID PRIMARY KEY,
    app TEXT NOT NULL CHECK (app IN ('niknolig', 'niknolig-defense')),
    subject TEXT NOT NULL CHECK (length(subject) BETWEEN 1 AND 128),
    title_encrypted BYTEA NOT NULL CHECK (octet_length(title_encrypted) BETWEEN 29 AND 1024),
    message_count INTEGER NOT NULL DEFAULT 0 CHECK (message_count BETWEEN 0 AND 400),
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    CONSTRAINT ai_conversations_window CHECK (updated_at >= created_at)
);

CREATE INDEX ai_conversations_owner_idx ON ai_conversations (app, subject, updated_at);
CREATE INDEX ai_conversations_updated_idx ON ai_conversations (updated_at);

-- client_id is the idempotency key of a user message: a retry after a lost response returns the
-- stored answer instead of calling the provider (and charging the quota) a second time.
CREATE TABLE ai_messages (
    id UUID PRIMARY KEY,
    conversation_id UUID NOT NULL REFERENCES ai_conversations (id) ON DELETE CASCADE,
    seq INTEGER NOT NULL CHECK (seq >= 1),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    client_id UUID,
    content_encrypted BYTEA NOT NULL CHECK (octet_length(content_encrypted) BETWEEN 29 AND 32768),
    created_at DOUBLE PRECISION NOT NULL,
    CONSTRAINT ai_messages_sequence UNIQUE (conversation_id, seq),
    CONSTRAINT ai_messages_client_id UNIQUE (conversation_id, client_id),
    CONSTRAINT ai_messages_client_role CHECK (client_id IS NULL OR role = 'user')
);

-- Durable per-account, per-day usage. Cost is whole micro-euro; reservations are made before the
-- provider call and settled afterwards, so concurrent requests can never exceed a limit.
CREATE TABLE ai_usage (
    app TEXT NOT NULL CHECK (app IN ('niknolig', 'niknolig-defense')),
    subject TEXT NOT NULL CHECK (length(subject) BETWEEN 1 AND 128),
    day DATE NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0 CHECK (calls >= 0),
    input_tokens BIGINT NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens BIGINT NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    cost_micro_eur BIGINT NOT NULL DEFAULT 0 CHECK (cost_micro_eur >= 0),
    PRIMARY KEY (app, subject, day)
);

CREATE INDEX ai_usage_day_idx ON ai_usage (day);

COMMIT;
