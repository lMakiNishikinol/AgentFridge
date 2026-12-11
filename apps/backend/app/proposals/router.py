"""W10/W11：用户读取并明确确认已校验和独立复核的提案。"""

from typing import Annotated

from fastapi import APIRouter, Query, Request
from fridge_bridge.business import Confirmation, ConfirmationResult

from app.core.dependencies import CurrentPrincipal
from app.core.mutations import OperationKey, WritePrincipal
from app.core.protocol import Envelope, success
from app.proposals import service
from app.proposals.schemas import (
    ProposalQuery,
    UserProposal,
    UserProposalRejection,
    UserProposalSummary,
)

router = APIRouter(prefix="/api/v1/proposals", tags=["proposals"])


@router.get("", response_model=Envelope[list[UserProposalSummary]])
def list_proposals(
    request: Request, principal: CurrentPrincipal, query: Annotated[ProposalQuery, Query()]
):
    return success(
        request.state.request_id,
        service.list_proposals(request.app.state.session_factory, principal.household_id, query),
    )


@router.get("/{result_ref}", response_model=Envelope[UserProposal])
def read(request: Request, principal: CurrentPrincipal, result_ref: str):
    return success(
        request.state.request_id,
        service.read_proposal(
            request.app.state.session_factory, principal.household_id, result_ref
        ),
    )


@router.post("/{result_ref}/confirm", response_model=Envelope[ConfirmationResult])
def confirm(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    result_ref: str,
    body: Confirmation,
):
    result = service.decide(request.app.state.session_factory, principal, result_ref, body, key)
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, result)


@router.post("/{result_ref}/reject", response_model=Envelope[UserProposalRejection])
def reject(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    result_ref: str,
    body: Confirmation,
):
    result = service.decide(
        request.app.state.session_factory, principal, result_ref, body, key, reject=True
    )
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, result)
