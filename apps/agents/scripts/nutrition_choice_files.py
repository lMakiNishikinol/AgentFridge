"""②独立文件工具；不改公共CLI，不访问RAG/数据库。"""
import argparse
import json
from pathlib import Path
from fridge_agents.analysis.choice_files import discover, select


def path(value):
    target = Path(value).resolve()
    if target.drive.lower() != 'f:':
        raise ValueError('FILES_MUST_STAY_ON_F_DRIVE')
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('step', choices=['discover','select'])
    for name in ('input','catalog','output'):
        parser.add_argument('--'+name, required=True)
    parser.add_argument('--session')
    parser.add_argument('--choice')
    args = parser.parse_args()
    sources = [path(args.input), path(args.catalog)]
    if args.step == 'select':
        if not args.session or not args.choice:
            parser.error('select requires --session and --choice')
        sources += [path(args.session), path(args.choice)]
    target = path(args.output)
    if target in sources or target.exists():
        parser.error('output must be a new file distinct from all input files')
    values = [json.loads(p.read_text(encoding='utf-8-sig')) for p in sources]
    result = discover(*values) if args.step == 'discover' else select(*values)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)


if __name__ == '__main__':
    main()
