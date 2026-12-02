"""⑤夜间偏好提取的纯规则和 handler 离线测试。

覆盖两轮复核提出的验收项：零参装配、候选级证据量下限、反对证据隔离、
家庭自然日锚定、逐批失败隔离、配置数字归一。
"""

import sys
from datetime import datetime, timedelta
from decimal import Decimal
from types import ModuleType

import pytest
from fridge_agents.errors import AgentFailure
from fridge_agents.night import NightBatchRunner
from fridge_agents.orchestration.preferences import (
    ExtractedPreference,
    InvalidatedPreference,
    NightEvidence,
    NightEvidenceBatch,
    PreferenceConfig,
    PreferenceSignal,
    aggregate_preferences,
    build_night_handler,
    night_adapter,
)
from fridge_bridge.runtime import NightRequest


@pytest.fixture(autouse=True)
def fixed_fixture_clock(monkeypatch):
    """固定旧样例的业务时间；不依赖测试机是否已过 2026-12-01。"""
    from fridge_agents.planning.night import preferences

    class FixtureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            moment = datetime.fromisoformat("2026-11-24T23:00:00+08:00")
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

    monkeypatch.setattr(preferences, "datetime", FixtureDateTime)


def _request(evidence_ids, *, batch_id="night-batch", context_id="household-context"):
    return NightRequest(
        request_id="night-request",
        task_id="night-task",
        invocation_id="night-invocation",
        context_id=context_id,
        execution_not_after="2026-12-01T01:00:00+08:00",
        reply_deadline_at="2026-12-01T01:05:00+08:00",
        batch_id=batch_id,
        expected_profile_version=5,
        evidence_refs=evidence_ids,
        checkpoint_id="night-checkpoint",
    )


def _signal(value="清淡", stance="support"):
    return PreferenceSignal(key="cooking_preference", value=value, stance=stance)


def _evidence(
    index, kind, *, day=None, signal=True, text=None, value="清淡", stance="support"
):
    occurred_at = datetime.fromisoformat("2026-11-01T20:00:00+08:00") + timedelta(
        days=index if day is None else day
    )
    return NightEvidence(
        evidence_id=f"evidence-{index}",
        kind=kind,
        occurred_at=occurred_at,
        version=1,
        structured_preferences=([_signal(value, stance)] if signal else []),
        feedback_text=text,
    )


def _evidence_at(moment, kind, *, evidence_id="evidence-boundary", value="清淡"):
    return NightEvidence(
        evidence_id=evidence_id,
        kind=kind,
        occurred_at=datetime.fromisoformat(moment),
        version=1,
        structured_preferences=[_signal(value)],
    )


def _batch(
    evidence,
    *,
    invalidated=(),
    context_id="household-context",
    window_start=None,
    window_end=None,
):
    moments = [item.occurred_at for item in evidence]
    return NightEvidenceBatch(
        batch_id="night-batch",
        context_id=context_id,
        expected_profile_version=5,
        window_start=window_start or min(moments),
        window_end=window_end or max(moments) + timedelta(seconds=1),
        evidence=evidence,
        invalidated_preferences=list(invalidated),
    )


def test_four_evidence_kinds_are_distinguished_and_aggregated():
    evidence = [
        _evidence(0, "recipe_accepted"),
        _evidence(1, "recipe_prepared"),
        _evidence(2, "recipe_eaten"),
        _evidence(3, "evaluation"),
    ]
    result = aggregate_preferences(
        _batch(evidence),
        config=PreferenceConfig(minimum_score=Decimal("0.10")),
    )

    assert result.effective_days == 3
    assert result.weak_evidence_count == 1
    assert result.strong_evidence_count == 3
    assert result.candidates[0].support_evidence_ids == [
        item.evidence_id for item in evidence
    ]


def test_multiple_records_on_same_household_day_count_once():
    evidence = [
        _evidence(0, "recipe_prepared", day=0),
        _evidence(1, "recipe_eaten", day=0),
        _evidence(2, "evaluation", day=0),
    ]

    assert aggregate_preferences(_batch(evidence)).effective_days == 1


def test_maturity_weight_changes_at_seven_days_and_volume_changes_score():
    six = [_evidence(index, "recipe_prepared") for index in range(6)]
    seven = [_evidence(index, "recipe_prepared") for index in range(7)]
    eight = [_evidence(index, "recipe_prepared") for index in range(8)]

    immature = aggregate_preferences(_batch(six))
    mature = aggregate_preferences(_batch(seven))
    more_evidence = aggregate_preferences(_batch(eight))

    assert immature.maturity_factor == Decimal("0.20")
    assert mature.maturity_factor == Decimal(1)
    assert immature.candidates[0].score == Decimal("1.2000")
    assert mature.candidates[0].score == Decimal("7.00")
    assert more_evidence.candidates[0].score > mature.candidates[0].score


def test_insufficient_evidence_returns_no_change():
    evidence = [_evidence(0, "recipe_accepted")]
    request = _request([evidence[0].evidence_id])
    handler = build_night_handler(lambda _: _batch(evidence))

    assert handler(request).inference is None


def test_corrected_or_withdrawn_inference_cannot_revive():
    evidence = [_evidence(index, "recipe_prepared") for index in range(7)]
    invalidated = InvalidatedPreference(
        inference_id="old-inference",
        key="cooking_preference",
        value="清淡",
        state="corrected",
    )

    result = aggregate_preferences(_batch(evidence, invalidated=[invalidated]))

    assert result.candidates == []


def test_same_batch_replay_is_stable():
    evidence = [_evidence(index, "recipe_prepared") for index in range(7)]
    request = _request([item.evidence_id for item in evidence])
    handler = build_night_handler(lambda _: _batch(evidence))

    first = handler(request).model_dump(mode="json")
    second = handler(request).model_dump(mode="json")

    assert first == second


def test_injected_offline_model_extracts_free_text_without_network():
    evidence = [
        _evidence(index, "evaluation", signal=False, text="晚餐更喜欢清淡蒸菜")
        for index in range(7)
    ]
    request = _request([item.evidence_id for item in evidence])
    calls = []

    def offline_model(texts):
        calls.append(texts)
        return [
            ExtractedPreference(
                evidence_id=item.evidence_id,
                key="meal_time",
                value="晚餐",
            )
            for item in texts
        ]

    result = build_night_handler(
        lambda _: _batch(evidence), model_extractor=offline_model
    )(request)

    assert len(calls) == 1
    assert len(calls[0]) == 7
    assert result.inference.inferred_updates[0].key == "meal_time"
    assert result.inference.inferred_updates[0].value == "晚餐"


# --- 两轮复核提出的验收项 ---------------------------------------------------


def test_night_adapter_is_zero_arg_and_exposes_handler(monkeypatch):
    """P0：AgentArts 用零参 instantiate 装配，必须返回三键映射。"""
    monkeypatch.delenv("AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER", raising=False)
    adapter = night_adapter()

    assert set(adapter) == {"handler", "commit", "reconcile"}
    assert callable(adapter["handler"])
    assert adapter["commit"] is None
    assert adapter["reconcile"] is None
    result = adapter["handler"](_request(["evidence-1"]))
    assert result.error.code == "CONTRACT_NOT_ENABLED"


def test_evidence_outside_batch_window_is_rejected():
    evidence = [_evidence(0, "recipe_prepared")]

    with pytest.raises(ValueError, match="证据发生时间必须落在批次窗口内"):
        _batch(
            evidence,
            window_start=datetime.fromisoformat("2026-11-02T00:00:00+08:00"),
            window_end=datetime.fromisoformat("2026-11-03T00:00:00+08:00"),
        )


def test_batch_window_start_must_be_before_end():
    evidence = [_evidence(0, "recipe_prepared")]
    moment = evidence[0].occurred_at

    for window_start, window_end in (
        (moment, moment),
        (moment + timedelta(seconds=1), moment),
    ):
        with pytest.raises(ValueError, match="批次窗口起始时间必须早于结束时间"):
            _batch(
                evidence,
                window_start=window_start,
                window_end=window_end,
            )


def test_batch_window_cannot_exceed_thirty_one_days():
    evidence = [_evidence(0, "recipe_prepared")]
    window_start = evidence[0].occurred_at

    with pytest.raises(ValueError, match="批次窗口跨度不得超过 31 天"):
        _batch(
            evidence,
            window_start=window_start,
            window_end=window_start + timedelta(days=31, seconds=1),
        )


def test_valid_window_includes_boundaries_and_counts_effective_days_inside_it():
    window_start = datetime.fromisoformat("2026-11-01T00:00:00+08:00")
    window_end = datetime.fromisoformat("2026-11-02T23:59:59+08:00")
    evidence = [
        _evidence_at(
            window_start.isoformat(),
            "recipe_prepared",
            evidence_id="evidence-start",
        ),
        _evidence_at(
            window_end.isoformat(),
            "evaluation",
            evidence_id="evidence-end",
        ),
        _evidence_at(
            "2026-11-02T12:00:00+08:00",
            "recipe_accepted",
            evidence_id="evidence-weak",
        ),
    ]

    batch = _batch(
        evidence,
        window_start=window_start,
        window_end=window_end,
    )

    assert aggregate_preferences(batch).effective_days == 2


def test_night_adapter_loads_evidence_provider_from_environment(monkeypatch):
    evidence = [_evidence(index, "recipe_prepared") for index in range(7)]
    request = _request([item.evidence_id for item in evidence])
    calls = []
    module = ModuleType("fake_night_evidence_provider")

    def provide(received):
        calls.append(received)
        return _batch(evidence)

    module.provide = provide
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv(
        "AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER",
        f"{module.__name__}:provide",
    )

    result = night_adapter()["handler"](request)

    assert calls == [request]
    assert result.inference is not None


def test_night_adapter_rejects_invalid_provider_configuration(monkeypatch):
    monkeypatch.setenv(
        "AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER",
        "missing_night_evidence_provider:provide",
    )
    with pytest.raises(AgentFailure) as missing:
        night_adapter()
    assert missing.value.detail.code == "NIGHT_PROVIDER_CONFIG_INVALID"

    module = ModuleType("non_callable_night_evidence_provider")
    module.provide = object()
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv(
        "AGENTFRIDGE_NIGHT_EVIDENCE_PROVIDER",
        f"{module.__name__}:provide",
    )
    with pytest.raises(AgentFailure) as non_callable:
        night_adapter()
    assert non_callable.value.detail.code == "NIGHT_PROVIDER_CONFIG_INVALID"


def test_single_supporting_evidence_in_mature_batch_is_not_enough():
    """候选级下限：成熟批次里只有 1 条支持的候选不得产出（P1）。"""
    mature = [_evidence(index, "recipe_prepared") for index in range(7)]
    lonely = _evidence(8, "recipe_prepared", value="重油")

    result = aggregate_preferences(_batch([*mature, lonely]))
    values = {candidate.value for candidate in result.candidates}

    assert result.maturity_factor == Decimal(1)
    assert "清淡" in values
    assert "重油" not in values


def test_accepted_only_never_produces_candidate():
    """弱证据单独出现时不能产出候选（锚定"仅接受菜谱是弱证据"）。"""
    evidence = [_evidence(index, "recipe_accepted") for index in range(7)]

    assert aggregate_preferences(_batch(evidence)).candidates == []


@pytest.mark.parametrize("unrelated_strong", [False, True])
def test_weak_volume_cannot_create_candidate(unrelated_strong):
    evidence = [
        _evidence(index, "recipe_accepted", day=index % 7) for index in range(90)
    ]
    if unrelated_strong:
        evidence.extend(
            _evidence(100 + n, "recipe_prepared", day=n, value="微辣") for n in range(7)
        )
    result = aggregate_preferences(_batch(evidence))
    assert "清淡" not in [item.value for item in result.candidates]


def test_future_evidence_is_rejected_before_model():
    evidence = [_evidence(0, "recipe_prepared", text="喜欢清淡")]
    now = evidence[0].occurred_at - timedelta(seconds=1)
    result = build_night_handler(
        lambda _: _batch(evidence),
        clock=lambda: now,
        model_extractor=lambda _: pytest.fail("未来证据不应送模型"),
    )(_request([evidence[0].evidence_id]))
    assert result.error.code == "NIGHT_EVIDENCE_FUTURE"


def test_opposing_evidence_is_not_reported_as_support():
    """反对证据必须与支持证据分开，不得混入 evidence_ids（P1）。"""
    support = [_evidence(index, "recipe_prepared") for index in range(7)]
    oppose = [
        _evidence(100 + index, "recipe_prepared", day=index, stance="oppose")
        for index in range(2)
    ]
    batch = _batch([*support, *oppose])
    candidate = aggregate_preferences(batch).candidates[0]

    assert candidate.support_count == 7
    assert candidate.oppose_count == 2
    assert set(candidate.oppose_evidence_ids).isdisjoint(candidate.support_evidence_ids)

    request = _request([item.evidence_id for item in batch.evidence])
    inference = build_night_handler(lambda _: batch)(request).inference
    assert set(inference.evidence_ids) == set(candidate.support_evidence_ids)


def test_household_day_boundary_follows_configured_offset():
    """家庭自然日必须真的按配置偏移换算（P1：此前改偏移不影响结果）。"""
    early = _evidence_at(
        "2026-11-01T00:30:00+08:00", "recipe_prepared", evidence_id="e-a"
    )
    late = _evidence_at(
        "2026-11-01T23:30:00+08:00", "recipe_prepared", evidence_id="e-b"
    )
    batch = _batch([early, late])

    assert aggregate_preferences(batch).effective_days == 1
    shifted = aggregate_preferences(
        batch, config=PreferenceConfig(timezone_offset_minutes=0)
    )
    assert shifted.effective_days == 2


def test_seven_records_on_one_day_stay_immature():
    """成熟度按自然日而非条数（P1：此前 7 条同日会被判成熟）。"""
    evidence = [_evidence(index, "recipe_prepared", day=0) for index in range(7)]

    result = aggregate_preferences(_batch(evidence))

    assert result.effective_days == 1
    assert result.maturity_factor == Decimal("0.20")


def test_float_config_is_normalized_to_decimal():
    """float 配置必须归一为 Decimal，否则 Decimal+float 会抛 TypeError（P1）。"""
    config = PreferenceConfig(accepted_weight=0.25, minimum_score=1.0)
    evidence = [_evidence(index, "recipe_prepared") for index in range(7)]

    assert isinstance(config.accepted_weight, Decimal)
    assert aggregate_preferences(_batch(evidence), config=config).candidates


def test_one_failed_request_does_not_block_following(tmp_path):
    """单家庭失败不得中断整轮夜间调度（P1）。"""

    class _Tools:
        enabled = frozenset({"night"})

    class _Runtime:
        tools = _Tools()

        def night(self, request):
            raise RuntimeError("provider down")

    first = _request(["evidence-1"], batch_id="batch-1")
    second = _request(["evidence-2"], batch_id="batch-2")
    runner = NightBatchRunner(_Runtime(), tmp_path)

    results = runner.run_once([first, second])

    assert [item.get("batch_id") for item in results] == ["batch-1", "batch-2"]
    assert all(item.get("response", {}).get("state") == "failed" for item in results)
