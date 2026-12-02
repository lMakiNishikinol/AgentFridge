"""Five offline food-analysis cases through the existing orchestration tool."""
import json
import sys
from pathlib import Path
from unittest.mock import Mock

from langchain.tools import tool

from fridge_agents.analysis.graph import build_analysis_agent
from fridge_agents.analysis.schemas import Catalog
from fridge_agents.analysis.tools import AnalysisTools, build_catalog_tools
from fridge_agents.orchestration.tools import build_orchestration_tools


def run():
    directory = Path(__file__).resolve().with_name("food_analysis_joint")
    raw = json.loads((directory / 'input.json').read_text(encoding='utf-8'))
    records = json.loads((directory / 'catalog.json').read_text(encoding='utf-8'))
    catalog = Catalog.model_validate(records)
    ambiguous = catalog.model_copy(deep=True)
    ambiguous.nutrition.append(ambiguous.nutrition[0].model_copy(update={'record_id': 'fixture_second'}))

    @tool
    def unavailable(food_name: str) -> list[dict]:
        """Simulate a failing local nutrition lookup."""
        raise RuntimeError('synthetic lookup failure')

    normal = build_catalog_tools(catalog)
    failure = AnalysisTools(unavailable, normal.storage_lookup, normal.mode)
    cases = [('normal', normal, {}, True), ('skip', normal, {}, False),
             ('missing_weight', normal, {'weight_g': None}, True),
             ('ambiguous', build_catalog_tools(ambiguous), {}, True),
             ('lookup_failure', failure, {}, True)]
    report = {}
    for name, tools, changes, requested in cases:
        request = raw | changes | {'request_id': 'joint-' + name}
        agent = Mock(wraps=build_analysis_agent(tools))
        analyze = build_orchestration_tools(Mock(), agent).analyze
        output = analyze.invoke({'request': request}) if requested else None
        assert agent.invoke.call_count == int(requested)
        report[name] = {'input': request, 'analysis_requested': requested,
                        'analysis_calls': agent.invoke.call_count,
                        'skip_reason': None if requested else 'analysis_not_requested',
                        'result': output.model_dump(mode='json') if output is not None else None}
    results = {name: case['result'] for name, case in report.items()}
    assert results['normal']['status'] == 'ready'
    assert results['normal']['nutrition_for_weight']['energy_kcal'] == '250.00'
    for name, missing in [('missing_weight', 'weight_g'), ('ambiguous', 'nutrition_record_id')]:
        assert results[name]['status'] == 'needs_input'
        assert missing in results[name]['missing_fields']
        assert results[name]['nutrition_for_weight'] is None
    assert len(results['ambiguous']['nutrition_candidates']) == 2
    assert results['lookup_failure']['status'] == 'error'
    assert results['lookup_failure']['error']['code'] == 'SOURCE_TOOL_FAILED'
    assert results['lookup_failure']['nutrition_for_weight'] is None
    return {'mode': 'synthetic_offline', 'cases': report}


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps(run(), ensure_ascii=False, indent=2))
