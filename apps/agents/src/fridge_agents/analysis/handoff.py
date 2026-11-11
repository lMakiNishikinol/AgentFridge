"""消费后端核验结果。结构/摘要校验不生成可信身份、观察或发布事实。"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, Field, JsonValue
from fridge_bridge.analysis import (
    AnalysisAuthorityContext, AnalysisHandoff, AnalysisManifestV2,
    AnalysisPublicationReceipt, AnalysisPublicationRequest, manifest_payload,
)
from fridge_bridge.contracts import canonical

from .schemas import AnalysisInput, Model


class ConsumptionError(ValueError):
    def __init__(self, code: str, fields=()):
        self.code, self.fields = code, list(fields)
        super().__init__(code)


class AnalysisContext(Model):
    authority: AnalysisAuthorityContext
    handoff: AnalysisHandoff
    effective_input: dict[str, JsonValue]
    as_of: AwareDatetime


class Confirmation(Model):
    status: Literal["unknown", "confirmed_leftover", "confirmed_not_leftover"]
    origin: Literal["unknown", "legacy", "verified_explicit"]
    evidence_refs: list[str] = Field(default_factory=list)


def _instant(value):
    if not isinstance(value, str):
        raise ConsumptionError("FIXED_AS_OF_REQUIRED", ["as_of"])
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _evidence(authority, field, value, kinds):
    return [item for item in authority.field_evidence if item.field == field
            and item.source_kind in kinds and canonical(item.value) == canonical(value)]


def resolve_confirmation(authority: AnalysisAuthorityContext) -> Confirmation:
    """作用域由validate_context先校验；默认False/null不参与显式冲突。"""
    raw, fields = authority.raw_request, set(authority.provided_fields)
    old = raw.get("confirmed_leftover") if "confirmed_leftover" in fields else None
    new = raw.get("leftover_confirmation") if "leftover_confirmation" in fields else None
    if old is not None and type(old) is not bool:
        raise ConsumptionError("INVALID_LEFTOVER_CONFIRMATION")
    if new is not None and (not isinstance(new, str) or new not in {"unknown", "confirmed_leftover", "confirmed_not_leftover"}):
        raise ConsumptionError("INVALID_LEFTOVER_CONFIRMATION")
    if (new == "confirmed_leftover" and old is False
            or new == "confirmed_not_leftover" and old is True):
        raise ConsumptionError("EXPLICIT_CONFIRMATION_CONFLICT")
    if new in {"confirmed_leftover", "confirmed_not_leftover"}:
        evidence = _evidence(authority, "leftover_confirmation", new, {"user_explicit"})
        if not evidence:
            raise ConsumptionError("CONFIRMATION_EVIDENCE_REQUIRED", ["leftover_confirmation"])
        return Confirmation(status=new, origin="verified_explicit",
                            evidence_refs=[item.evidence_ref for item in evidence])
    if old is True:
        return Confirmation(status="confirmed_leftover", origin="legacy")
    return Confirmation(status="unknown", origin="legacy" if old is False else "unknown")


def validate_context(context: AnalysisContext | dict, supplied_input: dict, *, now=None):
    # 重建嵌套对象，防止验证后的可变字段绕过校验。
    if isinstance(context, AnalysisContext):
        context = context.model_dump(mode="json")
    context = AnalysisContext.model_validate(context)
    authority, handoff = context.authority, context.handoff
    if authority.binding != handoff.candidate.binding:
        raise ConsumptionError("SCOPE_MISMATCH")
    checks = authority.verification
    if checks.scope != "passed" or checks.input_version != "passed":
        raise ConsumptionError("UNVERIFIABLE")
    if checks.item_confirmation in {"failed", "unverifiable"}:
        raise ConsumptionError("UNVERIFIABLE")
    if checks.grant != "active" or "analysis:compute" not in checks.purposes:
        raise ConsumptionError("AUTH_REVOKED")
    if authority.example_only or handoff.example_only or handoff.data_view.example_only:
        raise ConsumptionError("EXAMPLE_CANNOT_COMPUTE")
    now = now or datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ConsumptionError("INVALID_VERIFICATION_TIME")
    view = handoff.data_view
    if not isinstance(view.manifest, AnalysisManifestV2):
        raise ConsumptionError("UNSUPPORTED_MANIFEST_VERSION")
    if view.eligibility.authority_revision != checks.grant_revision:
        raise ConsumptionError("VERSION_CONFLICT")
    if checks.lease_status != "valid":
        raise ConsumptionError("LEASE_EXPIRED")
    if checks.item_confirmation == "needs_input" and handoff.candidate.eligibility == "eligible":
        raise ConsumptionError("CONFIRMATION_REQUIRED")
    if max(_instant(checks.checked_at), _instant(view.eligibility.checked_at)) > now:
        raise ConsumptionError("UNVERIFIABLE")
    if now >= min(_instant(checks.execution_not_after), _instant(checks.lease_until),
                  _instant(checks.grant_expires_at), _instant(view.eligibility.valid_until),
                  _instant(view.manifest.expires_at)):
        raise ConsumptionError("VIEW_EXPIRED")
    if view.eligibility.status != "eligible":
        raise ConsumptionError("VIEW_NOT_ELIGIBLE")
    # 食品安全as_of固定；不能以它替代授权/租约的当前时间检查。
    if not isinstance(supplied_input, dict) or canonical(supplied_input) != canonical(context.effective_input):
        raise ConsumptionError("EFFECTIVE_INPUT_MISMATCH")
    supplied_as_of = supplied_input.get("as_of")
    if not isinstance(supplied_as_of, str):
        raise ConsumptionError("FIXED_AS_OF_REQUIRED", ["as_of"])
    try:
        parsed_as_of = _instant(supplied_as_of)
    except ValueError as exc:
        raise ConsumptionError("FIXED_AS_OF_REQUIRED", ["as_of"]) from exc
    if (parsed_as_of.tzinfo is None or parsed_as_of.utcoffset() is None
            or parsed_as_of != context.as_of):
        raise ConsumptionError("FIXED_AS_OF_REQUIRED", ["as_of"])
    # JSON兼容不等于业务类型有效。先校验形状再遍历字段证据，
    # 使用原字典继续核验，不能用补默认值后的对象替代原始字段。
    AnalysisInput.model_validate(supplied_input)
    confirmation = resolve_confirmation(authority)
    if supplied_input.get("confirmed_leftover", False) != (confirmation.status == "confirmed_leftover"):
        raise ConsumptionError("EFFECTIVE_CONFIRMATION_MISMATCH")
    # 独立事实必须有独立证据，不能因为确认了剩菜就认定重量/生熟/历史。
    critical = {"food_id": {"reference", "user_explicit"},
                "food_state": {"reference", "user_explicit"},
                "weight_g": {"scale_measurement", "user_explicit"},
                "storage": {"user_explicit", "reference"},
                "temperature_c": {"user_explicit", "reference"},
                "opened": {"user_explicit", "reference"},
                "stored_at": {"user_explicit", "reference"},
                "opened_at": {"user_explicit", "reference"},
                "label_expiry_date": {"user_explicit", "reference"}}
    for field in ("brand", "product_sku", "recipe_id", "food_part", "edible_portion"):
        critical[field] = {"user_explicit", "reference"}
    for field in (supplied_input.get("leftover_history") or {}):
        critical[f"leftover_history.{field}"] = {"user_explicit"}
    missing = []
    for field, kinds in critical.items():
        value = supplied_input
        for part in field.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if value is not None and not _evidence(authority, field, value, kinds):
            missing.append(field)
    if missing:
        raise ConsumptionError("FACT_EVIDENCE_REQUIRED", missing)
    return context, confirmation


def input_snapshot(context: AnalysisContext, confirmation: Confirmation) -> dict:
    view = context.handoff.data_view
    return {"adapter_version": "analysis-consumption-v1", "raw_input": context.authority.raw_request,
            "provided_fields": context.authority.provided_fields,
            "effective_input": context.effective_input, "as_of": context.as_of.isoformat(),
            "binding": context.authority.binding.model_dump(mode="json"),
            "field_evidence": [item.model_dump(mode="json") for item in context.authority.field_evidence],
            "confirmation": confirmation.model_dump(mode="json"),
            "data_view": view.model_dump(mode="json"),
            "manifest": manifest_payload(view.manifest),
            "verification": context.authority.verification.model_dump(mode="json")}


def consume_receipt(request: AnalysisPublicationRequest, receipt: AnalysisPublicationReceipt):
    """只接受匹配的后端回执；不执行保存、不更新指针、不复活历史回执。"""
    request = AnalysisPublicationRequest.model_validate(request.model_dump(mode="json"))
    receipt = AnalysisPublicationReceipt.model_validate(receipt.model_dump(mode="json"))
    if (request.operation_id, request.binding, request.result_digest) != (
            receipt.operation_id, receipt.binding, receipt.result_digest):
        raise ConsumptionError("PUBLICATION_RECEIPT_MISMATCH")
    return receipt.model_copy(deep=True)
