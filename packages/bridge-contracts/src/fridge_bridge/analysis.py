"""Analysis DTOs and pure guards. Trusted state must be loaded by the caller."""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    JsonValue,
    RootModel,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from fridge_bridge.business import NutritionBasis, Version
from fridge_bridge.contracts import DTO, ID, Digest, canonical, digest

FieldPath = Annotated[
    str,
    StringConstraints(
        strict=True,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$",
        max_length=255,
    ),
]
ReferenceVersion = (
    Version | Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]
)
CandidateEligibility = Literal["eligible", "needs_input", "ineligible"]
ViewStatus = Literal["eligible", "expired", "withdrawn", "revoked", "superseded", "unverifiable"]
Purpose = Literal["analysis:compute", "analysis:publish", "analysis:archive"]
CheckStatus = Literal["passed", "failed", "unverifiable"]
Reason = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]


def _instant(value: str) -> datetime:
    if "T" not in value:
        raise ValueError("An ISO-8601 timestamp with timezone is required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("An aware timestamp is required")
    return parsed


def _wire_timestamp(value: str) -> str:
    _instant(value)
    return value


WireTimestamp = Annotated[
    str, StringConstraints(strict=True, max_length=64), AfterValidator(_wire_timestamp)
]


class AnalysisDTO(DTO):
    model_config = ConfigDict(revalidate_instances="always")


class AnalysisBinding(AnalysisDTO):
    household_id: ID
    subject_user_id: ID
    task_id: ID
    analysis_attempt_id: ID
    event_id: ID
    event_version: Version
    inference_run_id: ID
    observation_ref: ID
    observation_version: Version
    observation_digest: Digest
    food_index: Annotated[int, Field(ge=0, lt=100, strict=True)]
    input_version: Version
    confirmation_version: Version


class AnalysisCandidate(AnalysisDTO):
    binding: AnalysisBinding
    eligibility: CandidateEligibility
    missing_fields: list[FieldPath] = Field(max_length=100)

    @model_validator(mode="after")
    def consistent(self):
        if len(self.missing_fields) != len(set(self.missing_fields)):
            raise ValueError("Duplicate missing fields")
        if self.eligibility == "eligible" and self.missing_fields:
            raise ValueError("Eligible candidates cannot request missing fields")
        if self.eligibility == "needs_input" and not self.missing_fields:
            raise ValueError("A candidate needing input must identify missing fields")
        return self


class CalculationPolicies(AnalysisDTO):
    calculation_version: Literal["t06-decimal28-v1", "nutrition-decimal50-v1"]
    rounding_version: Literal["t06-4dp-half-even-v1", "nutrition-2dp-half-up-v1"]
    display_version: Literal["t06-display-4dp-v1", "nutrition-display-2dp-v1"]

    @model_validator(mode="after")
    def registered_combination(self):
        expected = {
            "t06-decimal28-v1": ("t06-4dp-half-even-v1", "t06-display-4dp-v1"),
            "nutrition-decimal50-v1": (
                "nutrition-2dp-half-up-v1",
                "nutrition-display-2dp-v1",
            ),
        }
        if (self.rounding_version, self.display_version) != expected[self.calculation_version]:
            raise ValueError("POLICY_VERSION_MISMATCH")
        return self


class RecordReference(AnalysisDTO):
    kind: Literal["nutrition_record", "storage_rule", "source_version"]
    id: ID
    version: ReferenceVersion
    content_digest: Digest

    @model_validator(mode="after")
    def nonblank_version(self):
        if isinstance(self.version, str) and not self.version.strip():
            raise ValueError("Reference version must be nonblank")
        return self


def reference_key(value: RecordReference) -> tuple[str, str, str]:
    """JSON keeps integer 1 and string '1' distinct in storage/index keys."""
    return value.kind, value.id, canonical(value.version)


class FrozenRecord(AnalysisDTO):
    ref: RecordReference
    record: dict[str, JsonValue] = Field(min_length=1)

    @model_validator(mode="after")
    def content_and_identity(self):
        if digest(self.record) != self.ref.content_digest:
            raise ValueError("RECORD_DIGEST_MISMATCH")
        identity_fields = {
            "nutrition_record": ("record_ref", "record_version"),
            "storage_rule": ("rule_ref", "rule_version"),
            "source_version": ("source_ref", "source_version"),
        }
        id_field, version_field = identity_fields[self.ref.kind]
        if self.record.get(id_field) != self.ref.id or canonical(
            self.record.get(version_field)
        ) != canonical(self.ref.version):
            raise ValueError("RECORD_REFERENCE_MISMATCH")
        if self.ref.kind != "source_version":
            references = TypeAdapter(list[RecordReference]).validate_python(
                self.record.get("source_refs")
            )
            if not references or any(ref.kind != "source_version" for ref in references):
                raise ValueError("SOURCE_REFERENCE_REQUIRED")
            if len({reference_key(ref) for ref in references}) != len(references):
                raise ValueError("Duplicate record source references")
        if self.ref.kind == "nutrition_record":
            NutritionBasis.model_validate(self.record.get("basis"))
            nutrients = self.record.get("nutrients")
            if not isinstance(nutrients, dict) or not nutrients:
                raise ValueError("Nutrition records require nutrient fields")
            if any(
                value is not None
                and (
                    not isinstance(value, str)
                    or re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) is None
                )
                for value in nutrients.values()
            ):
                raise ValueError("Nutrients must preserve nonnegative decimal strings or null")
        return self


class AnalysisManifestV2(AnalysisDTO):
    schema_version: Literal["analysis-data-view-v2"]
    binding: AnalysisBinding
    nutrition_records: list[FrozenRecord] = Field(max_length=100)
    storage_rules: list[FrozenRecord] = Field(max_length=100)
    source_versions: list[FrozenRecord] = Field(max_length=100)
    references: list[RecordReference] = Field(max_length=300)
    policies: CalculationPolicies
    created_at: WireTimestamp
    expires_at: WireTimestamp

    @model_validator(mode="after")
    def closed_manifest(self):
        if _instant(self.expires_at) <= _instant(self.created_at):
            raise ValueError("Manifest expiry must follow creation")
        groups = (
            (self.nutrition_records, "nutrition_record"),
            (self.storage_rules, "storage_rule"),
            (self.source_versions, "source_version"),
        )
        ordered = []
        for records, kind in groups:
            if any(item.ref.kind != kind for item in records):
                raise ValueError("MANIFEST_GROUP_MISMATCH")
            ordered.extend(item.ref for item in records)
        keys = [reference_key(ref) for ref in ordered]
        if len(keys) != len(set(keys)):
            raise ValueError("DUPLICATE_MANIFEST_REFERENCE")
        if self.references != ordered:
            raise ValueError("MANIFEST_REFERENCE_PROJECTION_MISMATCH")
        sources = {reference_key(item.ref): item.ref for item in self.source_versions}
        for item in self.nutrition_records + self.storage_rules:
            for value in item.record["source_refs"]:
                ref = RecordReference.model_validate(value)
                if sources.get(reference_key(ref)) != ref:
                    raise ValueError("MANIFEST_SOURCE_REFERENCE_MISMATCH")
        return self


class AnalysisManifestV1(RootModel[dict[str, JsonValue]]):
    """Read legacy snapshots without rewriting their payload or hash."""

    model_config = ConfigDict(hide_input_in_errors=True, allow_inf_nan=False)

    @model_validator(mode="after")
    def legacy_shape(self):
        if self.root.get("schema_version") != "analysis-data-view-v1":
            raise ValueError("UNSUPPORTED_MANIFEST_VERSION")
        AnalysisBinding.model_validate(self.root.get("binding"))
        CalculationPolicies.model_validate(self.root.get("policies"))
        for field in ("nutrition_records", "storage_rules", "source_versions"):
            records = self.root.get(field)
            if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
                raise ValueError("Invalid legacy manifest group")
        created = TypeAdapter(WireTimestamp).validate_python(self.root.get("created_at"))
        expires = TypeAdapter(WireTimestamp).validate_python(self.root.get("expires_at"))
        if _instant(expires) <= _instant(created):
            raise ValueError("Manifest expiry must follow creation")
        digest(self.root)
        return self


def manifest_payload(value: AnalysisManifestV2 | AnalysisManifestV1) -> dict:
    return value.model_dump(mode="json")


class ViewEligibility(AnalysisDTO):
    status: ViewStatus
    can_publish: Annotated[bool, Field(strict=True)]
    reason_codes: list[Reason] = Field(max_length=100)
    view_revision: Version
    authority_revision: Version
    checked_at: WireTimestamp
    valid_until: WireTimestamp

    @model_validator(mode="after")
    def consistent(self):
        eligible = self.status == "eligible"
        if self.can_publish != eligible or bool(self.reason_codes) == eligible:
            raise ValueError("VIEW_ELIGIBILITY_INCONSISTENT")
        if eligible and _instant(self.valid_until) <= _instant(self.checked_at):
            raise ValueError("Eligible view already expired at its check time")
        if self.status == "expired" and _instant(self.valid_until) > _instant(self.checked_at):
            raise ValueError("Expired view has not reached its deadline")
        return self


class AnalysisDataView(AnalysisDTO):
    data_view_ref: ID
    manifest_digest: Digest
    manifest: AnalysisManifestV2 | AnalysisManifestV1
    eligibility: ViewEligibility
    example_only: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="before")
    @classmethod
    def known_manifest_version(cls, value):
        if (
            isinstance(value, dict)
            and isinstance(value.get("manifest"), dict)
            and value["manifest"].get("schema_version")
            not in {"analysis-data-view-v1", "analysis-data-view-v2"}
        ):
            raise ValueError("UNSUPPORTED_MANIFEST_VERSION")
        return value

    @model_validator(mode="after")
    def frozen_content(self):
        payload = manifest_payload(self.manifest)
        if digest(payload) != self.manifest_digest:
            raise ValueError("MANIFEST_DIGEST_MISMATCH")
        if _instant(self.eligibility.checked_at) < _instant(payload["created_at"]):
            raise ValueError("VIEW_CHECK_PRECEDES_CREATION")
        if _instant(self.eligibility.valid_until) > _instant(payload["expires_at"]):
            raise ValueError("Eligibility cannot extend the frozen view deadline")
        if self.example_only and self.eligibility.can_publish:
            raise ValueError("EXAMPLE_CANNOT_PUBLISH")
        return self


class FieldEvidence(AnalysisDTO):
    field: FieldPath
    value: JsonValue
    source_kind: Literal["user_explicit", "scale_measurement", "vision_observation", "reference"]
    evidence_ref: ID
    evidence_version: Version
    confirmation_version: Version | None = None
    confirmed_by: ID | None = None

    @model_validator(mode="after")
    def explicit_confirmation(self):
        canonical(self.value)
        if self.source_kind == "user_explicit" and (
            self.confirmation_version is None or self.confirmed_by is None
        ):
            raise ValueError("Explicit evidence requires a confirmation version and actor")
        return self


class AnalysisVerification(AnalysisDTO):
    scope: CheckStatus
    input_version: CheckStatus
    item_confirmation: Literal["passed", "needs_input", "failed", "unverifiable"]
    grant: Literal["active", "expired", "revoked", "unverifiable"]
    grant_ref: ID | None
    grant_revision: Version
    purposes: list[Purpose] = Field(max_length=3)
    execution_generation: Version
    lease_generation: Version
    lease_status: Literal["valid", "expired", "stale", "unverifiable"]
    execution_not_after: WireTimestamp
    lease_until: WireTimestamp
    checked_at: WireTimestamp
    grant_expires_at: WireTimestamp
    revoked_at: WireTimestamp | None

    @model_validator(mode="after")
    def consistent(self):
        if len(set(self.purposes)) != len(self.purposes):
            raise ValueError("Duplicate authorization purposes")
        checked = _instant(self.checked_at)
        if self.grant == "active" and (
            self.grant_ref is None
            or self.revoked_at is not None
            or checked >= _instant(self.grant_expires_at)
        ):
            raise ValueError("AUTHORIZATION_INCONSISTENT")
        if self.grant == "revoked" and self.revoked_at is None:
            raise ValueError("A revoked authorization needs its revocation timestamp")
        if self.lease_status == "valid" and checked >= min(
            _instant(self.lease_until), _instant(self.execution_not_after)
        ):
            raise ValueError("LEASE_EXPIRED")
        return self


def _field_value(payload: dict, field: str):
    value = payload
    for component in field.split("."):
        if not isinstance(value, dict) or component not in value:
            raise ValueError("PROVIDED_FIELD_NOT_IN_PAYLOAD")
        value = value[component]
    return value


def capture_provided_fields(raw_request: dict[str, JsonValue]) -> list[str]:
    """Call on the original object before defaults; arrays remain atomic fields."""
    raw_request = TypeAdapter(dict[str, JsonValue]).validate_python(raw_request)

    def visit(value, prefix):
        result = []
        for key, child in value.items():
            field = f"{prefix}.{key}" if prefix else key
            TypeAdapter(FieldPath).validate_python(field)
            if isinstance(child, dict) and child:
                result.extend(visit(child, field))
            else:
                result.append(field)
        return result

    canonical(raw_request)
    return visit(raw_request, "")


class AnalysisAuthorityContext(AnalysisDTO):
    schema_version: Literal["analysis-authority-v1"]
    binding: AnalysisBinding
    raw_request: dict[str, JsonValue]
    provided_fields: list[FieldPath] = Field(max_length=200)
    field_evidence: list[FieldEvidence] = Field(max_length=200)
    verification: AnalysisVerification
    example_only: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def provenance(self):
        canonical(self.raw_request)
        if len(set(self.provided_fields)) != len(self.provided_fields):
            raise ValueError("Duplicate provided fields")
        for field in self.provided_fields:
            _field_value(self.raw_request, field)
        for evidence in self.field_evidence:
            if evidence.source_kind == "user_explicit":
                if (evidence.confirmed_by, evidence.confirmation_version) != (
                    self.binding.subject_user_id,
                    self.binding.confirmation_version,
                ):
                    raise ValueError("CONFIRMATION_SCOPE_MISMATCH")
                if evidence.field in self.provided_fields and canonical(
                    evidence.value
                ) != canonical(_field_value(self.raw_request, evidence.field)):
                    raise ValueError("EXPLICIT_EVIDENCE_MISMATCH")
        return self


def explicit_field_conflicts(
    previous: AnalysisAuthorityContext, current: AnalysisAuthorityContext
) -> list[str]:
    """Report contradictions only after binding the same immutable observation item."""
    previous = AnalysisAuthorityContext.model_validate(previous.model_dump(mode="json"))
    current = AnalysisAuthorityContext.model_validate(current.model_dump(mode="json"))
    scope = (
        "household_id",
        "subject_user_id",
        "event_id",
        "event_version",
        "inference_run_id",
        "observation_ref",
        "observation_version",
        "observation_digest",
        "food_index",
    )
    if any(getattr(previous.binding, field) != getattr(current.binding, field) for field in scope):
        raise ValueError("SCOPE_MISMATCH")
    conflicts = []
    for field in sorted(set(previous.provided_fields) & set(current.provided_fields)):
        before = _field_value(previous.raw_request, field)
        after = _field_value(current.raw_request, field)
        if before is not None and after is not None and canonical(before) != canonical(after):
            conflicts.append(field)
    return conflicts


class AnalysisHandoff(AnalysisDTO):
    candidate: AnalysisCandidate
    data_view: AnalysisDataView
    example_only: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def same_candidate(self):
        binding = AnalysisBinding.model_validate(
            manifest_payload(self.data_view.manifest)["binding"]
        )
        if self.candidate.binding != binding:
            raise ValueError("SCOPE_MISMATCH")
        return self


class AnalysisPublicationRequest(AnalysisDTO):
    operation_id: ID
    binding: AnalysisBinding
    expected_execution_generation: Version
    expected_lease_generation: Version
    expected_authority_revision: Version
    expected_current_pointer_version: Version
    data_view_ref: ID
    manifest_digest: Digest
    policies: CalculationPolicies
    result: dict[str, JsonValue] = Field(min_length=1)
    result_digest: Digest

    @model_validator(mode="after")
    def unchanged_result(self):
        if digest(self.result) != self.result_digest:
            raise ValueError("RESULT_DIGEST_MISMATCH")
        return self


class AnalysisPublicationReceipt(AnalysisDTO):
    operation_id: ID
    binding: AnalysisBinding
    receipt_ref: ID
    outcome: Literal["published", "blocked", "archived", "rejected"]
    result_ref: ID | None
    result_digest: Digest
    current_pointer_version: Version | None
    reason_codes: list[Reason] = Field(max_length=100)
    recorded_at: WireTimestamp

    @model_validator(mode="after")
    def outcome_binding(self):
        if self.outcome in {"published", "archived"}:
            if self.result_ref is None or self.reason_codes:
                raise ValueError("A successful receipt needs its result and no blocking reasons")
        elif not self.reason_codes:
            raise ValueError("A blocked receipt needs its reasons")
        if self.outcome == "published" and self.current_pointer_version is None:
            raise ValueError("A published receipt needs the committed pointer version")
        return self


def validate_analysis_publication(
    request: AnalysisPublicationRequest,
    handoff: AnalysisHandoff,
    authority: AnalysisAuthorityContext,
    *,
    current_pointer_version: int,
    now: datetime,
) -> AnalysisPublicationRequest:
    """Pure consistency guard; caller loads/locks current authority and commits atomically."""
    request = AnalysisPublicationRequest.model_validate(request.model_dump(mode="json"))
    handoff = AnalysisHandoff.model_validate(handoff.model_dump(mode="json"))
    authority = AnalysisAuthorityContext.model_validate(authority.model_dump(mode="json"))
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("An aware validation time is required")
    if authority.example_only or handoff.example_only or handoff.data_view.example_only:
        raise ValueError("EXAMPLE_CANNOT_PUBLISH")
    if request.binding != authority.binding or request.binding != handoff.candidate.binding:
        raise ValueError("SCOPE_MISMATCH")
    view, checks = handoff.data_view, authority.verification
    if not isinstance(view.manifest, AnalysisManifestV2):
        raise ValueError("UNSUPPORTED_MANIFEST_VERSION")
    if (request.data_view_ref, request.manifest_digest) != (
        view.data_view_ref,
        view.manifest_digest,
    ) or request.policies != view.manifest.policies:
        raise ValueError("MANIFEST_BINDING_MISMATCH")
    if (checks.scope, checks.input_version, checks.item_confirmation) != (
        "passed",
        "passed",
        "passed",
    ):
        raise ValueError("UNVERIFIABLE")
    if checks.grant != "active" or "analysis:publish" not in checks.purposes:
        raise ValueError("AUTH_REVOKED")
    if request.expected_execution_generation != checks.execution_generation:
        raise ValueError("STALE_GENERATION")
    if (
        request.expected_lease_generation != checks.lease_generation
        or checks.lease_status != "valid"
    ):
        raise ValueError("LEASE_EXPIRED")
    if request.expected_authority_revision != checks.grant_revision or (
        view.eligibility.authority_revision != checks.grant_revision
    ):
        raise ValueError("VERSION_CONFLICT")
    if request.expected_current_pointer_version != TypeAdapter(Version).validate_python(
        current_pointer_version
    ):
        raise ValueError("VERSION_CONFLICT")
    if _instant(checks.checked_at) > now or _instant(view.eligibility.checked_at) > now:
        raise ValueError("UNVERIFIABLE")
    if now >= min(
        _instant(checks.grant_expires_at),
        _instant(checks.execution_not_after),
        _instant(checks.lease_until),
        _instant(view.eligibility.valid_until),
        _instant(view.manifest.expires_at),
    ):
        raise ValueError("VIEW_EXPIRED")
    if handoff.candidate.eligibility != "eligible":
        raise ValueError("CONFIRMATION_REQUIRED")
    if view.eligibility.status != "eligible" or not view.eligibility.can_publish:
        raise ValueError("UNVERIFIABLE")
    return request


ANALYSIS_MODELS = {
    "authority": AnalysisAuthorityContext,
    "candidate": AnalysisCandidate,
    "data_view": AnalysisDataView,
    "handoff": AnalysisHandoff,
    "manifest_v2": AnalysisManifestV2,
    "publication_request": AnalysisPublicationRequest,
    "publication_receipt": AnalysisPublicationReceipt,
}
