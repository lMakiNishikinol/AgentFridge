import pytest
from fridge_bridge.vision import VisionRequest

from fridge_agents.errors import AgentFailure
from fridge_agents.orchestration.graph import build_device_graph
from fridge_agents.vision.handoff import ObservationBinding, TrustedDecision, observation_sha256, prepare_analysis_handoff
from fridge_agents.vision.schemas import VisionResult
from test_orchestration import assemble_tools, device_input


def trusted(kind, indices=(), *, stale=False):
    def resolve(value, result):
        req = value.request
        binding = ObservationBinding(
            event_id=req.event_id, observed_event_version=req.observed_event_version,
            inference_run_id=req.inference_run_id, observation_ref="fixture-observation",
            observation_version=2, observation_sha256=observation_sha256(result),
        )
        confirmed = binding.model_copy(update={"observation_version": 1}) if stale else binding
        return binding, TrustedDecision(binding=confirmed, kind=kind, food_indices=indices)

    return resolve


@pytest.mark.parametrize(("scenario", "expected"), [
    ("empty", "insufficient_evidence"), ("non_food", "explicit_non_food"),
    ("uncertain", "uncertain"), ("failure", "failed"),
])
def test_device_handoff_states(assemble_tools, device_input, monkeypatch, scenario, expected):
    assemble, provider = assemble_tools
    provider.foods = []
    resolver = trusted("non_food") if scenario == "non_food" else None
    if scenario == "uncertain":
        provider.foods = [{**provider.food, "food_name": "不确定", "category": "不确定",
                           "count": None, "status": "uncertain"}]
    if scenario == "failure":
        def timeout(_image, _prompt):
            raise AgentFailure("MODEL_TIMEOUT", "固定故障")

        monkeypatch.setattr(provider, "describe", timeout)
    state = build_device_graph(assemble(), resolve_trusted_decision=resolver).compile().invoke(device_input)
    assert state["vision_handoff_state"] == expected
    assert state["confirmed_analysis_inputs"] == ()
    assert state["analysis_result"] is None
    if scenario == "non_food":
        assert state["outcome"].state == "succeeded"
    if scenario == "failure":
        assert state["outcome"].error.code == "MODEL_TIMEOUT"


@pytest.mark.parametrize(("indices", "stale", "expected"), [
    (None, False, "waiting_food_list_confirmation"),
    ((1, 0), False, "ready"),
    ((0, 2), False, "failed"),
    ((0, 0), False, "failed"),
    ((0, 1), True, "failed"),
])
def test_multiple_food_confirmation(assemble_tools, device_input, indices, stale, expected):
    assemble, provider = assemble_tools
    provider.foods = [provider.food, {**provider.food, "food_name": "苹果", "category": "水果"}]
    resolver = trusted("confirmed_food_list", indices, stale=stale) if indices is not None else None
    state = build_device_graph(assemble(), resolve_trusted_decision=resolver).compile().invoke(device_input)
    assert state["vision_handoff_state"] == expected
    assert state["analysis_result"] is None
    inputs = state["confirmed_analysis_inputs"]
    assert [item.food_name for item in inputs] == (["茄子", "苹果"] if expected == "ready" else [])
    assert len({item.request_id for item in inputs}) == len(inputs)
    assert all(item.weight_g is None and item.leftover_history is None for item in inputs)


@pytest.mark.parametrize(("field", "value"), [
    ("event_id", "another-event"), ("inference_run_id", "another-run"),
    ("observation_ref", "another-observation"), ("observation_sha256", "0" * 64),
])
def test_confirmation_cannot_bind_a_different_observation(assemble_tools, device_input, field, value):
    assemble, provider = assemble_tools
    provider.foods = [provider.food, {**provider.food, "food_name": "苹果", "category": "水果"}]

    def resolve(request, result):
        binding, decision = trusted("confirmed_food_list", (0, 1))(request, result)
        altered = binding.model_copy(update={field: value})
        return (altered if field != "observation_ref" else binding,
                decision.model_copy(update={"binding": altered}))

    state = build_device_graph(assemble(), resolve_trusted_decision=resolve).compile().invoke(device_input)
    assert state["outcome"].error.code == "INVALID_VISION_RESULT"
    assert state["confirmed_analysis_inputs"] == () and state["analysis_result"] is None


def test_non_food_confirmation_cannot_override_observed_food(assemble_tools, device_input):
    assemble, _ = assemble_tools
    state = build_device_graph(assemble(), resolve_trusted_decision=trusted("non_food")).compile().invoke(device_input)
    assert state["outcome"].error.code == "INVALID_VISION_RESULT"
    assert state["vision_result"].response.items[0].name == "茄子"
    assert state["analysis_result"] is None


def test_confirmation_after_observation_roundtrip_without_image(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.foods = [provider.food, {**provider.food, "food_name": "苹果", "category": "水果"}]
    state = build_device_graph(assemble()).compile().invoke(device_input)
    original = state["input"].vision
    saved = state["vision_result"]
    binding, decision = trusted("confirmed_food_list", (0, 1))(original, saved)
    request = VisionRequest.model_validate_json(original.request.model_dump_json())
    result = VisionResult.model_validate_json(saved.model_dump_json())
    next(iter(original.local_images.values())).unlink()

    outcome, inputs = prepare_analysis_handoff(request, result, binding=binding, decision=decision)
    assert outcome == "ready"
    assert [item.food_name for item in inputs] == ["茄子", "苹果"]
    assert provider.calls == 1

    result.foods.reverse()
    result.response.items.reverse()
    with pytest.raises(ValueError, match="固定观察绑定"):
        prepare_analysis_handoff(request, result, binding=binding, decision=decision)


def test_confirming_list_cannot_supply_an_unknown_food_identity(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.foods = [
        provider.food,
        {**provider.food, "food_name": "不确定", "category": "不确定",
         "count": None, "status": "uncertain", "alternatives": ["苹果", "梨"]},
    ]
    graph = build_device_graph(assemble(), resolve_trusted_decision=trusted("confirmed_food_list", (0, 1)))
    result = graph.compile().invoke(device_input)
    assert result["vision_handoff_state"] == "uncertain"
    assert result["vision_result"].foods[1].alternatives == ["苹果", "梨"]
    assert result["confirmed_analysis_inputs"] == ()
    assert result["analysis_result"] is None


def test_same_name_foods_keep_distinct_inputs_and_no_inferred_weight(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.foods = [provider.food, {**provider.food, "count": None}]
    graph = build_device_graph(assemble(), resolve_trusted_decision=trusted("confirmed_food_list", (0, 1)))
    result = graph.compile().invoke(device_input)
    assert result["vision_handoff_state"] == "ready"
    assert [item.quantity for item in result["vision_result"].response.items] == ["1", None]
    first, second = result["confirmed_analysis_inputs"]
    assert first.food_name == second.food_name == "茄子"
    assert (first.request_id, second.request_id) == ("vision-1-food-0", "vision-1-food-1")
    assert first.weight_g is second.weight_g is None


def test_confirmed_saved_observation_can_drive_offline_analysis(assemble_tools, device_input):
    assemble, provider = assemble_tools
    provider.foods = [provider.food, {**provider.food, "food_name": "苹果", "category": "水果"}]
    tools = assemble()
    state = build_device_graph(tools).compile().invoke(device_input)
    assert state["analysis_result"] is None
    assert state["confirmed_analysis_inputs"] == ()

    original = state["input"].vision
    saved = state["vision_result"]
    binding, decision = trusted("confirmed_food_list", (0, 1))(original, saved)
    request = VisionRequest.model_validate_json(original.request.model_dump_json())
    result = VisionResult.model_validate_json(saved.model_dump_json())
    status, requests = prepare_analysis_handoff(request, result, binding=binding, decision=decision)
    assert status == "ready"
    analyzed = [tools.analyze.invoke({"request": item}) for item in requests]
    assert [(item.request_id, item.food_name) for item in analyzed] == [
        ("vision-1-food-0", "茄子"), ("vision-1-food-1", "苹果"),
    ]
    assert all(item.status == "needs_input" for item in analyzed)
    assert all(item.weight_g is None and item.nutrition_for_weight is None for item in analyzed)
    assert provider.calls == 1
