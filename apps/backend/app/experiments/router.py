"""探索配方实验区：候选版本、试做、评分与转菜谱历史。"""

from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.core.dependencies import CurrentPrincipal
from app.core.mutations import OperationKey, WritePrincipal
from app.core.protocol import Envelope, success
from app.experiments import service
from app.experiments.schemas import (
    ExperimentCreate,
    ExperimentDetail,
    ExperimentPage,
    ExperimentPromotion,
    ExperimentQuery,
    ExperimentRatingInput,
    ExperimentTrialInput,
)

router = APIRouter(prefix="/api/v1/experiments", tags=["experiments"])


@router.get("", response_model=Envelope[ExperimentPage])
def list_experiments(
    request: Request, principal: CurrentPrincipal, query: Annotated[ExperimentQuery, Query()]
):
    return success(
        request.state.request_id,
        service.list_experiments(request.app.state.session_factory, principal.household_id, query),
    )


@router.post("", response_model=Envelope[ExperimentDetail])
def create_experiment(
    request: Request, principal: WritePrincipal, key: OperationKey, body: ExperimentCreate
):
    result = service.create_experiment(request.app.state.session_factory, principal, body, key)
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, result)


@router.get("/{experiment_ref}", response_model=Envelope[ExperimentDetail])
def read_experiment(request: Request, principal: CurrentPrincipal, experiment_ref: str):
    return success(
        request.state.request_id,
        service.read_experiment(
            request.app.state.session_factory, principal.household_id, experiment_ref
        ),
    )


@router.post("/{experiment_ref}/trials", response_model=Envelope[ExperimentDetail])
def record_trial(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    experiment_ref: str,
    body: ExperimentTrialInput,
):
    result = service.record_trial(
        request.app.state.session_factory, principal, experiment_ref, body, key
    )
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, result)


@router.post("/{experiment_ref}/ratings", response_model=Envelope[ExperimentDetail])
def rate_experiment(
    request: Request,
    principal: WritePrincipal,
    key: OperationKey,
    experiment_ref: str,
    body: ExperimentRatingInput,
):
    result = service.rate_experiment(
        request.app.state.session_factory, principal, experiment_ref, body, key
    )
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, result)


@router.post("/{experiment_ref}/promote", response_model=Envelope[ExperimentPromotion])
def promote_experiment(
    request: Request, principal: WritePrincipal, key: OperationKey, experiment_ref: str
):
    result = service.promote_experiment(
        request.app.state.session_factory, principal, experiment_ref, key
    )
    request.app.state.updates_notifier.notify()
    return success(request.state.request_id, result)
