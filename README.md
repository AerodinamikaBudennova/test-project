# HintWise

HintWise gives students a short hint to help them take the next step without revealing the answer.
I used AI for diagrams, tabel generation and sentences beautify.

[System description](#system-description) · [API](#api) · [Handled failure scenarios](#handled-failure-scenarios) · [Deliberately excluded scenarios](#deliberately-excluded-scenarios) · [Observability](#3-observability) · [Structured logs](#structured-logs) · [Examples](examples/README.md)

## Start the application

1. From the project root, run `python -m pip install -r requirements.txt`.
2. Set `MOCK_LLM=true` in `.env` for an offline demo, then run `python -m uvicorn main:app --reload`.
3. Run the request in [test_main.http](test_main.http) against `http://127.0.0.1:8000/process`.

## Offline demo

Set `MOCK_LLM=true` in `.env` and restart the server. Every valid request gets the same sample hint without an API key or an OpenAI call. The app still validates responses, saves jobs and supports polling. Both modes use the same SQLite database (`hintwise.sqlite3` by default). Set `DATABASE_PATH` to choose another file.

Set `MOCK_LLM=false` and restart to use the configured OpenAI model again.

## System description

### Architecture

**Submitting a request** · Read from top to bottom. The worker starts only after SQLite saves the request.

```mermaid
sequenceDiagram
    participant C as Client
    participant S as FastAPI + HintService
    participant D as SQLite
    participant W as Worker

    C->>S: POST /process
    S->>S: Check prompt cache
    opt Cache miss
        S->>D: Load active prompt
        D-->>S: Prompt and version
    end
    S->>D: Save request
    D-->>S: Commit confirmed
    S->>W: Submit job
    Note over S,W: Wait up to 5 seconds
    alt Hint ready
        W-->>S: Saved result
        S-->>C: 200 OK with hint
    else Still processing
        S-->>C: 202 with request ID
    end
```

**Background generation** · The same worker handles both paths. It continues running after a `202`.

```mermaid
flowchart LR
    W[Worker] --> L[Call OpenAI]
    L --> V[Validate hint]
    V -->|Save result| D[(SQLite)]
```

### Request lifecycle

1. **Validate and save.** FastAPI validates the message. HintWise gets the active prompt from the cache or SQLite, then saves the request and prompt version with status `processing`.
2. **Generate the hint.** A background worker calls OpenAI and retries temporary failures. The API waits up to five seconds after submitting the job.
3. **Save the outcome.** The worker stores the hint or error in SQLite and marks the request as `completed` or `failed`.

### Restart recovery

On startup, HintWise resubmits requests still marked `processing`. Each keeps its original request ID and prompt version. Repeating an interrupted provider call may incur an additional charge.

## API

| Endpoint | Purpose |
|---|---|
| `POST /process` | Submit a message and request a hint |
| `GET /requests/{request_id}` | Check progress or retrieve a saved result |
| `GET /metrics` | Read Prometheus metrics |

### Responses to `POST /process`

| HTTP status | Meaning | Example |
|---|---|---|
| `200 OK` | The response includes the hint, prompt version and request ID. | [Algebra](examples/01-algebra.json) |
| `202 Accepted` | The job is still pending. The response includes its request ID. | [Slow response](examples/07-slow-response.json) |
| `422 Unprocessable Entity` | Input validation failed before the request was saved. | [Empty message](examples/04-empty-input.json) |
| `502 Bad Gateway` | Generation failed. The response includes the saved request ID. | [Invalid provider output](examples/05-invalid-output.json) |
| `504 Gateway Timeout` | Generation timed out. The response includes the saved request ID. | [Provider timeout](examples/06-timeout.json) |


## Handled failure scenarios

The HTTP codes below apply to the initial `POST /process`. If the client already received `202 Accepted`, it can poll the URL in `Location` to see the final status and any saved error.

| Failure scenario | How HintWise handles it | Why |
|---|---|---|
| Empty or invalid input | Pydantic rejects the request with `422` before generation starts. | Avoids spending tokens on invalid requests. |
| Temporary connection failure | Retries connection timeouts and transient connection errors with increasing delays and random variation. | Gives the network time to recover and spreads retries across clients. |
| Temporary provider outage | Retries provider responses `500`, `502` and `503` up to three total attempts, including the first call. | Limits the extra load and cost during an outage. |
| Provider rate limit | For a temporary `429`, waits at least as long as `Retry-After` specifies or stops if the delay would exceed the generation deadline. | Avoids retrying too early. |
| Invalid credentials or exhausted quota | Stops without retrying when the provider rejects credentials or reports insufficient quota. | Further attempts require a configuration or billing change. |
| Slow generation | Returns `202` with a request ID after five seconds and continues processing in the background. | Clients can check progress without submitting another job. |
| Provider read timeout | Stops without retrying and returns `504`. | The provider may already have processed and billed the request. |
| Invalid or incomplete provider output | Rejects incomplete responses or invalid hint data and returns `502` without a corrective retry. | Keeps malformed results out of storage and avoids another paid call. |
| SQLite unavailable when saving a new request | Returns `500` before calling the provider. | Every generation must have a saved request to track its outcome. |
| Application crash during generation | On startup, resubmits unfinished requests with their original IDs and prompt versions. | Clients can keep polling the same job, though recovery may repeat a billable call. |
| Graceful shutdown | Waits for running tasks to finish and leaves queued requests in SQLite for the next startup. | Preserves accepted work across restarts. |
| Missing API key or model | Returns `503` for new generation requests. | Avoids provider calls until the service is configured. |

## Deliberately excluded scenarios

I designed this version for a single application process using SQLite. To keep deployment simple, I deferred the following safeguards.

| Scenario | Current limitation | Possible improvement |
|---|---|---|
| Duplicate provider calls after a crash | If the provider finishes before HintWise saves the result, recovery may trigger a second charge. | Reuse a stable job ID as a provider idempotency key where supported. |
| Multiple application processes | Two processes can resume the same unfinished job. | Make workers claim jobs atomically and allow expired claims to be reassigned. |
| Cache consistency across instances | Each instance caches the active prompt in memory. After a prompt change, other instances may use the previous version for up to 15 minutes by default. | Use a shared cache such as Redis and invalidate the cached prompt when a new version is promoted. |
| Prolonged provider outage | Each new job starts its own retry cycle. | Add a circuit breaker that temporarily pauses calls after repeated failures. |
| Traffic spikes | The worker pool limits concurrent calls, but queued jobs can grow without a limit. | Cap the queue and reject excess work with a retry delay. |
| Database failure after generation | A successful hint can be lost if the final write fails. | Retry transient write failures using the existing result before calling the provider again. |
| Incorrect or unhelpful hints | A hint can pass schema validation while giving incorrect guidance or revealing the answer. | Evaluate sample hints against teaching criteria and review them before promoting a prompt. |

## 3. Observability

To simplify production troubleshooting, the service provides the following features.

- **Structured JSON logging** for request processing, database operations, retries and failures.
- **Correlation IDs** for tracing requests across services.
- **Request IDs** for tracking persisted jobs throughout their lifecycle.
- **Prometheus metrics** for monitoring request volume, processing duration, provider failures, retries and token consumption.

I chose structured logs and Prometheus metrics because they were quick to set up and covered the main troubleshooting needs. In the future, I could add OpenTelemetry to trace requests across services and see where each request spends the most time.

**Future monitoring improvements** could include API and LLM latency, worker utilization, queue size, database errors, cache hit ratio and LLM response validation failures. These metrics would help distinguish local bottlenecks from provider slowdowns and flag increases in invalid responses after prompt changes.

### Structured logs

HintWise writes one JSON object per line to standard output. Search the server console for the `X-Correlation-ID` response header value to follow a single HTTP request. Use `request_id` to follow the saved job across polls and restarts.

### A successful retry

The first attempt failed. After a 481 ms delay, the second attempt succeeded. The client received `200 OK` in 1.52 seconds. You can reproduce this scenario with the [failure demos](tests/e2e/README.md).

| Time (UTC) | Level | Event | What happened |
|---|---|---|---|
| 11:16:26.807 | INFO | `generation.started` | HintWise starts handling the message. The job has no request ID yet. |
| 11:16:26.808 | INFO | `prompt.loaded_from_db` | The cache is empty or expired. SQLite returns prompt version 2. |
| 11:16:26.808 | INFO | `prompt.cached` | HintWise caches the prompt for reuse. |
| 11:16:26.810 | INFO | `request.saved` | SQLite commits the request with status `processing` before the provider call. |
| 11:16:26.810 | WARNING | `generation.retry` | A temporary failure triggers a 481 ms wait before attempt 2. |
| 11:16:28.321 | INFO | `provider.completed` | Attempt 2 returns a valid hint. |
| 11:16:28.323 | INFO | `request.status_updated` | SQLite saves the hint and sets the status to `completed`. |
| 11:16:28.323 | INFO | `generation.completed` | The worker finishes successfully. |
| 11:16:28.324 | INFO | `http.response` | The client receives `200 OK` after 1,520.61 ms. |

<details>
<summary>View all nine original JSON log entries</summary>

```jsonl
{"timestamp": "2026-12-17T11:16:26.807834+00:00", "service": "hintwise", "level": "INFO", "logger": "app.services", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "event": "generation.started"}
{"timestamp": "2026-12-17T11:16:26.808607+00:00", "service": "hintwise", "level": "INFO", "logger": "app.db.prompt_cache", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "prompt_version": 2, "event": "prompt.loaded_from_db"}
{"timestamp": "2026-12-17T11:16:26.808730+00:00", "service": "hintwise", "level": "INFO", "logger": "app.db.prompt_cache", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "prompt_version": 2, "event": "prompt.cached"}
{"timestamp": "2026-12-17T11:16:26.810199+00:00", "service": "hintwise", "level": "INFO", "logger": "app.db.storage", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "request_status": "processing", "prompt_version": 2, "event": "request.saved"}
{"timestamp": "2026-12-17T11:16:26.810452+00:00", "service": "hintwise", "level": "WARNING", "logger": "app.services", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "prompt_version": 2, "attempt": 2, "delay_seconds": 0.481, "error_type": "TransientGenerationError", "event": "generation.retry"}
{"timestamp": "2026-12-17T11:16:28.321137+00:00", "service": "hintwise", "level": "INFO", "logger": "app.llm.client", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "provider_request_id": "req_6483adcf0d1241d3b283b888ca127d34", "prompt_version": 2, "attempt": 2, "event": "provider.completed"}
{"timestamp": "2026-12-17T11:16:28.323928+00:00", "service": "hintwise", "level": "INFO", "logger": "app.db.storage", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "request_status": "completed", "prompt_version": 2, "event": "request.status_updated"}
{"timestamp": "2026-12-17T11:16:28.323979+00:00", "service": "hintwise", "level": "INFO", "logger": "app.services", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "prompt_version": 2, "event": "generation.completed"}
{"timestamp": "2026-12-17T11:16:28.324696+00:00", "service": "hintwise", "level": "INFO", "logger": "app.api.request_logging", "correlation_id": "0719f0c1-9f35-4a80-bb9c-8b5f117060be", "request_id": "de8cdfc8-ba3a-4c8a-a8b0-ae34536d4ec6", "method": "POST", "path": "/process", "status_code": 200, "duration_ms": 1520.61, "event": "http.response"}
```

</details>

## Development workflow

I developed this version without incremental commits and ran tests locally. I did not set up GitHub Actions for automated checks.

## AI tooling
I used OpenAI Codex in PyCharm to generate schemas, refactor the FastAPI service, and write and run tests for failure scenarios. I also used it to document the request flow and rephrase text for clarity.

## Timing

| Activity | Time spent |
|---|---:|
| Identifying potential issues and deciding how to address them | 1 hour |
| Developing the application | 5 hours |
| Recording the demo video | 1 hour |
| Writing the README | 1.5 hours |
| **Total** | **8.5 hours** |
