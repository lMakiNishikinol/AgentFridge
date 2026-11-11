"""重新进入①边界的可变模型必须重验；不调用真实模型。"""

import json

import pytest
from pydantic import ValidationError

from test_vision import vision_input, StubProvider, food_json
from fridge_agents.vision.graph import build_vision_agent
from fridge_agents.vision.normalization import normalize_food
from fridge_agents.vision.schemas import Food, VisionInput


@pytest.mark.parametrize("change", ["confirmation", "event_version", "nested_request"])
def test_mutated_input_is_rejected_before_provider(workspace, vision_input, change):
    value = VisionInput.model_validate(vision_input)
    if change == "confirmation":
        value.confirmed_leftover = "false"
    else:
        value.request.observed_event_version = -1
    incoming = {"request": value.request, "local_images": value.local_images} if change == "nested_request" else value
    provider = StubProvider(food_json())
    result = build_vision_agent(provider, workspace).invoke({"input": incoming})["result"]
    assert result.error.code == "INVALID_INPUT"
    assert provider.calls == 0


def test_input_paths_are_not_rewritten_in_callers_model(workspace, vision_input):
    value = VisionInput.model_validate(vision_input)
    # 使用合法相对路径验证图内解析不会改写调用方模型。
    value.local_images["m1"] = value.local_images["m1"].relative_to(workspace.root)
    before = value.model_dump()
    provider = StubProvider(food_json())
    result = build_vision_agent(provider, workspace).invoke({"input": value})["result"]
    assert result.error is None
    assert value.model_dump() == before


@pytest.mark.parametrize("observed", [False, True])
def test_normalization_revalidates_mutable_models(observed):
    value = Food.model_validate(json.loads(food_json())["foods"][0])
    if observed:
        value = normalize_food(value)
        value.raw_model_name = "苹果"
    else:
        value.count = True
    with pytest.raises(ValidationError):
        normalize_food(value)
