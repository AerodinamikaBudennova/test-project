# HintWise application logs

Each application event is one JSON line on standard output. Configure a log
collector to parse JSON and filter on `service = hintwise`. Uvicorn has its
own logging configuration. Use `uvicorn main:app --no-access-log` to avoid
duplicate HTTP access lines and raw query strings in server access logs.

## Follow one operation

Send an opaque identifier in `X-Correlation-ID` on POST /process. Reuse the
returned header when calling GET /requests/{request_id}. Each HTTP call without
a valid header gets a new UUID. IDs may contain 1–128 ASCII letters, digits,
periods, underscores, colons or hyphens. Never use secrets or personal data as
IDs. The service logs this value and forwards it to the configured OpenAI client.

Search by `correlation_id` across services, by `request_id` for one stored
generation, and by `provider_request_id` for a provider response. Correlation
IDs stay in memory and logs only. After restart, resumed jobs use their request ID
as the correlation ID. Correlation IDs do not deduplicate requests. The same ID can cover multiple operations.

## Fields

- `timestamp` is UTC. `level`, `service`, `logger` and `event` identify the event.
- `http.response` records method, route template, status code and duration in
  milliseconds until the response is ready. A 202 may precede the final outcome.
- `generation.retry` records the next attempt and delay in seconds.
- `generation.completed` and `generation.failed` record the generation outcome.
- Provider events include the attempt number and provider ID when available.

The application excludes bodies, credentials, query strings and raw exception
messages. The service does not ship logs to a remote destination or store a log
history in SQLite. Configure collection and retention in the deployment.
