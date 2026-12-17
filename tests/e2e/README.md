# HintWise failure demo

In PyCharm, run `tests/e2e/demo_server.py` with the project interpreter. Leave `DEMO_SCENARIO` unset. Pytest sets it for each temporary server.

From the project root, run the following command in the activated virtual environment. The `-s` option shows each outcome in the terminal.

```sh
python -m pytest -q -s tests/e2e
```

The demo takes about eight seconds locally. It starts its own Uvicorn servers on temporary loopback ports. No running server, API key, or external provider is required. Each test uses a new SQLite database in a temporary directory. The test process sends real HTTP requests to HintWise. Only the outgoing provider transport is mocked.

## What to show

| Scenario | Provider attempts | What the caller sees | What SQLite stores |
|---|---|---|---|
| Temporary outage and rate limit | 503 → 429 → 200 | POST 200 with a hint | One completed request |
| Retry budget exhausted | 503 → 503 → 503 | POST 502 | One failed request with no output |
| Database unavailable | Zero during the outage | POST 500, then a new POST 200 after recovery | No row during the outage, then one completed request |
| Abrupt process stop | First call interrupted, second succeeds | POST 202, then GET 200 with the result after restart | One row transitions from processing to completed |

### Show one scenario at a time

```sh
python -m pytest -q -s tests/e2e -k recover
python -m pytest -q -s tests/e2e -k exhaust
python -m pytest -q -s tests/e2e -k database_unavailable
python -m pytest -q -s tests/e2e -k crash_and_restart
```

### How to explain the results

- The retry cases use short backoff intervals and the real three-attempt policy. The tests verify that each attempt sends the same prompt and message. The 502 case uses the returned request ID to retrieve the failed request.
- The database case moves the temporary database directory after startup. SQLite cannot open the next connection. The app returns a generic 500 and never sends the message to the provider. Restoring the directory allows a new request to succeed. The service does not automatically retry database failures.
- The crash case waits the real five seconds, confirms the job is processing, then kills only the test server while the provider response is blocked. A fresh process opens the same database and resumes the job with its original ID and prompt version. The client polls without repeating the POST.
- A crash can cause another billable model call. One stored result does not guarantee exactly one provider execution. This demo exercises single-process recovery, not concurrent ownership by multiple servers.

The console shows application logs after each demo server stops. The temporary test directory also contains the application log in `server.log`, scripted provider attempts in `calls.jsonl`, and the database in `db/demo.sqlite3`.
