from enum import StrEnum
from typing import Literal, NamedTuple, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Prompt(NamedTuple):
    version: int
    text: str


class HintStatus(StrEnum):
    GENERATED = "generated"
    INSUFFICIENT_CONTEXT = "insufficient_context"
    UNSUPPORTED = "unsupported"


class ProcessRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class HintResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: HintStatus
    topic: str | None
    hint: str | None
    key_concept: str | None
    clarification: str | None

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.status == HintStatus.GENERATED:
            if not all(
                value and value.strip()
                for value in (self.topic, self.hint, self.key_concept)
            ):
                raise ValueError(
                    "Generated hints require a topic, hint and key concept."
                )
        elif self.status == HintStatus.INSUFFICIENT_CONTEXT:
            if not self.clarification or not self.clarification.strip():
                raise ValueError("Missing clarification.")
        return self


class ProcessMetadata(BaseModel):
    prompt_version: int
    request_id: UUID = Field(default_factory=uuid4)


class ProcessResponse(BaseModel):
    result: HintResult
    metadata: ProcessMetadata


class Completed(ProcessResponse):
    request_id: UUID
    status: Literal["completed"] = "completed"


class HintJob(NamedTuple):
    request_id: UUID
    message: str
    prompt: Prompt


class Processing(BaseModel):
    request_id: UUID
    status: Literal["processing"] = "processing"


class Failed(BaseModel):
    request_id: UUID
    status: Literal["failed"] = "failed"
    error: str
