"""文件两步调用层：摘要只防止误用旧选择，不提供可信确认或授权。"""
from copy import deepcopy
from fridge_bridge.analysis import capture_provided_fields
from fridge_bridge.contracts import digest
from .local_choice import analyse_choice
from .schemas import AnalysisInput, Catalog


def _facts(catalog, raw):
    effective = deepcopy(raw)
    effective.pop('nutrition_record_id', None)
    result = analyse_choice(Catalog(mode=catalog.mode), effective)
    result['raw_input'] = deepcopy(raw)
    return result


def discover(raw: dict, catalog_raw: dict) -> dict:
    if not isinstance(raw, dict) or not isinstance(catalog_raw, dict):
        raise ValueError('INPUT_AND_CATALOG_MUST_BE_OBJECTS')
    value = AnalysisInput.model_validate(raw)
    if 'as_of' not in raw:
        raise ValueError('FIXED_AS_OF_REQUIRED')
    catalog = Catalog.model_validate(catalog_raw)
    result = _facts(catalog, raw)
    result['catalog_digest'] = digest(catalog_raw)
    candidates = [record.model_dump(mode='json', include={'record_id','food_name','food_state','aliases'})
                  for record in catalog.nutrition
                  if value.food_state is None or record.food_state == value.food_state]
    session = {'schema_version': 'local-choice-files-v1', 'input_digest': digest(raw),
               'catalog_digest': digest(catalog_raw), 'raw_input': deepcopy(raw),
               'provided_fields': capture_provided_fields(raw), 'catalog_snapshot': deepcopy(catalog_raw),
               'candidates': candidates, 'candidate_origin': 'local_catalog_identity_only',
               'backend_confirmed': False, 'analysis': result}
    session['session_digest'] = digest(session)
    return session


def select(raw: dict, catalog_raw: dict, session: dict, choice: dict) -> dict:
    if not all(isinstance(value, dict) for value in (raw, catalog_raw, session, choice)):
        raise ValueError('INPUT_CATALOG_SESSION_CHOICE_MUST_BE_OBJECTS')
    catalog = Catalog.model_validate(catalog_raw)
    fallback = _facts(catalog, raw)
    fallback['provided_fields'] = capture_provided_fields(raw)
    fallback['choice'] = deepcopy(choice)
    fallback['current_catalog_digest'] = digest(catalog_raw)
    fallback['catalog_digest'] = digest(catalog_raw)
    fallback['catalog_snapshot'] = deepcopy(catalog_raw)
    fallback['original_session_digest'] = session.get('session_digest')
    payload = deepcopy(session)
    saved_digest = payload.pop('session_digest', None)
    if (payload.get('schema_version') != 'local-choice-files-v1'
            or digest(payload) != saved_digest
            or payload.get('input_digest') != digest(raw)
            or payload.get('catalog_digest') != digest(catalog_raw)
            or not isinstance(choice, dict) or choice.get('session_digest') != saved_digest):
        fallback.update(selection_status='stale_selection', regenerate_candidates=True)
        fallback['result']['missing_fields'] = sorted(set(fallback['result']['missing_fields'] + ['regenerate_candidates']))
        return fallback
    if (set(choice) != {'session_digest', 'record_id', 'reason'}
            or any(not isinstance(choice[key], str) or not choice[key].strip() for key in choice)):
        fallback.update(selection_status='invalid_selection', regenerate_candidates=False)
        fallback['result']['missing_fields'].append('explicit_choice')
        return fallback
    try:
        result = analyse_choice(catalog, raw, choice={key: choice[key] for key in ('record_id','reason')})
    except ValueError:
        fallback.update(selection_status='invalid_selection', regenerate_candidates=False)
        fallback['result']['missing_fields'].append('explicit_choice')
        return fallback
    result.update(provided_fields=capture_provided_fields(raw), session_digest=saved_digest,
                  catalog_snapshot=deepcopy(catalog_raw), catalog_digest=digest(catalog_raw),
                  regenerate_candidates=False)
    return result
