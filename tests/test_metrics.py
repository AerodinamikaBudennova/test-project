import json

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from main import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "metrics.sqlite3"))
    monkeypatch.setenv("OPENAI_API_KEY", "secret-key")
    monkeypatch.setenv("OPENAI_MODEL", "metrics-test")
    monkeypatch.setenv("INITIAL_RETRY_DELAY", "0.001")
    monkeypatch.setenv("MAX_ATTEMPTS", "3")
    with TestClient(app) as client:
        yield client


def scrape(api):
    response = api.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    for private in (
        "secret-key",
        "private-message",
        "private-id",
        "provider-id",
        'route="/metrics"',
    ):
        assert private not in response.text
    return [
        sample
        for metric in text_string_to_metric_families(response.text)
        for sample in metric.samples
    ]


def test_retry_and_poll_metrics(api, monkeypatch):
    before = scrape(api)
    replies = iter([503, 200])

    def reply(url, **kwargs):
        result = dict(
            status="unsupported",
            topic=None,
            hint=None,
            key_concept=None,
            clarification=None,
        )
        return httpx.Response(
            next(replies),
            request=httpx.Request("POST", url),
            headers={"x-request-id": "provider-id"},
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(result)},
                    }
                ],
                "usage": {"prompt_tokens": 42, "completion_tokens": 12},
            },
        )

    monkeypatch.setattr(app.state.hint_service.llm_client.client, "post", reply)
    response = api.post(
        "/process",
        json={"message": "private-message"},
        headers={"X-Correlation-ID": "private-id"},
    )
    assert response.status_code == 200
    job = response.json()["metadata"]["request_id"]
    assert api.get(f"/requests/{job}").status_code == 200
    after = scrape(api)
    assert job not in str(after)

    def delta(name, **labels):
        def read(samples):
            return sum(
                s.value for s in samples if s.name == name and s.labels == labels
            )

        return read(after) - read(before)

    assert (
        delta(
            "http_requests_total",
            method="GET",
            route="/requests/{request_id}",
            status_code="200",
        )
        == 1
    )
    assert (
        delta("http_requests_total", method="POST", route="/process", status_code="200")
        == 1
    )
    assert delta("llm_retries_total") == 1
    assert delta("llm_requests_total", model="metrics-test", outcome="error") == 1
    assert delta("llm_requests_total", model="metrics-test", outcome="success") == 1
    assert delta("hint_results_total", status="unsupported", prompt_version="1") == 1
    assert delta("hint_processing_duration_seconds_count", outcome="completed") == 1
    assert delta("llm_tokens_total", model="metrics-test", type="input") == 42
    assert delta("llm_tokens_total", model="metrics-test", type="output") == 12


def test_timeout_records_one_failed_job(api, monkeypatch):
    def fail(*args, **kwargs):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(app.state.hint_service.llm_client.client, "post", fail)

    def failures():
        return sum(
            s.value
            for s in scrape(api)
            if s.name == "hint_processing_duration_seconds_count"
            and s.labels == {"outcome": "failed"}
        )

    before = failures()
    assert api.post("/process", json={"message": "private-message"}).status_code == 504
    assert failures() == before + 1
