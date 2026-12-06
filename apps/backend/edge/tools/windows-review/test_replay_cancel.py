"""Verify cancellation through the loopback API using an owned Windows child."""

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from urllib.parse import urlencode

from app import HERE, Handler, Runs, read, write


class ReplayCancellationTest(unittest.TestCase):
    def setUp(self):
        temp_root = HERE / 'tmp'
        temp_root.mkdir(exist_ok=True)
        local = TemporaryDirectory(dir=temp_root)
        self.addCleanup(local.cleanup)
        self.output = temp_root / local.name
        self.runs = Runs(HERE, self.output, sys.executable, '', 'fixture')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.runs = self.runs
        self.server.host = f'127.0.0.1:{self.server.server_port}'
        self.server.token = 'fixture-token'
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, **overrides):
        connection = HTTPConnection(self.server.host, timeout=2)
        try:
            headers = {'Origin': 'http://' + self.server.host, 'X-Run-Token': self.server.token}
            headers.update(overrides)
            connection.request(method, path, headers=headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def run_record(self, key, state='running'):
        folder = self.output / key
        folder.mkdir()
        row = dict(key=key, mode=folder.parent.name, state=state, video={}, events=[], issues=[])
        write(folder / 'run.json', row)
        return folder, row

    def child(self, key):
        folder, row = self.run_record(key)
        env = os.environ.copy()
        env.update({name: str(folder) for name in ('TEMP', 'TMP', 'TMPDIR', 'APPDATA', 'LOCALAPPDATA')})
        code = (
            'from pathlib import Path; import time; '
            'Path("data").mkdir(); Path("data/partial.txt").write_text("partial", encoding="utf-8"); '
            'print("working", flush=True); time.sleep(30)'
        )
        with (folder / 'replay.log').open('wb') as log:
            process = subprocess.Popen([sys.executable, '-B', '-c', code], cwd=folder, env=env, stdout=log,
                                       stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        with self.runs.lock:
            self.runs.jobs[folder] = process
        waiter = Thread(target=self.runs.finish, args=(folder, row, process), daemon=True)
        waiter.start()
        self.addCleanup(waiter.join, 5)
        self.addCleanup(self.reap, process)
        self.wait_until(lambda: b'working' in (folder / 'replay.log').read_bytes())
        return folder, process

    @staticmethod
    def reap(process):
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)

    def wait_until(self, condition):
        deadline = monotonic() + 5
        while not condition():
            if monotonic() >= deadline:
                self.fail('local subprocess did not reach the expected state')
            sleep(0.02)

    def test_cancel_only_selected_child_and_keep_files(self):
        folder, selected = self.child('replay/selected')
        other, survivor = self.child('replay/other')
        route = '/api/cancel/replay/selected'
        unauthorized = ({'X-Run-Token': 'bad'}, {'Origin': 'http://wrong'}, {'Host': 'wrong'})
        for headers in unauthorized:
            self.assertEqual(self.request('POST', route, **headers)[0], 403)
            self.assertIsNone(selected.poll())

        status, result = self.request('POST', route)
        self.assertEqual((status, result), (202, {'key': 'replay/selected', 'state': 'cancelling'}))
        self.wait_until(lambda: self.runs.detail(folder)['state'] == 'cancelled')
        row = read(folder / 'run.json')
        self.assertEqual(row['state'], 'cancelled')
        self.assertLessEqual(row['cancel_requested_at'], row['finished_at'])
        self.assertNotEqual(row['exit_code'], 0)
        self.assertIn('working', self.runs.detail(folder)['log_tail'])
        self.assertEqual((folder / 'data' / 'partial.txt').read_text(encoding='utf-8'), 'partial')
        self.assertEqual(self.runs.detail(other)['state'], 'running')
        self.assertIsNone(survivor.poll())
        self.assertEqual(self.request('POST', route)[0], 409)

    def test_untracked_restart_and_phone_runs_cannot_be_cancelled(self):
        stale, row = self.run_record('replay/stale', 'cancelling')
        row['pid'] = os.getpid()
        write(stale / 'run.json', row)
        self.run_record('phone/imported', 'completed')
        self.assertEqual(self.runs.detail(stale)['state'], 'interrupted')
        self.assertEqual(self.request('POST', '/api/cancel/replay/stale')[0], 409)
        self.assertEqual(self.request('POST', '/api/cancel/replay/missing')[0], 409)
        self.assertEqual(self.request('POST', '/api/cancel/phone/imported')[0], 400)
        self.assertEqual(read(stale / 'run.json')['state'], 'cancelling')

    def test_finish_wins_when_normal_exit_races_with_cancel(self):
        folder, row = self.run_record('replay/normal')
        process = Mock()
        process.poll.return_value = None
        process.wait.return_value = 0
        self.runs.jobs[folder] = process
        (folder / 'replay.log').write_text('{"ok":true,"stats":{"errors":0}}\n', encoding='utf-8')
        route = '/api/cancel/replay/normal'
        self.assertEqual(self.request('POST', route)[0], 202)
        self.assertEqual(self.request('POST', route)[0], 202)
        process.terminate.assert_called_once_with()
        self.assertEqual(read(folder / 'run.json')['state'], 'cancelling')

        self.runs.finish(folder, row, process)
        final = read(folder / 'run.json')
        self.assertEqual((final['state'], final['exit_code']), ('completed', 0))
        self.assertIn('cancel_requested_at', final)
        self.assertEqual(self.request('POST', route)[0], 409)

    def test_already_exited_child_is_never_signalled(self):
        folder, _ = self.run_record('replay/exited')
        process = Mock()
        process.poll.return_value = 1
        self.runs.jobs[folder] = process
        self.assertEqual(self.request('POST', '/api/cancel/replay/exited')[0], 409)
        process.terminate.assert_not_called()

    def test_compare_loads_exact_keys_and_rejects_swapped_sources(self):
        _, phone = self.run_record('phone/first', 'completed')
        _, replay = self.run_record('replay/second', 'completed')
        compare = Mock(return_value={'verified': True})
        self.server.annotations = SimpleNamespace(compare=compare)
        query = urlencode({'phone': phone['key'], 'replay': replay['key']})
        self.assertEqual(self.request('GET', '/api/compare?' + query), (200, {'verified': True}))
        compare.assert_called_once_with(phone, replay)
        swapped = urlencode({'phone': replay['key'], 'replay': phone['key']})
        self.assertEqual(self.request('GET', '/api/compare?' + swapped)[0], 400)


if __name__ == '__main__':
    unittest.main()
