"""One JSON record per line for collection from the application stdout stream."""

import json
import logging
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import uuid4

import httpx

CORRELATION_HEADER = "X-Correlation-ID"
_context: ContextVar[dict] = ContextVar("log_context", default={})
_FIELDS = (
    "correlation_id",
    "request_id",
    "request_status",
    "provider_request_id",
    "prompt_version",
    "method",
    "path",
    "status_code",
    "duration_ms",
    "attempt",
    "delay_seconds",
    "error_type",
    "error_count",
)


def correlation_id(value: str | None = None) -> str:
    if value and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", value):
        return value
    return str(uuid4())


def current_correlation_id() -> str | None:
    return _context.get().get("correlation_id")


def forward_correlation_id(request: httpx.Request) -> None:
    request.headers[CORRELATION_HEADER] = current_correlation_id() or correlation_id()


@contextmanager
def log_context(**fields: object) -> Iterator[None]:
    token = _context.set({**_context.get(), **fields})
    try:
        yield
    finally:
        _context.reset(token)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "service": "hintwise",
            "level": record.levelname,
            "logger": record.name,
        }
        fields = {**_context.get(), **record.__dict__}
        data.update(
            {key: fields[key] for key in _FIELDS if fields.get(key) is not None}
        )
        # Standalone operations can run without HTTP middleware.
        if not data.get("correlation_id"):
            data["correlation_id"] = str(data.get("request_id") or uuid4())
        data["event"] = record.getMessage()
        return json.dumps(data, default=str)


@contextmanager
def application_logging() -> Iterator[None]:
    logger = logging.getLogger("app")
    previous_level, previous_propagation = logger.level, logger.propagate
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        yield
    finally:
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagation
