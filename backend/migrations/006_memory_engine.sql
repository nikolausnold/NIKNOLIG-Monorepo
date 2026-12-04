-- Elektro-Engel memory (additive; 000-005 are unchanged).
-- Applied only with --approve-memory-schema (APPROVE_MEMORY_SCHEMA=1) and only after 005.
BEGIN;

-- One consent per (app, subject). Only a SHA-256 of the receipt is stored; withdrawal
-- clears the hash so the receipt can never be accepted again.
CREATE TABLE memory_consents (
    app TEXT NOT NULL CHECK (app IN ('niknolig', 'niknolig-defense')),
    subject TEXT NOT NULL CHECK (length(subject) BETWEEN 1 AND 128),
    receipt_hash BYTEA CHECK (receipt_hash IS NULL OR octet_length(receipt_hash) = 32),
    granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    PRIMARY KEY (app, subject),
    CONSTRAINT memory_consents_state CHECK ((revoked_at IS NULL) = (receipt_hash IS NOT NULL)),
    CONSTRAINT memory_consents_window CHECK (expires_at > granted_at)
);

-- Memory content is AES-256-GCM ciphertext (nonce || ciphertext || tag) bound to
-- app, subject and id; timestamps are exact epoch seconds supplied by the engine.
CREATE TABLE memory_records (
    id UUID PRIMARY KEY,
    app TEXT NOT NULL CHECK (app IN ('niknolig', 'niknolig-defense')),
    subject TEXT NOT NULL CHECK (length(subject) BETWEEN 1 AND 128),
    kind TEXT NOT NULL CHECK (kind IN ('preference', 'fact')),
    content_encrypted BYTEA NOT NULL CHECK (octet_length(content_encrypted) BETWEEN 29 AND 4096),
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL,
    CONSTRAINT memory_records_window CHECK (expires_at > created_at AND updated_at >= created_at)
);

CREATE INDEX memory_records_owner_idx ON memory_records (app, subject);
CREATE INDEX memory_records_expiry_idx ON memory_records (expires_at);

COMMIT;
