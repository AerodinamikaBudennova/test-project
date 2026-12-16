"""Translate OpenAI HTTP failures into the exceptions used by HintService."""

import logging
import ssl
import time
from email.utils import parsedate_to_datetime

import httpx

from app.exceptions import (
    ConnectionTimeout,
    GenerationError,
    GenerationTimeout,
    TransientGenerationError,
)

logger = logging.getLogger(__name__)
RETRYABLE_STATUSES = {500, 502, 503}


def classify_error(error: httpx.HTTPError) -> GenerationError:
    if isinstance(error, httpx.HTTPStatusError):
        return _status_error(error.response)

    name = type(error).__name__
    logger.error("provider.transport_error", extra={"error_type": name})
    # A connection timeout occurs before delivery. A read timeout may follow billing.
    if isinstance(error, httpx.ConnectTimeout):
        return ConnectionTimeout(name)
    if isinstance(error, httpx.TimeoutException):
        return GenerationTimeout()
    if isinstance(error, httpx.ConnectError) and not isinstance(
        error.__cause__, ssl.SSLError
    ):
        return TransientGenerationError(name)
    return GenerationError()


def _status_error(response: httpx.Response) -> GenerationError:
    status = response.status_code
    logger.error(
        "provider.http_error",
        extra={
            "status_code": status,
            "provider_request_id": response.headers.get("x-request-id"),
        },
    )
    rate_limited = status == 429 and not _quota_exhausted(response)
    if rate_limited or status in RETRYABLE_STATUSES:
        return TransientGenerationError(f"HTTP {status}", _retry_after(response))
    return GenerationError()


def _retry_after(response: httpx.Response) -> float:
    value = response.headers.get("Retry-After", "").strip()
    if not value:
        return 0
    if value.isascii() and value.isdigit():
        return float(value)
    try:
        return max(0, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


def _quota_exhausted(response: httpx.Response) -> bool:
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        return False
    return isinstance(error, dict) and any(
        error.get(field) == "insufficient_quota" for field in ("code", "type")
    )
