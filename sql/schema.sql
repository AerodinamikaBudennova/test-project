CREATE TABLE IF NOT EXISTS prompts (
    version INTEGER PRIMARY KEY,
    parent_version INTEGER REFERENCES prompts(version),
    text TEXT NOT NULL,
    reason TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_prompt
    ON prompts(is_active) WHERE is_active = 1;

CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY NOT NULL,
    input TEXT NOT NULL,
    prompt_version INTEGER NOT NULL REFERENCES prompts(version),
    status TEXT NOT NULL DEFAULT 'processing',
    output TEXT,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    CHECK (
        (status = 'processing' AND output IS NULL AND error IS NULL AND completed_at IS NULL)
        OR (status = 'completed' AND output IS NOT NULL AND error IS NULL AND completed_at IS NOT NULL)
        OR (status = 'failed' AND output IS NULL AND error IS NOT NULL AND completed_at IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS unfinished_requests
    ON requests(created_at) WHERE status = 'processing';


UPDATE requests
SET status = 'processing',
    output = NULL,
    error = NULL,
    completed_at = NULL
WHERE request_id = '00923ef2-5f8d-4e08-ad05-eb03c5317ad9';
