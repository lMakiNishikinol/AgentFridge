"""离线目录两步演示的调用方适配，不是后端可信确认或固定视图适配。"""
from copy import deepcopy
from fridge_bridge.contracts import digest
from .graph import build_analysis_agent
from .schemas import AnalysisInput, AnalysisResult, Catalog, StorageAdvice
from .leftovers import assess_leftovers
from .tools import build_catalog_tools


def analyse_choice(catalog: Catalog, raw_input: dict, *, choice: dict | None = None, nutrition_rag=None):
    if not isinstance(catalog, Catalog):
        raise ValueError('LOCAL_CATALOG_REQUIRED')
    catalog = catalog.model_copy(deep=True)
    raw = deepcopy(raw_input)
    value = AnalysisInput.model_validate(raw)
    effective = deepcopy(raw)
    selected = None
    status = 'not_selected'
    result = None
    if choice is not None:
        if (not isinstance(choice, dict) or set(choice) != {'record_id', 'reason'}
                or any(not isinstance(choice[key], str) or not choice[key].strip() for key in choice)):
            raise ValueError('EXPLICIT_CHOICE_REQUIRED')
        if value.nutrition_record_id and value.nutrition_record_id != choice['record_id']:
            raise ValueError('SELECTION_CONFLICT')
        records = [r for r in catalog.nutrition if r.record_id == choice['record_id']]
        if not records:
            status, missing = 'record_not_found', ['nutrition_record_id']
        elif value.food_state is None:
            status, missing = 'needs_input', ['food_state']
        elif records[0].food_state != value.food_state:
            status, missing = 'food_state_mismatch', ['food_state', 'nutrition_record_id']
        else:
            selected = records[0]
            status = 'selected_local_record'
            effective.update(food_name=selected.food_name, nutrition_record_id=selected.record_id)
        if selected is None:
            # A nutrition selection failure does not invalidate independent facts.
            label = StorageAdvice(label_expiry_date=value.label_expiry_date,
                                  sources=[value.label_source] if value.label_source is not None else [])
            if value.confirmed_leftover:
                label.notice += " 包装日期按原样保留；与剩菜建议窗口分别展示，不自动合成或延长任何适用期限。"
            result = AnalysisResult(request_id=value.request_id, food_name=value.food_name,
                                    mode=catalog.mode, status='needs_input', missing_fields=missing,
                                    weight_g=value.weight_g, storage_advice=label,
                                    leftover_advice=assess_leftovers(value) if value.confirmed_leftover else None)
    elif value.nutrition_record_id is not None:
        raise ValueError('EXPLICIT_CHOICE_REQUIRED')
    state = {} if result is not None else build_analysis_agent(
        build_catalog_tools(catalog), nutrition_rag=nutrition_rag).invoke({'input': effective})
    result = result or state['result']
    return {'mode': 'local_demo_not_backend_confirmation', 'backend_confirmed': False,
            'raw_input': raw, 'effective_input': effective, 'choice': deepcopy(choice),
            'selection_status': status, 'catalog_digest': digest(catalog.model_dump(mode='json')),
            'used_record': selected.model_dump(mode='json') if selected else None,
            'nutrition_suggestions': state['nutrition_suggestions'].model_dump(mode='json')
                if 'nutrition_suggestions' in state else None,
            'result': result.model_dump(mode='json')}
