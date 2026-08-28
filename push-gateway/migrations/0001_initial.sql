CREATE TABLE IF NOT EXISTS push_devices (
    token_hash TEXT PRIMARY KEY,
    apns_token TEXT NOT NULL,
    apns_topic TEXT NOT NULL,
    apns_environment TEXT NOT NULL CHECK (apns_environment IN ('production', 'sandbox')),
    locale TEXT NOT NULL DEFAULT 'en',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS push_deliveries (
    token_hash TEXT NOT NULL,
    event_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (token_hash, event_id)
);

CREATE INDEX IF NOT EXISTS push_deliveries_created_at
ON push_deliveries(created_at);
