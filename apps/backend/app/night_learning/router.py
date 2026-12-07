from typing import Annotated

from fastapi import APIRouter, Query, Request
from fridge_bridge.contracts import ID

from app.core.dependencies import CurrentPrincipal
from app.core.mutations import OperationKey, WritePrincipal
from app.core.protocol import Envelope, success
from app.night_learning import meals

router = APIRouter(prefix="/api/v1/meal-occasions", tags=["meal-occasions"])


@router.get("", response_model=Envelope[list[meals.OccasionData]])
def list_meals(
    request: Request,
    principal: CurrentPrincipal,
    recipe_id: ID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
):
    return success(
        request.state.request_id,
        meals.list_occasions(
            request.app.state.session_factory,
            principal.household_id,
            recipe_id,
            limit,
        ),
    )


@router.post("", response_model=Envelope[meals.OccasionData])
def create_meal(
    request: Request, principal: WritePrincipal, key: OperationKey, body: meals.OccasionInput
):
    result = meals.create_occasion(request.app.state.session_factory, principal, key, body)
    return success(request.state.request_id, result)


@router.post("/{occasion_id}/activities", response_model=Envelope[meals.ActivityResult])
def add_activity(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    occasion_id: ID,
    body: meals.ActivityInput,
):
    result = meals.record_activity(
        request.app.state.session_factory, principal, key, occasion_id, body
    )
    return success(request.state.request_id, result)


@router.post("/{occasion_id}/corrections", response_model=Envelope[meals.ActivityResult])
def correct_meal(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    occasion_id: ID,
    body: meals.OccasionCorrection,
):
    result = meals.change_occasion(
        request.app.state.session_factory, principal, key, occasion_id, body
    )
    return success(request.state.request_id, result)


@router.post("/{occasion_id}/deletion", response_model=Envelope[meals.ActivityResult])
def delete_meal(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    occasion_id: ID,
    body: meals.OccasionDeletion,
):
    result = meals.change_occasion(
        request.app.state.session_factory,
        principal,
        key,
        occasion_id,
        body,
        delete=True,
    )
    return success(request.state.request_id, result)
