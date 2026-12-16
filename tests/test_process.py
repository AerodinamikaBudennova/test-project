import json
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.prompts import PROMPT_VERSION
from main import app


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    with TestClient(app) as client:
        yield client


def test_process(api, monkeypatch):
    message = "How do plants convert light into chemical energy?"
    hint = dict(
        status="generated",
        topic="biology",
        hint="Which organelle contains chlorophyll?",
        key_concept="Photosynthesis",
        clarification=None,
    )
    provider = app.state.hint_service.llm_client.client

    def reply(url, json, timeout):
        assert json["messages"][-1] == {"role": "user", "content": message}
        assert json["model"] == "test-model"
        assert json["response_format"]["json_schema"]["strict"]
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"choices": [choice]}
        )

    choice = {"finish_reason": "stop", "message": {"content": json.dumps(hint)}}
    monkeypatch.setattr(provider, "post", reply)
    ids = set()
    for _ in range(2):
        response = api.post("/process", json={"message": message})
        assert response.status_code == 200
        data = response.json()
        assert data["result"] == {k: v for k, v in hint.items() if v is not None}
        assert data["metadata"]["prompt_version"] == PROMPT_VERSION
        request_id = data["metadata"]["request_id"]
        ids.add(UUID(request_id))
        saved = api.get(f"/requests/{request_id}")
        assert saved.status_code == 200
        assert saved.json() == {**data, "request_id": request_id, "status": "completed"}
    assert len(ids) == 2


@pytest.mark.parametrize(
    "error,status",
    [
        (httpx.ReadTimeout("timeout"), 504),
        (httpx.ConnectError("offline"), 502),
        (None, 502),
    ],
)
def test_provider_errors(api, monkeypatch, error, status):
    def fail(url, **kwargs):
        if error:
            raise error
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"choices": []}
        )

    monkeypatch.setattr(app.state.hint_service.llm_client.client, "post", fail)
    response = api.post("/process", json={"message": "Help"})
    assert response.status_code == status


def test_missing_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with TestClient(app) as client:
        response = client.post("/process", json={"message": "Help"})
        assert response.status_code == 503
        invalid = client.post("/process", json={"message": ""})
        assert invalid.status_code == 422


def test_unknown_request(api):
    assert (api.get(f"/requests/{uuid4()}")).status_code == 404
