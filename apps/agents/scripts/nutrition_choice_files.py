"""②独立文件工具；不改公共CLI，不访问RAG/数据库。"""
import argparse
import json
import os
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[3]


def configure():
    for name, folder in {'TEMP':'tmp','TMP':'tmp','TMPDIR':'tmp',
                         'XDG_CACHE_HOME':'cache','LOCALAPPDATA':'localappdata',
                         'APPDATA':'appdata','PYTHONPYCACHEPREFIX':'pycache'}.items():
        target = (WORKSPACE / '.local' / 'nutrition-choice-files' / folder).resolve()
        if not target.is_relative_to(WORKSPACE):
            raise ValueError('RUNTIME_PATH_OUTSIDE_WORKSPACE')
        target.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(target)
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    sys.dont_write_bytecode = True


def path(value):
    target = Path(value).resolve()
    if not target.is_relative_to(WORKSPACE):
        raise ValueError('FILES_MUST_STAY_IN_PROJECT_WORKSPACE')
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=['discover','select'])
    for name in ('input','catalog','output'):
        parser.add_argument('--'+name, required=True)
    parser.add_argument('--session')
    parser.add_argument('--choice')
    args = parser.parse_args()
    configure()
    from fridge_agents.analysis.choice_files import discover, select
    sources = [path(args.input), path(args.catalog)]
    if args.step == 'select':
        if not args.session or not args.choice:
            parser.error('select requires --session and --choice')
        sources += [path(args.session), path(args.choice)]
    target = path(args.output)
    if target in sources or target.exists():
        parser.error('output must be a new file distinct from all input files')
    values = [json.loads(p.read_text(encoding='utf-8-sig')) for p in sources]
    if not all(isinstance(value, dict) for value in values):
        parser.error('all input JSON documents must be top-level objects')
    result = discover(*values) if args.step == 'discover' else select(*values)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(f'error: {exc}') from None
