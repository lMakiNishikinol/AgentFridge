"""测试的全部临时文件留在工作区内的 `.local/`；禁止 pytest 默认使用用户临时目录。"""

import json
from pathlib import Path

import pytest

from fridge_agents.config import Workspace

WORKSPACE = Path(__file__).resolve().parents[4]
Workspace(WORKSPACE).configure_process()


@pytest.fixture
def workspace(tmp_path):
    return Workspace(tmp_path)


@pytest.fixture(autouse=True)
def condition_extractor_stub(monkeypatch):
    """离线测试注入 StructuredModel；不把旧正则解析器伪装成生产兜底。"""
    from fridge_agents.planning import conditions_model

    class FixtureStructuredModel:
        outputs = {
            "我一个人": {"people": 1},
            "就我吃": {"people": 1},
            "只有我": {"people": 1},
            "单人份": {"people": 1},
            "两个人": {"people": 2},
            "2人": {"people": 2},
            "三个人": {"people": 3},
            "3人": {"people": 3},
            "四个人": {"people": 4},
            "4人": {"people": 4},
            "炒锅": {"available_equipment": ["炒锅"]},
            "平底锅": {"available_equipment": ["平底锅"]},
            "汤锅": {"available_equipment": ["汤锅"]},
            "蒸锅": {"available_equipment": ["蒸锅"]},
            "电饭煲": {"available_equipment": ["电饭煲"]},
            "高压锅": {"available_equipment": ["高压锅"]},
            "空气炸锅": {"available_equipment": ["空气炸锅"]},
            "烤箱": {"available_equipment": ["烤箱"]},
            "微波炉": {"available_equipment": ["微波炉"]},
            "番茄炒蛋": {"dishes": ["番茄炒蛋"]},
            "青椒炒蛋": {"dishes": ["青椒炒蛋"]},
        }

        def __call__(self, schema, instruction, data):
            request = conditions_model.ConditionExtractionInput.model_validate(data)
            return schema(**self.outputs.get(request.current, {}))


    extractor = conditions_model.build_condition_extractor(FixtureStructuredModel())
    monkeypatch.setattr(conditions_model, "default_extractor", lambda: extractor)


@pytest.fixture
def fixture_catalog():
    from fridge_agents.analysis.schemas import Catalog
    path = Path(__file__).resolve().parents[1] / "examples/catalog.fixture.json"
    return Catalog.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.fixture
def analysis_input():
    path = Path(__file__).resolve().parents[1] / "examples/analysis_request.fixture.json"
    return json.loads(path.read_text(encoding="utf-8"))
