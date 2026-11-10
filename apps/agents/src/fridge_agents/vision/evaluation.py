"""仅评估已保存的①输出，不调用模型，不把测试／重放计入真实识图成绩。"""

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from fridge_agents.config import Workspace
from fridge_agents.vision.schemas import Name, StrictModel, VisionResult
from fridge_bridge.vision import VisionRequest, validate_observation


class EvaluationCase(StrictModel):
    case_id: Name
    split: Literal["development", "holdout"]
    group: Literal["fresh", "leafy_similar", "prepared_dish", "mixed", "uncertain", "no_food"]
    expected_mode: Literal["live", "replay", "test"]
    image: Path
    image_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prediction: Path
    expected_names: list[Name | None] = Field(max_length=100)
    expected_state: Literal["identified", "needs_input", "no_food_evidence"]
    annotation_source: Name
    permission: Name


class EvaluationManifest(StrictModel):
    version: Name
    data_kind: Literal["fixture", "annotated_images"]
    cases: list[EvaluationCase] = Field(min_length=1, max_length=10000)

    @model_validator(mode="after")
    def unique_cases(self):
        if len({case.case_id for case in self.cases}) != len(self.cases):
            raise ValueError("评测 case_id 不得重复")
        splits = defaultdict(set)
        for case in self.cases:
            if self.data_kind == "fixture" and case.expected_mode != "test":
                raise ValueError("fixture 清单只能声明 test 模式")
            splits[case.image_sha256].add(case.split)
            if (case.expected_state == "no_food_evidence") != (not case.expected_names):
                raise ValueError("无食品标注必须为空，其他状态必须标注食品项")
            if case.expected_state == "identified" and None in case.expected_names:
                raise ValueError("identified 标注不得包含未知名称")
        if any(len(values) > 1 for values in splits.values()):
            raise ValueError("同一图片不能同时进入开发集和独立评测集")
        return self


def evaluate_saved(manifest: EvaluationManifest, workspace: Workspace) -> dict:
    """图片哈希、R01 关联及预测结构失败时计入失败，不静默排除难例。"""
    rows, buckets = [], defaultdict(list)
    for case in manifest.cases:
        row = {"case_id": case.case_id, "split": case.split, "group": case.group,
               "mode": case.expected_mode, "valid": False, "names_exact": False, "state_exact": False}
        try:
            image = workspace.inside(case.image)
            if hashlib.sha256(image.read_bytes()).hexdigest() != case.image_sha256:
                raise ValueError("图片摘要不匹配")
            bundle = json.loads(workspace.inside(case.prediction).read_text(encoding="utf-8-sig"))
            result = VisionResult.model_validate(bundle["result"])
            if result.mode != case.expected_mode:
                raise ValueError("预测模式与清单不一致")
            request = VisionRequest.model_validate(bundle["request"])
            if len(request.images) != 1 or request.images[0].sha256 != case.image_sha256:
                raise ValueError("预测未绑定本次单图摘要")
            if manifest.data_kind == "fixture" and result.mode != "test":
                raise ValueError("fixture 只允许显式 test 结果")
            row["mode"] = result.mode
            if result.error or result.response is None or result.provenance is None:
                raise ValueError("预测失败或缺少追溯信息")
            validate_observation(request, result.response)
            if len(result.foods) != len(result.response.items):
                raise ValueError("内部食品与 R01 项数不一致")
            expected = Counter(case.expected_names)
            actual = Counter(item.name for item in result.response.items)
            row.update(valid=True, names_exact=expected == actual,
                       state_exact=case.expected_state == result.response.state,
                       review_codes=sorted({issue.code for issue in result.review_issues}),
                       model=result.provenance.model, prompt_version=result.provenance.prompt_version,
                       normalization_version=result.provenance.normalization_version,
                       mapping_version=result.provenance.mapping_version)
        except (ValueError, OSError, KeyError, TypeError):
            row["error"] = "INVALID_SAVED_PREDICTION"
        rows.append(row)
        buckets[(row["mode"], case.split, case.group)].append(row)
    summaries = []
    for (mode, split, group), entries in sorted(buckets.items()):
        count = len(entries)
        versions = sorted({(row["model"], row["prompt_version"], row["normalization_version"],
                            row["mapping_version"]) for row in entries if row["valid"]},
                          key=lambda version: tuple(value or "" for value in version))
        # 缺失／坏预测仍计入声明模式的分母；不同版本混用不生成比较用准确率。
        mixed = len(versions) > 1
        summaries.append({"mode": mode, "split": split, "group": group, "cases": count,
                          "versions": versions, "mixed_versions": mixed,
                          "valid": sum(row["valid"] for row in entries),
                          "names_exact_rate": None if mixed else sum(row["names_exact"] for row in entries) / count,
                          "state_exact_rate": None if mixed else sum(row["state_exact"] for row in entries) / count})
    return {"evaluation_mode": "offline_saved_outputs", "external_requests": 0,
            "manifest_version": manifest.version, "data_kind": manifest.data_kind,
            "cases": rows, "summaries": summaries,
            "limitation": "按模式、划分和场景分开统计；test/replay 不是本次真实识图。"}
