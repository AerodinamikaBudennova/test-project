import json
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db.storage import Storage
from app.observability.logging_config import CORRELATION_HEADER, log_context
from app.prompts import HINT_PROMPT
from main import app


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "logs.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.setenv("OPENAI_API_KEY", "secret-key")
    monkeypatch.setenv("OPENAI_MODEL", "test")
    monkeypatch.setenv("INITIAL_RETRY_DELAY", "0.001")
    return path


def events(capsys):
    output = capsys.readouterr().out
    for private in ["secret-key", "private-student", "private-query", HINT_PROMPT[:20]]:
        assert private not in output
    records = [json.loads(line) for line in output.splitlines()]
    assert all(next(reversed(record)) == "event" for record in records)
    return records


def success(request):
    hint = dict(hint="Isolate the variable.")
    return httpx.Response(
        200,
        headers={"x-request-id": "provider-1"},
        json={
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(hint)}}
            ]
        },
    )


def test_trace_through_retry_and_poll(database, monkeypatch, capsys):
    sent = []

    def provider(self, request):
        sent.append(request.headers[CORRELATION_HEADER])
        if len(sent) == 1:
            return httpx.Response(503)
        return success(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", provider)
    with TestClient(app) as api:
        headers = {CORRELATION_HEADER: "client-123"}
        response = api.post(
            "/process?secret=private-query",
            headers=headers,
            json={"message": "private-student"},
        )
        assert response.headers[CORRELATION_HEADER] == "client-123"
        job = response.json()["metadata"]["request_id"]
        assert api.get(f"/requests/{job}", headers=headers).status_code == 200
    assert sent == ["client-123", "client-123"]
    records = events(capsys)
    assert all(r["correlation_id"] == "client-123" for r in records)
    assert all(r["request_id"] == job for r in records[1:])
    assert [r["event"] for r in records] == [
        "generation.started",
        "prompt.loaded_from_db",
        "prompt.cached",
        "request.saved",
        "provider.http_error",
        "generation.retry",
        "provider.completed",
        "request.status_updated",
        "generation.completed",
        "http.response",
        "http.response",
    ]
    by_event = {r["event"]: r for r in records}
    version = response.json()["metadata"]["prompt_version"]
    assert by_event["prompt.loaded_from_db"]["prompt_version"] == version
    assert by_event["prompt.cached"]["prompt_version"] == version
    assert by_event["request.saved"]["request_status"] == "processing"
    assert by_event["request.status_updated"]["request_status"] == "completed"
    assert by_event["provider.completed"]["provider_request_id"] == "provider-1"
    assert by_event["provider.completed"]["attempt"] == 2
    assert records[-1]["path"] == "/requests/{request_id}"


def test_generated_ids_on_validation_errors(database, capsys):
    with TestClient(app) as api:
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(
                pool.map(
                    lambda i: api.post(
                        "/process",
                        json={},
                        headers={CORRELATION_HEADER: "invalid id"} if i else {},
                    ),
                    range(4),
                )
            )
    ids = {UUID(r.headers[CORRELATION_HEADER]) for r in responses}
    assert len(ids) == 4
    records = events(capsys)
    assert {UUID(r["correlation_id"]) for r in records} == ids
    assert all(r["status_code"] == 422 for r in records)


def test_resumed_job_uses_request_id_for_tracing(database, monkeypatch, capsys):
    storage = Storage(database)
    storage.initialize()
    with log_context(correlation_id="before-restart"):
        job = storage.create_job("private-student")
    assert Storage(database).unfinished_jobs() == [job]
    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda self, request: success(request)
    )
    with TestClient(app):
        pass
    assert storage.request_status(job.request_id).status == "completed"
    records = events(capsys)
    assert any(
        r["event"] == "generation.completed"
        and r["correlation_id"] == str(job.request_id)
        for r in records
    )


def test_concurrent_provider_calls_keep_separate_ids(database, monkeypatch, capsys):
    def provider(self, request):
        body = json.loads(request.content)
        assert request.headers[CORRELATION_HEADER] == body["messages"][-1]["content"]
        return success(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", provider)
    with TestClient(app) as api:

        def send(index):
            trace = f"trace-{index}"
            response = api.post(
                "/process", headers={CORRELATION_HEADER: trace}, json={"message": trace}
            )
            assert response.headers[CORRELATION_HEADER] == trace
            return response.json()["metadata"]["request_id"], trace

        with ThreadPoolExecutor(max_workers=4) as pool:
            traces = dict(pool.map(send, range(12)))
    assert len(traces) == 12
    for record in events(capsys):
        if record["event"] == "generation.started":
            # The request ID is allocated after this event.
            assert record["correlation_id"] in traces.values()
            continue
        assert record["correlation_id"] == traces[record["request_id"]]


@pytest.mark.parametrize("error,code", [(httpx.ReadTimeout, 504), (RuntimeError, 500)])
def test_error_response_keeps_generated_id(database, monkeypatch, capsys, error, code):
    def provider(self, request):
        raise error("private-student")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", provider)
    with TestClient(app) as api:
        response = api.post("/process", json={"message": "private-student"})
    assert response.status_code == code
    trace = response.headers[CORRELATION_HEADER]
    UUID(trace)
    records = events(capsys)
    assert all(r["correlation_id"] == trace for r in records)
    updates = [r for r in records if r["event"] == "request.status_updated"]
    assert [r["request_status"] for r in updates] == ["failed"]
    assert response.json()["request_id"] == updates[0]["request_id"]
    assert records[-1]["status_code"] == code


def test_standalone_log_has_correlation_id(capsys):
    import logging

    from app.observability.logging_config import application_logging

    with application_logging():
        logging.getLogger("app.db.storage").info("storage.initialized")
    UUID(events(capsys)[0]["correlation_id"])
