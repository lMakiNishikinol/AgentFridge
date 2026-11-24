"""⑤离线样例；时钟、模型输出和证据均由明确标注的 fixture 提供。"""

import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from fridge_bridge.runtime import NightRequest

from fridge_agents.planning.night.extraction import NightTextExtractor
from fridge_agents.planning.night.preferences import (
    InvalidatedPreference,
    NightEvidenceBatch,
    PreferenceSignal,
    build_night_handler,
)


class FixtureChatModel:
    def __init__(self, output):
        self.output = output
        self.calls = 0

    def with_structured_output(self, schema):
        self.schema = schema
        return self

    def invoke(self, messages):
        self.calls += 1
        return self.schema.model_validate(deepcopy(self.output))


def run_fixture(path: Path, scenario="text"):
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if raw.get("mode") != "offline_fixture":
        raise ValueError("只接受明确标记的离线样例")
    if scenario not in {
        "text",
        "no-change",
        "withdrawn",
        "conflict",
        "same-day",
        "replay",
    }:
        raise ValueError("Unknown offline scenario")
    now = datetime.fromisoformat(raw["clock"])
    request = NightRequest.model_validate(raw["request"])
    batch = NightEvidenceBatch.model_validate(raw["batch"])
    model = FixtureChatModel(raw["model_output"])
    if scenario in {"no-change", "conflict"}:
        for index, item in enumerate(batch.evidence):
            item.feedback_text = None
            item.structured_preferences = [
                PreferenceSignal(
                    key="cooking_preference",
                    value="清蒸",
                    stance="oppose"
                    if scenario == "conflict" and index >= 3
                    else "support",
                )
            ]
            if scenario == "no-change":
                item.kind = "recipe_accepted"
    if scenario == "withdrawn":
        batch.invalidated_preferences = [
            InvalidatedPreference(
                inference_id="previous-inference",
                key="cooking_preference",
                value="清蒸",
                state="withdrawn",
            )
        ]
    if scenario == "same-day":
        for item in batch.evidence:
            item.occurred_at = batch.evidence[0].occurred_at
    handler = build_night_handler(
        lambda _: batch, model_extractor=NightTextExtractor(model), clock=lambda: now
    )
    result = handler(request)
    output = {
        "mode": "offline_fixture",
        "scenario": scenario,
        "model": "fixture-only",
        "external_requests": 0,
        "database_written": False,
        "state": "failed"
        if result.error
        else "pending_writeback"
        if result.inference
        else "no_change",
        "result": result.model_dump(mode="json"),
        "model_calls": model.calls,
        "notice": "external_requests=0 是本离线流程声明，不是网络审计计数；没有调用 T07。",
    }
    if scenario == "replay":
        output["repeated_extraction_equal"] = result == handler(request)
        output["model_calls"] = model.calls
        output["notice"] += (
            " 此项仅重放纯提取；持久恢复和提交幂等另由 runtime/runner 验证。"
        )
    return output
