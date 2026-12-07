"""Manual action labels and explicit packet review for one edge run."""

from collections import Counter, defaultdict
import csv
import io
from math import isfinite
from pathlib import Path
import re


IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,120}\Z')
KINDS = {'food', 'nonfood', 'human'}
DIRECTIONS = {'in', 'out'}
FALSE_POSITIVE = '!false_positive'


class RevisionConflict(ValueError):
    pass


def identifier(value, field):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f'{field}只能使用英文字母、数字、连字符和下划线')
    return value


def packet_id(packet):
    return f"{packet['kind']}/{packet['packet']}"


def validate_actions(actions, duration):
    if not isinstance(actions, list) or len(actions) > 2000:
        raise ValueError('标注必须是动作列表，最多 2000 条')
    result, seen = [], set()
    for row in actions:
        if not isinstance(row, dict):
            raise ValueError('每条标注必须是对象')
        action_id = identifier(row.get('action_id'), '动作 ID')
        if action_id in seen:
            raise ValueError(f'本片段存在重复的动作 ID：{action_id}')
        seen.add(action_id)
        kind, direction = row.get('kind'), row.get('direction')
        if kind not in KINDS or direction not in DIRECTIONS:
            raise ValueError(f'{action_id} 的类别或方向无效')
        start, end = row.get('start_s'), row.get('end_s')
        if not all(type(item) in (int, float) and isfinite(item) for item in (start, end)) or not 0 <= start < end <= duration + .000001:
            raise ValueError(f'{action_id} 的时间范围须位于录像内，且开始早于结束')
        label = row.get('label')
        if not isinstance(label, str) or not label.strip() or len(label) > 240:
            raise ValueError(f'{action_id} 须填写可辨认的目标或干扰说明')
        result.append(dict(action_id=action_id, kind=kind, direction=direction,
                           start_s=start, end_s=end, label=label.strip()))
    return sorted(result, key=lambda row: (row['start_s'], row['action_id']))


def validate_review(actions, run, matches, missed):
    if not isinstance(matches, dict) or not isinstance(missed, list) or any(not isinstance(item, str) for item in missed):
        raise ValueError('匹配和人工漏报列表格式无效')
    known = {row['action_id']: row for row in actions}
    available = {packet_id(packet): packet for packet in run['events']}
    if len(set(missed)) != len(missed) or any(item not in known or known[item]['kind'] == 'human' for item in missed):
        raise ValueError('人工漏报须对应本片段中唯一的物体动作')
    for key, action in matches.items():
        if key not in available or not isinstance(action, str) or (action != FALSE_POSITIVE and action not in known):
            raise ValueError('匹配引用了其他运行的包或其他片段的动作')
        if (action in missed and available[key]['kind'] == 'events'
                and available[key]['direction'] == known[action]['direction']):
            raise ValueError(f'{action} 已匹配正确方向正式包，请取消人工漏报标记')
    return {'matches': matches, 'missed': sorted(missed)}


def evaluate(actions, run, review):
    """No time-window matching. A human supplies each link or rejection."""
    packets_by_action = defaultdict(list)
    matched = review['matches']
    missed = set(review['missed'])
    packet_rows, action_rows = [], []
    for packet in run['events']:
        key = packet_id(packet)
        target = matched.get(key)
        if target and target != FALSE_POSITIVE:
            packets_by_action[target].append(packet)
        else:
            disposition = 'unreviewed'
            if target == FALSE_POSITIVE:
                disposition = 'false_positive' if packet['kind'] == 'events' else 'rejected_candidate'
            packet_rows.append(dict(packet_id=key, kind=packet['kind'], frame=packet['frame'],
                                    direction=packet['direction'], action_id=None, disposition=disposition))
    for action in actions:
        action_id = action['action_id']
        linked = packets_by_action[action_id]
        correct = False
        counts = Counter()
        for packet in linked:
            if packet['kind'] == 'candidates':
                disposition = 'candidate'
            elif action['kind'] == 'human':
                disposition = 'false_positive'
            elif packet['direction'] != action['direction']:
                disposition = 'wrong_direction'
            elif correct:
                disposition = 'duplicate'
            else:
                disposition = 'hit'
                correct = True
            counts[disposition] += 1
            packet_rows.append(dict(packet_id=packet_id(packet), kind=packet['kind'], frame=packet['frame'],
                                    direction=packet['direction'], action_id=action_id, disposition=disposition))
        counts.setdefault('duplicate', 0)
        if action['kind'] == 'human':
            result = 'negative'
        elif correct:
            result = 'hit'
        elif action_id in missed:
            result = 'missed'
        elif counts['candidate']:
            result = 'candidate_only'
        else:
            result = 'unreviewed'
        action_rows.append(dict(**action, result=result, counts=dict(counts)))
    manual_locations = {packet_id(item): item['manual_playback_seconds'] for item in run['events']
                        if 'manual_playback_seconds' in item}
    for row in packet_rows:
        if row['packet_id'] in manual_locations:
            row['manual_playback_seconds'] = manual_locations[row['packet_id']]
    packet_rows.sort(key=lambda row: (row['frame'] is None, row['frame'] or 0, row['packet_id']))
    summary = dict(edge_positive_actions=sum(row['kind'] != 'human' for row in actions),
                   negative_actions=sum(row['kind'] == 'human' for row in actions),
                   hits=sum(row['result'] == 'hit' for row in action_rows),
                   missed=sum(row['result'] == 'missed' for row in action_rows),
                   candidate_only=sum(row['kind'] != 'human' and row['counts'].get('candidate', 0) > 0
                                      and row['result'] != 'hit' for row in action_rows),
                   pending_actions=sum(row['result'] in ('unreviewed', 'candidate_only') for row in action_rows),
                   duplicates=sum(row['disposition'] == 'duplicate' for row in packet_rows),
                   false_positives=sum(row['disposition'] == 'false_positive' for row in packet_rows),
                   wrong_direction=sum(row['disposition'] == 'wrong_direction' for row in packet_rows),
                   unmatched_packets=sum(row['disposition'] == 'unreviewed' for row in packet_rows))
    return dict(summary=summary, actions=action_rows, packets=packet_rows)


def csv_report(report):
    buffer = io.StringIO(newline='')
    fields = ('row_type', 'clip_id', 'run_key', 'video_sha256', 'action_id', 'action_kind', 'start_s', 'end_s',
              'label', 'action_direction', 'action_result', 'formal_duplicates', 'packet_id', 'packet_kind',
              'packet_frame', 'packet_direction', 'packet_disposition', 'manual_playback_seconds')
    output = csv.DictWriter(buffer, fieldnames=fields)
    output.writeheader()
    base = {key: report[key] for key in ('clip_id', 'run_key', 'video_sha256')}
    for row in report['evaluation']['actions']:
        label = row['label']
        if label.startswith(('=', '+', '-', '@')):
            label = "'" + label
        output.writerow(dict(**base, row_type='action', action_id=row['action_id'], action_kind=row['kind'],
                             start_s=row['start_s'], end_s=row['end_s'], label=label, action_direction=row['direction'],
                             action_result=row['result'], formal_duplicates=row['counts']['duplicate']))
    for row in report['evaluation']['packets']:
        output.writerow(dict(**base, row_type='packet', action_id=row['action_id'], packet_id=row['packet_id'],
                             packet_kind=row['kind'], packet_frame=row['frame'], packet_direction=row['direction'],
                             packet_disposition=row['disposition'],
                             manual_playback_seconds=row.get('manual_playback_seconds')))
    return buffer.getvalue().encode('utf-8-sig')


def review_coverage(run):
    processed = run.get('stats', {}).get('frames') if run['mode'] == 'replay' else None
    length = run['video']['frames']
    scope = 'unknown' if processed is None else 'full' if processed == length else 'partial'
    return dict(scope=scope, processed_frames=processed, video_frames=length)


class Annotations:
    def __init__(self, folder, read, write, lock):
        self.folder = Path(folder)
        self.folder.mkdir(exist_ok=True)
        self.read, self.write, self.lock = read, write, lock

    def _file_for_run(self, run):
        for path in self.folder.glob('*.json'):
            state = self.read(path)
            if run['key'] in state['runs']:
                return path
        return None

    def review(self, run, clip=None):
        with self.lock:
            path = self._file_for_run(run)
            if clip:
                requested = self.folder / (identifier(clip, '片段标识') + '.json')
                if path is not None and path != requested:
                    raise ValueError('本次运行已绑定另一片段')
                path = requested
            if path is None:
                return None
            return self._report(run, self._record(path, run))

    def compare(self, baseline, replay, *, desktop_baseline=False):
        source = 'replay' if desktop_baseline else 'phone'
        role = 'baseline' if desktop_baseline else 'phone'
        if (baseline['mode'], replay['mode']) != (source, 'replay') or baseline['key'] == replay['key']:
            raise ValueError('请按对照类型选择两次不同的运行')
        if any(run['state'] != 'completed' for run in (baseline, replay)):
            raise ValueError('只对照已完成的运行')
        if baseline['video']['sha256'] != replay['video']['sha256']:
            raise ValueError('两次运行的录像摘要不同')
        with self.lock:
            left, right = [self._file_for_run(run) for run in (baseline, replay)]
            if left is None or right is None or left != right:
                raise ValueError('请先给两次运行分别保存同一片段的标注')
            state = self._record(left, baseline)
            old, new = [self._report(run, state) for run in (baseline, replay)]
        a, b = [[{key: row[key] for key in ('result', 'counts')} for row in report['evaluation']['actions']]
                for report in (old, new)]
        rows = [dict(**action, **{role: before}, replay=after, changed=before != after)
                for action, before, after in zip(state['actions'], a, b, strict=True)]
        runs = {name: {k: report[k] for k in ('run_key', 'coverage', 'provenance')}
                | {'summary': report['evaluation']['summary']}
                for name, report in ((role, old), ('replay', new))}
        return dict(schema_version=1, clip_id=state['clip_id'], video_sha256=state['video_sha256'],
                    revision=state['revision'], runs=runs, actions=rows)

    def _record(self, path, run):
        if path.exists():
            state = self.read(path)
            if state['video_sha256'] != run['video']['sha256']:
                raise ValueError('片段标识已绑定到另一份录像摘要')
            return state
        return dict(clip_id=path.stem, video_sha256=run['video']['sha256'], revision=0, actions=[], runs={})

    def save(self, run, payload):
        path = self.folder / (identifier(payload.get('clip_id'), '片段标识') + '.json')
        if run['state'] != 'completed':
            raise ValueError('该运行尚未完成')
        with self.lock:
            bound = self._file_for_run(run)
            if bound is not None and bound != path:
                raise ValueError('本次运行已绑定另一片段')
            state = self._record(path, run)
            revision = payload.get('revision')
            if type(revision) is not int or revision != state['revision']:
                raise RevisionConflict('标注已被其他页面保存，请重新载入')
            actions = validate_actions(payload.get('actions'), run['video']['frames'] / run['video']['fps'])
            review = validate_review(actions, run, payload.get('matches'), payload.get('missed'))
            next_by_id = {row['action_id']: row for row in actions}
            old_by_id = {row['action_id']: row for row in state['actions']}
            for key, previous in state['runs'].items():
                if key == run['key']:
                    continue
                bound_ids = (set(previous['matches'].values()) - {FALSE_POSITIVE}) | set(previous['missed'])
                if any(next_by_id.get(action_id) != old_by_id.get(action_id) for action_id in bound_ids):
                    raise ValueError('已有其他运行引用这些标注，请先解除对应匹配或漏报标记')
            state['actions'], state['revision'] = actions, revision + 1
            state['runs'][run['key']] = review
            self.write(path, state)
            return self._report(run, state)

    def import_labels(self, run, report, *, revision):
        if run['state'] != 'completed':
            raise ValueError('该运行尚未完成')
        if not isinstance(report, dict) or type(report.get('schema_version')) is not int or report['schema_version'] != 1:
            raise ValueError('请选择本工具导出的第 1 版标注 JSON')
        if report.get('video_sha256') != run['video']['sha256']:
            raise ValueError('导入文件的录像摘要与当前运行不一致')
        path = self.folder / (identifier(report.get('clip_id'), '片段标识') + '.json')
        actions = validate_actions(report.get('actions'), run['video']['frames'] / run['video']['fps'])
        with self.lock:
            bound = self._file_for_run(run)
            if bound is not None and bound != path:
                raise ValueError('本次运行已绑定另一片段')
            state = self._record(path, run)
            if type(revision) is not int or revision != state['revision']:
                raise RevisionConflict('标注版本已变化，请重新载入片段')
            if state['actions'] and actions != state['actions']:
                raise RevisionConflict('导入标注与本地标注不同，请先核对，现有标注已保留')
            if state['actions'] == actions and run['key'] in state['runs']:
                return self._report(run, state)
            # Only ground truth belongs to the clip. Packet IDs and missed
            # decisions from the exported run are deliberately not replayed.
            state['actions'] = actions
            state['revision'] += 1
            state['runs'].setdefault(run['key'], {'matches': {}, 'missed': []})
            self.write(path, state)
            return self._report(run, state)

    @staticmethod
    def _report(run, state):
        review = state['runs'].get(run['key'], {'matches': {}, 'missed': []})
        return dict(schema_version=1, clip_id=state['clip_id'], revision=state['revision'], run_key=run['key'],
                    video_sha256=state['video_sha256'], source=run['mode'], provenance=run.get('provenance', {}),
                    saved_for_run=run['key'] in state['runs'], coverage=review_coverage(run), actions=state['actions'], review=review,
                    evaluation=evaluate(state['actions'], run, review))
