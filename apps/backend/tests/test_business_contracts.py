"""Shared A/B/C packets and deterministic guards; no Agent/cloud execution."""

import asyncio
import json
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from fridge_bridge.business import (
    BUSINESS_INPUTS,
    BUSINESS_OUTPUTS,
    WIRE_INPUTS,
    Confirmation,
    ConfirmationResult,
    HealthChanges,
    Nutrients,
    NutritionResult,
    ProfileCommit,
    Proposal,
    ProposalAuthority,
    ProposalBinding,
    ProposalCreate,
    ReviewRecord,
    ServiceExecutionContext,
    ToolCheckpoint,
    Versions,
    VitaminTarget,
    migrate_proposal_ref,
    nutrients_to_web,
    prepare_tool_call,
    proposal_hash,
    validate_business_result,
    validate_confirmation,
    validate_confirmation_result,
    validate_profile_commit,
    validate_result_binding,
    validate_review,
)
from fridge_bridge.contracts import WRITE_TOOLS, digest
from fridge_bridge.lifecycle import (
    Candidate,
    IntakeConfirmation,
    LabelEvidence,
    kj_to_kcal,
    transition_candidate,
)
from fridge_bridge.runtime import (
    ChatAccepted,
    ChatRequest,
    CloudImageGrant,
    NightRequest,
    PlannerRequest,
    ReviewerRequest,
    RuntimeResponse,
    correlate_runtime,
    validate_image_grant,
)
from PIL import Image
from pydantic import ValidationError

from app.core.errors import AppError
from app.devices.contracts import EdgeEventMetadata, FoodEvent, ReshootMetadata
from app.devices.ports import FrameUpload, validate_frame_uploads
from app.integration.ports import DisabledCloudRuntime, DisabledConfirmation
from app.vision.contracts import (
    VisionObservation,
    VisionRequest,
    validate_observation_write,
)
from scripts.export_business_contracts import contract_document

FIXTURES = (
    Path(__file__).resolve().parents[3] / "packages/bridge-contracts/fixtures/business_v0.2.json"
)
PACKETS = json.loads(FIXTURES.read_text(encoding="utf-8"))
NOW = datetime.fromisoformat("2026-10-29T12:00:00+08:00")


@pytest.mark.parametrize("case", PACKETS["negative_tool_inputs"], ids=lambda case: case["reason"])
def test_shared_negative_tool_packets(case):
    with pytest.raises(ValidationError):
        BUSINESS_INPUTS[case["tool"]].model_validate(case["business"])


@pytest.mark.parametrize("case", PACKETS["negative_chat_inputs"])
def test_shared_negative_frontend_packets(case):
    with pytest.raises(ValidationError):
        ChatRequest.model_validate(case)


def proposal():
    return Proposal.model_validate(deepcopy(PACKETS["tool_outputs"]["fridge_proposal_get"]))


def context(role="reviewer"):
    return ServiceExecutionContext(
        grant_id="grant_1",
        context_id="context_1",
        household_id="home_1",
        role=role,
        invocation_id="review_1",
        request_id="request_1",
        task_id="task_1",
        result_refs=["proposal_1"],
        batch_id="batch_1",
    )


def authority():
    return ProposalAuthority(
        result_ref="proposal_1",
        context_id="context_1",
        household_id="home_1",
        planner_invocation_id="planner_1",
    )


@pytest.mark.parametrize("tool", BUSINESS_INPUTS)
def test_shared_seven_tool_packets_validate_in_both_directions(tool):
    call = prepare_tool_call(
        tool,
        PACKETS["tool_inputs"][tool],
        execution_id="exec_1",
        operation_id="op_1" if tool in WRITE_TOOLS else None,
    )
    envelope = {
        "ok": True,
        "request_id": "request_1",
        "data": PACKETS["tool_outputs"][tool],
        "error": None,
    }
    result = validate_business_result(tool, envelope, request_id="request_1")
    validate_result_binding(tool, call, result)
    checkpoint = ToolCheckpoint(
        tool=tool, call=call, call_hash=digest(call.model_dump(mode="json"))
    )
    assert ToolCheckpoint.model_validate_json(checkpoint.model_dump_json()) == checkpoint
    assert WIRE_INPUTS[tool].model_json_schema()["additionalProperties"] is False


@pytest.mark.parametrize("tool", BUSINESS_INPUTS)
def test_transport_authority_is_never_model_business_input(tool):
    with pytest.raises(ValidationError):
        BUSINESS_INPUTS[tool].model_validate(
            {**PACKETS["tool_inputs"][tool], "household_id": "evil"}
        )


@pytest.mark.parametrize("tool", BUSINESS_INPUTS)
def test_output_cannot_be_an_untyped_success(tool):
    with pytest.raises(ValidationError):
        validate_business_result(
            tool,
            {"ok": True, "request_id": "request_1", "data": {}, "error": None},
            request_id="request_1",
        )


@pytest.mark.parametrize("tool", BUSINESS_INPUTS)
def test_operation_id_is_required_only_for_writes(tool):
    with pytest.raises(ValidationError):
        prepare_tool_call(
            tool,
            PACKETS["tool_inputs"][tool],
            execution_id="exec_1",
            operation_id=None if tool in WRITE_TOOLS else "op_1",
        )


def test_reference_migration_is_explicit_and_rejects_ambiguity():
    assert migrate_proposal_ref({"proposal_ref": "p_1"}) == {"result_ref": "p_1"}
    with pytest.raises(ValueError):
        migrate_proposal_ref({"proposal_ref": "p_1", "result_ref": "p_2"})
    with pytest.raises(ValidationError):
        ProposalBinding.model_validate(
            {**PACKETS["tool_inputs"]["fridge_proposal_validate"], "proposal_ref": "p_1"}
        )


@pytest.mark.parametrize("case", ["kind", "profile", "inventory", "source", "option", "hash"])
def test_incomplete_or_modified_proposal_is_rejected(case):
    value = deepcopy(PACKETS["tool_outputs"]["fridge_proposal_get"])
    if case == "kind":
        value["kind"] = "health"
    elif case in {"profile", "inventory"}:
        value["expected_versions"].pop(case + "_version")
    elif case == "source":
        value["payload"]["options"][0]["source_refs"] = ["absent"]
    elif case == "option":
        value["payload"]["recommended_option_id"] = "absent"
    else:
        value["payload"]["options"][0]["title"] = "different"
    with pytest.raises(ValidationError):
        Proposal.model_validate(value)


def test_health_partial_update_survives_json_without_clearing_other_fields():
    original = ProposalCreate.model_validate(PACKETS["health_proposal"])
    restored = ProposalCreate.model_validate_json(original.model_dump_json())
    assert restored.payload.changes.model_fields_set == {"protein_g_target"}
    assert proposal_hash(original) == proposal_hash(restored)
    with pytest.raises(ValidationError):
        HealthChanges(protein_g_target=None)


@pytest.mark.parametrize("case", ["scope", "household", "same_invocation", "role", "hash"])
def test_review_binds_independent_identity_scope_and_content(case):
    ctx, owner = context(), authority()
    review = ReviewRecord.model_validate(PACKETS["tool_inputs"]["fridge_review_record"])
    validate_review(ctx, owner, proposal(), review)
    if case == "scope":
        owner.context_id = "other"
    elif case == "household":
        owner.household_id = "other"
    elif case == "same_invocation":
        ctx.invocation_id = owner.planner_invocation_id
    elif case == "role":
        ctx.role = "planner"
    else:
        review.payload_hash = "f" * 64
    with pytest.raises(ValueError):
        validate_review(ctx, owner, proposal(), review)


@pytest.mark.parametrize("case", ["option", "version", "inventory", "profile", "expired", "review"])
def test_confirmation_rejects_stale_or_unreviewed_meals(case):
    p = proposal()
    cmd = Confirmation(
        result_ref=p.result_ref,
        expected_proposal_version=p.proposal_version,
        payload_hash=p.payload_hash,
        expected_inventory_version=4,
        expected_profile_version=2,
        selected_option_id="option_1",
    )
    versions = Versions.model_validate(PACKETS["versions"])
    validate_confirmation(p, cmd, versions=versions, now=NOW)
    if case == "option":
        cmd.selected_option_id = None
    elif case == "version":
        cmd.expected_proposal_version += 1
    elif case == "inventory":
        versions.inventory_version += 1
    elif case == "profile":
        versions.profile_version += 1
    elif case == "expired":
        p.expires_at = NOW
    else:
        p.review_status = "blocked"
    with pytest.raises(ValueError):
        validate_confirmation(p, cmd, versions=versions, now=NOW)


def test_night_commit_cannot_change_explicit_health_or_cross_batch():
    create = ProposalCreate.model_validate(PACKETS["night_proposal"])
    p = Proposal(
        **create.model_dump(),
        result_ref="proposal_1",
        proposal_version=1,
        payload_hash=proposal_hash(create),
        state="reviewed",
        hard_ok=True,
        review_status="not_required",
        expires_at=NOW + timedelta(minutes=5),
    )
    cmd = ProfileCommit(
        batch_id="batch_1",
        result_ref="proposal_1",
        expected_proposal_version=1,
        payload_hash=p.payload_hash,
        expected_profile_version=2,
    )
    validate_profile_commit(
        context("night"), p, cmd, authority=authority(), profile_version=2, now=NOW
    )
    cmd.batch_id = "other"
    with pytest.raises(ValueError):
        validate_profile_commit(
            context("night"), p, cmd, authority=authority(), profile_version=2, now=NOW
        )
    invalid = deepcopy(PACKETS["night_proposal"])
    invalid["payload"]["inferred_updates"][0]["key"] = "protein_g_target"
    with pytest.raises(ValidationError):
        ProposalCreate.model_validate(invalid)


def test_candidate_three_hour_expiry_and_trash_retention_restore_only_relation():
    candidate = Candidate(
        candidate_id="c_1",
        lot_id="lot_1",
        source_event_id="event_1",
        taken_at=NOW,
        active_until=NOW + timedelta(hours=3),
        state="active",
        version=1,
        trashed_at=None,
        purge_at=None,
        restored_at=None,
    )
    with pytest.raises(ValueError):
        transition_candidate(candidate, "trash", expected_version=1, now=NOW)
    trashed = transition_candidate(
        candidate, "trash", expected_version=1, now=candidate.active_until
    )
    with pytest.raises(ValueError):
        transition_candidate(trashed, "restore", expected_version=1, now=trashed.trashed_at)
    restored = transition_candidate(trashed, "restore", expected_version=2, now=trashed.trashed_at)
    assert restored.state == "restored" and restored.lot_id == candidate.lot_id
    with pytest.raises(ValueError):
        transition_candidate(restored, "trash", expected_version=3, now=restored.purge_at)
    with pytest.raises(ValueError):
        transition_candidate(trashed, "restore", expected_version=2, now=trashed.purge_at)
    assert (
        transition_candidate(trashed, "purge", expected_version=2, now=trashed.purge_at).state
        == "purged"
    )


def runtime_identity():
    return dict(
        request_id="request_1",
        task_id="task_1",
        invocation_id="planner_1",
        context_id="context_1",
        execution_not_after=NOW + timedelta(seconds=20),
        reply_deadline_at=NOW + timedelta(seconds=25),
    )


def test_frontend_cloud_and_night_mappings_are_distinct():
    chat = ChatRequest.model_validate(PACKETS["chat"])
    request = PlannerRequest(
        **runtime_identity(),
        agent=chat.agent,
        route_id="0123abcd",
        thread_id="thread_1",
        checkpoint_id="checkpoint_1",
        query=chat.query,
    )
    response = RuntimeResponse(
        request_id="request_1",
        task_id="task_1",
        invocation_id="planner_1",
        state="needs_input",
        reply="请补充目标",
        result_ref=None,
        review_status="need_input",
        missing_fields=["target"],
        error=None,
    )
    correlate_runtime(request, response)
    response.invocation_id = "other"
    with pytest.raises(ValueError):
        correlate_runtime(request, response)
    with pytest.raises(ValidationError):
        ReviewerRequest(
            **runtime_identity(),
            result_ref="proposal_1",
            expected_proposal_version=1,
            payload_hash="0" * 64,
            planner_invocation_id="planner_1",
            checkpoint_id="c_1",
        )
    with pytest.raises(ValidationError):
        NightRequest(
            **request.model_dump(),
            batch_id="batch_1",
            expected_profile_version=2,
            evidence_refs=["chat_1"],
        )
    with pytest.raises(ValidationError):
        ChatRequest(agent="health", route_id="0123abcd", query="question")


def test_legacy_health_namespace_is_not_a_new_chat_or_runtime_entry():
    with pytest.raises(ValidationError, match="agent"):
        ChatRequest.model_validate({**PACKETS["chat"], "agent": "health"})
    with pytest.raises(ValidationError, match="agent"):
        ChatAccepted(
            agent="health",
            request_id="req_1",
            route_id="0123abcd",
            task_id="task_1",
            thread_id="thread_1",
            state="queued",
        )
    with pytest.raises(ValidationError, match="agent"):
        PlannerRequest(
            **runtime_identity(),
            agent="health",
            route_id="0123abcd",
            thread_id="thread_1",
            checkpoint_id="checkpoint_1",
            query="请调整健康目标",
        )


def test_cloud_media_grants_are_bounded_and_authority_owned():
    grant = CloudImageGrant(
        frame_id="f_1",
        media_ref="m_1",
        sha256="0" * 64,
        read_url="https://media.example.test/object?fixture=not-a-secret",
        expires_at=NOW + timedelta(minutes=1),
        audience="runtime_1",
    )
    validate_image_grant(
        grant,
        allowed_hosts={"media.example.test"},
        audience="runtime_1",
        now=NOW,
        required_until=NOW + timedelta(seconds=30),
    )
    for hosts, audience, deadline in [
        ({"other"}, "runtime_1", NOW + timedelta(seconds=30)),
        ({"media.example.test"}, "other", NOW + timedelta(seconds=30)),
        ({"media.example.test"}, "runtime_1", NOW + timedelta(minutes=2)),
    ]:
        with pytest.raises(ValueError):
            validate_image_grant(
                grant, allowed_hosts=hosts, audience=audience, now=NOW, required_until=deadline
            )


def test_frame_bytes_match_metadata_and_unknown_motion_is_retained():
    buffer = BytesIO()
    Image.new("RGB", (2, 2)).save(buffer, format="PNG")
    content = buffer.getvalue()
    frame = dict(
        frame_id="frame_1",
        captured_at=NOW,
        width=2,
        height=2,
        media_type="image/png",
        byte_size=len(content),
        sha256=sha256(content).hexdigest(),
        detections=[],
    )
    event = EdgeEventMetadata(
        event_id="evt_1",
        occurred_at=NOW,
        direction="ambiguous",
        direction_state="ambiguous",
        evidence={"motion_observed": True},
        frames=[frame],
    )
    upload = FrameUpload("frame_1", content, "image/png")
    validate_frame_uploads(event.frames, [upload])
    for files in [
        [],
        [upload, upload],
        [FrameUpload("other", content, "image/png")],
        [FrameUpload("frame_1", content + b"x", "image/png")],
        [FrameUpload("frame_1", content, "image/jpeg")],
    ]:
        with pytest.raises(ValueError):
            validate_frame_uploads(event.frames, files)
    event.frames[0].width = 3
    with pytest.raises(ValueError):
        validate_frame_uploads(event.frames, [upload])


def test_reshoot_and_late_inference_cannot_replace_manual_resolution():
    current = FoodEvent(
        event_id="evt_1",
        event_version=2,
        state="recognizing",
        direction="in",
        questions=[],
        items=[],
        inference_run_id="infer_1",
        resolution_source=None,
        images=[{"frame_id": "f_1", "media_ref": "m_1", "sha256": "0" * 64}],
    )
    request = VisionRequest(
        request_id="request_1",
        task_id="task_1",
        event_id="evt_1",
        observed_event_version=2,
        inference_run_id="infer_1",
        images=[{"frame_id": "f_1", "media_ref": "m_1", "sha256": "0" * 64}],
    )
    observation = VisionObservation(
        event_id="evt_1",
        observed_event_version=2,
        inference_run_id="infer_1",
        state="needs_input",
        items=[],
        missing_fields=["name"],
        provider_ref="fixture",
        provider_version="1",
        completed_at=NOW,
    )
    validate_observation_write(current, request, observation)
    assert current.images[0].media_ref == request.images[0].media_ref
    current.state = "failed"
    with pytest.raises(ValueError, match="EVENT_PROCESSING_FAILED"):
        validate_observation_write(current, request, observation)
    from fridge_bridge.edge import validate_event_write

    validate_event_write(current, expected_version=2, allow_failed=True)
    current.state, current.resolution_source = "resolved", "manual"
    with pytest.raises(ValueError):
        validate_observation_write(current, request, observation)
    current.state = "recognizing"
    current.event_version = 3
    with pytest.raises(ValueError):
        validate_observation_write(current, request, observation)
    assert ReshootMetadata.model_fields["event_id"].is_required()


def test_label_is_evidence_not_verified_nutrition_and_outtake_not_intake():
    assert kj_to_kcal("418.4") == "100.0000"
    with pytest.raises(ValidationError):
        LabelEvidence(
            evidence_ref="e_1",
            event_id="evt_1",
            frame_id="f_1",
            media_ref="m_1",
            sha256="0" * 64,
            observed_at=NOW,
            state="verified",
        )
    with pytest.raises(ValidationError):
        IntakeConfirmation(
            source_event_id="evt_1",
            lot_id="lot_1",
            candidate_id=None,
            expected_version=1,
            quantity="100",
            unit="g",
            eaten_at=NOW,
            confirmed_by_user=False,
        )
    with pytest.raises(ValidationError):
        VitaminTarget(vitamin_id="unknown", value="1", unit="g", source_ref="s_1")


def test_reserved_ports_do_not_advertise_fake_acceptance_or_enabled_routes(unit_client):
    with pytest.raises(AppError, match="接口契约"):
        asyncio.run(DisabledCloudRuntime().plan(None))
    with pytest.raises(AppError):
        DisabledConfirmation().confirm(
            user_id="u_1", household_id="h_1", command=None, idempotency_key="action_1"
        )
    document = contract_document()
    paths = unit_client.get("/openapi.json").json()["paths"]
    assert all(binding["path"] not in paths for binding in document["reserved_http_bindings"])
    assert set(document["tools"]) == set(BUSINESS_OUTPUTS)


def test_confirmation_result_binds_selected_option_and_recipe_history():
    p = proposal()
    command = Confirmation(
        result_ref=p.result_ref,
        expected_proposal_version=1,
        payload_hash=p.payload_hash,
        expected_profile_version=2,
        expected_inventory_version=4,
        selected_option_id="option_1",
    )
    result = ConfirmationResult(
        result_ref=p.result_ref,
        selected_option_id="option_1",
        recipe_history_id="recipe_1",
        profile_version=2,
        inventory_version=4,
    )
    validate_confirmation_result(command, result)
    for changed in [
        result.model_copy(update={"selected_option_id": "other"}),
        result.model_copy(update={"recipe_history_id": None}),
        result.model_copy(update={"result_ref": "other"}),
    ]:
        with pytest.raises(ValueError):
            validate_confirmation_result(command, changed)


def test_nutrient_compatibility_keeps_zero_unknown_and_quantity_strings():
    value = nutrients_to_web(Nutrients(energy_kcal="0", protein_g="2.5000"))
    assert value == {"energy": "0", "protein": "2.5000", "fat": None, "carbs": None, "sodium": None}
    with pytest.raises(ValidationError):
        kj_to_kcal(float("nan"))


def test_boolean_one_is_not_explicit_user_confirmation():
    with pytest.raises(ValidationError):
        IntakeConfirmation(
            source_event_id="evt_1",
            lot_id="lot_1",
            candidate_id=None,
            expected_version=1,
            quantity="100",
            unit="g",
            eaten_at=NOW,
            confirmed_by_user=1,
        )


def test_shared_result_binding_rejects_wrong_reference_and_version():
    tool = "fridge_proposal_validate"
    call = prepare_tool_call(tool, PACKETS["tool_inputs"][tool], execution_id="exec_1")
    for patch in [{"result_ref": "other"}, {"proposal_version": 2}, {"payload_hash": "f" * 64}]:
        result = validate_business_result(
            tool,
            {
                "ok": True,
                "request_id": "request_1",
                "error": None,
                "data": {**PACKETS["tool_outputs"][tool], **patch},
            },
            request_id="request_1",
        )
        with pytest.raises(ValueError):
            validate_result_binding(tool, call, result)


def test_vitamin_estimates_keep_unit_source_and_unknown_separate_from_targets():
    data = deepcopy(PACKETS["tool_outputs"]["fridge_nutrition_estimate"])
    data["sources"] = [
        {
            "source_ref": "source_1",
            "kind": "database",
            "title": "fixture only",
            "observed_at": NOW,
            "version": "1",
            "evidence_refs": [],
        }
    ]
    data["vitamins"] = [
        {"vitamin_id": "C", "value": "0", "unit": "mg", "source_ref": "source_1"},
        {"vitamin_id": "D", "value": None, "unit": "ug", "source_ref": None},
    ]
    result = NutritionResult.model_validate(data)
    assert result.vitamins[0].value == "0" and result.vitamins[1].value is None
    for changed in [
        {**data, "sources": []},
        {**data, "missing_fields": []},
        {**data, "vitamins": data["vitamins"] * 2},
        {**data, "vitamins": [{**data["vitamins"][0], "unit": "g"}]},
    ]:
        with pytest.raises(ValidationError):
            NutritionResult.model_validate(changed)


def test_checkpoint_keeps_same_hash_when_optional_defaults_were_omitted():
    business = deepcopy(PACKETS["tool_inputs"]["fridge_proposal_create"])
    business["payload"].pop("recommended_option_id")
    business["payload"].pop("missing_fields")
    business["payload"]["options"][0].pop("additional_ingredients")
    call = prepare_tool_call(
        "fridge_proposal_create", business, execution_id="exec_1", operation_id="op_1"
    )
    checkpoint = ToolCheckpoint(
        tool="fridge_proposal_create", call=call, call_hash=digest(call.model_dump(mode="json"))
    )
    restored = ToolCheckpoint.model_validate_json(checkpoint.model_dump_json())
    assert restored == checkpoint


def test_context_result_must_match_the_authenticated_snapshot():
    call = prepare_tool_call("fridge_context", {}, execution_id="exec_1")
    result = validate_business_result(
        "fridge_context",
        {
            "ok": True,
            "request_id": "request_1",
            "error": None,
            "data": PACKETS["tool_outputs"]["fridge_context"],
        },
        request_id="request_1",
    )
    with pytest.raises(ValueError):
        validate_result_binding("fridge_context", call, result, context_id="other")
