"""Internal frozen-view DTOs; A owns public DTO delivery and trusted authority adapters."""

import hashlib
import json
import math
import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

ID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
Version = Annotated[int, Field(strict=True, ge=0)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Kind = Literal["nutrition_record", "storage_rule", "source_version"]
HASH_VERSION = "analysis-canonical-json-v1"


class InternalDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, allow_inf_nan=False)


def validate_json(value):
    """Allow finite JSON metadata scores, but never coerce a Decimal through float."""
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if isinstance(value, list):
        for item in value:
            validate_json(item)
        return
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        for item in value.values():
            validate_json(item)
        return
    raise ValueError("Expected finite JSON values; decimals must be serialized as strings")


def canonical_digest(value):
    validate_json(value)
    data = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def reject_measurement_floats(value):
    if type(value) is float:
        raise ValueError("Measurement values must not use binary floats")
    if isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            reject_measurement_floats(item)


def validate_nutrient_values(value):
    if value is None:
        return
    if not isinstance(value, dict):
        raise ValueError("Nutrients must be a JSON object or null")
    for name in (
        "energy_kcal",
        "protein_g",
        "fat_g",
        "carbs_g",
        "carbohydrate_g",
        "fiber_g",
        "sodium_mg",
    ):
        number = value.get(name)
        if number is not None and (
            not isinstance(number, str) or re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", number) is None
        ):
            raise ValueError("Nutrients must preserve nonnegative decimal strings, zero or null")


class Binding(InternalDTO):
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
    food_index: Version
    input_version: Version
    confirmation_version: Version


class ExpectedVersions(InternalDTO):
    execution_generation: Version
    lease_generation: Version
    authority_ref: ID
    authority_revision: Version


class Policies(InternalDTO):
    calculation_version: str = Field(min_length=1, max_length=128)
    rounding_version: str = Field(min_length=1, max_length=128)
    display_version: str = Field(min_length=1, max_length=128)


class CandidateEligibility(InternalDTO):
    """candidate.eligibility is a string; this object is the complete candidate assessment."""

    eligibility: Literal["eligible", "needs_input", "ineligible"]
    missing_fields: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    assessment_version: str = Field(min_length=1, max_length=128)


class PublicationState(InternalDTO):
    """Dynamic view state; excluded from immutable manifest digest."""

    status: Literal["eligible", "expired", "withdrawn", "revoked", "superseded", "unverifiable"]
    can_publish: bool = Field(strict=True)
    reason_codes: list[str] = Field(default_factory=list)
    view_revision: Version = 0
    authority_revision: Version = 0
    checked_at: AwareDatetime
    valid_until: AwareDatetime | None = None

    @model_validator(mode="after")
    def no_false_grant(self):
        if self.can_publish != (self.status == "eligible"):
            raise ValueError("Only eligible publication state may permit publication")
        if self.can_publish and (
            self.reason_codes or self.valid_until is None or self.valid_until <= self.checked_at
        ):
            raise ValueError("Publication grant must be current, bounded and unblocked")
        return self


class ManifestRef(InternalDTO):
    kind: Kind
    id: ID
    version: (
        Annotated[int, Field(strict=True, ge=0)]
        | Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    )
    content_digest: Digest

    def key(self):
        return self.kind, self.id, version_key(self.version)


class InternalRecord(InternalDTO):
    """A-frozen v2 ref + complete record, with identity and record-only digest validation."""

    ref: ManifestRef
    record: dict[str, Any]

    @model_validator(mode="after")
    def intact(self):
        validate_json(self.record)
        if "nutrients" in self.record:
            validate_nutrient_values(self.record["nutrients"])
        id_field, version_field = {
            "nutrition_record": ("record_ref", "record_version"),
            "storage_rule": ("rule_ref", "rule_version"),
            "source_version": ("source_ref", "source_version"),
        }[self.ref.kind]
        if self.record.get(id_field) != self.ref.id or version_key(
            self.record.get(version_field)
        ) != version_key(self.ref.version):
            raise ValueError("ref and record identity/version differ")
        for key in ("nutrients", "basis", "reference_duration", "duration"):
            if key in self.record:
                reject_measurement_floats(self.record[key])
        if any(ref.kind != "source_version" for ref in self.source_refs):
            raise ValueError("Source dependency must refer to a source version")
        if len({ref.key() for ref in self.source_refs}) != len(self.source_refs):
            raise ValueError("Duplicate source dependency")
        expected = canonical_digest(self.record)
        if expected != self.ref.content_digest:
            raise ValueError("Record content digest mismatch")
        return self

    @property
    def source_refs(self):
        values = self.record.get("source_refs", [])
        if not isinstance(values, list):
            raise ValueError("source_refs must be a JSON array")
        return [ManifestRef.model_validate(value) for value in values]


def version_key(value):
    if type(value) is not int and type(value) is not str:
        raise ValueError("Version must be a nonnegative integer or nonempty string; not bool")
    if (type(value) is int and value < 0) or (type(value) is str and not value):
        raise ValueError("Invalid version")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class InternalManifest(InternalDTO):
    schema_version: Literal["analysis-data-view-v2"] = "analysis-data-view-v2"
    binding: Binding
    policies: Policies
    created_at: AwareDatetime
    expires_at: AwareDatetime
    nutrition_records: list[InternalRecord] = Field(max_length=100)
    storage_rules: list[InternalRecord] = Field(max_length=100)
    source_versions: list[InternalRecord] = Field(max_length=500)
    references: list[ManifestRef] = Field(max_length=700)

    @model_validator(mode="after")
    def closed(self):
        if self.expires_at <= self.created_at:
            raise ValueError("View must have a positive validity window")
        for records, expected_kind in (
            (self.nutrition_records, "nutrition_record"),
            (self.storage_rules, "storage_rule"),
            (self.source_versions, "source_version"),
        ):
            if any(record.ref.kind != expected_kind for record in records):
                raise ValueError("Record kind does not match manifest group")
        by_key = {record.ref.key(): record for record in self.records}
        if len(by_key) != len(self.records):
            raise ValueError("Duplicate reference identity/version")
        by_digest = {}
        for record in self.records:
            encoded = json.dumps(
                record.record,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            old = by_digest.setdefault(record.ref.content_digest, encoded)
            if old != encoded:
                raise ValueError("Same content digest cannot identify different complete records")
            for source in record.source_refs:
                stored = by_key.get(source.key())
                if stored is None or stored.ref != source:
                    raise ValueError("Manifest must contain the complete exact source closure")
        projected = [record.ref for record in self.records]
        if [r.model_dump() for r in self.references] != [r.model_dump() for r in projected]:
            raise ValueError("references is not the exact ordered projection of groups")
        return self

    @property
    def records(self):
        return [*self.nutrition_records, *self.storage_rules, *self.source_versions]


class UnsupportedManifestVersion(ValueError):
    pass


class ParsedManifest:
    """Keep original JSON for hashes, timestamps and v1 reads; never normalize it on write."""

    def __init__(self, raw, expected_digest):
        from copy import deepcopy

        validate_json(raw)
        version = raw.get("schema_version") if isinstance(raw, dict) else None
        if version not in {"analysis-data-view-v1", "analysis-data-view-v2"}:
            raise UnsupportedManifestVersion("UNSUPPORTED_MANIFEST_VERSION")
        if canonical_digest(raw) != expected_digest:
            raise ValueError("Manifest digest mismatch")
        self.raw = deepcopy(raw)
        self.schema_version = version
        self._digest = expected_digest
        if version == "analysis-data-view-v2":
            self.typed = InternalManifest.model_validate(raw)
        else:
            # v1 has direct complete nutrition/rule objects and partial source references.
            # Read its own structure. Do not invent v2 kinds, hashes or full source bodies.
            allowed = {
                "schema_version",
                "binding",
                "nutrition_records",
                "storage_rules",
                "source_versions",
                "policies",
                "created_at",
                "expires_at",
            }
            if set(raw) != allowed:
                raise ValueError("Invalid v1 manifest structure")
            Binding.model_validate(raw["binding"])
            Policies.model_validate(raw["policies"])
            sources = set()
            for group, identity, ver in (
                ("nutrition_records", "record_ref", "record_version"),
                ("storage_rules", "rule_ref", "rule_version"),
                ("source_versions", "source_ref", "source_version"),
            ):
                if not isinstance(raw[group], list):
                    raise ValueError("Invalid v1 record group")
                seen = set()
                for record in raw[group]:
                    key = (record[identity], version_key(record[ver]))
                    if key in seen:
                        raise ValueError("Duplicate v1 reference")
                    seen.add(key)
                    if group == "source_versions":
                        sources.add(record[identity])
                        if not isinstance(record.get("content_digest"), str):
                            raise ValueError("Missing v1 source digest")
            for record in [*raw["nutrition_records"], *raw["storage_rules"]]:
                if any(
                    not isinstance(ref, str) or ref not in sources
                    for ref in record.get("source_refs", [])
                ):
                    raise ValueError("Invalid v1 source dependency")
            self.typed = None
        self.binding = Binding.model_validate(raw["binding"])
        self.policies = Policies.model_validate(raw["policies"])
        self.created_at = datetime.fromisoformat(raw["created_at"].replace("Z", "+00:00"))
        self.expires_at = datetime.fromisoformat(raw["expires_at"].replace("Z", "+00:00"))
        if (
            self.created_at.tzinfo is None
            or self.expires_at.tzinfo is None
            or self.expires_at <= self.created_at
        ):
            raise ValueError("Invalid manifest timestamps")

    @property
    def records(self):
        if self.typed is None:
            raise UnsupportedManifestVersion("V1_REQUIRES_A_EXPLICIT_ADAPTER")
        return [record.model_copy(deep=True) for record in self.typed.records]

    def digest(self):
        return self._digest

    def original(self):
        from copy import deepcopy

        return deepcopy(self.raw)


class FrozenInput(InternalDTO):
    raw_input: dict[str, Any]
    provided_fields: list[str] | None
    effective_input: dict[str, Any]
    as_of: AwareDatetime
    raw_provenance: Literal["ingress_capture", "normalized_legacy"]

    @model_validator(mode="after")
    def preserve_provenance(self):
        validate_json(self.raw_input)
        validate_json(self.effective_input)
        # A's provided_fields describes pre-normalization dot paths. raw_input may
        # contain normalized nulls, so do NOT infer or assert equality with its keys.
        if self.provided_fields is not None:
            if len(self.provided_fields) != len(set(self.provided_fields)):
                raise ValueError("Duplicate provided field")
            if any(not field or field.startswith("/") for field in self.provided_fields):
                raise ValueError("Expected A's dot paths, not JSON pointers")
        if self.raw_provenance == "normalized_legacy" and self.provided_fields is not None:
            raise ValueError("Legacy normalized input cannot fabricate provided_fields")
        if self.raw_provenance == "ingress_capture" and self.provided_fields is None:
            raise ValueError("Ingress capture requires its original field-presence metadata")
        for name in ("weight_g", "quantity", "temperature_c"):
            reject_measurement_floats(self.raw_input.get(name))
            reject_measurement_floats(self.effective_input.get(name))
        if "as_of" in self.effective_input:
            if not isinstance(self.effective_input["as_of"], str):
                raise ValueError("effective as_of must be an aware timestamp string")
            value = datetime.fromisoformat(self.effective_input["as_of"].replace("Z", "+00:00"))
            if value.tzinfo is None or value.astimezone(UTC) != self.as_of.astimezone(UTC):
                raise ValueError("effective as_of differs from fixed analysis time")
        return self


class ResultSubmission(InternalDTO):
    operation_id: ID
    binding: Binding
    expected: ExpectedVersions
    data_view_ref: ID
    manifest_digest: Digest
    policies: Policies
    frozen_input: FrozenInput
    selected_refs: list[ManifestRef] = Field(default_factory=list, max_length=100)
    payload: dict[str, Any]
    payload_digest: Digest
    expected_pointer_version: Version

    @model_validator(mode="after")
    def complete_result(self):
        validate_json(self.payload)
        if "candidate" in self.payload:
            candidate = self.payload["candidate"]
            if (
                not isinstance(candidate, dict)
                or not isinstance(candidate.get("eligibility"), str)
                or candidate.get("eligibility") not in {"eligible", "needs_input", "ineligible"}
                or not isinstance(candidate.get("missing_fields", []), list)
                or any(not isinstance(field, str) for field in candidate.get("missing_fields", []))
            ):
                raise ValueError("Invalid candidate applicability fields")
            if (
                "binding" in candidate
                and Binding.model_validate(candidate["binding"]) != self.binding
            ):
                raise ValueError("Candidate binding differs from result binding")
        for key in ("nutrition_per_100g", "nutrition_for_weight", "nutrients"):
            if key in self.payload:
                validate_nutrient_values(self.payload[key])
                reject_measurement_floats(self.payload[key])
        if canonical_digest(self.payload) != self.payload_digest:
            raise ValueError("Result payload digest mismatch")
        if len({r.key() for r in self.selected_refs}) != len(self.selected_refs):
            raise ValueError("Duplicate selected reference")
        return self

    def request_digest(self):
        return canonical_digest(self.model_dump(mode="json"))


def read_manifest(raw, expected_digest):
    return ParsedManifest(raw, expected_digest)
