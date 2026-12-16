import json
import time
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.db.storage import Storage
from app.exceptions import GenerationError
from app.llm.client import LLMClient
from app.schemas import HintResult
from main import app


@pytest.fixture
def storage(tmp_path, monkeypatch):
    path = tmp_path / "jobs.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("OPENAI_MODEL", "test")
    store = Storage(path)
    store.initialize()
    return store


def poll(api, location):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        response = api.get(location)
        assert response.status_code == 200
        if response.json()["status"] != "processing":
            return response.json()
        time.sleep(0.01)
    pytest.fail("Job did not finish")


def test_slow_call_continues_after_five_seconds(storage, monkeypatch, capsys):
    release = Event()
    observed = []

    def delayed(**kwargs):
        # This connection can see only committed rows from the POST handler.
        (job,) = storage.unfinished_jobs()
        assert job.message == kwargs["user_message"]
        assert job.prompt.text == kwargs["system_prompt"]
        observed.append(str(job.request_id))
        assert release.wait(12)
        return HintResult(
            status="unsupported",
            topic=None,
            hint=None,
            key_concept=None,
            clarification=None,
        )

    generate = Mock(side_effect=delayed)
    monkeypatch.setattr(LLMClient, "generate", generate)
    with TestClient(app) as api:
        try:
            api.headers["X-Correlation-ID"] = "slow-job"
            start = time.monotonic()
            accepted = api.post("/process", json={"message": "Help"})
            assert 4.9 <= time.monotonic() - start < 7
            assert accepted.status_code == 202
            assert accepted.headers["X-Correlation-ID"] == "slow-job"
            request_id = accepted.json()["request_id"]
            assert observed == [request_id]
            location = accepted.headers["location"]
            assert location == f"/requests/{request_id}"
            assert accepted.headers["retry-after"] == "3"
            assert (
                api.get(location).json()
                == accepted.json()
                == {"request_id": request_id, "status": "processing"}
            )
        finally:
            release.set()
        result = poll(api, location)
        assert result["status"] == "completed"
        assert result["metadata"] == {"request_id": request_id, "prompt_version": 1}
        assert result["result"] == {"status": "unsupported"}
        assert api.get(location).json() == result
        generate.assert_called_once()
        assert storage.unfinished_jobs() == []
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(record["event"] == "generation.completed" for record in records)
    assert all(record["correlation_id"] == "slow-job" for record in records)


def test_restart_resumes_job_and_records_failure(storage, monkeypatch, capsys):
    job = storage.create_job("Help")
    generate = Mock(side_effect=GenerationError("private details"))
    monkeypatch.setattr(LLMClient, "generate", generate)
    with TestClient(app) as api:
        assert poll(api, f"/requests/{job.request_id}") == {
            "request_id": str(job.request_id),
            "status": "failed",
            "error": "generation_failed",
        }
    with TestClient(app):
        assert storage.unfinished_jobs() == []
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    failed = next(
        record for record in records if record["event"] == "generation.failed"
    )
    assert failed["correlation_id"] == str(job.request_id)
    generate.assert_called_once()
