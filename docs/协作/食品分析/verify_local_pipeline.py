"""Two installed Python environments; supports merged or split checkouts, no DB."""
import json
import runpy
import sys
from copy import deepcopy
from pathlib import Path

import argparse
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('phase', choices=['generate', 'receive'])
parser.add_argument('--workspace-root', type=Path, required=True)
parser.add_argument('--output-dir', type=Path, required=True)
args = parser.parse_args()
ROOT = args.workspace_root.resolve()
if not args.output_dir.resolve().is_relative_to(ROOT):
    raise ValueError('Output directory must be inside workspace root')
args.output_dir.mkdir(parents=True, exist_ok=True)
HERE = args.output_dir.resolve()
if (ROOT / 'apps/agents').is_dir() and (ROOT / 'apps/backend').is_dir():
    AGENT = BACKEND = ROOT
else:
    AGENT = ROOT / 'AgentFridge-b-analysis-consumption'
    BACKEND = ROOT / 'AgentFridge-b-analysis-data-dto-compat'
if not (AGENT / 'apps/agents').is_dir() or not (BACKEND / 'apps/backend').is_dir():
    raise ValueError('Workspace must contain the merged repository or both split checkouts')
CAPTURE = HERE / 'fresh-analysis-cases.json'


def generate():
    helpers = runpy.run_path(str(AGENT / 'apps/agents/tests/test_analysis_consumption.py'))
    cases = {}
    for name in ('partial_nutrition', 'unique_storage_rule', 'complete_nutrition'):
        payload = helpers['payload'].__wrapped__()
        # Bind the synthetic context to OfflineRepo's actual synthetic observation body.
        observation_digest = helpers['bridge'].digest({'items': [{'name': '示例'}]})
        for binding in (payload['authority']['binding'], payload['handoff']['candidate']['binding'],
                        payload['handoff']['data_view']['manifest']['binding']):
            binding['observation_digest'] = observation_digest
        if name == 'unique_storage_rule':
            helpers['storage_selection'](payload, [helpers['condition'](opened=False),
                                                  helpers['condition'](opened=True)],
                                         stored_at='2026-11-09T08:00:00Z')
            for entry in payload['handoff']['data_view']['manifest']['storage_rules']:
                entry['record'].update(anchor='stored_at', min_days=1, max_days=2)
            payload['authority']['raw_request'] = deepcopy(payload['effective_input'])
            payload['authority']['provided_fields'] = helpers['bridge'].capture_provided_fields(
                payload['authority']['raw_request'])
            helpers['evidence'](payload)
        if name == 'complete_nutrition':
            record = payload['handoff']['data_view']['manifest']['nutrition_records'][0]['record']
            for field in ('protein_g', 'fat_g', 'carbs_g', 'sodium_mg'):
                record['nutrients'][field] = '0.0000'
            record['nutrients']['fiber_g'] = '1.5000'
        helpers['rehash'](payload)
        output = helpers['run'](payload).model_dump(mode='json')
        assert output['error'] is None, output['error']
        assert output['nutrition_for_weight']['energy_kcal'] == '62.50'
        if name == 'unique_storage_rule':
            assert output['reference_queries']['storage']['status'] == 'matched'
            assert output['storage_advice']['rule_id'] == 'storage-0'
        if name == 'complete_nutrition':
            assert output['nutrition_for_weight']['fat_g'] == '0.00'
            assert output['nutrition_for_weight']['fiber_g'] == '3.75'
        cases[name] = {'context': payload, 'result': output}
    CAPTURE.write_text(json.dumps({'fixture_only': True, 'cases': cases},
                                  ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'generated_now': len(cases), 'capture': str(CAPTURE)}))


def receive():
    # Backend is a source-run application (uv package=false). Shared contracts,
    # nutrition-core and agents still come from their installed distributions.
    sys.path.insert(0, str(BACKEND / 'apps/backend'))
    from sqlalchemy.engine import Engine
    import psycopg
    def forbidden(*args, **kwargs):
        raise AssertionError('REAL_DATABASE_FORBIDDEN')
    Engine.connect = forbidden
    psycopg.connect = forbidden
    helpers = runpy.run_path(str(BACKEND / 'apps/backend/tests/analysis_data/test_analysis_output.py'))
    from app.analysis_data.models import AnalysisResult
    from app.analysis_data.schemas import ResultSubmission, canonical_digest
    from app.analysis_data.service import AnalysisDataService, BlockedOperation, ServiceIdentity
    from tests.analysis_data.test_service import OfflineRepo, OfflineAuthority
    capture = json.loads(CAPTURE.read_text(encoding='utf-8'))
    assert capture['fixture_only'] is True
    checks = []
    for name, case in capture['cases'].items():
        submission = helpers['receive'](case)
        repo = OfflineRepo(case['context']['handoff']['data_view'], submission.binding,
                           submission.expected, submission.frozen_input)
        view = repo.views.pop('view')
        view.id = submission.data_view_ref
        repo.views[view.id] = view
        repo.result = lambda home, ref: next((r for r in repo.staged
            if isinstance(r, AnalysisResult) and (r.household_id, r.id) == (home, ref)), None)
        service = AnalysisDataService(repo, authority=OfflineAuthority())
        identity = ServiceIdentity(submission.binding.household_id, 'offline-coordinator')
        permission = submission.expected.model_copy(update={'authority_ref': 'archive-grant'})
        receipt = service.archive_analysis_result(identity, submission, archive_authority=permission)
        restored = service.read_analysis_snapshot(identity, receipt['result_ref'], read_authority=permission)
        assert restored['snapshot']['payload'] == case['result']
        assert restored['currentness_checked'] is False
        assert restored['result_digest'] == canonical_digest(case['result'])
        replay = service.archive_analysis_result(identity, submission, archive_authority=permission)
        assert replay['idempotent_hit'] is True
        assert len(repo.staged) == 1 and repo.current is None
        changed = submission.snapshot_payload()
        changed['payload']['nutrition_for_weight']['fiber_g'] = '99.00'
        changed['payload_digest'] = canonical_digest(changed['payload'])
        try:
            service.archive_analysis_result(identity, ResultSubmission.model_validate(changed),
                                             archive_authority=permission)
        except BlockedOperation as exc:
            assert 'IDEMPOTENCY_CONFLICT' in exc.reason_codes
        else:
            raise AssertionError('Changed result accepted for original operation')
        try:
            AnalysisDataService(repo).read_analysis_snapshot(identity, receipt['result_ref'],
                                                            read_authority=permission)
        except BlockedOperation as exc:
            assert 'UNVERIFIABLE' in exc.reason_codes
        else:
            raise AssertionError('Read accepted without authority implementation')
        checks.append({'case': name, 'archive_read_exact': True, 'replay_idempotent': True,
                       'changed_result_rejected': True, 'unverified_read_blocked': True,
                       'current_pointer_unchanged': True})
    report = {'mode': 'fresh_two_environment_offline_pipeline', 'checks': checks,
              'database_used': False, 'real_authority_verified': False,
              'notice': 'Synthetic inputs and in-memory repository; not SQL, transaction or live integration evidence.'}
    path = HERE / 'fresh-analysis-pipeline.result.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'cases_passed': len(checks), 'report': str(path)}))


if __name__ == '__main__':
    {'generate': generate, 'receive': receive}[args.phase]()
