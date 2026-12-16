"""Parameterized SQLite statements for HintWise."""

# Prompts

SEED_PROMPT = """
INSERT INTO prompts (version, text, reason, is_active)
SELECT :version, :text, :reason, 1
WHERE NOT EXISTS (SELECT 1 FROM prompts)
"""

GET_ACTIVE_PROMPT = """
SELECT version, text
FROM prompts
WHERE is_active = 1
"""

DEACTIVATE_PROMPT = """
UPDATE prompts
SET is_active = 0
WHERE version = :version
"""

INSERT_PROMPT = """
INSERT INTO prompts (parent_version, text, reason, is_active)
VALUES (:parent_version, :text, :reason, 1)
"""

# Requests

INSERT_REQUEST = """
INSERT INTO requests (request_id, input, prompt_version)
VALUES (:request_id, :input, :prompt_version)
"""

GET_REQUEST_STATUS = """
SELECT status, output, error, prompt_version
FROM requests
WHERE request_id = :request_id
"""

GET_UNFINISHED_REQUESTS = """
SELECT r.request_id, r.input, p.version, p.text
FROM requests AS r
JOIN prompts AS p ON p.version = r.prompt_version
WHERE r.status = 'processing'
ORDER BY r.created_at, r.rowid
"""

COMPLETE_REQUEST = """
UPDATE requests
SET status = 'completed',
    output = :output,
    completed_at = CURRENT_TIMESTAMP
WHERE request_id = :request_id
  AND prompt_version = :prompt_version
  AND status = 'processing'
"""

FAIL_REQUEST = """
UPDATE requests
SET status = 'failed',
    error = :error,
    completed_at = CURRENT_TIMESTAMP
WHERE request_id = :request_id
  AND status = 'processing'
"""
