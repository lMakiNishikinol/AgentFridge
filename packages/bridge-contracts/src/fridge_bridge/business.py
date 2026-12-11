"""Business v0.2: data and deterministic guards, with no Agent or transport runtime."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BeforeValidator,
    Field,
    StringConstraints,
    create_model,
    model_serializer,
    model_validator,
)

from fridge_bridge.contracts import (
    DTO,
    ID,
    WRITE_TOOLS,
    BusinessResult,
    Digest,
    RequestID,
    ToolInput,
    ToolName,
    digest,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Amount = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,14}(?:\.[0-9]{1,4})?$")]
Version = Annotated[int, Field(ge=0, strict=True)]
Kind = Literal["meal", "health", "profile_inference"]
ReviewStatus = Literal["not_required", "passed", "blocked", "need_input", "failed"]
VitaminID = Literal["A", "B1", "B2", "B3", "B5", "B6", "B7", "B9", "B12", "C", "D", "E", "K"]


def explicit_true(value):
    if value is not True:
        raise ValueError("An explicit boolean true is required")
    return value


ExplicitTrue = Annotated[Literal[True], BeforeValidator(explicit_true)]


class SourceRef(DTO):
    source_ref: ID
    kind: Literal["user", "label", "database", "knowledge", "conversation", "event"]
    title: Name
    version: Name | None = None
    observed_at: AwareDatetime
    evidence_refs: list[ID] = Field(default_factory=list, max_length=30)


class Versions(DTO):
    inventory_version: Version | None = None
    profile_version: Version | None = None


class Issue(DTO):
    code: ID
    message: Text
    field: Name | None = None
    severity: Literal["hard", "missing", "warning"]


class Ingredient(DTO):
    lot_id: ID | None = None
    name: Name
    quantity: Amount | None = None
    unit: Unit | None = None

    @model_validator(mode="after")
    def measurement(self):
        if self.quantity is not None and (Decimal(self.quantity) <= 0 or self.unit is None):
            raise ValueError("Known ingredient quantity needs a positive amount and a unit")
        return self


class MealOption(DTO):
    option_id: ID
    mode: Literal["reheat", "remix", "new"]
    title: Name
    ingredients: list[Ingredient] = Field(min_length=1, max_length=100)
    steps: list[Text] = Field(min_length=1, max_length=50)
    additional_ingredients: list[Ingredient] = Field(default_factory=list, max_length=50)
    source_refs: list[ID] = Field(default_factory=list, max_length=30)


class MealPayload(DTO):
    options: list[MealOption] = Field(min_length=1, max_length=10)
    recommended_option_id: ID | None = None
    missing_fields: list[Name] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def selection(self):
        ids = [option.option_id for option in self.options]
        if len(ids) != len(set(ids)) or (
            self.recommended_option_id is not None and self.recommended_option_id not in ids
        ):
            raise ValueError("Option IDs must be unique and the recommendation must exist")
        return self


class VitaminMeasurement(DTO):
    vitamin_id: VitaminID
    value: Amount | None
    unit: Literal["mg", "ug"]
    source_ref: ID | None

    @model_validator(mode="after")
    def provenance(self):
        if self.value is not None and self.source_ref is None:
            raise ValueError("Known vitamin measurements require a source")
        return self


class VitaminTarget(VitaminMeasurement):
    value: Amount
    source_ref: ID


class HealthChanges(DTO):
    # Omitted means unchanged; null is not an implicit deletion command.
    energy_kcal_target: Amount | None = None
    protein_g_target: Amount | None = None
    vitamin_targets: list[VitaminTarget] | None = Field(default=None, max_length=13)
    excluded_foods: list[Name] | None = Field(default=None, max_length=100)
    preferences: list[Name] | None = Field(default=None, max_length=100)

    @model_serializer(mode="wrap")
    def partial_fields(self, handler):
        return {key: value for key, value in handler(self).items() if key in self.model_fields_set}

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        schema = handler(core_schema)
        schema["minProperties"] = 1
        for value in schema["properties"].values():
            value.pop("default", None)
            if "anyOf" in value:
                choices = [choice for choice in value.pop("anyOf") if choice.get("type") != "null"]
                value.update(choices[0])
        return schema

    @model_validator(mode="after")
    def explicit_changes(self):
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("Changes need at least one non-null explicit field")
        vitamins = self.vitamin_targets or []
        if len({v.vitamin_id for v in vitamins}) != len(vitamins):
            raise ValueError("Vitamin targets must be unique")
        return self


class HealthPayload(DTO):
    changes: HealthChanges
    source_text: Text
    missing_fields: list[Name] = Field(default_factory=list, max_length=30)
    requires_user_confirmation: ExplicitTrue = True


class InferredUpdate(DTO):
    key: Literal["food_preference", "meal_time", "cooking_preference"]
    value: Text
    evidence_ids: list[ID] = Field(min_length=1, max_length=30)


class InferencePayload(DTO):
    summary: Text
    evidence_ids: list[ID] = Field(min_length=1, max_length=100)
    inferred_updates: list[InferredUpdate] = Field(max_length=100)
    preserve_explicit_restrictions: ExplicitTrue = True

    @model_validator(mode="after")
    def evidence(self):
        if any(
            set(update.evidence_ids) - set(self.evidence_ids) for update in self.inferred_updates
        ):
            raise ValueError("Inferred updates must reference supplied evidence")
        return self


class ProposalCreate(DTO):
    kind: Kind
    payload: MealPayload | HealthPayload | InferencePayload
    sources: list[SourceRef] = Field(max_length=100)
    expected_versions: Versions

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        schema = handler(core_schema)
        payloads = schema["properties"]["payload"]["anyOf"]
        schema["allOf"] = []
        for index, kind in enumerate(("meal", "health", "profile_inference")):
            versions = ["profile_version"] + (["inventory_version"] if kind == "meal" else [])
            schema["allOf"].append(
                {
                    "if": {"properties": {"kind": {"const": kind}}},
                    "then": {
                        "properties": {
                            "payload": payloads[index],
                            "expected_versions": {
                                "required": versions,
                                "properties": {
                                    name: {"type": "integer", "minimum": 0} for name in versions
                                },
                            },
                        }
                    },
                }
            )
        return schema

    @model_validator(mode="before")
    @classmethod
    def typed_payload(cls, value):
        if isinstance(value, dict) and isinstance(value.get("payload"), dict):
            types = {
                "meal": MealPayload,
                "health": HealthPayload,
                "profile_inference": InferencePayload,
            }
            if value.get("kind") in types:
                value = {**value, "payload": types[value["kind"]].model_validate(value["payload"])}
        return value

    @model_validator(mode="after")
    def dependencies(self):
        types = {
            "meal": MealPayload,
            "health": HealthPayload,
            "profile_inference": InferencePayload,
        }
        if not isinstance(self.payload, types[self.kind]):
            raise ValueError("Proposal kind and payload disagree")
        if self.expected_versions.profile_version is None or (
            self.kind == "meal" and self.expected_versions.inventory_version is None
        ):
            raise ValueError("Proposal must bind all affected business versions")
        refs = {source.source_ref for source in self.sources}
        if len(refs) != len(self.sources):
            raise ValueError("Source references must be unique")
        if isinstance(self.payload, MealPayload):
            used = {r for o in self.payload.options for r in o.source_refs}
        elif isinstance(self.payload, HealthPayload):
            used = {v.source_ref for v in self.payload.changes.vitamin_targets or []}
        else:
            used = set(self.payload.evidence_ids)
        if used - refs:
            raise ValueError("Payload references an absent source")
        return self


def proposal_hash(proposal: ProposalCreate) -> str:
    """Hash only immutable kind/payload/sources/versions, never mutable rule/review state."""
    return digest(
        {
            k: v
            for k, v in proposal.model_dump(mode="json").items()
            if k in {"kind", "payload", "sources", "expected_versions"}
        }
    )


class ProposalRef(DTO):
    result_ref: ID


class ProposalBinding(ProposalRef):
    expected_proposal_version: Version
    payload_hash: Digest


class ReviewRecord(ProposalBinding):
    approved_option_ids: list[ID] | None = Field(default=None, max_length=10)
    semantic_ok: bool = Field(strict=True)
    issues: list[Issue] = Field(max_length=100)

    @model_serializer(mode="wrap")
    def optional_option_binding(self, handler):
        values = handler(self)
        if self.approved_option_ids is None:
            values.pop("approved_option_ids", None)
        return values

    @model_validator(mode="after")
    def consistent(self):
        if self.semantic_ok and any(i.severity in {"hard", "missing"} and (self.approved_option_ids is None or not (i.field or "").startswith("payload.options.")) for i in self.issues):
            raise ValueError("Passing review cannot contain blocking issues")
        return self


class ProfileCommit(ProposalBinding):
    batch_id: ID
    expected_profile_version: Version


class Empty(DTO):
    pass


class Nutrients(DTO):
    energy_kcal: Amount | None = None
    protein_g: Amount | None = None
    fat_g: Amount | None = None
    carbs_g: Amount | None = None
    sodium_mg: Amount | None = None


def nutrients_to_web(value: Nutrients) -> dict:
    """Map the enabled Web v0.1 nutrient names without converting unknown to zero."""
    mapping = {
        "energy": "energy_kcal",
        "protein": "protein_g",
        "fat": "fat_g",
        "carbs": "carbs_g",
        "sodium": "sodium_mg",
    }
    return {web: getattr(value, business) for web, business in mapping.items()}


class NutritionBasis(DTO):
    kind: Literal["per_100g", "per_serving", "batch", "actual_portion", "unspecified"]
    quantity: Amount | None = None
    unit: Unit | None = None

    @model_validator(mode="after")
    def measurement(self):
        if (self.quantity is None) != (self.unit is None):
            raise ValueError("Basis quantity and unit must be supplied together")
        if self.quantity is not None and Decimal(self.quantity) <= 0:
            raise ValueError("Basis quantity must be positive")
        if self.kind == "per_100g" and (self.quantity, self.unit) != ("100", "g"):
            raise ValueError("per_100g is explicitly 100 g")
        return self


class NutritionEstimate(DTO):
    items: list[Ingredient] = Field(min_length=1, max_length=100)
    sources: list[SourceRef] = Field(max_length=100)
    basis: NutritionBasis


class NutritionResult(DTO):
    nutrients: Nutrients
    basis: NutritionBasis
    sources: list[SourceRef] = Field(max_length=100)
    missing_fields: list[Name] = Field(max_length=30)
    estimated: bool = Field(strict=True)
    vitamins: list[VitaminMeasurement] = Field(default_factory=list, max_length=13)

    @model_validator(mode="after")
    def provenance(self):
        refs = {source.source_ref for source in self.sources}
        if len(refs) != len(self.sources) or any(
            v.source_ref is not None and v.source_ref not in refs for v in self.vitamins
        ):
            raise ValueError("Nutrition source references are inconsistent")
        if len({v.vitamin_id for v in self.vitamins}) != len(self.vitamins):
            raise ValueError("Vitamin measurements must be unique")
        values = list(self.nutrients.model_dump().values()) + [v.value for v in self.vitamins]
        if any(value is not None for value in values) and not self.sources:
            raise ValueError("Known nutrition needs at least one source")
        if any(value is None for value in values) and not self.missing_fields:
            raise ValueError("Unknown nutrition must report missing fields")
        return self


class CandidateSummary(DTO):
    candidate_id: ID
    lot_id: ID
    source_event_id: ID
    taken_at: AwareDatetime
    state: Literal["active", "trashed", "restored", "purged"]
    version: Version


class ContextLot(Ingredient):
    lot_id: ID
    category: Literal["fresh", "leftover", "snack", "unknown"]
    expires_at: AwareDatetime | None = None
    nutrition: NutritionResult | None = None


class ProfileSnapshot(DTO):
    explicit: HealthChanges | None = None
    inferred: list[InferredUpdate] = Field(max_length=100)


class ContextResult(DTO):
    context_id: ID
    versions: Versions
    inventory: list[ContextLot] = Field(max_length=1000)
    profile: ProfileSnapshot
    candidates: list[CandidateSummary] = Field(max_length=100)
    evidence: list[SourceRef] = Field(max_length=100)
    missing_fields: list[Name] = Field(max_length=30)


class ProposalCreated(ProposalRef):
    payload_hash: Digest
    proposal_version: Version
    state: Literal["draft", "needs_input"]


class Proposal(ProposalCreate):
    eligible_option_ids: list[ID] | None = None
    result_ref: ID
    payload_hash: Digest
    proposal_version: Version
    state: Literal["draft", "needs_input", "reviewed", "confirmed", "rejected", "expired"]
    hard_ok: bool | None = Field(default=None, strict=True)
    review_status: ReviewStatus
    expires_at: AwareDatetime

    @model_validator(mode="after")
    def content_hash(self):
        if self.payload_hash != proposal_hash(self):
            raise ValueError("Proposal content hash mismatch")
        return self


class ValidationResult(ProposalRef):
    eligible_option_ids: list[ID] | None = None
    option_issues: list[Issue] = Field(default_factory=list, max_length=100)
    proposal_version: Version
    payload_hash: Digest
    hard_ok: bool = Field(strict=True)
    issues: list[Issue] = Field(max_length=100)

    @model_validator(mode="after")
    def consistent(self):
        if self.hard_ok and any(i.severity in {"hard", "missing"} for i in self.issues):
            raise ValueError("Passing validation cannot contain blocking issues")
        return self


class ReviewResult(ProposalRef):
    approved_option_ids: list[ID] | None = None
    proposal_version: Version
    payload_hash: Digest
    review_status: ReviewStatus
    issues: list[Issue] = Field(max_length=100)


class ProfileCommitted(DTO):
    result_ref: ID
    batch_id: ID
    outcome: Literal["changed", "no_change"]
    profile_version: Version


BUSINESS_INPUTS = {
    "fridge_context": Empty,
    "fridge_proposal_create": ProposalCreate,
    "fridge_proposal_get": ProposalRef,
    "fridge_proposal_validate": ProposalBinding,
    "fridge_review_record": ReviewRecord,
    "fridge_nutrition_estimate": NutritionEstimate,
    "fridge_profile_commit": ProfileCommit,
}
BUSINESS_OUTPUTS = {
    "fridge_context": ContextResult,
    "fridge_proposal_create": ProposalCreated,
    "fridge_proposal_get": Proposal,
    "fridge_proposal_validate": ValidationResult,
    "fridge_review_record": ReviewResult,
    "fridge_nutrition_estimate": NutritionResult,
    "fridge_profile_commit": ProfileCommitted,
}
WIRE_INPUTS = {
    tool: create_model(
        f"{model.__name__}Call",
        __base__=DTO,
        execution_id=(ID, ...),
        operation_id=(ID, ...) if tool in WRITE_TOOLS else (type(None), None),
        business=(model, ...),
    )
    for tool, model in BUSINESS_INPUTS.items()
}
WIRE_OUTPUTS = {
    tool: create_model(
        f"{model.__name__}Envelope", __base__=BusinessResult, data=(model | None, ...)
    )
    for tool, model in BUSINESS_OUTPUTS.items()
}


def prepare_tool_call(
    tool: str, business: dict, *, execution_id: str, operation_id: str | None = None
) -> ToolInput:
    """Trusted caller injects checkpointed IDs; no ID generation or model execution here."""
    wire = WIRE_INPUTS[tool].model_validate(
        {"execution_id": execution_id, "operation_id": operation_id, "business": business}
    )
    return ToolInput.model_validate(wire.model_dump(mode="json"))


def validate_business_result(tool: str, value: dict, *, request_id: str) -> BusinessResult:
    result = WIRE_OUTPUTS[tool].model_validate(value)
    if result.request_id != request_id:
        raise ValueError("Result request correlation mismatch")
    return result


def migrate_proposal_ref(value: dict) -> dict:
    """Explicit v0.1 migration helper; live v0.2 schemas accept only result_ref."""
    result = dict(value)
    if "proposal_ref" in result:
        old = result.pop("proposal_ref")
        if "result_ref" in result and result["result_ref"] != old:
            raise ValueError("Ambiguous proposal reference")
        result["result_ref"] = old
    return result


class Confirmation(ProposalBinding):
    expected_inventory_version: Version | None = None
    expected_profile_version: Version
    selected_option_id: ID | None = None


class ConfirmationResult(DTO):
    result_ref: ID
    selected_option_id: ID | None
    recipe_history_id: ID | None
    profile_version: Version
    inventory_version: Version


class ServiceExecutionContext(DTO):
    """Built from authenticated service grant; never constructed from tool business input."""

    grant_id: ID
    context_id: ID
    household_id: ID
    role: Literal["planner", "reviewer", "night"]
    invocation_id: ID
    request_id: RequestID
    task_id: ID
    result_refs: list[ID] = Field(max_length=20)
    batch_id: ID | None = None


class ProposalAuthority(DTO):
    """Loaded from trusted proposal storage, never from the model request."""

    result_ref: ID
    household_id: ID
    context_id: ID
    planner_invocation_id: ID


def validate_proposal_scope(
    context: ServiceExecutionContext, authority: ProposalAuthority, result_ref: str
):
    if (
        authority.result_ref != result_ref
        or result_ref not in context.result_refs
        or authority.household_id != context.household_id
        or authority.context_id != context.context_id
    ):
        raise ValueError("PROPOSAL_SCOPE_INVALID")


def validate_binding(proposal: Proposal, binding: ProposalBinding):
    if (proposal.result_ref, proposal.proposal_version, proposal.payload_hash) != (
        binding.result_ref,
        binding.expected_proposal_version,
        binding.payload_hash,
    ):
        raise ValueError("PROPOSAL_CONFLICT")


def validate_review(
    context: ServiceExecutionContext,
    authority: ProposalAuthority,
    proposal: Proposal,
    review: ReviewRecord,
):
    validate_binding(proposal, review)
    validate_proposal_scope(context, authority, proposal.result_ref)
    if context.role != "reviewer" or context.invocation_id == authority.planner_invocation_id:
        raise ValueError("INDEPENDENT_REVIEW_REQUIRED")


def validate_confirmation(proposal: Proposal, value: Confirmation, *, versions: Versions, now):
    validate_binding(proposal, value)
    if (
        proposal.state != "reviewed"
        or proposal.expires_at <= now
        or not proposal.hard_ok
        or proposal.review_status != "passed"
    ):
        raise ValueError("PROPOSAL_NOT_CONFIRMABLE")
    if value.expected_profile_version != versions.profile_version or (
        proposal.expected_versions.profile_version != versions.profile_version
    ):
        raise ValueError("PROFILE_VERSION_CONFLICT")
    if proposal.kind == "meal":
        if (
            value.expected_inventory_version != versions.inventory_version
            or proposal.expected_versions.inventory_version != versions.inventory_version
        ):
            raise ValueError("INVENTORY_VERSION_CONFLICT")
        if value.selected_option_id not in {o.option_id for o in proposal.payload.options}:
            raise ValueError("OPTION_REQUIRED")
    elif proposal.kind != "health" or value.selected_option_id is not None:
        raise ValueError("CONFIRMATION_KIND_INVALID")


def validate_profile_commit(
    context: ServiceExecutionContext,
    proposal: Proposal,
    value: ProfileCommit,
    *,
    authority: ProposalAuthority,
    profile_version: int,
    now,
):
    validate_binding(proposal, value)
    validate_proposal_scope(context, authority, proposal.result_ref)
    if (
        context.role != "night"
        or context.batch_id != value.batch_id
        or proposal.result_ref not in context.result_refs
        or proposal.kind != "profile_inference"
    ):
        raise ValueError("BACKGROUND_SCOPE_INVALID")
    if (
        proposal.state != "reviewed"
        or proposal.expires_at <= now
        or not proposal.hard_ok
        or proposal.review_status not in {"passed", "not_required"}
    ):
        raise ValueError("PROPOSAL_NOT_COMMITTABLE")
    if (
        value.expected_profile_version != profile_version
        or proposal.expected_versions.profile_version != profile_version
    ):
        raise ValueError("PROFILE_VERSION_CONFLICT")


class ToolCheckpoint(DTO):
    tool: ToolName
    call: ToolInput
    call_hash: Digest

    @model_validator(mode="after")
    def stable(self):
        from fridge_bridge.contracts import validate_tool_input

        validate_tool_input(self.tool, self.call)
        if digest(self.call.model_dump(mode="json")) != self.call_hash:
            raise ValueError("EXECUTION_CONFLICT")
        return self


def validate_result_binding(
    tool: str, call: ToolInput, result: BusinessResult, *, context_id: str | None = None
):
    """Check per-call correlation in addition to the per-tool output shape."""
    if not result.ok:
        return
    data = result.model_dump(mode="json")["data"]
    args = call.business
    if tool == "fridge_context" and context_id is not None and data["context_id"] != context_id:
        raise ValueError("RESULT_CONTEXT_MISMATCH")
    if "result_ref" in args and data.get("result_ref") != args["result_ref"]:
        raise ValueError("RESULT_REFERENCE_MISMATCH")
    for source, target in (
        ("expected_proposal_version", "proposal_version"),
        ("payload_hash", "payload_hash"),
    ):
        if source in args and target in data and args[source] != data[target]:
            raise ValueError("RESULT_VERSION_MISMATCH")
    if tool == "fridge_proposal_create" and data["payload_hash"] != proposal_hash(
        ProposalCreate.model_validate(args)
    ):
        raise ValueError("RESULT_HASH_MISMATCH")
    if tool == "fridge_profile_commit":
        expected = args["expected_profile_version"] + (data["outcome"] == "changed")
        if data["batch_id"] != args["batch_id"] or data["profile_version"] != expected:
            raise ValueError("RESULT_BATCH_MISMATCH")


def validate_confirmation_result(command: Confirmation, result: ConfirmationResult):
    if (
        result.result_ref != command.result_ref
        or result.selected_option_id != command.selected_option_id
        or (command.selected_option_id is not None) != (result.recipe_history_id is not None)
    ):
        raise ValueError("CONFIRMATION_RESULT_INVALID")
