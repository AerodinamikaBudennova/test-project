import pytest
from pydantic import ValidationError

from app.schemas import HintResult, ProcessRequest


@pytest.mark.parametrize("message", ["", "a" * 4001])
def test_invalid_length(message):
    with pytest.raises(ValidationError):
        ProcessRequest(message=message)


@pytest.mark.parametrize("status", ["generated", "insufficient_context"])
def test_missing_fields(status):
    with pytest.raises(ValidationError):
        HintResult(
            status=status, topic=None, hint=None, key_concept=None, clarification=None
        )


@pytest.mark.parametrize(
    "status,question",
    [("unsupported", None), ("insufficient_context", "What is the full problem?")],
)
def test_non_generated(status, question):
    result = HintResult(
        status=status, topic=None, hint=None, key_concept=None, clarification=question
    )
    assert result.status == status
