"""Exercise action review and exports through the local HTTP server."""

import csv
from hashlib import sha256
from http.server import ThreadingHTTPServer
import io
import json
import secrets
from threading import Lock, Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from annotations import Annotations
from app import HERE, Handler, Runs, load_model_profiles, read, write


def event(packet, frame, kind='events', direction='in'):
    return dict(kind=kind, packet=packet, frame=frame, direction=direction)


def label(action_id, kind, title, start, end):
    return dict(action_id=action_id, kind=kind, label=title, start_s=start, end_s=end, direction='in')


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.output = HERE / 'validation-runs' / secrets.token_hex(6)
        self.output.mkdir(parents=True)
        self.start()

    def start(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.runs = Runs(HERE, self.output, None, '', 'fixture')
        self.server.annotations = Annotations(self.output / '_annotations', read, write, Lock())
        self.server.host = f'127.0.0.1:{self.server.server_port}'
        self.server.token = 'test-token'
        self.url = 'http://' + self.server.host
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def tearDown(self):
        self.stop()

    def load(self, path, payload=None, *, decode=True):
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.url + path, data=body, headers={'Origin': self.url, 'X-Run-Token': self.server.token})
        with urlopen(request, timeout=5) as response:
            return json.load(response) if decode else response.read()

    def run_fixture(self, key, packets, video_hash='a'*64, *, processed=None):
        folder = self.output / key
        folder.mkdir()
        mode = key.split('/')[0]
        write(folder / 'run.json', dict(key=key, mode=mode, created_at='2026-12-03T10:00:00+00:00', state='completed',
                                        video={'sha256': video_hash, 'fps': 12, 'frames': 360}, events=packets,
                                        stats={'frames': processed}, trace=processed is not None))

    def test_model_profile_selects_recorded_files_without_exposing_paths(self):
        data = self.output / 'assets'
        data.mkdir()
        model, config, video = (data / name for name in ('model.onnx', 'edge.toml', 'test.mp4'))
        model.write_bytes(b'fixture')
        config.write_text('', encoding='utf-8')
        video.write_bytes(b'video')
        profile_path = data / 'profiles.json'
        profile = {'label': 'Replay baseline', 'model': str(model), 'config': str(config)}
        write(profile_path, {'baseline': profile})
        self.server.runs.model_profiles = load_model_profiles(HERE, profile_path)
        self.assertEqual(self.load('/api/runs')['model_profiles'], [{'id': 'baseline', 'label': 'Replay baseline'}])
        metadata = {'path': str(video), 'sha256': 'a'*64, 'fps': 12, 'frames': 360}
        def save_run(folder, row, _maximum):
            write(folder / 'run.json', row)

        with patch('app.probe_video', return_value=metadata), patch.object(self.server.runs, 'start', side_effect=save_run):
            key = self.load('/api/run/replay', {'video': str(video), 'model_profile': 'baseline'})['key']
        run = read(self.output / key / 'run.json')
        self.assertEqual(run['provenance']['model_profile'], 'baseline')
        self.assertEqual(run['provenance']['model_sha256'], sha256(b'fixture').hexdigest())
        for fields in ({'model_profile': 'unknown'}, {'model_profile': 'baseline', 'model': str(model)}):
            with self.assertRaises(HTTPError) as error:
                self.load('/api/run/replay', {'video': str(video), **fields})
            self.assertEqual(error.exception.code, 400)
        write(profile_path, {'baseline': {**profile, 'model': str(HERE.parent)}})
        with self.assertRaises(ValueError):
            load_model_profiles(HERE, profile_path)

    def test_manual_review_duplicate_nonfood_overlap_and_resume(self):
        key = 'phone/run-a'
        self.run_fixture(key, [event('bag-main', 84), event('bag-duplicate', 86), event('human-only', 85),
                               event('bag-candidate', 88, 'candidates')])
        self.run_fixture('replay/run-b', [], processed=120)
        self.run_fixture('phone/other-video', [], 'b'*64)
        action_rows = [label('action-001', 'food', '番茄', 2, 5), label('action-002', 'nonfood', '空塑料袋', 6, 9),
                       label('action-003', 'human', '手臂', 5, 10)]
        saved = self.load('/api/review/' + key, dict(clip_id='s05-a', revision=0, actions=action_rows,
                                                    matches={}, missed=['action-001']))['review']
        self.assertEqual(saved['evaluation']['summary']['unmatched_packets'], 4)
        self.assertEqual(saved['evaluation']['summary']['hits'], 0)
        self.assertEqual(saved['evaluation']['summary']['missed'], 1)
        matches = {'events/bag-main': 'action-002', 'events/bag-duplicate': 'action-002',
                   'events/human-only': 'action-003', 'candidates/bag-candidate': 'action-002'}
        body = dict(clip_id='s05-a', revision=1, actions=action_rows, matches=matches, missed=['action-001'])
        result = self.load('/api/review/' + key, body)['review']
        summary = result['evaluation']['summary']
        self.assertEqual((summary['edge_positive_actions'], summary['hits'], summary['missed']), (2, 1, 1))
        self.assertEqual((summary['duplicates'], summary['false_positives'], summary['unmatched_packets']), (1, 1, 0))
        with self.assertRaises(HTTPError) as outdated:
            self.load('/api/review/' + key, body)
        self.assertEqual(outdated.exception.code, 409)
        next_run = self.load('/api/review/replay/run-b?clip=s05-a')['review']
        self.assertEqual(next_run['actions'], result['actions'])
        self.assertEqual(next_run['review'], {'matches': {}, 'missed': []})
        self.assertFalse(next_run['saved_for_run'])
        comparison_path = '/api/compare?phone=phone/run-a&replay=replay/run-b'
        with self.assertRaises(HTTPError) as unbound:
            self.load(comparison_path)
        self.assertEqual(unbound.exception.code, 400)
        self.load('/api/review/replay/run-b', dict(clip_id='s05-a', revision=2, actions=action_rows,
                                                   matches={}, missed=['action-002']))
        comparison = self.load(comparison_path)
        self.assertEqual(comparison['runs']['phone']['coverage']['scope'], 'unknown')
        self.assertEqual(comparison['runs']['replay']['coverage'],
                         {'scope': 'partial', 'processed_frames': 120, 'video_frames': 360})
        bag = next(row for row in comparison['actions'] if row['action_id'] == 'action-002')
        self.assertEqual((bag['phone']['result'], bag['replay']['result'], bag['changed']), ('hit', 'missed', True))
        with self.assertRaises(HTTPError) as different_video:
            self.load('/api/compare?phone=phone/other-video&replay=replay/run-b')
        self.assertEqual(different_video.exception.code, 400)
        other = self.load('/api/review/phone/other-video', dict(clip_id='s05-b', revision=0,
                    actions=[label('action-001', 'nonfood', '空杯', 2, 5)], matches={}, missed=[]))['review']
        self.assertEqual(other['actions'][0]['action_id'], 'action-001')
        self.assertEqual(other['clip_id'], 's05-b')
        with self.assertRaises(HTTPError) as wrong_clip:
            self.load('/api/review/phone/other-video?clip=s05-a')
        self.assertEqual(wrong_clip.exception.code, 400)
        self.stop()
        self.start()
        reopened = self.load('/api/review/' + key)['review']
        self.assertEqual(reopened['review']['matches'], matches)
        self.assertEqual(reopened['evaluation']['summary'], summary)
        exported = self.load('/api/export/' + key + '.json')
        self.assertEqual(exported, reopened)
        records = list(csv.DictReader(io.StringIO(self.load('/api/export/' + key + '.csv', decode=False).decode('utf-8-sig'))))
        self.assertEqual(len(records), 7)
        self.assertTrue(all(row['clip_id'] == 's05-a' for row in records))
        self.assertEqual(next(row for row in records if row['action_id'] == 'action-001')['action_result'], 'missed')
        self.assertEqual(next(row for row in records if row['packet_id'] == 'events/bag-duplicate')['packet_disposition'], 'duplicate')

    def test_trace_serves_only_completed_recorded_frames(self):
        key = 'replay/trace-sample'
        self.run_fixture(key, [], processed=1)
        (self.output / key / 'trace.ndjson').write_text('{"frame":1,"tracks":[]}\n', encoding='utf-8')
        self.assertEqual(self.load('/api/trace/' + key + '?frame=1'), {'frame': 1, 'tracks': []})
        for number, status in ((2, 404), (0, 400)):
            with self.assertRaises(HTTPError) as missing:
                self.load(f'/api/trace/{key}?frame={number}')
            self.assertEqual(missing.exception.code, status)

    def test_replaced_video_cannot_be_served_with_original_digest(self):
        key = 'phone/replaced'
        video = self.output / 'original.mp4'
        original = b'original sample'
        video.write_bytes(original)
        self.run_fixture(key, [], sha256(original).hexdigest())
        record = self.output / key / 'run.json'
        row = read(record)
        row['video']['path'] = str(video)
        write(record, row)
        url = '/media/video/' + key
        self.assertEqual(self.load(url, decode=False), original)
        changed = video.with_suffix('.new')
        changed.write_bytes(b'replaced sample')
        changed.replace(video)
        with self.assertRaises(HTTPError) as replaced:
            self.load(url, decode=False)
        self.assertEqual(replaced.exception.code, 400)
        self.assertIn('SHA-256', json.load(replaced.exception)['error'])

    def test_candidate_and_wrong_direction_do_not_become_hits(self):
        key = 'replay/run-a'
        self.run_fixture(key, [event('reverse', 20, direction='out'), event('candidate', 21, 'candidates')])
        actions = [label('action-001', 'food', '番茄', 1, 3)]
        body = dict(clip_id='sample', revision=0, actions=actions,
                    matches={'events/reverse': 'action-001', 'candidates/candidate': 'action-001'}, missed=[])
        result = self.load('/api/review/' + key, body)['review']['evaluation']
        self.assertEqual(result['summary']['hits'], 0)
        self.assertEqual(result['summary']['wrong_direction'], 1)
        self.assertEqual(result['summary']['pending_actions'], 1)
        self.assertEqual(result['actions'][0]['result'], 'candidate_only')

    def test_export_reimports_across_stores_without_copying_review_results(self):
        source = 'phone/source'
        self.run_fixture(source, [event('human-only', 15)])
        actions = [label('action-001', 'nonfood', '空杯', 1, 3), label('action-002', 'human', '手', 1, 3)]
        self.load('/api/review/' + source, dict(clip_id='s05-a', revision=0, actions=actions,
                                               matches={'events/human-only': 'action-002'}, missed=['action-001']))
        exported = self.load('/api/export/' + source + '.json')
        self.assertEqual(exported['evaluation']['summary']['false_positives'], 1)
        self.assertEqual(exported['evaluation']['summary']['missed'], 1)
        self.stop()
        self.output = self.output.with_name(self.output.name + '-receiver')
        self.output.mkdir()
        self.start()
        target = 'replay/target'
        self.run_fixture(target, [event('cup', 18)])
        self.run_fixture('replay/different-video', [], 'b'*64)
        with self.assertRaises(HTTPError) as mismatch:
            self.load('/api/import-labels/replay/different-video', dict(report=exported, revision=0))
        self.assertEqual(mismatch.exception.code, 400)
        result = self.load('/api/import-labels/' + target, dict(report=exported, revision=0))['review']
        self.assertEqual(result['actions'], exported['actions'])
        self.assertEqual(result['review'], {'matches': {}, 'missed': []})
        self.assertEqual(result['evaluation']['summary']['unmatched_packets'], 1)
        self.assertEqual(result['evaluation']['summary']['false_positives'], 0)
        self.assertEqual(result['evaluation']['summary']['missed'], 0)
        self.assertEqual(self.load('/api/review/' + target)['review'], result)
        duplicate = self.load('/api/import-labels/' + target, dict(report=exported, revision=1))['review']
        self.assertEqual(duplicate, result)
        changed = dict(exported, actions=[dict(actions[0], label='不同标注'), actions[1]])
        with self.assertRaises(HTTPError) as conflict:
            self.load('/api/import-labels/' + target, dict(report=changed, revision=1))
        self.assertEqual(conflict.exception.code, 409)
        self.assertEqual(self.load('/api/review/' + target)['review'], result)


if __name__ == '__main__':
    unittest.main()
