from typing import Literal, NamedTuple
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class Prompt(NamedTuple):
    version: int
    text: str


class ProcessRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000, pattern=r"\S")


class HintResult(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    hint: str = Field(min_length=1)


class ProcessMetadata(BaseModel):
    prompt_version: int
    request_id: UUID = Field(default_factory=uuid4)


class ProcessResponse(BaseModel):
    result: HintResult
    metadata: ProcessMetadata


class Completed(BaseModel):
    # Older completed requests may have produced no hint.
    result: HintResult | None
    metadata: ProcessMetadata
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
