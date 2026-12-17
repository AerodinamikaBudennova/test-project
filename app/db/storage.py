import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from app.config import DEFAULT_PROMPT_CACHE_SECONDS
from app.db import queries
from app.db.prompt_cache import PromptCache
from app.observability.logging_config import log_context
from app.prompts import HINT_PROMPT, PROMPT_VERSION
from app.schemas import (
    Completed,
    Failed,
    HintJob,
    HintResult,
    Processing,
    ProcessMetadata,
    ProcessResponse,
    Prompt,
)

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = PROJECT_ROOT / "sql" / "schema.sql"


class Storage:
    """SQLite persistence for prompt versions and hint requests."""

    def __init__(
        self, path: Path, *, prompt_cache_seconds: int = DEFAULT_PROMPT_CACHE_SECONDS
    ):
        self.path = path
        self._prompt_cache = PromptCache(prompt_cache_seconds)

    @contextmanager
    def connect(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        """Reserve the writer before reading when a decision depends on that read."""
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.row_factory = sqlite3.Row
            with db:
                if immediate:
                    db.execute("BEGIN IMMEDIATE")
                yield db

    def initialize(self) -> None:
        with self.connect() as db:
            db.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            db.execute("BEGIN IMMEDIATE")
            columns = db.execute("PRAGMA table_info(requests)")
            if "correlation_id" in {row["name"] for row in columns}:
                db.execute("ALTER TABLE requests DROP COLUMN correlation_id")
            db.execute(
                queries.SEED_PROMPT,
                {
                    "version": PROMPT_VERSION,
                    "text": HINT_PROMPT,
                    "reason": "Generate one guiding hint without classifying the message",
                },
            )

    def active_prompt(self) -> Prompt:
        return self._prompt_cache.get(self._load_active_prompt)

    def _load_active_prompt(self) -> Prompt:
        with self.connect() as db:
            return _read_active_prompt(db)

    def publish_prompt(self, text: str, reason: str) -> int:
        """Switch versions atomically so a failed insert keeps the old prompt active."""
        if not text.strip() or not reason.strip():
            raise ValueError("Prompt text and reason are required")

        with self.connect(immediate=True) as db:
            current = _read_active_prompt(db)
            if current.text == text:
                raise ValueError("Proposed prompt is unchanged")

            db.execute(queries.DEACTIVATE_PROMPT, {"version": current.version})
            cursor = db.execute(
                queries.INSERT_PROMPT,
                {"parent_version": current.version, "text": text, "reason": reason},
            )
            if cursor.lastrowid is None:
                raise RuntimeError("Prompt version was not created")
            version = cursor.lastrowid

        self._prompt_cache.invalidate()
        return version

    def create_job(self, message: str) -> HintJob:
        """Pin the active prompt and commit the request before generation starts."""
        request_id = uuid4()
        with self.connect(immediate=True) as db:
            with log_context(request_id=request_id):
                prompt = self._prompt_cache.get(lambda: _read_active_prompt(db))
            db.execute(
                queries.INSERT_REQUEST,
                {
                    "request_id": str(request_id),
                    "input": message,
                    "prompt_version": prompt.version,
                },
            )
        logger.info(
            "request.saved",
            extra={
                "request_status": "processing",
                "request_id": request_id,
                "prompt_version": prompt.version,
            },
        )
        return HintJob(request_id, message, prompt)

    def unfinished_jobs(self) -> list[HintJob]:
        with self.connect() as db:
            rows = db.execute(queries.GET_UNFINISHED_REQUESTS)
            return [
                HintJob(
                    request_id=UUID(row["request_id"]),
                    message=row["input"],
                    prompt=Prompt(version=row["version"], text=row["text"]),
                )
                for row in rows
            ]

    def complete_job(self, response: ProcessResponse) -> None:
        metadata = response.metadata
        output = response.result.model_dump_json(exclude_none=True)
        with self.connect() as db:
            updated = db.execute(
                queries.COMPLETE_REQUEST,
                {
                    "output": output,
                    "request_id": str(metadata.request_id),
                    "prompt_version": metadata.prompt_version,
                },
            )
            if updated.rowcount != 1:
                raise RuntimeError("No matching processing request")
        logger.info(
            "request.status_updated",
            extra={"request_id": metadata.request_id, "request_status": "completed"},
        )

    def fail_job(self, request_id: UUID, error: str) -> None:
        """Preserve the first terminal outcome if a late failure arrives."""
        with self.connect() as db:
            updated = db.execute(
                queries.FAIL_REQUEST, {"error": error, "request_id": str(request_id)}
            )
        if updated.rowcount == 1:
            logger.info(
                "request.status_updated",
                extra={"request_id": request_id, "request_status": "failed"},
            )

    def request_status(
        self, request_id: UUID
    ) -> Processing | Failed | Completed | None:
        with self.connect() as db:
            row = db.execute(
                queries.GET_REQUEST_STATUS, {"request_id": str(request_id)}
            ).fetchone()

        if row is None:
            return None
        if row["status"] == "processing":
            return Processing(request_id=request_id)
        if row["status"] == "failed":
            return Failed(request_id=request_id, error=row["error"])

        return Completed(
            result=_decode_result(row["output"]),
            metadata=ProcessMetadata(
                request_id=request_id, prompt_version=row["prompt_version"]
            ),
        )


def _read_active_prompt(db: sqlite3.Connection) -> Prompt:
    row = db.execute(queries.GET_ACTIVE_PROMPT).fetchone()
    if row is None:
        raise RuntimeError("No active prompt found. Initialize storage first.")
    return Prompt(version=row["version"], text=row["text"])


def _decode_result(output: str) -> HintResult | None:
    data = json.loads(output)
    if "status" in data:
        # Legacy responses may contain a hint, a question, or neither.
        hint = data.get("hint") or data.get("clarification")
        return HintResult(hint=hint) if hint else None
    return HintResult.model_validate(data)
