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


@pytest.fixture
def fixture_catalog():
    from fridge_agents.analysis.schemas import Catalog
    path = Path(__file__).resolve().parents[1] / "examples/catalog.fixture.json"
    return Catalog.model_validate_json(path.read_text(encoding="utf-8"))


@pytest.fixture
def analysis_input():
    path = Path(__file__).resolve().parents[1] / "examples/analysis_request.fixture.json"
    return json.loads(path.read_text(encoding="utf-8"))
