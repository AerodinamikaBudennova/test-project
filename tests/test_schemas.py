import pytest
from pydantic import ValidationError

from app.schemas import HintResult, ProcessRequest


@pytest.mark.parametrize("message", ["", "a" * 4001])
def test_invalid_length(message):
    with pytest.raises(ValidationError):
        ProcessRequest(message=message)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"hint": None},
        {"hint": ""},
        {"hint": "   "},
        {"hint": "Try again", "status": "generated"},
    ],
)
def test_hint_requires_only_nonempty_text(payload):
    with pytest.raises(ValidationError):
        HintResult.model_validate(payload)


def test_hint_only():
    assert HintResult(hint="  Isolate the variable. ").model_dump() == {
        "hint": "Isolate the variable."
    }
