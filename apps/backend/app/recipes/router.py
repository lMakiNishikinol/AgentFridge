from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from app.core.dependencies import CurrentPrincipal
from app.core.mutations import OperationKey, WritePrincipal
from app.core.protocol import Envelope, success
from app.nutrition.schemas import DateRange
from app.recipes import service
from app.recipes.schemas import (
    IntakeCorrection,
    IntakeCreatedData,
    IntakeInput,
    IntakeMutationData,
    IntakePage,
    IntakeQuery,
    IntakeSummary,
    RecipeCorrection,
    RecipeData,
    RecipeFeedback,
    RecipeMutationData,
    RecipePage,
    RecipeQuery,
    VersionAction,
)

router = APIRouter(prefix="/api/v1", tags=["recipes-intake"])


@router.get("/recipes", response_model=Envelope[RecipePage])
def recipes(request: Request, principal: CurrentPrincipal, query: Annotated[RecipeQuery, Query()]):
    return success(
        request.state.request_id,
        service.list_recipes(request.app.state.session_factory, principal.household_id, query),
    )


@router.get("/recipes/export", response_model=Envelope[RecipePage])
def export_recipes(
    request: Request, principal: CurrentPrincipal, query: Annotated[RecipeQuery, Query()]
):
    data = service.list_recipes(request.app.state.session_factory, principal.household_id, query)
    return JSONResponse(
        success(request.state.request_id, data).model_dump(mode="json"),
        headers={"Content-Disposition": 'attachment; filename="recipes-page.json"'},
    )


@router.get("/recipes/{recipe_id}", response_model=Envelope[RecipeData])
def recipe(request: Request, principal: CurrentPrincipal, recipe_id: str):
    return success(
        request.state.request_id,
        service.get_recipe(request.app.state.session_factory, principal.household_id, recipe_id),
    )


@router.post("/recipes/{recipe_id}/corrections", response_model=Envelope[RecipeMutationData])
def correct_recipe(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    recipe_id: str,
    body: RecipeCorrection,
):
    return success(
        request.state.request_id,
        service.change_recipe(
            request.app.state.session_factory, principal, recipe_id, body, key, "correct"
        ),
    )


@router.post("/recipes/{recipe_id}/feedback", response_model=Envelope[RecipeMutationData])
def recipe_feedback(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    recipe_id: str,
    body: RecipeFeedback,
):
    return success(
        request.state.request_id,
        service.change_recipe(
            request.app.state.session_factory, principal, recipe_id, body, key, "feedback"
        ),
    )


@router.post("/recipes/{recipe_id}/deletion", response_model=Envelope[RecipeMutationData])
def delete_recipe(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    recipe_id: str,
    body: VersionAction,
):
    return success(
        request.state.request_id,
        service.change_recipe(
            request.app.state.session_factory, principal, recipe_id, body, key, "delete"
        ),
    )


@router.get("/intakes", response_model=Envelope[IntakePage])
def intakes(request: Request, principal: CurrentPrincipal, query: Annotated[IntakeQuery, Query()]):
    return success(
        request.state.request_id,
        service.list_intakes(request.app.state.session_factory, principal.household_id, query),
    )


@router.get("/intakes/summary", response_model=Envelope[IntakeSummary])
def summary(request: Request, principal: CurrentPrincipal, query: Annotated[DateRange, Query()]):
    return success(
        request.state.request_id,
        service.intake_summary(request.app.state.session_factory, principal.household_id, query),
    )


@router.post("/intakes", response_model=Envelope[IntakeCreatedData])
def record_intake(
    request: Request, principal: WritePrincipal, key: OperationKey, body: IntakeInput
):
    return success(
        request.state.request_id,
        service.record_intake(request.app.state.session_factory, principal, body, key),
    )


@router.post("/intakes/{intake_id}/corrections", response_model=Envelope[IntakeMutationData])
def correct_intake(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    intake_id: str,
    body: IntakeCorrection,
):
    return success(
        request.state.request_id,
        service.change_intake(request.app.state.session_factory, principal, intake_id, body, key),
    )


@router.post("/intakes/{intake_id}/deletion", response_model=Envelope[IntakeMutationData])
def delete_intake(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    intake_id: str,
    body: VersionAction,
):
    return success(
        request.state.request_id,
        service.change_intake(
            request.app.state.session_factory, principal, intake_id, body, key, delete=True
        ),
    )
