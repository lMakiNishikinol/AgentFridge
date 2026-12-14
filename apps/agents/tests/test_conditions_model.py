"""菜名与当次条件只能来自可注入结构化模型。"""

import pytest

from fridge_agents.planning.conditions_model import (
    ConditionExtractionInput,
    build_condition_extractor,
)


class ExampleStructuredModel:
    def __call__(self, schema, instruction, data):
        value = ConditionExtractionInput.model_validate(data)
        outputs = {
            "番茄炒蛋": {"dishes": ["番茄炒蛋"]},
            "青椒炒蛋": {"dishes": ["青椒炒蛋"]},
            "只问快手晚餐": {},
        }
        return schema.model_validate(outputs[value.current])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("番茄炒蛋", ["番茄炒蛋"]),
        ("青椒炒蛋", ["青椒炒蛋"]),
        ("只问快手晚餐", []),
    ],
)
def test_injected_model_extracts_named_dishes(text, expected):
    result = build_condition_extractor(ExampleStructuredModel())([text])
    assert result.get("c_planning", {}).get("dishes", []) == expected


def test_model_failure_means_no_named_dish():
    def failing_model(schema, instruction, data):
        ConditionExtractionInput.model_validate(data)
        raise RuntimeError("fixture model unavailable")



def test_condition_model_distinguishes_unmentioned_from_explicit_empty_and_false():
    def model(schema, instruction, data):
        assert data == {"history": ["previous turn"], "current": "current turn"}
        return schema(dishes=[], allow_shopping=False, mode="reheat", meal_time="晚餐")

    assert build_condition_extractor(model)(["previous turn", "current turn"]) == {
        "c_planning": {"dishes": [], "allow_shopping": False, "meal_time": "晚餐"},
        "c_workflow": {"mode": "reheat"},
    }

