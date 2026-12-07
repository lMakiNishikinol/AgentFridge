"""Trusted planner-side adapter for the private night-learning capability."""

from collections.abc import Callable

from fridge_bridge.contracts import NIGHT_READ_TOOL, ToolInput, digest
from fridge_bridge.night_transport import NightReadTool, validate_transport_result

from fridge_agents.errors import AgentFailure
from fridge_agents.planning.night.production import NightLearningPorts


def build_connector_ports(transport_for_meal: Callable, option_targets: Callable):
    def call(meal, request: NightReadTool):
        body = request.model_dump(mode="json")
        key = digest(
            [meal.request.request_id, meal.request.context_id, NIGHT_READ_TOOL, body]
        )
        wire = ToolInput(execution_id=f"exec_{key[:40]}", business=body)
        result = validate_transport_result(
            NIGHT_READ_TOOL,
            transport_for_meal(meal)(NIGHT_READ_TOOL, wire),
            request_id=meal.request.request_id,
        )
        if not result.ok:
            raise AgentFailure(result.error.code, result.error.message)
        return result.data

    def resolve(meal):
        value = call(meal, NightReadTool(action="scope")).scope
        if value is None:
            raise ValueError("缺少已授权的用餐范围")
        return value

    def read(meal, role, request):
        value = call(
            meal, NightReadTool(action="read", view_role=role, read=request)
        ).learning
        if value is None:
            raise ValueError("缺少已授权的学习读视图")
        return value

    return NightLearningPorts(
        resolve_meal=resolve,
        read_night_learning=read,
        targets_for_option=option_targets,
    )
