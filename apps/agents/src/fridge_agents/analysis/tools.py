"""LangChain 工具边界：首版读取审核后 JSON，可替换为团队的查询工具。"""

from dataclasses import dataclass
from pathlib import Path

from langchain.tools import tool
from langchain_core.tools import BaseTool

from fridge_agents.analysis.schemas import Catalog
from fridge_agents.config import Workspace


@dataclass(frozen=True)
class AnalysisTools:
    nutrition_lookup: BaseTool
    storage_lookup: BaseTool
    mode: str


def load_catalog(workspace: Workspace, path: Path, *, allow_fixture: bool = False) -> Catalog:
    catalog = Catalog.model_validate_json(workspace.inside(path).read_text(encoding="utf-8-sig"))
    if catalog.mode == "fixture" and not allow_fixture:
        raise ValueError("测试资料不能用于真实分析；练习时显式传入 --allow-fixture")
    return catalog


def build_catalog_tools(catalog: Catalog) -> AnalysisTools:
    # 固定绑定本次目录，不使用跨用户共享的可变全局数据。
    @tool
    def nutrition_lookup(food_name: str) -> list[dict]:
        """按标准中文名或明确别名查询营养候选，保留来源及生熟状态，不模糊猜测。"""
        return [item.model_dump(mode="json") for item in catalog.nutrition
                if food_name == item.food_name or food_name in item.aliases]

    @tool
    def storage_lookup(food_name: str) -> list[dict]:
        """查询某食品的条件化保存规则；具体条件由图节点继续校验。"""
        return [item.model_dump(mode="json") for item in catalog.storage if food_name == item.food_name]

    return AnalysisTools(nutrition_lookup, storage_lookup, catalog.mode)
