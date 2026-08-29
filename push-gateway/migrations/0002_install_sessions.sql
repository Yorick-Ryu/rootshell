CREATE TABLE IF NOT EXISTS push_install_sessions (
    code_hash TEXT PRIMARY KEY,
    device_token_hash TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (device_token_hash) REFERENCES push_devices(token_hash) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS push_install_sessions_device
ON push_install_sessions(device_token_hash);

CREATE INDEX IF NOT EXISTS push_install_sessions_expiration
ON push_install_sessions(expires_at);

CREATE TABLE IF NOT EXISTS push_senders (
    sender_hash TEXT PRIMARY KEY,
    device_token_hash TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    FOREIGN KEY (device_token_hash) REFERENCES push_devices(token_hash) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS push_senders_device
ON push_senders(device_token_hash);
