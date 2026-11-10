"""家庭熟菜保存的确定性判断；不让识图模型推断历史或编造保存期限。"""

from datetime import timedelta
from decimal import Decimal

from fridge_agents.analysis.schemas import AnalysisInput, LeftoverAdvice, Source

SOURCES = [
    Source(source_id="foodsafety_chill", title="FoodSafety.gov — Chill",
           url="https://www.foodsafety.gov/keep-food-safe/4-steps-to-food-safety",
           version="reviewed 2023-09-18; checked 2026-11-08"),
    Source(source_id="usfsis_leftovers", title="USDA FSIS — leftovers storage bulletin",
           url="https://content.govdelivery.com/accounts/USFSIS/bulletins/2222200",
           version="2018-12-12; checked 2026-11-08"),
]


def assess_leftovers(value: AnalysisInput) -> LeftoverAdvice:
    result = LeftoverAdvice(decision="needs_input", sources=SOURCES)
    history = value.leftover_history

    def reject(message):
        result.decision = "do_not_store"
        result.reasons = [message]
        return result

    # 已知的不利事实先处理，不被其他缺失字段掩盖。
    if history:
        if history.spoilage_reported is True:
            return reject("调用方报告变质迹象，建议丢弃，不通过冷藏或复热补救。")
        if history.room_minutes is not None:
            if history.room_minutes >= 120:
                return reject("累计室温放置已达到或超过 2 小时上限；按本策略保守处理，建议丢弃。")
            if (history.ambient_max_c is not None and history.ambient_max_c > 32
                    and history.room_minutes >= 60):
                return reject("环境曾高于 32℃，累计室温时长达到或超过 1 小时；建议丢弃。")
        # 年龄上限仅用于已确认适用的普通熟菜及完整、简单保存历史。
        # 其他条件缺失不抹去已知超限事实，但不能借此覆盖特殊食品或冷冻/解冻历史。
        if (value.food_state == "cooked" and history.cooked_at is not None
                and history.ordinary_cooked_dish_confirmed is True
                and history.fully_cooked_confirmed is True
                and history.history_complete is True
                and history.handling_pattern == "fresh_or_refrigerated"
                and value.as_of - history.cooked_at >= timedelta(days=4)):
            return reject("从原始烹调时间起已达到冷藏参考上限，不建议通过再次冷藏或冷冻延长期限。")
    if value.food_state != "cooked":
        result.missing_fields.append("food_state")
    if not history:
        result.missing_fields.append("leftover_history")
    else:
        for field in ["cooked_at", "room_minutes", "ambient_max_c", "history_complete",
                      "cold_chain_confirmed", "fully_cooked_confirmed", "ordinary_cooked_dish_confirmed",
                      "spoilage_reported", "handling_pattern"]:
            if getattr(history, field) is None:
                result.missing_fields.append(f"leftover_history.{field}")
        for field in ["history_complete", "cold_chain_confirmed", "fully_cooked_confirmed", "ordinary_cooked_dish_confirmed"]:
            if getattr(history, field) is False:
                result.missing_fields.append(f"leftover_history.{field}")
        if history.handling_pattern == "other":
            result.missing_fields.append("supported_handling_history")
    if value.storage not in {"fridge", "freezer"}:
        result.missing_fields.append("storage")
    if value.temperature_c is None:
        result.missing_fields.append("temperature_c")
    elif ((value.storage == "fridge" and not Decimal("0") <= value.temperature_c <= Decimal("4"))
          or (value.storage == "freezer" and value.temperature_c > Decimal("-18"))):
        result.missing_fields.append("suitable_storage_temperature")
        result.reasons.append("目标设备温度不满足本策略条件，应调整设备或更换合适设备；这不等于食物已变质。")
    result.missing_fields = sorted(set(result.missing_fields))
    if result.missing_fields:
        return result
    # 首版用烹调完成时刻保守起算，不将重新放入冰箱当作新起点。
    try:
        earliest = history.cooked_at + timedelta(days=3)
        latest = history.cooked_at + timedelta(days=4)
    except OverflowError:
        result.missing_fields = ["representable_cooked_at"]
        return result
    result.decision = "conditional_storage"
    result.reasons = ["在所确认的烹调和保存历史成立的前提下，可按目标方式保存；请分装至浅容器、覆盖并及时冷却，避免等待整锅在室温下完全凉透。"]
    if value.storage == "fridge":
        result.recommended_use_by_min = earliest
        result.recommended_use_by_max = latest
        result.remaining_hours_max = Decimal(str((latest - value.as_of).total_seconds())) / Decimal("3600")
    else:
        # 不把冷冻质量窗口当作食品安全到期日，也不武断换算月数为天数。
        result.missing_fields = ["freezer_quality_duration_reference"]
        result.reasons.append("可考虑冷冻，但首版未录入通用冷冻质量期限，暂不返回冷冻截止日期。")
    return result
