"""固定v2视图的内部选择器；目录身份、资料适用性和查询失败分别处理。"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from fridge_bridge.analysis import FrozenRecord
from fridge_bridge.contracts import canonical

from .handoff import AnalysisContext, ConsumptionError
from .schemas import AnalysisInput, Source, StorageAdvice

SELECTORS = ("food_id", "food_state", "brand", "product_sku", "recipe_id", "food_part", "edible_portion")


@dataclass
class Selection:
    status: str
    selected: FrozenRecord | None = None
    candidates: list[dict] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)


def _storage_conditions(record: dict, value: AnalysisInput, missing: list, reasons: list):
    """先筛选保存条件；其他缺项不能掩盖已知不匹配，不改变规则温区。"""
    conditions = record.get("conditions")
    if conditions is None:
        conditions = {}
    if not isinstance(conditions, dict):
        raise ConsumptionError("INVALID_STORAGE_RULE")
    for name in ("storage", "opened"):
        expected, actual = conditions.get(name), getattr(value, name)
        if expected is None:
            missing.append(f"storage_rule.conditions.{name}")
        elif ((name == "opened" and type(expected) is not bool)
              or (name == "storage" and (not isinstance(expected, str)
                                          or expected not in {"fridge", "freezer", "room"}))):
            raise ConsumptionError("INVALID_STORAGE_RULE")
        elif actual is not None and expected != actual:
            reasons.append(f"CONDITION_MISMATCH:{name}")
        if actual is None:
            missing.append(name)
    bounds = {}
    for name in ("min_temperature_c", "max_temperature_c"):
        raw = conditions.get(name)
        if raw is None:
            missing.append(f"storage_rule.conditions.{name}")
            continue
        # JSON数值不经float重新解释；内部规则温度允许整数或原始定点字符串。
        if type(raw) not in {str, int}:
            raise ConsumptionError("INVALID_STORAGE_RULE")
        try:
            number = Decimal(raw)
        except (InvalidOperation, ValueError) as exc:
            raise ConsumptionError("INVALID_STORAGE_RULE") from exc
        if not number.is_finite():
            raise ConsumptionError("INVALID_STORAGE_RULE")
        bounds[name] = number
    low, high = bounds.get("min_temperature_c"), bounds.get("max_temperature_c")
    if low is not None and high is not None and low > high:
        raise ConsumptionError("INVALID_STORAGE_RULE")
    temperature = value.temperature_c
    if temperature is None:
        missing.append("temperature_c")
    elif (low is not None and temperature < low) or (high is not None and temperature > high):
        reasons.append("CONDITION_MISMATCH:temperature_c")


def select_records(context: AnalysisContext, value: AnalysisInput, kind: str) -> Selection:
    manifest = context.handoff.data_view.manifest
    records = manifest.nutrition_records if kind == "nutrition" else manifest.storage_rules
    requested = value.nutrition_record_id if kind == "nutrition" else value.storage_rule_id
    if requested and not any(item.ref.id == requested for item in records):
        raise ConsumptionError("REFERENCE_NOT_IN_VIEW", [f"{kind}_record_id"])
    result, eligible, pending = Selection("missing"), [], []
    if context.handoff.candidate.eligibility != "eligible":
        result.missing_fields = context.handoff.candidate.missing_fields or ["candidate_eligibility"]
        return result
    for item in records:
        if requested and item.ref.id != requested:
            continue
        missing, reasons = [], []
        record = item.record
        if kind == "nutrition" and record.get("basis", {}).get("kind") != "per_100g":
            reasons.append("BUSINESS_BASIS_NOT_SUPPORTED")
        for name in SELECTORS:
            # any必须来自资料显式声明；缺少资料条件不等于任意适用。
            condition = record.get("applicability", {}).get(name)
            if condition == {"mode": "any"} and name != "food_id":
                continue
            expected = record.get(name)
            if isinstance(condition, dict) and condition.get("mode") == "exact":
                expected = condition.get("value")
            actual = getattr(value, name)
            if expected is None or actual is None:
                missing.append(name if actual is None else f"reference.applicability.{name}")
            elif canonical(expected) != canonical(actual):
                reasons.append(f"CONDITION_MISMATCH:{name}")
        if kind == "storage":
            _storage_conditions(record, value, missing, reasons)
        status = "ineligible" if reasons else "needs_input" if missing else "eligible"
        result.candidates.append({"ref": item.ref.model_dump(mode="json"), "eligibility": status,
                                  "missing_fields": missing, "reasons": reasons,
                                  "assessment_version": "analysis-reference-selection-v2"})
        if status == "eligible":
            eligible.append(item)
        elif status == "needs_input":
            pending.extend(missing)
    if len(eligible) > 1:
        result.status = "ambiguous"
        result.missing_fields = [f"{kind}_reference_selection"]
    elif pending:
        result.missing_fields = sorted(set(pending))
    elif len(eligible) == 1:
        result.status, result.selected = "matched", eligible[0]
    else:
        result.missing_fields = [f"{kind}_reference"]
    return result


def display_sources(context: AnalysisContext, record: FrozenRecord) -> list[Source]:
    """完整来源永远在快照中；旧展示字段只映射明确具备元数据的来源。"""
    sources = {canonical(item.ref.model_dump(mode="json")): item for item in
               context.handoff.data_view.manifest.source_versions}
    output = []
    for ref in record.record["source_refs"]:
        source = sources[canonical(ref)]
        body = source.record
        if body.get("title") and body.get("url"):
            try:
                output.append(Source(source_id=source.ref.id, title=body["title"], url=body["url"],
                                     version=canonical(source.ref.version)))
            except ValueError:
                # 原始完整来源仍在快照；展示模型不应使独立保存结论丢失。
                continue
    return output


def storage_from_record(context: AnalysisContext, value: AnalysisInput, record: FrozenRecord):
    """只消费明确的旧规则字段；未知期限表达不推算、不改安全阈值。"""
    body = record.record
    conditions = body.get("conditions", {})
    required = ("storage", "opened", "min_temperature_c", "max_temperature_c")
    missing = [f"storage_rule.conditions.{name}" for name in required if name not in conditions]
    missing += [f"storage_rule.{name}" for name in ("anchor", "min_days", "max_days") if name not in body]
    missing += [name for name in ("storage", "opened", "temperature_c") if getattr(value, name) is None]
    if missing:
        return None, missing
    if (type(conditions["opened"]) is not bool or conditions["storage"] not in {"fridge", "freezer", "room"}
            or not isinstance(body["anchor"], str)
            or body["anchor"] not in {"stored_at", "opened_at"}
            or any(type(body[name]) is not int or body[name] < 0 for name in ("min_days", "max_days"))
            or body["min_days"] > body["max_days"]
            or body["anchor"] == "opened_at" and conditions["opened"] is not True):
        raise ConsumptionError("INVALID_STORAGE_RULE")
    low, high = Decimal(str(conditions["min_temperature_c"])), Decimal(str(conditions["max_temperature_c"]))
    if not low.is_finite() or not high.is_finite() or low > high:
        raise ConsumptionError("INVALID_STORAGE_RULE")
    if (conditions["storage"] != value.storage or conditions["opened"] != value.opened
            or not low <= value.temperature_c <= high):
        return None, ["applicable_storage_rule"]
    anchor: datetime | None = getattr(value, body["anchor"])
    if anchor is None:
        return None, [body["anchor"]]
    try:
        advice = StorageAdvice(label_expiry_date=value.label_expiry_date, rule_id=record.ref.id,
                               recommended_use_by_min=anchor + timedelta(days=body["min_days"]),
                               recommended_use_by_max=anchor + timedelta(days=body["max_days"]),
                               sources=display_sources(context, record))
    except OverflowError as exc:
        raise ConsumptionError("INVALID_STORAGE_WINDOW") from exc
    if value.label_source:
        advice.sources.insert(0, value.label_source)
    return advice, []
