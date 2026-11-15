from copy import deepcopy
import json
import subprocess
import sys
from pathlib import Path
import pytest
from test_nutrition_rag_acceptance import synthetic_reference
from fridge_agents.analysis.choice_files import discover, select


RAW = dict(request_id='files-demo',food_name='未命中名称',food_state='raw',weight_g='250',
           as_of='2026-11-15T00:00:00Z')


@pytest.mark.parametrize('position', range(4))
@pytest.mark.parametrize('bad', [[], None, True, 'invalid'])
def test_nonobject_top_levels_rejected(position,bad):
    values=[{}, {}, {}, {}]
    values[position]=bad
    with pytest.raises(ValueError,match='MUST_BE_OBJECTS'):
        select(*values)


def test_script_resolved_workspace_boundary():
    import runpy
    module=runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/nutrition_choice_files.py'))
    root=module['WORKSPACE']
    assert module['path'](root/'examples'/'a.json').is_relative_to(root)
    for outside in ['F:/outside-smart-yolo/result.json', root/'..'/'escape.json']:
        with pytest.raises(ValueError,match='PROJECT_WORKSPACE'):
            module['path'](outside)


def test_script_rejects_nonobject_without_output(tmp_path):
    script=Path(__file__).resolve().parents[1]/'scripts/nutrition_choice_files.py'
    bad=tmp_path/'bad.json';bad.write_text('[]',encoding='utf-8')
    output=tmp_path/'must-not-exist.json'
    result=subprocess.run([sys.executable,'-B',str(script),'discover','--input',str(bad),
        '--catalog',str(bad),'--output',str(output)],capture_output=True)
    assert result.returncode!=0
    assert b'top-level objects' in result.stderr
    assert not output.exists()


def setup(catalog, raw=None):
    raw=deepcopy(raw or RAW)
    records=catalog.model_dump(mode='json')
    session=discover(raw,records)
    choice=dict(session_digest=session['session_digest'],record_id='raw-demo',reason='用户明确选择')
    return raw,records,session,choice


def test_two_files_steps(synthetic_reference):
    raw,catalog,session,choice=setup(synthetic_reference)
    assert session['analysis']['result']['nutrition_for_weight'] is None
    assert session['candidates'][0]['record_id']=='raw-demo'
    assert 'nutrients' not in session['candidates'][0]
    result=select(raw,catalog,session,choice)
    assert result['result']['nutrition_for_weight']['energy_kcal']=='62.50'
    assert result['raw_input']==raw
    assert result['provided_fields']==list(raw)
    assert result['used_record']['record_id']=='raw-demo'
    assert result['backend_confirmed'] is False


@pytest.mark.parametrize('change',['input','record','source','session','choice_digest'])
def test_old_choice_rejected(synthetic_reference,change):
    raw,catalog,session,choice=setup(synthetic_reference)
    if change=='input':raw['weight_g']='300'
    elif change=='record':catalog['nutrition'][0]['nutrients']['energy_kcal']='99'
    elif change=='source':catalog['nutrition'][0]['source']['version']='new'
    elif change=='session':session['candidates']=[]
    else:choice['session_digest']='bad'
    result=select(raw,catalog,session,choice)
    assert result['selection_status']=='stale_selection'
    assert result['regenerate_candidates'] is True
    assert result['result']['nutrition_for_weight'] is None


@pytest.mark.parametrize('failure',['absent','wrong_state','blank_reason','stale'])
def test_failed_selection_keeps_negative_and_label(synthetic_reference,failure):
    raw=RAW|dict(food_state='cooked',confirmed_leftover=True,
        leftover_history={'spoilage_reported':True},label_expiry_date='2026-11-20',
        label_source=dict(source_id='label',title='synthetic',url='https://example.invalid/label',version='v1'))
    raw,catalog,session,choice=setup(synthetic_reference,raw)
    if failure=='absent':choice['record_id']='absent'
    elif failure=='blank_reason':choice['reason']=''
    elif failure=='stale':raw['weight_g']='300'
    result=select(raw,catalog,session,choice)
    assert result['result']['leftover_advice']['decision']=='do_not_store'
    assert result['result']['storage_advice']['label_expiry_date']=='2026-11-20'
    assert result['result']['storage_advice']['sources'][0]['source_id']=='label'
    assert result['result']['nutrition_for_weight'] is None


def test_script_roundtrip_and_no_overwrite(synthetic_reference,tmp_path):
    raw,catalog,_,_=setup(synthetic_reference)
    inputs=tmp_path/'input.json'; refs=tmp_path/'catalog.json';session=tmp_path/'session.json'
    choice=tmp_path/'choice.json'; output=tmp_path/'result.json'
    inputs.write_text(json.dumps(raw),encoding='utf-8');refs.write_text(json.dumps(catalog),encoding='utf-8')
    script=Path(__file__).resolve().parents[1]/'scripts/nutrition_choice_files.py'
    cmd=[sys.executable,'-B',str(script)]
    first=cmd+['discover','--input',str(inputs),'--catalog',str(refs),'--output',str(session)]
    subprocess.run(first,check=True,capture_output=True)
    choice.write_text(json.dumps(dict(session_digest=json.loads(session.read_text(encoding='utf-8'))['session_digest'],
        record_id='raw-demo',reason='caller')),encoding='utf-8')
    subprocess.run(cmd+['select','--input',str(inputs),'--catalog',str(refs),'--session',str(session),
        '--choice',str(choice),'--output',str(output)],check=True,capture_output=True)
    assert json.loads(output.read_text(encoding='utf-8'))['result']['nutrition_for_weight']['energy_kcal']=='62.50'
    assert subprocess.run(first,capture_output=True).returncode!=0
