import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import ANY, Mock

import pytest

from app.config import Settings
from app.db.storage import Storage
from app.llm.client import LLMClient
from app.prompts import HINT_PROMPT
from app.schemas import HintResult
from app.services import HintService


@pytest.fixture
def service(tmp_path):
    storage = Storage(tmp_path / "test.sqlite3")
    storage.initialize()
    client = Mock(spec=LLMClient)
    client.generate.return_value = HintResult(
        status="unsupported",
        topic=None,
        hint=None,
        key_concept=None,
        clarification=None,
    )
    with ThreadPoolExecutor() as workers:
        yield HintService(client, storage, workers, Settings(_env_file=None))


def test_generate_hint(service):
    message = "Why is the sky blue?"
    response = service.generate_hint(message)
    service.llm_client.generate.assert_called_once_with(
        system_prompt=HINT_PROMPT,
        user_message=message,
        response_model=HintResult,
        timeout=ANY,
    )
    with service.storage.connect() as db:
        row = db.execute("SELECT * FROM requests").fetchone()
        assert row["input"] == message
        assert json.loads(row["output"]) == {"status": "unsupported"}
        assert row["request_id"] == str(response.metadata.request_id)
        assert row["prompt_version"] == response.metadata.prompt_version == 1


def test_prompt_change_during_generation(service):
    def promote(**kwargs):
        assert kwargs["system_prompt"] == HINT_PROMPT
        service.storage.publish_prompt("Ask one question.", "Reduce scaffolding")
        return service.llm_client.generate.return_value

    service.llm_client.generate.side_effect = promote
    inflight = service.generate_hint("one")
    assert inflight.metadata.prompt_version == 1
    service.llm_client.generate.side_effect = None
    service.storage.initialize()
    latest = service.generate_hint("two")
    assert latest.metadata.prompt_version == 2
    assert (
        service.llm_client.generate.call_args.kwargs["system_prompt"]
        == "Ask one question."
    )
