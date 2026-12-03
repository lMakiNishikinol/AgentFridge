"""④的图内来源、生成快照和②适用证据；不扩展公共业务 DTO。"""

from typing import Literal

from fridge_bridge.business import Ingredient, Issue, Name, Text
from fridge_bridge.contracts import DTO, ID, Digest, digest
from pydantic import AwareDatetime, ConfigDict, Field, HttpUrl, model_validator

Mode = Literal["new", "reheat", "remix"]


class PlanningDTO(DTO):
    model_config = ConfigDict(revalidate_instances="always")


class LeftoverEvidence(PlanningDTO):
    lot_id: ID
    context_id: ID
    input_version: int = Field(ge=1, strict=True)
    inventory_version: int = Field(ge=0, strict=True)
    lot_hash: Digest
    decision: Literal["conditional_storage", "do_not_store", "needs_input"]
    applicable_modes: list[Mode] = Field(default_factory=list, max_length=3)
    components: list[Name] | None = Field(default=None, min_length=1, max_length=100)
    cooked_at: AwareDatetime | None = None
    storage_started_at: AwareDatetime | None = None
    assessed_at: AwareDatetime
    valid_until: AwareDatetime
    reference_id: ID
    missing_fields: list[Name] = Field(default_factory=list, max_length=30)


def leftover_issues(lot, evidence, *, mode, value, context, now):
    """所有模式共用门禁；②拒绝优先于任何模型建议。"""

    def issue(code, severity="missing"):
        descriptions = {
            "LEFTOVER_ASSESSMENT_REQUIRED": "缺少该批熟菜当前适用的②判断",
            "LEFTOVER_REJECTED": "②已给出不利判断，该批熟菜不可用于本次规划",
            "LEFTOVER_BINDING_INVALID": "熟菜判断与本轮批次或版本不匹配",
            "LEFTOVER_ASSESSMENT_EXPIRED": "熟菜判断已过期，需重新核对",
            "LEFTOVER_HISTORY_INVALID": "熟菜烹调及保存时间不一致",
            "LEFTOVER_COMPONENT_EXCLUDED": "熟菜已知成分命中本轮或家庭限制",
        }
        return Issue(
            code=code,
            field=lot.lot_id,
            message=descriptions.get(code, code),
            severity=severity,
        )

    if evidence is None:
        return [issue("LEFTOVER_ASSESSMENT_REQUIRED")]
    evidence = LeftoverEvidence.model_validate(evidence)
    if evidence.decision == "do_not_store":
        return [issue("LEFTOVER_REJECTED", "hard")]
    if (
        evidence.lot_id != lot.lot_id
        or evidence.context_id != context.context_id
        or evidence.input_version != value.scope.input_version
        or evidence.inventory_version != context.versions.inventory_version
        or evidence.lot_hash != digest(lot.model_dump(mode="json"))
    ):
        return [issue("LEFTOVER_BINDING_INVALID", "hard")]
    if not evidence.assessed_at <= now < evidence.valid_until:
        return [issue("LEFTOVER_ASSESSMENT_EXPIRED", "hard")]
    if evidence.decision == "needs_input" or evidence.missing_fields:
        return [
            Issue(
                code="LEFTOVER_FACTS_REQUIRED",
                field=lot.lot_id,
                message="请补充："
                + "、".join(evidence.missing_fields or ["该熟菜的烹调和保存事实"]),
                severity="missing",
            )
        ]
    if (
        mode not in evidence.applicable_modes
        or evidence.components is None
        or evidence.cooked_at is None
        or evidence.storage_started_at is None
    ):
        return [
            Issue(
                code="LEFTOVER_APPLICABILITY_REQUIRED",
                field=lot.lot_id,
                message="请核对本次制作方式的适用性、熟菜成分、原烹调时间及保存开始时间",
                severity="missing",
            )
        ]
    if not evidence.cooked_at <= evidence.storage_started_at <= evidence.assessed_at:
        return [issue("LEFTOVER_HISTORY_INVALID", "hard")]
    excluded = set(
        value.conditions.get("c_planning", {}).get("excluded_foods", [])
    ) | set(
        context.profile.explicit.excluded_foods or []
        if context.profile.explicit
        else []
    )
    if any(term in component for term in excluded for component in evidence.components):
        return [issue("LEFTOVER_COMPONENT_EXCLUDED", "hard")]
    return []


class RecipeSnapshot(PlanningDTO):
    source_id: ID
    url: HttpUrl
    content: str = Field(min_length=1, max_length=20000)
    content_hash: Digest
    retrieved_at: AwareDatetime
    origin_version: Digest | None = None

    @model_validator(mode="after")
    def verify_content(self):
        # digest 是仓库共享 JSON 摘要，适配器须使用相同表示。
        if self.content_hash != digest(self.content):
            raise ValueError("SOURCE_HASH_INVALID")
        return self


class DraftStep(PlanningDTO):
    text: Text
    origin: Literal["source", "model"]
    source_id: ID | None = None
    quote: Text | None = None

    @model_validator(mode="after")
    def provenance(self):
        if self.origin == "source" and (
            not self.source_id or not self.quote or self.text != self.quote
        ):
            raise ValueError("SOURCE_STEP_NEEDS_EXACT_QUOTE")
        if self.origin == "model" and (self.source_id or self.quote):
            raise ValueError("MODEL_STEP_CANNOT_BORROW_SOURCE")
        return self


class CandidateDraft(PlanningDTO):
    nutrition: None = None
    candidate_id: ID
    mode: Mode
    experimental: bool
    title: Name
    ingredients: list[Ingredient] = Field(min_length=1, max_length=100)
    additional_ingredients: list[Ingredient] = Field(
        default_factory=list, max_length=100
    )
    steps: list[DraftStep] = Field(min_length=1, max_length=50)
    required_equipment: list[Name] = Field(max_length=30)
    minutes: int = Field(ge=1, le=1440, strict=True)
    servings: int = Field(ge=1, le=100, strict=True)
    preferences: list[Name] = Field(default_factory=list, max_length=30)
    unknown_fields: list[Name] = Field(
        default_factory=list,
        max_length=30,
        description="未核实的关键安全/制作条件；未知营养单独保留nutrition=null",
    )
    rationale: Text

    @model_validator(mode="after")
    def generated_is_experimental(self):
        if any(step.origin == "model" for step in self.steps) and not self.experimental:
            raise ValueError("MODEL_STEPS_REQUIRE_EXPERIMENT")
        return self


class CandidateBatch(PlanningDTO):
    candidates: list[CandidateDraft] = Field(default_factory=list, max_length=10)


class PreparationCheck(PlanningDTO):
    """可信程序/②适配层提供，不交给生成模型填写。"""

    candidate_hash: Digest
    context_hash: Digest
    input_version: int = Field(ge=1, strict=True)
    reference_id: ID
    assessed_at: AwareDatetime
    valid_until: AwareDatetime
    status: Literal["applicable", "needs_input", "rejected"]
    missing_fields: list[Name] = Field(default_factory=list, max_length=30)


class ReviewEvidence(PlanningDTO):
    input_hash: Digest
    task_id: ID
    context_id: ID
    input_version: int = Field(ge=1, strict=True)
    planner_invocation_id: ID
    context_hash: Digest
    candidates: list[CandidateDraft] = Field(max_length=10)
    sources: list[RecipeSnapshot] = Field(default_factory=list, max_length=20)
    generation_id: ID

    @model_validator(mode="after")
    def unique(self):
        for items, key in [
            (self.candidates, "candidate_id"),
            (self.sources, "source_id"),
        ]:
            ids = [getattr(item, key) for item in items]
            if len(ids) != len(set(ids)):
                raise ValueError("DUPLICATE_EVIDENCE_ID")
        return self


class ExtensionResult(PlanningDTO):
    reply: Text | None = None
    candidates: list[CandidateDraft] = Field(default_factory=list, max_length=10)
    issues: list[Issue] = Field(default_factory=list, max_length=100)
    evidence: ReviewEvidence | None = None
    recommended_candidate_id: ID | None = None
    public_payload_ready: Literal[False] = False
