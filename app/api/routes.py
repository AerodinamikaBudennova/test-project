from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.api.exception_handlers import request_error
from app.exceptions import GenerationError, GenerationTimeout
from app.observability.metrics import REGISTRY
from app.schemas import Completed, Failed, Processing, ProcessRequest, ProcessResponse
from app.services import HintService

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics() -> Response:
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


def get_hint_service(request: Request) -> HintService | None:
    return request.app.state.hint_service


@router.post(
    "/process",
    response_model=ProcessResponse,
    response_model_exclude_none=True,
    responses={202: {"model": Processing, "description": "Poll the URL in Location"}},
)
def process(
    payload: ProcessRequest,
    request: Request,
    service: Annotated[HintService | None, Depends(get_hint_service)],
) -> ProcessResponse | Response:
    if service is None:
        raise HTTPException(503, "Hint generation is not configured.")

    def remember_job(request_id: UUID) -> None:
        request.state.job_id = request_id

    try:
        result = service.generate_hint(payload.message, on_saved=remember_job)
    except GenerationTimeout:
        return request_error(request, 504, "Hint generation timed out.")
    except GenerationError:
        return request_error(request, 502, "Could not obtain a valid hint response.")

    match result:
        case Processing(request_id=request_id):
            return Response(
                content=result.model_dump_json(),
                status_code=202,
                media_type="application/json",
                headers={
                    "Location": f"/requests/{request_id}",
                    "Retry-After": "3",
                },
            )
        case ProcessResponse():
            return result


@router.get("/requests/{request_id}", response_model_exclude_none=True)
def request_status(
    request_id: UUID, request: Request, response: Response
) -> Processing | Completed | Failed:
    request.state.job_id = request_id
    status = request.app.state.storage.request_status(request_id)
    if status is None:
        raise HTTPException(404, "Request not found.")
    response.headers["Cache-Control"] = "no-store"
    if isinstance(status, Processing):
        response.headers["Retry-After"] = "3"
    return status
