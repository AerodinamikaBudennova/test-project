import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from random import uniform
from time import monotonic, sleep
from uuid import UUID

from app.config import Settings
from app.db.storage import Storage
from app.exceptions import GenerationError, GenerationTimeout, TransientGenerationError
from app.llm.client import LLMClient
from app.observability.logging_config import (
    correlation_id,
    current_correlation_id,
    log_context,
)
from app.observability.metrics import HINT_RESULTS, LLM_RETRIES, PROCESSING_DURATION
from app.schemas import (
    HintJob,
    HintResult,
    Processing,
    ProcessMetadata,
    ProcessResponse,
)

logger = logging.getLogger(__name__)


class HintService:
    def __init__(
        self,
        llm_client: LLMClient,
        storage: Storage,
        workers: ThreadPoolExecutor,
        settings: Settings,
    ):
        self.llm_client = llm_client
        self.storage = storage
        self.workers = workers
        self.settings = settings

    def generate_hint(
        self, message: str, *, on_saved: Callable[[UUID], None] | None = None
    ) -> ProcessResponse | Processing:
        started = monotonic()
        trace_id = current_correlation_id() or correlation_id()
        with log_context(correlation_id=trace_id):
            logger.info("generation.started")
            job = self.storage.create_job(message)
            if on_saved is not None:
                on_saved(job.request_id)
            future = self.workers.submit(
                self._generate_and_update_result, job, started, trace_id
            )
        # Only limit the caller's wait. Generation continues after a 202.
        done, _ = wait([future], timeout=5)
        if done:
            return future.result()
        return Processing(request_id=job.request_id)

    def resume(self) -> None:
        for job in self.storage.unfinished_jobs():
            self.workers.submit(self._generate_and_update_result, job, monotonic())

    def _generate_and_update_result(
        self, job: HintJob, started: float, trace_id: str | None = None
    ) -> ProcessResponse:
        # Worker threads and restarted jobs do not inherit HTTP request context.
        with log_context(
            correlation_id=trace_id or str(job.request_id),
            request_id=job.request_id,
            prompt_version=job.prompt.version,
        ):
            outcome = "failed"
            try:
                response = self._run_job(job)
                outcome = "completed"
                HINT_RESULTS.labels(job.prompt.version).inc()
                return response
            finally:
                PROCESSING_DURATION.labels(outcome).observe(monotonic() - started)

    def _run_job(self, job: HintJob) -> ProcessResponse:
        try:
            result = self._generate_with_retry(job)
            #sleep(10)  # Local demo only. Delay saving the result past the first poll.
            metadata = ProcessMetadata(
                request_id=job.request_id, prompt_version=job.prompt.version
            )
            response = ProcessResponse(result=result, metadata=metadata)
            self.storage.complete_job(response)
            logger.info("generation.completed")
            return response
        except Exception as exc:
            logger.error("generation.failed", extra={"error_type": type(exc).__name__})
            if isinstance(exc, GenerationTimeout):
                error = "generation_timeout"
            elif isinstance(exc, GenerationError):
                error = "generation_failed"
            else:
                error = "internal_error"
            self.storage.fail_job(job.request_id, error)
            raise

    def _generate_with_retry(self, job: HintJob) -> HintResult:
        settings = self.settings
        deadline = monotonic() + settings.generation_deadline
        attempt = 1
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise GenerationTimeout("Generation deadline exceeded")
            try:
                if attempt > 1:
                    LLM_RETRIES.inc()
                with log_context(attempt=attempt):
                    # Local demos only. Uncomment one line to simulate provider failures.
                    #if attempt == 1: raise TransientGenerationError("Demo 503")
                    #raise TransientGenerationError("Demo 503")
                    result = self.llm_client.generate(
                        system_prompt=job.prompt.text,
                        user_message=job.message,
                        response_model=HintResult,
                        timeout=min(remaining, settings.request_timeout),
                    )
            except TransientGenerationError as exc:
                if attempt >= settings.max_attempts:
                    raise
                backoff = min(
                    settings.initial_retry_delay * 2 ** (attempt - 1),
                    settings.max_retry_delay,
                )
                # The provider's requested minimum takes precedence over local backoff.
                delay = max(exc.retry_after, uniform(backoff / 2, backoff))
                if delay >= deadline - monotonic():
                    raise GenerationTimeout(
                        "Retry exceeds generation deadline"
                    ) from exc
                attempt += 1
                logger.warning(
                    "generation.retry",
                    extra={
                        "request_id": str(job.request_id),
                        "attempt": attempt,
                        "error_type": type(exc).__name__,
                        "delay_seconds": round(delay, 3),
                    },
                )
                sleep(delay)
            else:
                if monotonic() >= deadline:
                    raise GenerationTimeout("Generation deadline exceeded")
                return result
