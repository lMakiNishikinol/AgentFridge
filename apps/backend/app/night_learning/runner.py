"""A-side scheduled execution and T07 recovery. The cloud computes but never commits."""

from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
from fridge_bridge.night_learning import (
    NightComputeRequest,
    NightLearningCommit,
    NightLearningComputation,
)

from app.night_learning.models import NightLearningBatch
from app.night_learning.service import commit, freeze_workset, reconcile, record_computation


def run_night(sessions, household_id, compute: Callable, *, send=None):
    workset = freeze_workset(sessions, household_id)
    if workset is None:
        return None
    with sessions() as db:
        registered = db.get(NightLearningBatch, workset.batch_id).command
    if registered is None:
        result = NightLearningComputation.model_validate(compute(workset))
        command = record_computation(sessions, household_id, workset.batch_id, result)
    else:
        command = NightLearningCommit.model_validate(registered)
    known = reconcile(sessions, household_id, command.operation_id, command.request_digest())
    if known is not None:
        return known.verify(command)
    if send is None:
        return commit(sessions, household_id, command)
    try:
        return send(command).verify(command)
    except (TimeoutError, httpx.TransportError):
        known = reconcile(sessions, household_id, command.operation_id, command.request_digest())
        if known is None:
            raise
        return known.verify(command)


def agentarts_compute(client: httpx.Client, url: str, headers_for: Callable, context_for: Callable):
    """Use the coordinator's actual AgentArts address and per-batch authorized identity."""

    address = urlsplit(url)
    if (
        not address.hostname
        or address.username
        or address.password
        or address.fragment
        or (
            address.scheme != "https"
            and not (address.scheme == "http" and address.hostname in {"localhost", "127.0.0.1"})
        )
    ):
        raise ValueError("AgentArts invocation requires its authorized HTTPS endpoint")

    def call(workset):
        request = NightComputeRequest(
            contract_version="night-learning-1",
            context_id=context_for(workset),
            task_id=workset.batch_id,
            workset=workset,
        )
        response = client.post(
            url,
            headers=headers_for(workset),
            json={
                "entry": "night",
                "input": {
                    "scope": {"household_id": workset.household_id},
                    "request": request.model_dump(mode="json"),
                },
            },
        )
        response.raise_for_status()
        return NightLearningComputation.model_validate(response.json())

    return call
