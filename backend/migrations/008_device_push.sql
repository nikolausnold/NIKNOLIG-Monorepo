-- Push registration for the device connection API (additive; 000-007 are unchanged).
-- Applied only with --approve-device-push-schema and only after 007.
-- One Firebase Cloud Messaging token per device installation. The composite key ties the token to the
-- installation's own app area, so a token registered by one app can never be addressed through the other.
BEGIN;

CREATE TABLE device_push_tokens (
    device_id UUID PRIMARY KEY,
    app_area app_area NOT NULL,
    token TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT device_push_tokens_installation_fkey
        FOREIGN KEY (device_id, app_area) REFERENCES device_installations (id, app_area) ON DELETE CASCADE,
    CONSTRAINT device_push_tokens_token_format CHECK (length(token) BETWEEN 20 AND 2048 AND token ~ '^[A-Za-z0-9_:.-]+$'),
    CONSTRAINT device_push_tokens_token_unique UNIQUE (token)
);

COMMIT;
