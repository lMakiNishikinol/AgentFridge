"""Two installed Python environments; supports merged or split checkouts, no DB."""
import json
import importlib.util
import runpy
import sys
import os
import subprocess
import uuid
from datetime import datetime, timezone
from copy import deepcopy
from pathlib import Path

import argparse
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('phase', choices=['run', 'edge', 'vision', 'catalog', 'generate', 'receive'])
parser.add_argument('--with-edge', action='store_true', help='Prepend synthetic edge packet adaptation')
parser.add_argument('--workspace-root', type=Path, required=True)
parser.add_argument('--output-dir', type=Path, required=True)
parser.add_argument('--agent-python', type=Path)
parser.add_argument('--backend-python', type=Path)
parser.add_argument('--stage-timeout', type=float, default=120)
args = parser.parse_args()
ROOT = args.workspace_root.resolve()
if ROOT.drive.upper() == 'C:':
    raise ValueError('Workspace must not be on C drive')
if not args.output_dir.resolve().is_relative_to(ROOT):
    raise ValueError('Output directory must be inside workspace root')
if not 0 < args.stage_timeout <= 3600:
    raise ValueError('Stage timeout must be positive and at most 3600 seconds')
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
VISION_CAPTURE = HERE / 'fresh-vision-cases.json'
CATALOG_CAPTURE = HERE / 'fresh-catalog-cases.json'
EDGE_CAPTURE = HERE / 'fresh-edge-adapter.json'


def run_pipeline():
    """Launch installed environments without shell or production connections."""
    run_dir = (HERE / 'runs' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
                               + '-' + uuid.uuid4().hex)).resolve()
    if not run_dir.is_relative_to(ROOT) or run_dir.drive.upper() == 'C:':
        raise ValueError('Run output must remain inside workspace')
    run_dir.mkdir(parents=True, exist_ok=False)
    summary_path = run_dir / 'summary.json'
    summary = {'status': 'running', 'mode': 'offline_demo', 'fixture_only': True, 'database_used': False,
               'real_authority_verified': False, 'run_dir': str(run_dir), 'stages': []}

    def save():
        temporary = summary_path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(summary_path)

    save()
    env = os.environ.copy()
    for key in list(env):
        if key.upper() in {'PYTHONPATH', 'PYTHONHOME', 'PYTHONOPTIMIZE', 'PYTHONPYCACHEPREFIX'}:
            env.pop(key)
    for key in ('TEMP', 'TMP', 'TMPDIR', 'APPDATA', 'LOCALAPPDATA', 'XDG_CACHE_HOME',
                'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'UV_CACHE_DIR', 'PIP_CACHE_DIR',
                'RUFF_CACHE_DIR', 'PYTHONUSERBASE', 'HF_HOME'):
        location = run_dir / 'runtime' / key.lower()
        location.mkdir(parents=True, exist_ok=True)
        env[key] = str(location)
    env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PYTHONUTF8='1',
               PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', LANGSMITH_TRACING='false',
               LANGCHAIN_TRACING_V2='false', LANGCHAIN_TRACING='false',
               HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    interpreters = {
        'agent': args.agent_python or ROOT / '.local/wheel-venv/Scripts/python.exe',
        'backend': args.backend_python or ROOT / '.local/backend-venv/Scripts/python.exe',
    }
    # The socket guard is also installed for preflight, before third-party imports.
    guard = ("import socket; "
             "exec('def offline(*a, **k):\\n raise RuntimeError(\"OFFLINE_NETWORK_FORBIDDEN\")'); "
             "socket.create_connection=offline; socket.socket.connect=offline; "
             "socket.socket.connect_ex=offline; socket.socket.sendto=offline; ")

    def execute(label, python, code):
        stage = {'stage': label, 'status': 'running', 'log': str(run_dir / (label + '.log'))}
        summary['stages'].append(stage)
        save()
        with Path(stage['log']).open('w', encoding='utf-8') as log:
            try:
                result = subprocess.run([str(python), '-B', '-c', guard + code],
                                        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                                        timeout=args.stage_timeout, shell=False, check=False)
            except subprocess.TimeoutExpired as exc:
                stage.update(status='failed', reason='STAGE_TIMEOUT')
                raise RuntimeError('STAGE_TIMEOUT: ' + label) from exc
            except OSError as exc:
                stage.update(status='failed', reason='INTERPRETER_START_FAILED')
                raise RuntimeError('INTERPRETER_START_FAILED: ' + label) from exc
        stage['returncode'] = result.returncode
        stage['status'] = 'passed' if result.returncode == 0 else 'failed'
        save()
        if result.returncode:
            raise RuntimeError('STAGE_FAILED: ' + label + '; see project-local log')

    try:
        for role, python in interpreters.items():
            python = python.resolve()
            if python.drive.upper() == 'C:' or not python.is_file():
                raise RuntimeError('MISSING_OR_FORBIDDEN_' + role.upper() + '_PYTHON')
            interpreters[role] = python
        dependencies = {
            'agent': ['pytest', 'fridge_agents', 'fridge_bridge.analysis', 'fridge_nutrition',
                      'langchain_core', 'langgraph', 'PIL', 'pydantic'],
            'backend': ['pytest', 'fridge_bridge.analysis', 'sqlalchemy', 'psycopg', 'fastapi'],
        }
        if args.with_edge:
            dependencies['agent'].append('fridge_agents.vision.edge_adapter')
        for role, modules in dependencies.items():
            code = ('import importlib,importlib.util,json,sys; modules=' + repr(modules) + '; '
                    'missing=[m for m in modules if importlib.util.find_spec(m) is None]; '
                    'origins={m: getattr(importlib.import_module(m), "__file__", None) '
                    'for m in modules if m not in missing}; '
                    'print(json.dumps({"python":sys.executable,"module_origins":origins,'
                    '"missing_dependencies":missing})); raise SystemExit(bool(missing))')
            execute('preflight-' + role, interpreters[role], code)
            # Record installed source locations rather than claiming matching code from versions.
            preflight = run_dir / ('preflight-' + role + '.log')
            summary.setdefault('environments', {})[role] = json.loads(
                preflight.read_text(encoding='utf-8').splitlines()[-1])
            save()
        phases = [('vision', 'agent'), ('catalog', 'backend'), ('generate', 'agent'), ('receive', 'backend')]
        if args.with_edge:
            phases.insert(0, ('edge', 'agent'))
        for phase, role in phases:
            argv = [str(Path(__file__).resolve()), phase, '--workspace-root', str(ROOT),
                    '--output-dir', str(run_dir)]
            code = ('import runpy,sys; sys.argv=' + repr(argv) + '; '
                    'runpy.run_path(sys.argv[0], run_name="__main__")')
            execute(phase, interpreters[role], code)
        report = json.loads((run_dir / 'fresh-analysis-pipeline.result.json').read_text(encoding='utf-8'))
        if report.get('mode') != 'four_module_offline_pipeline' or len(report.get('checks', [])) != 3:
            raise RuntimeError('INCOMPLETE_PIPELINE_REPORT')
        summary.update(status='passed', pipeline_report=report)
        if args.with_edge:
            edge_result = json.loads((run_dir / EDGE_CAPTURE.name).read_text(encoding='utf-8'))
            if not edge_result.get('fixture_only') or edge_result['sidecar']['backend_acceptance_verified']:
                raise RuntimeError('INVALID_EDGE_DEMO_BOUNDARY')
            if not all(check.get('edge_packet_linked') for check in report['checks']):
                raise RuntimeError('EDGE_NOT_LINKED_TO_ARCHIVE')
            summary['edge_adapter'] = {'fixture_only': True, 'crop_frame_id': edge_result['sidecar']['selected_crop_frame_id'],
                                       'backend_acceptance_verified': False, 'inventory_applied': False}
    except Exception as exc:
        summary.update(status='failed', error=str(exc))
    finally:
        save()
    print(json.dumps({'status': summary['status'], 'summary': str(summary_path)}, ensure_ascii=False))
    return 0 if summary['status'] == 'passed' else 1


def write_capture(path, cases):
    path.write_text(json.dumps({'fixture_only': True, 'cases': cases},
                              ensure_ascii=False, indent=2), encoding='utf-8')


def edge():
    """Use the actual validator and adapter, without importing edge Publisher."""
    from PIL import Image
    from fridge_agents.config import Workspace
    from fridge_agents.vision.edge_adapter import adapt_edge_packet
    path = ROOT / 'apps/backend/edge/edge/contract.py'
    spec = importlib.util.spec_from_file_location('_demo_edge_contract', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    packet = HERE / 'edge-packet'
    packet.mkdir(exist_ok=False)
    for name, size in [('crop', (12, 10)), ('origin', (24, 20))]:
        Image.new('RGB', size, 'green').save(packet / (name + '.png'))
    at = datetime(2026, 11, 15, tzinfo=timezone.utc)
    material = module.EventMaterial(event_id='synthetic_edge_event', occurred_at=at, direction='in',
        direction_state='confirmed', zones=('outside', 'gate', 'inside'), motion_observed=True,
        detector_version='synthetic', tracker_version='synthetic', crop_frame_id='crop',
        crop_captured_at=at, crop_width=12, crop_height=10, crop=(packet / 'crop.png').read_bytes(),
        origin_frame_id='origin', origin_captured_at=at, origin_width=24, origin_height=20,
        origin=(packet / 'origin.png').read_bytes(), media_type='image/png')
    metadata = module.build_metadata(material)
    source = dict(event_id=material.event_id, direction='in', zones=['outside', 'gate', 'inside'],
                  crop_frame_id='crop', origin_frame_id='origin', fixture_only=True)
    for name, value in [('metadata', metadata), ('source', source)]:
        (packet / (name + '.json')).write_text(json.dumps(value), encoding='utf-8')
    binding = dict(request_id='synthetic-request', task_id='synthetic-task', event_id=material.event_id,
                   observed_event_version=1, inference_run_id='synthetic-run')
    value = adapt_edge_packet(packet, workspace=Workspace(HERE), binding=binding, crop_frame_id='crop',
        media_refs={'crop': 'synthetic_crop_media', 'origin': 'synthetic_origin_media'},
        validate_packet=module.validate_packet)
    assert len(value.vision_input.request.images) == 1
    assert not value.sidecar['backend_acceptance_verified'] and not value.sidecar['inventory_applied']
    EDGE_CAPTURE.write_text(json.dumps({'fixture_only': True, **value.model_dump(mode='json')},
                                      ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'edge_packet_adapted': True, 'capture': str(EDGE_CAPTURE)}))


def vision():
    """Run the actual vision graph with a synthetic provider and synthetic image."""
    from fridge_agents.config import Workspace
    from fridge_bridge.contracts import digest
    helpers = runpy.run_path(str(AGENT / 'apps/agents/tests/test_vision_quality.py'))
    invoke = helpers['run_case'].__wrapped__(Workspace(HERE))
    edge_result = json.loads(EDGE_CAPTURE.read_text(encoding='utf-8')) if EDGE_CAPTURE.exists() else None
    cases = {}
    for name, raw in {
        'matched': helpers['food'](),
        'ambiguous': helpers['food'](food_name='青菜'),
        'unmatched': helpers['food'](food_name='未收录的合成食品'),
        'failed': helpers['food'](),
        'uncertain': helpers['food'](food_name='不确定', category='不确定',
                                    status='uncertain', count=None),
    }.items():
        if edge_result is None:
            result, request, _ = invoke([raw])
        else:
            from fridge_agents.vision.schemas import VisionInput
            from fridge_agents.vision.graph import build_vision_agent
            from fridge_agents.vision.providers import ProviderReply
            assert edge_result['fixture_only'] is True
            class Provider:
                mode = 'test'
                def describe(self, image, prompt):
                    return ProviderReply(json.dumps({'foods': [raw]}, ensure_ascii=False),
                                         'synthetic-model', 'synthetic-request', datetime(2000, 1, 1, tzinfo=timezone.utc))
            adapted = VisionInput.model_validate(edge_result['vision_input'])
            result = build_vision_agent(Provider(), Workspace(HERE)).invoke({'input': adapted})['result']
            request = adapted.request.model_dump(mode='json')
            assert result.error is None
            assert result.response.items[0].evidence_frame_ids == ['crop']
        assert result.error is None
        observation = {'items': result.response.model_dump(mode='json')['items'],
                       'vision_result': result.model_dump(mode='json'), 'request': request}
        if edge_result is not None:
            observation['edge_sidecar'] = edge_result['sidecar']
        cases[name] = {'observation': observation, 'observation_digest': digest(observation)}
    write_capture(VISION_CAPTURE, cases)
    print(json.dumps({'vision_cases_generated': len(cases), 'capture': str(VISION_CAPTURE)}))


def catalog():
    """Run the real query service/DTO over injected Session results, never SQL."""
    sys.path.insert(0, str(BACKEND / 'apps/backend'))
    from sqlalchemy.engine import Engine
    from sqlalchemy.exc import OperationalError
    import psycopg
    def forbidden(*args, **kwargs):
        raise AssertionError('REAL_DATABASE_FORBIDDEN')
    Engine.connect = forbidden
    psycopg.connect = forbidden
    from app.catalog.schemas import CatalogQuery
    from app.catalog.service import lookup_catalog
    from app.core.errors import AppError
    from app.core.protocol import success
    helpers = runpy.run_path(str(BACKEND / 'apps/backend/tests/catalog/test_catalog.py'))
    capture = json.loads(VISION_CAPTURE.read_text(encoding='utf-8'))
    assert capture['fixture_only'] is True
    for name, case in capture['cases'].items():
        item = case['observation']['vision_result']['foods'][0]
        if item['status'] != 'identified':
            case['envelope'] = None
            continue
        rows = []
        if name in {'matched', 'failed'}:
            rows = [helpers['row'](alias=helpers['alias']())]
        elif name == 'ambiguous':
            rows = [helpers['row']('food_a', '小白菜', helpers['alias'](name='青菜')),
                    helpers['row']('food_b', '上海青', helpers['alias']('second', '青菜', 'hh_example'))]
        sessions, _ = helpers['factory'](rows, error=(
            OperationalError('synthetic', {}, Exception('synthetic')) if name == 'failed' else None))
        try:
            value = lookup_catalog(sessions, 'hh_example', CatalogQuery(name=item['raw_model_name']))
            case['envelope'] = success('synthetic-catalog-request', value).model_dump(mode='json')
            assert value.status == name
        except AppError as exc:
            assert name == 'failed' and exc.status == 503
            case['envelope'] = {'ok': False, 'data': None, 'error': {'code': exc.code}}
    write_capture(CATALOG_CAPTURE, capture['cases'])
    print(json.dumps({'catalog_cases_checked': len(capture['cases']), 'capture': str(CATALOG_CAPTURE)}))


def consume_catalog():
    """Load the actual local DTO only; no backend import in the agent runtime."""
    from fridge_agents.vision.schemas import VisionResult
    from fridge_agents.vision.catalog import lookup_foods
    spec = importlib.util.spec_from_file_location(
        '_offline_catalog_dto', BACKEND / 'apps/backend/app/catalog/schemas.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    capture = json.loads(CATALOG_CAPTURE.read_text(encoding='utf-8'))
    assert capture['fixture_only'] is True
    for name, case in capture['cases'].items():
        result = VisionResult.model_validate(case['observation']['vision_result'])
        before = result.model_dump(mode='json')
        calls = []
        def query(**kwargs):
            calls.append(kwargs)
            assert kwargs == {'name': result.foods[0].raw_model_name, 'locale': 'zh-CN'}
            envelope = case['envelope']
            assert envelope is not None
            if not envelope['ok']:
                raise RuntimeError('SYNTHETIC_CATALOG_UNAVAILABLE')
            return deepcopy(envelope['data'])
        lookup = lookup_foods(result, query=query, decode=module.CatalogResult.model_validate)[0]
        expected = ('not_queried', None) if name == 'uncertain' else (
            ('failed', None) if name == 'failed' else ('succeeded', name))
        assert (lookup.lookup_status, lookup.match_status) == expected
        assert len(calls) == (0 if name == 'uncertain' else 1)
        assert result.model_dump(mode='json') == before
        case['lookup'] = lookup.model_dump(mode='json')
    return capture


def generate():
    helpers = runpy.run_path(str(AGENT / 'apps/agents/tests/test_analysis_consumption.py'))
    cases = {}
    directory = consume_catalog() if CATALOG_CAPTURE.exists() else None
    if directory is not None:
        write_capture(HERE / 'fresh-catalog-consumed.json', directory['cases'])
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
        if directory is not None:
            matched = directory['cases']['matched']
            selected = matched['lookup']['catalog_result']['candidates'][0]
            observation = matched['observation']
            request = observation['request']
            for binding in (payload['authority']['binding'], payload['handoff']['candidate']['binding'],
                            payload['handoff']['data_view']['manifest']['binding']):
                binding.update(event_id=request['event_id'], event_version=request['observed_event_version'],
                               task_id=request['task_id'], inference_run_id=request['inference_run_id'],
                               observation_ref='synthetic-fixed-observation', food_index=0,
                               observation_digest=matched['observation_digest'])
            payload['effective_input'].update(food_name=selected['name'], food_id=selected['food_id'])
            payload['authority']['raw_request'] = deepcopy(payload['effective_input'])
            payload['authority']['provided_fields'] = helpers['bridge'].capture_provided_fields(payload['authority']['raw_request'])
            helpers['evidence'](payload)
            for evidence in payload['authority']['field_evidence']:
                if evidence['field'] == 'food_id':
                    evidence['source_kind'] = 'reference'
                    evidence['evidence_ref'] = 'synthetic-catalog-evidence'
            for group in ('nutrition_records', 'storage_rules'):
                for entry in payload['handoff']['data_view']['manifest'][group]:
                    entry['record'].update(food_id=selected['food_id'], food_name=selected['name'])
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
        if directory is not None:
            cases[name]['observation'] = deepcopy(directory['cases']['matched']['observation'])
            output['catalog_snapshot'] = {
                'binding': deepcopy(payload['authority']['binding']),
                'lookup': deepcopy(directory['cases']['matched']['lookup'])}
            assert output['catalog_snapshot']['lookup']['catalog_result']['candidates'][0]['food_id'] == payload['effective_input']['food_id']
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
        if 'observation' in case:
            repo.obs.payload = deepcopy(case['observation'])
            repo.obs.content_digest = canonical_digest(repo.obs.payload)
            repo.obs.item_count = len(repo.obs.payload['items'])
        service = AnalysisDataService(repo, authority=OfflineAuthority())
        identity = ServiceIdentity(submission.binding.household_id, 'offline-coordinator')
        permission = submission.expected.model_copy(update={'authority_ref': 'archive-grant'})
        receipt = service.archive_analysis_result(identity, submission, archive_authority=permission)
        restored = service.read_analysis_snapshot(identity, receipt['result_ref'], read_authority=permission)
        assert restored['snapshot']['payload'] == case['result']
        assert restored['currentness_checked'] is False
        assert restored['result_digest'] == canonical_digest(case['result'])
        edge_linked = False
        if 'observation' in case:
            catalog_snapshot = restored['snapshot']['payload']['catalog_snapshot']
            assert catalog_snapshot['binding']['observation_digest'] == canonical_digest(case['observation'])
            selected = catalog_snapshot['lookup']['catalog_result']['candidates'][0]
            assert selected['food_id'] == restored['snapshot']['frozen_input']['effective_input']['food_id']
            assert case['observation']['vision_result']['foods'][0]['raw_model_name'] == '西红柿'
            assert case['observation']['vision_result']['foods'][0]['standard_name'] == selected['name']
            if 'edge_sidecar' in case['observation']:
                sidecar = case['observation']['edge_sidecar']
                assert sidecar['metadata']['event_id'] == submission.binding.event_id
                assert sidecar['selected_crop_frame_id'] in case['observation']['items'][0]['evidence_frame_ids']
                assert not sidecar['backend_acceptance_verified'] and not sidecar['inventory_applied']
                edge_linked = True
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
                       'current_pointer_unchanged': True, 'edge_packet_linked': edge_linked})
    report = {'mode': 'fresh_two_environment_offline_pipeline', 'checks': checks,
              'database_used': False, 'real_authority_verified': False,
              'notice': 'Synthetic inputs and in-memory repository; not SQL, transaction or live integration evidence.'}
    consumed = HERE / 'fresh-catalog-consumed.json'
    if consumed.exists():
        directory = json.loads(consumed.read_text(encoding='utf-8'))
        assert directory['fixture_only'] is True
        report['mode'] = 'four_module_offline_pipeline'
        report['catalog_outcomes'] = {name: {
            'lookup_status': case['lookup']['lookup_status'],
            'match_status': case['lookup']['match_status'],
            'eligible_for_analysis': case['lookup']['match_status'] == 'matched',
        } for name, case in directory['cases'].items()}
        assert [name for name, value in report['catalog_outcomes'].items()
                if value['eligible_for_analysis']] == ['matched']
    path = HERE / 'fresh-analysis-pipeline.result.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'cases_passed': len(checks), 'report': str(path)}))


if __name__ == '__main__':
    if args.phase == 'run':
        raise SystemExit(run_pipeline())
    {'edge': edge, 'vision': vision, 'catalog': catalog, 'generate': generate, 'receive': receive}[args.phase]()
