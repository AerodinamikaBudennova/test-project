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
    hint = {"hint": "Which organelle contains chlorophyll?"}
    provider = app.state.hint_service.llm_client.client

    def reply(url, json, timeout):
        assert json["messages"][-1] == {"role": "user", "content": message}
        assert json["model"] == "test-model"
        schema = json["response_format"]["json_schema"]
        assert schema["strict"]
        assert schema["schema"]["required"] == ["hint"]
        assert set(schema["schema"]["properties"]) == {"hint"}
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
        assert data["result"] == hint
        assert data["metadata"]["prompt_version"] == PROMPT_VERSION
        request_id = data["metadata"]["request_id"]
        ids.add(UUID(request_id))
        saved = api.get(f"/requests/{request_id}")
        assert saved.status_code == 200
        assert saved.json() == {**data, "status": "completed"}
        assert "request_id" not in saved.json()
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
    request_id = response.json()["request_id"]
    saved = api.get(f"/requests/{request_id}").json()
    assert saved["request_id"] == request_id
    assert saved["status"] == "failed"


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


@pytest.mark.parametrize("message", ["", "   \t"])
def test_empty_message(api, message):
    response = api.post("/process", json={"message": message})
    assert response.status_code == 422
    assert response.json() == {"detail": "Message cannot be empty."}


def test_long_message_keeps_validation_details(api):
    response = api.post("/process", json={"message": "a" * 4001})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "string_too_long"


def test_offline_demo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_MODEL", "")

    def reject_network(*args):
        pytest.fail("Mock mode attempted a network request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reject_network)
    with TestClient(app) as client:
        response = client.post("/process", json={"message": "Help"})
        assert response.status_code == 200
        body = response.json()
        assert body["result"]["hint"]
        saved = client.get("/requests/" + body["metadata"]["request_id"])
        assert saved.json() == {**body, "status": "completed"}
    assert not (tmp_path / "hintwise.mock.sqlite3").exists()
    assert (tmp_path / "hintwise.sqlite3").exists()
