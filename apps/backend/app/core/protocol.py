from typing import Any

from pydantic import BaseModel, ConfigDict


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


class Envelope[T](BaseModel):
    ok: bool
    request_id: str
    data: T | None
    error: ErrorBody | None


def success[T](request_id: str, data: T) -> Envelope[T]:
    return Envelope(ok=True, request_id=request_id, data=data, error=None)
