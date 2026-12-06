"""Re-run the historical fixture videos using one pinned checkout and one model."""

import argparse
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from app import HERE, Runs, inside, read, sha, write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--checkout', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--materials', type=Path, required=True)
    parser.add_argument('--case', help='仅用于短窗检查；省略以重跑全部资料')
    parser.add_argument('--max-frames', type=int, help='仅用于短窗检查；完整回放省略')
    args = parser.parse_args()
    root = args.workspace.resolve(strict=True)
    checkout, materials = [inside(root, path) for path in (args.checkout, args.materials)]
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=checkout, text=True).strip()
    if head != args.commit or subprocess.check_output(['git', 'status', '--porcelain', '--', 'apps/backend/edge', 'packages/bridge-contracts'], cwd=checkout):
        parser.error('检出必须位于指定提交，且边缘源码及共享契约路径干净')
    tracking = checkout / 'docs/协作/视觉交接/evidence/20261123.json'
    evidence = read(tracking)
    names = sorted(evidence['cases'])
    if len(names) != 10 or (args.case and args.case not in names):
        parser.error('证据表须包含十个历史影片，且所选短测影片须在表内')
    model = inside(root, materials / 'models/yolov8n.onnx')
    if sha(model) != evidence['replay']['model_sha256']:
        parser.error('ONNX 摘要不同于仓库证据表')
    if args.case:
        names = [args.case]
    inputs = []
    for name in names:
        folder = materials / 'cases' / name
        video, truth, config = [inside(root, path) for path in
                                (folder / 'camera.mp4', folder / 'ground-truth.json', materials / 'configs/replay' / f'{name}.toml')]
        expected = evidence['cases'][name]
        if sha(video) != expected['video']['sha256'] or sha(truth) != expected['ground_truth_sha256']:
            parser.error(f'{name} 录像或真值摘要不同于仓库证据表')
        inputs.append((name, video, truth, config, expected['video']['frames']))
    output = inside(root, HERE / 'batches' / (head[:7] + '-' + secrets.token_hex(5)), strict=False)
    edge_paths = os.pathsep.join((str(checkout / 'apps/backend/edge'), str(checkout / 'packages/bridge-contracts/src'),
                                 os.environ.get('PYTHONPATH', ''))).rstrip(os.pathsep)
    store = Runs(root, output, Path(sys.executable), edge_paths, head)
    report = dict(commit=head, evidence_sha256=sha(tracking), model_sha256=sha(model),
                  complete_corpus=args.case is None and args.max_frames is None, cases={})
    for name, video, truth, config, total in inputs:
        key = store.create('replay', dict(video=str(video), config=str(config), model=str(model), max_frames=args.max_frames))
        run = store.folder(key)
        print(name, run, flush=True)
        result = store.detail(run)
        while result['state'] == 'running':
            time.sleep(1)
            result = store.detail(run)
        required_frames = min(total, args.max_frames) if args.max_frames else total
        okay = result['state'] == 'completed' and result.get('stats', {}).get('frames') == required_frames
        report['cases'][name] = dict(key=key, passed=okay, status=result['state'], stats=result.get('stats'),
                                     video=result['video']['sha256'], ground_truth=sha(truth), config=sha(config),
                                     verified_formal=sum(item['kind'] == 'events' for item in result['events']),
                                     local_candidates=sum(item['kind'] == 'candidates' for item in result['events']))
        write(output / 'batch-index.json', report)
        print(name, 'complete' if okay else 'failed', flush=True)
    return int(not all(case['passed'] for case in report['cases'].values()))


if __name__ == '__main__':
    sys.exit(main())
