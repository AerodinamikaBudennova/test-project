import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest

from app.config import Settings
from app.db.storage import Storage
from app.exceptions import GenerationError, GenerationTimeout
from app.llm.client import LLMClient
from app.services import HintService


@pytest.fixture
def retry_setup(tmp_path, monkeypatch):
    clock = [0.0]

    def advance(delay):
        clock[0] += delay

    sleep = Mock(side_effect=advance)
    monkeypatch.setattr("app.services.monotonic", lambda: clock[0])
    monkeypatch.setattr("app.services.sleep", sleep)
    monkeypatch.setattr("app.services.uniform", lambda low, high: high)
    transport = Mock()
    storage = Storage(tmp_path / "test.sqlite3")
    storage.initialize()
    settings = Settings(
        _env_file=None,
        max_attempts=3,
        generation_deadline=30,
        request_timeout=30,
        initial_retry_delay=0.5,
        max_retry_delay=5,
    )
    with (
        httpx.Client(transport=httpx.MockTransport(transport)) as client,
        ThreadPoolExecutor() as workers,
    ):
        yield (
            HintService(LLMClient(client, "test"), storage, workers, settings),
            transport,
            sleep,
        )


def success():
    output = dict(
        status="unsupported",
        topic=None,
        hint=None,
        key_concept=None,
        clarification=None,
    )
    return httpx.Response(
        200,
        json={
            "choices": [
                {"finish_reason": "stop", "message": {"content": json.dumps(output)}}
            ]
        },
    )


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectTimeout("timeout"),
        httpx.ConnectError("offline"),
        httpx.Response(500),
        httpx.Response(502),
        httpx.Response(503),
    ],
)
def test_retry_saves_one_sample(retry_setup, failure, caplog):
    service, transport, sleep = retry_setup
    transport.side_effect = [failure, success()]
    result = service.generate_hint("private input")
    first, second = [call.args[0] for call in transport.call_args_list]
    assert first.content == second.content
    assert second.extensions["timeout"]["read"] == 29.5
    sleep.assert_called_once_with(0.5)
    assert any(
        getattr(r, "request_id", None) == str(result.metadata.request_id)
        for r in caplog.records
    )
    assert "private input" not in caplog.text
    with service.storage.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM requests WHERE status = 'completed'"
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM requests WHERE status != 'completed'"
            ).fetchone()[0]
            == 0
        )


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(400),
        httpx.Response(401),
        httpx.Response(403),
        httpx.Response(404),
        httpx.Response(429, json={"error": {"code": "insufficient_quota"}}),
        httpx.Response(504),
        httpx.ReadTimeout("timeout"),
        httpx.Response(200, json={}),
        httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]},
        ),
    ],
)
def test_no_retry(retry_setup, failure):
    service, transport, sleep = retry_setup
    transport.side_effect = [failure]
    with pytest.raises(GenerationError):
        service.generate_hint("test")
    transport.assert_called_once()
    sleep.assert_not_called()


def test_exhausted_attempts(retry_setup):
    service, transport, sleep = retry_setup
    transport.side_effect = [httpx.Response(503) for _ in range(3)]
    with pytest.raises(GenerationError):
        service.generate_hint("test")
    assert transport.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [0.5, 1]
    with service.storage.connect() as db:
        assert (
            db.execute(
                "SELECT error FROM requests WHERE status != 'completed'"
            ).fetchone()[0]
            == "generation_failed"
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM requests WHERE status = 'completed'"
            ).fetchone()[0]
            == 0
        )


def test_retry_after(retry_setup):
    service, transport, sleep = retry_setup
    transport.side_effect = [
        httpx.Response(429, headers={"Retry-After": "7"}),
        success(),
    ]
    service.generate_hint("test")
    sleep.assert_called_once_with(7)


def test_delay_exceeds_remaining_budget(retry_setup):
    service, transport, sleep = retry_setup
    transport.side_effect = [
        httpx.Response(503, headers={"Retry-After": "25"}),
        httpx.Response(429, headers={"Retry-After": "6"}),
    ]
    with pytest.raises(GenerationTimeout):
        service.generate_hint("test")
    sleep.assert_called_once_with(25)
    assert transport.call_count == 2
