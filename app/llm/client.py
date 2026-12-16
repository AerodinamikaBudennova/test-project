import logging
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.exceptions import GenerationError, GenerationTimeout
from app.llm.openai_errors import classify_error
from app.observability.metrics import LLM_REQUESTS, record_usage

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"

logger = logging.getLogger(__name__)
Result = TypeVar("Result", bound=BaseModel)


class LLMClient:
    def __init__(self, client: httpx.Client, model: str):
        self.client = client
        self.model = model

    def generate(
        self,
        *,
        system_prompt: str,
        user_message: str,
        response_model: type[Result],
        timeout: float | None = None,
    ) -> Result:
        payload = self._build_payload(system_prompt, user_message, response_model)

        try:
            response = self._send(payload, timeout)
            result = self._parse(response, response_model)
        except GenerationTimeout:
            LLM_REQUESTS.labels(self.model, "timeout").inc()
            raise
        except GenerationError:
            LLM_REQUESTS.labels(self.model, "error").inc()
            raise
        LLM_REQUESTS.labels(self.model, "success").inc()
        return result

    def _build_payload(
        self, system_prompt: str, user_message: str, response_model: type[Result]
    ) -> dict[str, object]:
        return {
            "model": self.model,
            "store": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "strict": True,
                    "schema": response_model.model_json_schema(),
                },
            },
        }

    def _send(
        self, payload: dict[str, object], timeout: float | None
    ) -> httpx.Response:
        try:
            response = self.client.post(
                OPENAI_CHAT_URL,
                json=payload,
                timeout=timeout if timeout is not None else self.client.timeout,
            )
            return response.raise_for_status()
        except httpx.HTTPError as exc:
            raise classify_error(exc) from exc

    def _parse(self, response: httpx.Response, response_model: type[Result]) -> Result:
        fields = {"provider_request_id": response.headers.get("x-request-id")}
        try:
            body = response.json()
            if isinstance(body, dict):
                record_usage(self.model, body.get("usage"))
            choice = body["choices"][0]
            if choice["finish_reason"] != "stop":
                logger.error("provider.incomplete", extra=fields)
                raise GenerationError("Incomplete response")
            result = response_model.model_validate_json(choice["message"]["content"])
        except ValidationError as exc:
            logger.error(
                "provider.validation_failed",
                extra={**fields, "error_count": exc.error_count()},
            )
            raise GenerationError("Invalid response") from exc
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            logger.error(
                "provider.malformed", extra={**fields, "error_type": type(exc).__name__}
            )
            raise GenerationError("Invalid response") from exc
        logger.info("provider.completed", extra=fields)
        return result
