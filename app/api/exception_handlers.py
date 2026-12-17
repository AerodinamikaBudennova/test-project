from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


async def validation_error(request: Request, exc: RequestValidationError):
    for error in exc.errors():
        if error["loc"] == ("body", "message") and error["type"] in {
            "string_too_short",
            "string_pattern_mismatch",
        }:
            return JSONResponse({"detail": "Message cannot be empty."}, status_code=422)
    return await request_validation_exception_handler(request, exc)


def request_error(request: Request, status_code: int, detail: str) -> JSONResponse:
    body = {"detail": detail}
    if job_id := getattr(request.state, "job_id", None):
        body["request_id"] = str(job_id)
    return JSONResponse(body, status_code=status_code)
