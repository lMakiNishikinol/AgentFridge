"""Internal frozen-view DTOs; A owns public DTO delivery and trusted authority adapters."""

import json
import math
import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fridge_bridge.analysis import (
    AnalysisAuthorityContext,
    AnalysisBinding,
    AnalysisCandidate,
    AnalysisHandoff,
    AnalysisManifestV1,
    AnalysisManifestV2,
    AnalysisPublicationRequest,
    CalculationPolicies,
    FieldEvidence,
    FieldPath,
    FrozenRecord,
    RecordReference,
    ViewEligibility,
)
from fridge_bridge.analysis import (
    AnalysisDataView as PublicDataView,
)
from fridge_bridge.contracts import canonical as bridge_canonical
from fridge_bridge.contracts import digest as bridge_digest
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
    return bridge_digest(value)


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


Binding = AnalysisBinding


class ExpectedVersions(InternalDTO):
    execution_generation: Version
    lease_generation: Version
    authority_ref: ID
    authority_revision: Version


Policies = CalculationPolicies


class CandidateEligibility(InternalDTO):
    """candidate.eligibility is a string; this object is the complete candidate assessment."""

    eligibility: Literal["eligible", "needs_input", "ineligible"]
    missing_fields: list[FieldPath] = Field(default_factory=list, max_length=100)
    reasons: list[str] = Field(default_factory=list)
    assessment_version: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def consistent(self):
        if len(set(self.missing_fields)) != len(self.missing_fields):
            raise ValueError("Duplicate candidate missing fields")
        if self.eligibility == "eligible" and self.missing_fields:
            raise ValueError("Eligible candidate cannot require missing fields")
        if self.eligibility == "needs_input" and not self.missing_fields:
            raise ValueError("Candidate needing input must identify missing fields")
        return self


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
        ViewEligibility.model_validate(self.model_dump(mode="json"))
        if self.can_publish != (self.status == "eligible"):
            raise ValueError("Only eligible publication state may permit publication")
        if self.can_publish and (
            self.reason_codes or self.valid_until is None or self.valid_until <= self.checked_at
        ):
            raise ValueError("Publication grant must be current, bounded and unblocked")
        return self


class ManifestRef(RecordReference):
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
        FrozenRecord.model_validate(self.model_dump(mode="json"))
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
    return bridge_canonical(value)


class InternalManifest(InternalDTO):
    schema_version: Literal["analysis-data-view-v2"] = "analysis-data-view-v2"
    binding: Binding
    policies: Policies
    created_at: AwareDatetime
    expires_at: AwareDatetime
    nutrition_records: list[InternalRecord] = Field(max_length=100)
    storage_rules: list[InternalRecord] = Field(max_length=100)
    source_versions: list[InternalRecord] = Field(max_length=100)
    references: list[ManifestRef] = Field(max_length=300)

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
        AnalysisManifestV2.model_validate(self.model_dump(mode="json"))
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
            AnalysisManifestV1.model_validate(raw)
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
    provided_fields: list[FieldPath] | None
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
            for path in self.provided_fields:
                item = self.raw_input
                for component in path.split("."):
                    if not isinstance(item, dict) or component not in item:
                        raise ValueError("PROVIDED_FIELD_NOT_IN_PAYLOAD")
                    item = item[component]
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
    candidate: AnalysisCandidate | None = None
    field_evidence: list[FieldEvidence] = Field(default_factory=list, max_length=200)
    example_only: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def complete_result(self):
        validate_json(self.payload)
        if "candidate" in self.payload:
            nested = self.effective_candidate()
            if nested.binding != self.binding:
                raise ValueError("Candidate binding differs from result binding")
            if self.candidate is not None and nested != self.candidate:
                raise ValueError("Nested candidate contradicts the explicit handoff candidate")
        if self.candidate is not None and self.candidate.binding != self.binding:
            raise ValueError("Handoff candidate binding differs from result binding")
        for key in ("nutrition_per_100g", "nutrition_for_weight", "nutrients"):
            if key in self.payload:
                validate_nutrient_values(self.payload[key])
                reject_measurement_floats(self.payload[key])
        if canonical_digest(self.payload) != self.payload_digest:
            raise ValueError("Result payload digest mismatch")
        if len({r.key() for r in self.selected_refs}) != len(self.selected_refs):
            raise ValueError("Duplicate selected reference")
        self._validate_analysis_metadata()
        return self

    def _validate_analysis_metadata(self):
        """Check ②'s frozen output statements without treating them as live verification."""
        versions = self.payload.get("calculation_versions")
        if versions is not None and Policies.model_validate(versions) != self.policies:
            raise ValueError("CALCULATION_VERSION_MISMATCH")
        snapshot = self.payload.get("input_snapshot")
        if snapshot is None:
            return  # Legacy/error output may have no consumer snapshot. Never fabricate one.
        if not isinstance(snapshot, dict):
            raise ValueError("Analysis input_snapshot must be an object or null")
        for name in ("raw_input", "provided_fields", "effective_input"):
            if name not in snapshot or canonical_digest(snapshot[name]) != canonical_digest(
                getattr(self.frozen_input, name)
            ):
                raise ValueError(f"ANALYSIS_INPUT_SNAPSHOT_MISMATCH:{name}")
        captured = FrozenInput(
            raw_input=snapshot["raw_input"],
            provided_fields=snapshot["provided_fields"],
            effective_input=snapshot["effective_input"],
            as_of=snapshot.get("as_of"),
            raw_provenance=self.frozen_input.raw_provenance,
        )
        if captured.as_of != self.frozen_input.as_of:
            raise ValueError("ANALYSIS_AS_OF_MISMATCH")
        if Binding.model_validate(snapshot.get("binding")) != self.binding:
            raise ValueError("ANALYSIS_BINDING_MISMATCH")
        view = PublicDataView.model_validate(snapshot.get("data_view"))
        if (view.data_view_ref, view.manifest_digest) != (self.data_view_ref, self.manifest_digest):
            raise ValueError("ANALYSIS_DATA_VIEW_MISMATCH")
        manifest = read_manifest(view.manifest.model_dump(mode="json"), view.manifest_digest)
        if (
            canonical_digest(snapshot.get("manifest")) != view.manifest_digest
            or manifest.binding != self.binding
            or manifest.policies != self.policies
        ):
            raise ValueError("ANALYSIS_MANIFEST_MISMATCH")
        available = {record.ref.key(): record.ref for record in manifest.records}
        for ref in self.selected_refs:
            if available.get(ref.key()) != ref:
                raise ValueError("ANALYSIS_REFERENCE_MISMATCH")
        storage = self.payload.get("storage_advice")
        if storage is not None and not isinstance(storage, dict):
            raise ValueError("Analysis storage_advice must be an object or null")
        for kind, identifier in (
            ("nutrition_record", self.payload.get("nutrition_record_id")),
            ("storage_rule", (storage or {}).get("rule_id")),
        ):
            if identifier is not None and not any(
                ref.kind == kind and ref.id == identifier for ref in self.selected_refs
            ):
                raise ValueError("ANALYSIS_SELECTED_REFERENCE_MISMATCH")
        queries = self.payload.get("reference_queries", {})
        if not isinstance(queries, dict):
            raise ValueError("Analysis reference_queries must be an object")
        for query_name, query in queries.items():
            if not isinstance(query, dict) or not isinstance(query.get("candidates", []), list):
                raise ValueError("Invalid analysis reference query")
            expected_kind = {"nutrition": "nutrition_record", "storage": "storage_rule"}.get(
                query_name
            )
            candidate_keys = set()
            for candidate in query.get("candidates", []):
                if not isinstance(candidate, dict):
                    raise ValueError("Invalid analysis reference candidate")
                ref = ManifestRef.model_validate(candidate.get("ref"))
                if available.get(ref.key()) != ref:
                    raise ValueError("ANALYSIS_QUERY_REFERENCE_MISMATCH")
                if ref.kind != expected_kind:
                    raise ValueError("ANALYSIS_QUERY_KIND_MISMATCH")
                if ref.key() in candidate_keys:
                    raise ValueError("ANALYSIS_DUPLICATE_QUERY_REFERENCE")
                candidate_keys.add(ref.key())
                CandidateEligibility(
                    eligibility=candidate.get("eligibility"),
                    missing_fields=candidate.get("missing_fields", []),
                    reasons=candidate.get("reasons", []),
                    assessment_version=candidate.get("assessment_version", "legacy-unversioned"),
                )
        # Candidate membership is evidence, never an instruction to select that record.
        final_ids = {
            "nutrition_record": self.payload.get("nutrition_record_id"),
            "storage_rule": (storage or {}).get("rule_id"),
        }
        if any(final_ids.get(ref.kind) != ref.id for ref in self.selected_refs):
            raise ValueError("ANALYSIS_UNSELECTED_REFERENCE")
        for kind, query_name in (("nutrition_record", "nutrition"), ("storage_rule", "storage")):
            identifier = final_ids[kind]
            if identifier is None:
                continue
            requested = self.frozen_input.effective_input.get(
                "nutrition_record_id" if kind == "nutrition_record" else "storage_rule_id"
            )
            if requested is not None and requested != identifier:
                raise ValueError("ANALYSIS_EXPLICIT_SELECTION_MISMATCH")
            selected = [ref for ref in self.selected_refs if ref.kind == kind]
            if len(selected) != 1:
                raise ValueError("ANALYSIS_SELECTED_REFERENCE_MISMATCH")
            query = queries.get(query_name, {})
            chosen = [
                c for c in query.get("candidates", []) if c["ref"] == selected[0].model_dump()
            ]
            if (
                query.get("status") != "matched"
                or len(chosen) != 1
                or chosen[0].get("eligibility") != "eligible"
            ):
                raise ValueError("ANALYSIS_SELECTION_NOT_MATCHED")
            # Explicit selection narrows applicability to that ID, as in the consumer.
            # Without it, every eligible or pending record is a competing candidate.
            competitors = [
                c
                for c in query.get("candidates", [])
                if (requested is None or c["ref"]["id"] == requested)
                and c["eligibility"] in {"eligible", "needs_input"}
            ]
            if len(competitors) != 1 or competitors[0] != chosen[0]:
                raise ValueError("ANALYSIS_SELECTION_AMBIGUOUS")

    def request_digest(self):
        return canonical_digest(self.snapshot_payload())

    def snapshot_payload(self):
        """Preserve existing request hashes when newly added metadata was not supplied."""
        payload = self.model_dump(mode="json")
        for name in ("candidate", "field_evidence", "example_only"):
            if name not in self.model_fields_set:
                payload.pop(name)
        return payload

    def effective_candidate(self):
        if "candidate" not in self.payload:
            return self.candidate
        value = self.payload["candidate"]
        if not isinstance(value, dict):
            raise ValueError("Result candidate must be an object")
        # Validate known business fields without changing the original payload/hash.
        return AnalysisCandidate.model_validate(
            {
                "binding": value.get("binding", self.binding.model_dump(mode="json")),
                "eligibility": value.get("eligibility"),
                "missing_fields": value.get("missing_fields", []),
            }
        )

    def validated_copy(self):
        return type(self).model_validate(self.snapshot_payload())


def adapt_publication_request(request, *, handoff, context_snapshot, frozen_input, selected_refs):
    """Pure internal adaptation only: no grant, database lookup or runtime verification.

    A's context DTO is retained as statements/evidence, NEVER turned into an AuthorityDecision.
    The caller must supply explicit selected references and the original fixed input.
    """

    def raw(value):
        return value.model_dump(mode="json") if isinstance(value, BaseModel) else value

    request = AnalysisPublicationRequest.model_validate(raw(request))
    handoff = AnalysisHandoff.model_validate(raw(handoff))
    context = AnalysisAuthorityContext.model_validate(raw(context_snapshot))
    frozen = FrozenInput.model_validate(raw(frozen_input))
    if request.binding != handoff.candidate.binding or request.binding != context.binding:
        raise ValueError("SCOPE_MISMATCH")
    view = handoff.data_view
    if not isinstance(view.manifest, AnalysisManifestV2):
        raise UnsupportedManifestVersion("V1_REQUIRES_A_EXPLICIT_ADAPTER")
    if (request.data_view_ref, request.manifest_digest) != (
        view.data_view_ref,
        view.manifest_digest,
    ) or request.policies != view.manifest.policies:
        raise ValueError("MANIFEST_BINDING_MISMATCH")
    if (
        canonical_digest(frozen.raw_input) != canonical_digest(context.raw_request)
        or frozen.provided_fields != context.provided_fields
    ):
        raise ValueError("ORIGINAL_INPUT_MISMATCH")
    if context.verification.grant_ref is None:
        raise ValueError("UNVERIFIABLE")
    refs = [ManifestRef.model_validate(raw(value)) for value in selected_refs]
    available = {
        ManifestRef.model_validate(raw(ref)).key(): raw(ref) for ref in view.manifest.references
    }
    if any(available.get(ref.key()) != ref.model_dump(mode="json") for ref in refs):
        raise ValueError("MANIFEST_REFERENCE_MISMATCH")
    return ResultSubmission(
        operation_id=request.operation_id,
        binding=request.binding,
        expected=ExpectedVersions(
            execution_generation=request.expected_execution_generation,
            lease_generation=request.expected_lease_generation,
            authority_ref=context.verification.grant_ref,
            authority_revision=request.expected_authority_revision,
        ),
        data_view_ref=request.data_view_ref,
        manifest_digest=request.manifest_digest,
        policies=request.policies,
        frozen_input=frozen,
        selected_refs=refs,
        payload=request.result,
        payload_digest=request.result_digest,
        expected_pointer_version=request.expected_current_pointer_version,
        candidate=handoff.candidate,
        field_evidence=context.field_evidence,
        example_only=context.example_only or handoff.example_only or view.example_only,
    )


def read_manifest(raw, expected_digest):
    return ParsedManifest(raw, expected_digest)
