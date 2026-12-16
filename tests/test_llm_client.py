import httpx
import pytest

from app.exceptions import GenerationError, GenerationTimeout
from app.llm.client import LLMClient
from app.schemas import HintResult


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (429, {"error": "private body"}, "provider.http_error"),
        (200, {"choices": []}, "provider.malformed"),
        (200, {"choices": [{"finish_reason": "length"}]}, "provider.incomplete"),
        (
            200,
            {
                "choices": [
                    {"finish_reason": "stop", "message": {"content": "private body"}}
                ]
            },
            "provider.validation_failed",
        ),
    ],
)
def test_response_logs(caplog, status, body, expected):
    def respond(request):
        return httpx.Response(status, json=body, headers={"x-request-id": "req_123"})

    with httpx.Client(
        transport=httpx.MockTransport(respond),
        headers={"Authorization": "Bearer private key"},
    ) as client:
        with pytest.raises(GenerationError):
            LLMClient(client, "test").generate(
                system_prompt="private prompt",
                user_message="private message",
                response_model=HintResult,
            )
    assert expected in caplog.text
    assert caplog.records[-1].provider_request_id == "req_123"
    assert "private" not in caplog.text


@pytest.mark.parametrize(
    "error,expected",
    [(httpx.ReadTimeout, GenerationTimeout), (httpx.ConnectError, GenerationError)],
)
def test_transport_logs(caplog, error, expected):
    def fail(request):
        raise error("private details")

    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        with pytest.raises(expected):
            LLMClient(client, "test").generate(
                system_prompt="test", user_message="test", response_model=HintResult
            )
    assert caplog.records[-1].error_type == error.__name__
    assert "private" not in caplog.text
