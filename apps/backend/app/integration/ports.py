from typing import Protocol

from fridge_bridge.business import (
    ServiceExecutionContext,
)
from fridge_bridge.contracts import BusinessResult, ToolInput, ToolName
from fridge_bridge.runtime import (
    CloudImageGrant,
    EntryResponse,
    NightRequest,
    PlannerRequest,
    ReviewerRequest,
    RuntimeResponse,
)
from pydantic import AwareDatetime

from app.core.errors import AppError


class CloudRuntimePort(Protocol):
    async def plan(
        self,
        request: PlannerRequest,
        *,
        household_id: str | None = None,
        input_version: int | None = None,
    ) -> EntryResponse: ...
    async def review(self, request: ReviewerRequest) -> RuntimeResponse: ...
    async def night(self, request: NightRequest) -> RuntimeResponse: ...


class CloudMediaPort(Protocol):
    def grant_read(
        self,
        *,
        context: ServiceExecutionContext,
        frame_id: str,
        media_ref: str,
        audience: str,
        required_until: AwareDatetime,
    ) -> CloudImageGrant:
        """Future authorized resolver; caller cannot supply a URL or storage path."""
        ...


class BusinessToolPort(Protocol):
    def execute(
        self, context: ServiceExecutionContext, tool: ToolName, call: ToolInput
    ) -> BusinessResult:
        """Future deterministic dispatcher; verify scope and versions before any write."""
        ...


def unavailable():
    return AppError(503, "CONTRACT_NOT_ENABLED", "接口契约已预留，执行端尚未启用")


class DisabledCloudRuntime:
    async def plan(
        self,
        request: PlannerRequest,
        *,
        household_id: str | None = None,
        input_version: int | None = None,
    ) -> EntryResponse:
        raise unavailable()

    async def review(self, request: ReviewerRequest) -> RuntimeResponse:
        raise unavailable()

    async def night(self, request: NightRequest) -> RuntimeResponse:
        raise unavailable()


class DisabledBusinessTools:
    def execute(
        self, context: ServiceExecutionContext, tool: ToolName, call: ToolInput
    ) -> BusinessResult:
        raise unavailable()
