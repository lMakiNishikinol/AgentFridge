"""② 的内部图：校验 → 查询工具 → 计算 → 保存规则 → 汇总。

营养数值由可追溯资料与确定性计算产生。首版不让大模型自由生成营养数字。
"""

from datetime import UTC, datetime, timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from fridge_agents.analysis.schemas import (
    AnalysisInput, AnalysisResult, LeftoverAdvice, NutritionRecord, StorageAdvice, StorageRule,
)
from fridge_agents.analysis.tools import AnalysisTools
from fridge_agents.analysis.rag.chain import FoodRagService, query_from_analysis
from fridge_agents.errors import AgentError
from fridge_agents.analysis.leftovers import assess_leftovers
from fridge_agents.analysis.nutrition import calculate_portion, legacy_values, to_analysis_values
from fridge_agents.analysis.nutrition_rag import NutritionRagClient, NutritionSuggestions


class AnalysisState(TypedDict, total=False):
    input: AnalysisInput | dict
    nutrition_records: list[NutritionRecord]
    storage_rules: list[StorageRule]
    leftover_assessment: LeftoverAdvice | None
    result: AnalysisResult
    trace: list[str]
    nutrition_suggestions: NutritionSuggestions
    context: object
    snapshot: dict
    confirmation_status: str
    selections: dict


def build_analysis_agent(tools: AnalysisTools, rag_service: FoodRagService | None = None, *, clock=None, nutrition_rag: NutritionRagClient | None = None):
    """独立子图；工具可替换为未来团队提供的 LangChain/MCP 查询工具。"""
    if rag_service is not None and rag_service.mode != tools.mode:
        raise ValueError("不能混用真实资料与 fixture 索引")

    if nutrition_rag is not None and tools.mode != "reference":
        raise ValueError("不能混用 fixture 与营养 RAG")

    def new_result(state: AnalysisState, status: str, **fields) -> AnalysisResult:
        """各成功/失败分支保留已校验的包装证据与独立保存判断。"""
        value = state["input"]
        label = StorageAdvice(label_expiry_date=value.label_expiry_date,
                              sources=[value.label_source] if value.label_source is not None else [])
        if value.confirmed_leftover:
            label.notice += " 包装日期按原样保留；与剩菜建议窗口分别展示，不自动合成或延长任何适用期限。"
        assessment = state["leftover_assessment"]
        return AnalysisResult(request_id=value.request_id, food_name=value.food_name,
                              mode=tools.mode, status=status, weight_g=value.weight_g,
                              storage_advice=label,
                              leftover_advice=assessment.model_copy(deep=True) if assessment is not None else None,
                              input_snapshot=state.get("snapshot"),
                              confirmation_status=state.get("confirmation_status"),
                              **fields)

    def check_input(state: AnalysisState):
        try:
            extra = {}
            if tools.context is not None:
                from .handoff import input_snapshot, validate_context
                context, confirmation = validate_context(tools.context, state.get("input"),
                                                        now=(clock or (lambda: datetime.now(UTC)))())
                extra = {"context": context, "snapshot": input_snapshot(context, confirmation),
                         "confirmation_status": confirmation.status}
            value = AnalysisInput.model_validate(state.get("input"))
            # 在依赖资料工具之前计算独立判断；工具/营养失败不能抹去已知不利事实。
            return {"input": value,
                    "leftover_assessment": assess_leftovers(value) if value.confirmed_leftover else None,
                    "trace": ["check_input"], **extra}
        except ValueError as exc:
            from .handoff import ConsumptionError
            code = exc.code if isinstance(exc, ConsumptionError) else "INVALID_INPUT"
            missing = exc.fields if isinstance(exc, ConsumptionError) else []
            return {"result": AnalysisResult(mode=tools.mode, status="error", missing_fields=missing,
                                              error=AgentError(code=code, message="食品分析输入或可信上下文校验失败")),
                    "trace": ["check_input"]}

    def lookup(state: AnalysisState):
        value = state["input"]
        try:
            # 调用的确实是 LangChain StructuredTool，不是普通函数伪装的工具名。
            nutrition = tools.nutrition_lookup.invoke({"food_name": value.food_name})
            storage = tools.storage_lookup.invoke({"food_name": value.food_name})
            if "context" in state:
                from fridge_bridge.contracts import canonical
                from .handoff import ConsumptionError
                from .references import select_records
                context = state["context"]
                manifest = context.handoff.data_view.manifest
                if (canonical(nutrition) != canonical([item.model_dump(mode="json") for item in manifest.nutrition_records])
                        or canonical(storage) != canonical([item.model_dump(mode="json") for item in manifest.storage_rules])):
                    raise ConsumptionError("QUERY_VIEW_MISMATCH")
                selections = {"nutrition": select_records(context, value, "nutrition")}
                # 剩菜走独立策略，不让不适用的通用规则选择阻断它。
                if not value.confirmed_leftover:
                    selections["storage"] = select_records(context, value, "storage")
                return {"selections": selections, "trace": [*state["trace"], "lookup_sources"]}
            records = [NutritionRecord.model_validate(item) for item in nutrition]
            rules = [StorageRule.model_validate(item) for item in storage]
            if any(value.food_name not in [item.food_name, *item.aliases] for item in records):
                raise ValueError("工具返回其他食品的营养资料")
            if any(item.food_name != value.food_name for item in rules):
                raise ValueError("工具返回其他食品的保存规则")
            return {"nutrition_records": records, "storage_rules": rules,
                    "trace": [*state["trace"], "lookup_sources"]}
        except Exception as exc:
            from .handoff import ConsumptionError
            code = exc.code if isinstance(exc, ConsumptionError) else "SOURCE_TOOL_FAILED"
            # 工具异常不转换成“没有资料”，也不将第三方异常原文暴露到输出。
            return {"result": new_result(state, "error",
                                         error=AgentError(code=code, message="资料查询工具失败或返回了无效数据")),
                    "trace": [*state["trace"], "lookup_sources"]}

    def calculate(state: AnalysisState):
        value = state["input"]
        if "context" in state:
            from dataclasses import asdict
            from fridge_nutrition import NutritionError, Versions
            from .references import display_sources
            selection = state["selections"]["nutrition"]
            result = new_result(state, "needs_input")
            result.reference_queries = {kind: {"status": choice.status, "candidates": choice.candidates,
                                                "missing_fields": choice.missing_fields}
                                        for kind, choice in state["selections"].items()}
            result.missing_fields = list(selection.missing_fields)
            if value.weight_g is None:
                result.missing_fields.append("weight_g")
            if selection.selected is not None:
                record = selection.selected
                result.nutrition_record_id = record.ref.id
                result.nutrition_sources = display_sources(state["context"], record)
                nutrients = record.record["nutrients"]
                if value.weight_g is None:
                    # A known reference does not need a portion weight to be displayed.
                    try:
                        result.nutrition_per_100g = to_analysis_values(nutrients)
                    except NutritionError as exc:
                        result.status = "error"
                        result.error = AgentError(code=exc.detail.code, message="多个营养字段映射到同一项")
                    except ValueError:
                        result.status = "error"
                        result.error = AgentError(code="INVALID_NUTRITION_REFERENCE",
                                                  message="营养资料字段不符合支持的明确格式")
                # 源记录原始值直接传核心；不从Decimal模型或旧结果回算。
                else:
                    policies = state["context"].handoff.data_view.manifest.policies
                    calculation = calculate_portion(nutrients, state["context"].effective_input["weight_g"],
                        item_ref=str(state["context"].authority.binding.food_index),
                        food_ref=value.food_id, versions=Versions(**policies.model_dump()))
                    result.calculation_versions = asdict(calculation.versions)
                    result.nutrition_for_weight = to_analysis_values(calculation.nutrients)
                    if calculation.error:
                        result.status = "error"
                        result.calculation_error = asdict(calculation.error)
                        result.error = AgentError(code=calculation.error.code, message="营养资料无法按指定策略计算")
                    else:
                        result.nutrition_per_100g = to_analysis_values(nutrients)
                        result.missing_fields.extend(calculation.missing_fields)
            return {"result": result, "trace": [*state["trace"], "calculate_nutrition"]}
        missing = []
        if value.food_state is None:
            missing.append("food_state")
        if value.weight_g is None:
            missing.append("weight_g")
        candidates = [item for item in state["nutrition_records"]
                      if value.food_state is not None and item.food_state == value.food_state]
        if value.nutrition_record_id:
            candidates = [item for item in candidates if item.record_id == value.nutrition_record_id]
        result = new_result(state, "needs_input",
                            nutrition_candidates=[item.record_id for item in candidates])
        if len(candidates) != 1:
            missing.append("nutrition_record_id" if len(candidates) > 1 else "nutrition_reference")
        else:
            record = candidates[0]
            result.nutrition_record_id = record.record_id
            result.nutrition_per_100g = record.nutrients
            result.nutrition_sources = [record.source]
            # 缺失字段逐项保留 null；有明确依据的 0 则保留 0。
            for key, number in record.nutrients.model_dump().items():
                if number is None:
                    missing.append(f"nutrition.{key}")
            if value.weight_g is not None:
                from dataclasses import asdict
                calculation = calculate_portion(legacy_values(record.nutrients), format(value.weight_g, "f"),
                                                item_ref=value.request_id, food_ref=record.record_id)
                result.calculation_versions = asdict(calculation.versions)
                if calculation.error:
                    result.status = "error"
                    result.calculation_error = asdict(calculation.error)
                    result.error = AgentError(code="INVALID_NUTRITION_CALCULATION", message="营养参考值与重量超出可计算范围")
                    result.missing_fields = missing
                    return {"result": result, "trace": [*state["trace"], "calculate_nutrition"]}
                result.nutrition_for_weight = to_analysis_values(calculation.nutrients)
        result.missing_fields = missing
        return {"result": result, "trace": [*state["trace"], "calculate_nutrition"]}

    def advise_storage(state: AnalysisState):
        value, result = state["input"], state["result"].model_copy(deep=True)
        if value.confirmed_leftover:
            advice = result.leftover_advice
            if advice.missing_fields:
                result.missing_fields.extend(advice.missing_fields)
            result.missing_fields = sorted(set(result.missing_fields))
            result.status = "needs_input" if result.missing_fields else "ready"
            # 剩菜专用规则与原来的按名称查表互斥，避免两套期限相互矛盾。
            return {"result": result, "trace": [*state["trace"], "leftover_storage_guidance"]}
        if "context" in state:
            from .handoff import ConsumptionError
            from .references import storage_from_record
            selection = state["selections"]["storage"]
            if value.food_state == "cooked" and state.get("confirmation_status") == "unknown":
                result.missing_fields.append("leftover_confirmation")
                result.missing_fields = sorted(set(result.missing_fields))
                result.status = "needs_input"
                return {"result": result, "trace": [*state["trace"], "storage_guidance"]}
            result.missing_fields.extend(selection.missing_fields)
            try:
                if selection.selected:
                    advice, missing = storage_from_record(state["context"], value, selection.selected)
                    result.missing_fields.extend(missing)
                    if advice:
                        result.storage_advice = advice
            except (ValueError, ArithmeticError) as exc:
                result.status = "error"
                result.error = AgentError(code=exc.code if isinstance(exc, ConsumptionError) else "INVALID_STORAGE_RULE",
                                          message="保存规则不符合支持的明确格式")
                return {"result": result, "trace": [*state["trace"], "storage_guidance"]}
            result.missing_fields = sorted(set(result.missing_fields))
            result.status = "needs_input" if result.missing_fields else "ready"
            return {"result": result, "trace": [*state["trace"], "storage_guidance"]}
        advice = StorageAdvice(label_expiry_date=value.label_expiry_date)
        if value.label_source is not None:
            advice.sources.append(value.label_source)
        missing = result.missing_fields
        for field in ["food_state", "storage", "temperature_c", "opened"]:
            if getattr(value, field) is None:
                missing.append(field)
        rules = [rule for rule in state["storage_rules"]
                 if value.food_state == rule.food_state and value.storage == rule.storage
                 and value.opened is not None and value.opened == rule.opened
                 and value.temperature_c is not None
                 and rule.min_temperature_c <= value.temperature_c <= rule.max_temperature_c]
        if len(rules) != 1:
            missing.append("storage_rule_selection" if len(rules) > 1 else "storage_reference")
        else:
            rule = rules[0]
            anchor = getattr(value, rule.anchor)
            if anchor is None:
                missing.append(rule.anchor)
            else:
                try:
                    earliest = anchor + timedelta(days=rule.min_days)
                    latest = anchor + timedelta(days=rule.max_days)
                except OverflowError:
                    result.status = "error"
                    result.error = AgentError(code="INVALID_STORAGE_WINDOW", message="保存规则与起算时间超出可表示的日期范围")
                    result.storage_advice = advice
                    result.missing_fields = sorted(set(missing))
                    return {"result": result, "trace": [*state["trace"], "storage_guidance"]}
                advice.rule_id = rule.rule_id
                advice.recommended_use_by_min = earliest
                advice.recommended_use_by_max = latest
                advice.sources.append(rule.source)
        result.storage_advice = advice
        result.missing_fields = sorted(set(missing))
        result.status = "needs_input" if result.missing_fields else "ready"
        return {"result": result, "trace": [*state["trace"], "storage_guidance"]}

    def retrieve_guidance(state: AnalysisState):
        value, result = state["input"], state["result"].model_copy(deep=True)
        query = query_from_analysis(value)
        result.rag = rag_service.invoke(query)
        if result.rag.error:
            result.status, result.error = "error", result.rag.error
        elif result.rag.status != "answered":
            result.status = "needs_input"
            result.missing_fields = sorted(set(result.missing_fields +
                [f"rag.{field}" for field in (result.rag.missing_fields or ["document_evidence"])]))
        # 文档解释不自动变成可计算的保存规则，不抹去原有缺失项。
        return {"result": result, "trace": [*state["trace"], "retrieve_and_cite_guidance"]}

    def suggest_nutrition(state: AnalysisState):
        value = state["input"]
        return {"nutrition_suggestions": nutrition_rag.suggest(value.food_name, value.food_state),
                "trace": [*state["trace"], "suggest_nutrition"]}

    def after_lookup(state: AnalysisState):
        if "result" in state:
            return "stop"
        value = state["input"]
        if (nutrition_rag is not None and "context" not in state
                and value.nutrition_record_id is None and not any(
            value.food_state is None or record.food_state == value.food_state
            for record in state["nutrition_records"]
        )):
            return "suggest"
        return "next"

    graph = StateGraph(AnalysisState)
    for name, node in [("check_input", check_input), ("lookup", lookup),
                       ("calculate", calculate), ("storage", advise_storage)]:
        graph.add_node(name, node)
    graph.add_edge(START, "check_input")
    graph.add_conditional_edges("check_input", lambda s: "stop" if "result" in s else "next",
                                {"stop": END, "next": "lookup"})
    lookup_routes = {"stop": END, "next": "calculate"}
    if nutrition_rag is not None:
        graph.add_node("suggest_nutrition", suggest_nutrition)
        graph.add_edge("suggest_nutrition", "calculate")
        lookup_routes["suggest"] = "suggest_nutrition"
    graph.add_conditional_edges("lookup", after_lookup, lookup_routes)
    graph.add_conditional_edges("calculate", lambda s: "stop" if s["result"].error else "next",
                                {"stop": END, "next": "storage"})
    if rag_service is not None:
        graph.add_node("rag", retrieve_guidance)
        graph.add_conditional_edges("storage", lambda s: "stop" if (s["result"].error or
            s["result"].leftover_advice is not None and s["result"].leftover_advice.decision != "conditional_storage") else "next",
                                    {"stop": END, "next": "rag"})
        graph.add_edge("rag", END)
    else:
        graph.add_edge("storage", END)
    return graph.compile(name="food_analysis_agent")
