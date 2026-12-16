from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
from fastapi import FastAPI
from fastapi.concurrency import contextmanager_in_threadpool

from app.api.request_logging import log_request
from app.api.routes import router
from app.config import Settings
from app.db.storage import Storage
from app.llm.client import LLMClient
from app.observability.logging_config import application_logging, forward_correlation_id
from app.services import HintService


@contextmanager
def application_resources(app: FastAPI) -> Iterator[None]:
    settings = Settings()
    storage = Storage(
        settings.database_path, prompt_cache_seconds=settings.prompt_cache_seconds
    )
    storage.initialize()
    app.state.storage = storage
    key = settings.openai_api_key.get_secret_value().strip()
    if not key or not settings.openai_model:
        app.state.hint_service = None
        yield
        return

    with httpx.Client(
        timeout=settings.request_timeout,
        event_hooks={"request": [forward_correlation_id]},
        headers={"Authorization": f"Bearer {key}"},
    ) as client:
        workers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="hint")
        try:
            app.state.hint_service = HintService(
                LLMClient(client, settings.openai_model), storage, workers, settings
            )
            app.state.hint_service.resume()
            yield
        finally:
            # Queued jobs remain in SQLite for the next startup.
            workers.shutdown(cancel_futures=True)


@contextmanager
def logged_resources(app: FastAPI) -> Iterator[None]:
    with application_logging(), application_resources(app):
        yield


def lifespan(app: FastAPI):
    return contextmanager_in_threadpool(logged_resources(app))


app = FastAPI(
    title="HintWise",
    description="Educational hints that guide students toward a solution.",
    lifespan=lifespan,
)
app.middleware("http")(log_request)
app.include_router(router)
