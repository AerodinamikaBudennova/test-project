import logging
from time import perf_counter

from fastapi import Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from app.observability.logging_config import (
    CORRELATION_HEADER,
    correlation_id,
    log_context,
)
from app.observability.metrics import HTTP_REQUESTS

logger = logging.getLogger(__name__)


async def log_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    trace_id = correlation_id(request.headers.get(CORRELATION_HEADER))
    request.state.correlation_id = trace_id
    start = perf_counter()
    with log_context(correlation_id=trace_id):
        try:
            response = await call_next(request)
        except Exception as exc:
            logger.error("http.failed", extra={"error_type": type(exc).__name__})
            response = Response(
                '{"detail":"Internal server error"}',
                status_code=500,
                media_type="application/json",
            )

        response.headers[CORRELATION_HEADER] = trace_id
        route = getattr(request.scope.get("route"), "path", "unmatched")
        if route != "/metrics":
            method = (
                request.method
                if request.method
                in {"GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"}
                else "OTHER"
            )
            HTTP_REQUESTS.labels(method, route, response.status_code).inc()
        logger.info(
            "http.response",
            extra={
                "method": request.method,
                "path": route,
                "status_code": response.status_code,
                "duration_ms": round((perf_counter() - start) * 1000, 2),
                "request_id": getattr(request.state, "job_id", None),
            },
        )
        return response
