"""Local Windows replay and event review. Run with Python 3.12 and OpenCV."""

import argparse
from datetime import datetime, timezone
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from threading import Lock, Thread
import tomllib
from urllib.parse import parse_qs, urlsplit

from annotations import Annotations, RevisionConflict, csv_report
from shared_passages import replay as replay_shared_passages

HERE = Path(__file__).resolve().parent
BUCKETS = {'phone', 'replay'}
SAFE_ID = re.compile(r'[A-Za-z0-9_-]{1,120}\Z')
IMAGES = {'.jpg', '.jpeg', '.png'}
EDGE_PATHS = ('apps/backend/edge', 'packages/bridge-contracts')


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def media_signature(stream):
    stat = os.fstat(stream.fileno())
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def inside(parent, path, *, strict=True):
    resolved = Path(path).resolve(strict=strict)
    if not resolved.is_relative_to(parent):
        raise ValueError('路径必须在允许的项目目录内')
    return resolved


def load_model_profiles(root, path):
    profiles = read(inside(root, path))
    if not isinstance(profiles, dict):
        raise ValueError('模型预设文件须为 JSON 对象')
    registered = {}
    for key, profile in profiles.items():
        if not SAFE_ID.fullmatch(key) or not isinstance(profile, dict):
            raise ValueError('模型预设标识无效')
        label = profile.get('label')
        if not isinstance(label, str) or not label.strip() or len(label) > 120:
            raise ValueError('模型预设须有名称')
        model = inside(root, root / profile['model'])
        config = inside(root, root / profile['config'])
        if not model.is_file() or model.suffix.lower() != '.onnx' or not config.is_file() or config.suffix.lower() != '.toml':
            raise ValueError('模型预设需要项目内的 ONNX 模型和 TOML 配置')
        registered[key] = {'label': label.strip(), 'model': model, 'config': config}
    return registered


def probe_video(path):
    import cv2

    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        ok, first = cap.read()
        if not ok or not 0 < fps <= 1000 or frames < 1:
            raise ValueError('无法读取有效的录像帧率和帧数')
        height, width = first.shape[:2]
        return dict(path=str(path), sha256=sha(path), fps=fps, frames=frames, width=width, height=height)
    finally:
        cap.release()


def make_replay_config(path, model, output):
    text = path.read_text(encoding='utf-8-sig')
    for section, key, value in (('detector', 'model_path', model), ('publish', 'data_dir', output)):
        pattern = rf'(?ms)(^\[{section}\][^\S\n]*\n)(.*?)(?=^\[|\Z)'

        def replace(match):
            entry = f'{key} = {json.dumps(value.as_posix(), ensure_ascii=False)}'
            body, changed = re.subn(rf'(?m)^\s*{key}\s*=[^\n]*', lambda _: entry, match[2])
            return match[1] + (body if changed else entry + '\n' + body)

        text, count = re.subn(pattern, replace, text)
        if not count:
            text = text.rstrip() + f'\n\n[{section}]\n{key} = {json.dumps(value.as_posix(), ensure_ascii=False)}\n'
    config = tomllib.loads(text)
    if config['detector']['model_path'] != model.as_posix() or config['publish']['data_dir'] != output.as_posix():
        raise ValueError('回放配置去向校验失败')
    return text


def packets(data, video):
    entries, issues = [], []
    for group in ('events', 'candidates'):
        for directory in sorted((data / group).glob('*')):
            if not directory.is_dir():
                continue
            try:
                directory = inside(data, directory)
                if not SAFE_ID.fullmatch(directory.name):
                    raise ValueError('包目录名无效')
                if group == 'candidates' and (directory / 'note.json').is_file():
                    issues.append(dict(packet=directory.name, reason='诊断备注，无裁图'))
                    continue
                source = inside(data, directory / ('source.json' if group == 'events' else 'candidate.json'))
                row = read(source)
                auxiliary = []
                if group == 'events':
                    manifest_path = inside(data, directory / 'metadata.json')
                    manifest = read(manifest_path)
                    item, = manifest['frames']
                    if (row['event_id'], row['direction'], row['crop_frame_id']) != (manifest['event_id'], manifest['direction'], item['frame_id']):
                        raise ValueError('正式包事件、方向或裁图引用不一致')
                    crop_id = item['frame_id']
                    direction = row['direction']
                    expected_digest = item['sha256']
                    auxiliary.append(manifest_path)
                else:
                    crop_id = row['crop_frame_id']
                    direction = row['direction_hint']
                    expected_digest = None
                if not SAFE_ID.fullmatch(crop_id) or direction not in ('in', 'out'):
                    raise ValueError('帧引用或方向无效')
                crop, = [p for p in directory.iterdir() if p.stem == crop_id and p.suffix.lower() in IMAGES]
                crop = inside(data, crop)
                crop_sha = sha(crop)
                if expected_digest is not None and expected_digest != crop_sha:
                    raise ValueError('裁图 SHA-256 与正式包声明不一致')
                source_id = row['source_frame_id']
                match = re.search(r'_(\d{6,})\Z', source_id)
                frame = int(match[1]) if match else None
                if frame is not None and not 1 <= frame <= video['frames']:
                    raise ValueError('来源帧超出录像范围')
                if (row['source_width'], row['source_height']) != (video['width'], video['height']):
                    raise ValueError('来源帧尺寸与录像不一致')
                x1, y1, x2, y2 = row['crop_xyxy']
                if not (0 <= x1 < x2 <= video['width'] and 0 <= y1 < y2 <= video['height']):
                    raise ValueError('裁图坐标超出录像范围')
                entries.append(dict(kind=group, packet=directory.name, frame=frame, frame_id=source_id,
                                    direction=direction, reason=row.get('reason'), boxes=row.get('detections', []),
                                    crop=crop.relative_to(data).as_posix(), crop_sha256=crop_sha,
                                    declared_crop_digest=expected_digest is not None,
                                    bounds=[x1, y1, x2, y2], evidence=[source, crop, *auxiliary]))
            except (OSError, KeyError, ValueError, TypeError) as error:
                issues.append(dict(packet=directory.name, reason=str(error)))
    entries.sort(key=lambda row: (row['frame'] is None, row['frame'] or 0, row['packet']))
    return entries, issues


def android_session_packets(folder, video):
    session_path = inside(folder, folder / 'session.json')
    session = read(session_path)
    if session.get('session_format') != 'agentfridge-android-session-1':
        raise ValueError('不支持此 Android 会话文件')
    if session.get('video_finalize_error') != 0 or session.get('video_sha256') != video['sha256']:
        raise ValueError('Android 录像未正常封存，或与会话记录的摘要不符')
    entries, issues = [], []
    for candidate in sorted((folder / 'events').glob('event-*')):
        try:
            event = inside(folder, candidate)
            manifest_path = inside(event, event / 'metadata.json')
            capture_path = inside(event, event / 'capture.json')
            crop = inside(event, event / 'crop.jpg')
            manifest, captured = read(manifest_path), read(capture_path)
            frame, = manifest['frames']
            if manifest['event_id'] != event.name or manifest['direction'] not in {'in', 'out'}:
                raise ValueError('事件标识或方向不一致')
            digest = sha(crop)
            if frame['sha256'] != digest or frame['byte_size'] != crop.stat().st_size:
                raise ValueError('Android 事件裁图摘要或字节数不一致')
            entries.append(dict(
                kind='events', packet=event.name, frame=None,
                frame_id=f"相机分析帧 {captured['camera_frame_index']}",
                direction=manifest['direction'], reason='Android · 录像帧待对齐',
                boxes=[{'track_id': captured['track_id']}], bounds=None,
                crop=crop.relative_to(folder).as_posix(), crop_sha256=digest,
                declared_crop_digest=True, evidence=[manifest_path, capture_path, crop],
            ))
        except (OSError, KeyError, ValueError, TypeError) as error:
            issues.append(dict(packet=candidate.name, reason=str(error)))
    return entries, issues, session_path


class ReplayNotActive(RuntimeError):
    pass


class Runs:
    def __init__(self, root, output, python, edge_path, edge_revision, edge_checkout=None):
        self.root = root
        self.output = output
        self.python = python
        self.edge_path = edge_path
        self.edge_revision = edge_revision
        self.edge_checkout = edge_checkout
        self.lock = Lock()
        self.jobs = {}
        self.cancellations = {}
        self.media_lock = Lock()
        self.media_verified = {}
        self.model_profiles = {}
        for name in BUCKETS:
            (output / name).mkdir(parents=True, exist_ok=True)

    def index(self):
        rows = [self.detail(path.parent) for path in self.output.glob('*/*/run.json')]
        return sorted(rows, key=lambda row: row['created_at'], reverse=True)

    def folder(self, key):
        mode, run = key.split('/', 1)
        if mode not in BUCKETS or not SAFE_ID.fullmatch(run):
            raise ValueError('无效运行标识')
        return inside(self.output, self.output / mode / run)

    def detail(self, folder):
        with self.lock:
            row = read(folder / 'run.json')
            if row['state'] in {'preparing', 'running', 'cancelling'} and folder not in self.jobs:
                row['state'] = 'interrupted'
        log = folder / 'replay.log'
        if log.is_file():
            with log.open('rb') as stream:
                stream.seek(max(0, log.stat().st_size - 3000))
                row['log_tail'] = stream.read(3000).decode('utf-8', errors='replace')
        return row

    def record(self, folder):
        with self.lock:
            return read(folder / 'run.json')

    def mark_playback(self, key, values):
        folder = self.folder(key)
        with self.lock:
            path = folder / 'run.json'
            run = read(path)
            if not run.get('provenance', {}).get('android_session_verified'):
                raise ValueError('仅可手动定位 Android 会话事件')
            packet = values['packet']
            event = next((item for item in run['events'] if item['packet'] == packet), None)
            if event is None or event['frame'] is not None:
                raise ValueError('找不到待对齐的手机事件')
            seconds = values['seconds']
            if seconds is not None:
                video = run['video']
                limit = video['frames'] / video['fps'] + 0.5
                if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 <= seconds <= limit:
                    raise ValueError('录像位置超出可用时长')
                event['manual_playback_seconds'] = round(seconds, 3)
            else:
                event.pop('manual_playback_seconds', None)
            write(path, run)
            return event

    def verify_checkout(self):
        if self.edge_checkout is None:
            return 'operator_declared'
        head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=self.edge_checkout, text=True).strip()
        changes = subprocess.check_output(['git', 'status', '--porcelain', '--', *EDGE_PATHS],
                                          cwd=self.edge_checkout, text=True)
        if head != self.edge_revision or changes:
            raise ValueError('实际检出的边缘版本与登记 SHA 不同，或边缘与契约目录有未提交改动')
        return 'checked_git_head'

    def verify_media(self, path, stream, expected):
        with self.media_lock:
            signature = media_signature(stream)
            if self.media_verified.get(path) != (signature, expected):
                actual = file_digest(stream, 'sha256').hexdigest()
                if actual != expected or media_signature(stream) != signature:
                    raise ValueError('媒体与运行记录的 SHA-256 不一致，请恢复原始文件')
                self.media_verified[path] = (signature, expected)

    def create(self, mode, values):
        if mode not in BUCKETS:
            raise ValueError('无效运行来源')
        video_file = inside(self.root, values['video'])
        if video_file.suffix.lower() != '.mp4' or not video_file.is_file():
            raise ValueError('请选择项目目录内的 MP4 文件')
        if mode == 'phone':
            original = inside(self.root, values['packets'])
            android_session = (original / 'session.json').is_file()
            if not original.is_dir() or not (android_session or any(
                (original / name).is_dir() for name in ('events', 'candidates')
            )):
                raise ValueError('选择包含 events 或 candidates 的输出根目录')
        else:
            revision_verification = self.verify_checkout()
            profile_id = values.get('model_profile')
            profile = None
            if profile_id is not None:
                if not isinstance(profile_id, str) or profile_id not in self.model_profiles:
                    raise ValueError('未登记的模型预设')
                if 'model' in values or 'config' in values:
                    raise ValueError('预设模型与手动路径只能选择一种')
                profile = self.model_profiles[profile_id]
                settings = inside(self.root, profile['config'])
                model = inside(self.root, profile['model'])
            else:
                settings = inside(self.root, values['config'])
                model = inside(self.root, values['model'])
            if settings.suffix.lower() != '.toml' or model.suffix.lower() != '.onnx':
                raise ValueError('需要 TOML 配置和 ONNX 模型')
            maximum = values.get('max_frames')
            if maximum is not None and (type(maximum) is not int or maximum < 1):
                raise ValueError('帧数上限须为正整数')
            record_trace = values.get('trace', False)
            if type(record_trace) is not bool:
                raise ValueError('逐帧记录开关须为布尔值')
        video = probe_video(video_file)
        now = datetime.now(timezone.utc)
        identifier = now.strftime('%Y%m%dT%H%M%S') + '-' + secrets.token_hex(4)
        folder = self.output / mode / identifier
        key = f'{mode}/{identifier}'
        row = dict(key=key, mode=mode, created_at=now.isoformat(), video=video, state='preparing', events=[], issues=[])
        if mode == 'phone':
            if android_session:
                entries, issues, session_path = android_session_packets(original, video)
            else:
                entries, issues = packets(original, video)
            folder.mkdir()
            if android_session:
                shutil.copyfile(session_path, folder / 'session.json')
                session = read(folder / 'session.json')
                row['android_capture'] = {item: session[item] for item in (
                    'device', 'api_level', 'door_calibration', 'live_inference', 'live_event_count',
                    'analysis_frames', 'analysis_frames_while_recording', 'max_analysis_gap_ns', 'live_error',
                    'battery_start_percent', 'battery_end_percent', 'camera_timestamp_source',
                ) if item in session}
            for entry in entries:
                for path in entry.pop('evidence'):
                    dest = folder / 'data' / path.relative_to(original)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, dest)
                if sha(folder / 'data' / entry['crop']) != entry['crop_sha256']:
                    raise ValueError('导入过程中裁图已变化')
            row.update(state='completed', events=entries, issues=issues, provenance={
                'declared_by_operator': not android_session, 'android_session_verified': android_session,
            })
            write(folder / 'run.json', row)
            return key
        config = make_replay_config(settings, model, folder / 'data')
        folder.mkdir()
        (folder / 'replay.toml').write_text(config, encoding='utf-8')
        row.update(max_frames=maximum, trace=record_trace,
                   provenance=dict(edge_revision=self.edge_revision, edge_revision_verification=revision_verification,
                                   config_sha256=sha(settings),
                                   effective_config_sha256=sha(folder / 'replay.toml'), model_sha256=sha(model)))
        if profile is not None:
            row['provenance'].update(model_profile=profile_id, model_profile_label=profile['label'])
        self.start(folder, row, maximum)
        return key

    def start(self, folder, row, maximum):
        args = [str(self.python), '-B']
        if row.get('trace'):
            args += [str(HERE / 'trace_replay.py'), '--trace', str(folder / 'trace.ndjson')]
        else:
            args += ['-m', 'edge', 'replay']
        args += ['--video', row['video']['path'], '--config', str(folder / 'replay.toml')]
        if maximum is not None:
            args += ['--max-frames', str(maximum)]
        env = os.environ.copy()
        env.update({key: str(folder) for key in ('TEMP', 'TMP', 'TMPDIR', 'APPDATA', 'LOCALAPPDATA')})
        env['PYTHONPATH'] = self.edge_path
        with self.lock:
            row['state'] = 'running'
            write(folder / 'run.json', row)
            try:
                with (folder / 'replay.log').open('wb') as log:
                    process = subprocess.Popen(args, cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT,
                                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except OSError as error:
                row.update(state='failed', issues=[{'reason': str(error)}])
                write(folder / 'run.json', row)
                return
            self.jobs[folder] = process
        Thread(target=self.finish, args=(folder, row, process), daemon=True).start()

    def cancel(self, key):
        if not key.startswith('replay/'):
            raise ValueError('仅可取消电脑回放')
        try:
            folder = self.folder(key)
        except FileNotFoundError as error:
            raise ReplayNotActive('此回放已结束或不由当前服务运行') from error
        with self.lock:
            process = self.jobs.get(folder)
            if process is None:
                raise ReplayNotActive('此回放已结束或不由当前服务运行')
            row = read(folder / 'run.json')
            if row['key'] != key:
                raise ValueError('运行标识与记录不符')
            if folder not in self.cancellations:
                if process.poll() is not None:
                    raise ReplayNotActive('此回放已结束')
                try:
                    process.terminate()
                except OSError as error:
                    if process.poll() is not None:
                        raise ReplayNotActive('此回放已结束') from error
                    raise
                self.cancellations[folder] = datetime.now(timezone.utc).isoformat()
            row.update(state='cancelling', cancel_requested_at=self.cancellations[folder])
            write(folder / 'run.json', row)
            return {'key': key, 'state': row['state']}

    def finish(self, folder, row, process):
        code = None
        try:
            code = process.wait()
            row.update(exit_code=code, state='failed')
            if code == 0:
                last = (folder / 'replay.log').read_bytes().splitlines()[-1]
                summary = json.loads(last)
                if summary['ok'] and not summary['stats']['errors']:
                    items, issues = packets(folder / 'data', row['video'])
                    for item in items:
                        item.pop('evidence')
                    row.update(state='completed', stats=summary['stats'], events=items, issues=issues)
        except (OSError, IndexError, KeyError, TypeError, ValueError) as error:
            row['state'] = 'failed'
            row['issues'].append({'reason': str(error)})
        finally:
            with self.lock:
                requested_at = self.cancellations.pop(folder, None)
                if requested_at is not None:
                    row['cancel_requested_at'] = requested_at
                    if code is not None and code != 0:
                        row['state'] = 'cancelled'
                row['finished_at'] = datetime.now(timezone.utc).isoformat()
                try:
                    write(folder / 'run.json', row)
                finally:
                    self.jobs.pop(folder, None)


class Handler(BaseHTTPRequestHandler):
    def json(self, status, value):
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, expected=None):
        with path.open('rb') as stream:
            if expected is not None:
                self.server.runs.verify_media(path, stream, expected)
            return self.send_stream(path, stream)

    def send_stream(self, path, stream):
        size = os.fstat(stream.fileno()).st_size
        first, last, status = 0, size - 1, 200
        header = self.headers.get('Range')
        if header:
            match = re.fullmatch(r'bytes=(\d+)-(\d*)', header)
            if not match or int(match[1]) >= size or (match[2] and int(match[2]) < int(match[1])):
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            first = int(match[1])
            if match[2]:
                last = min(last, int(match[2]))
            status = 206
        self.send_response(status)
        self.send_header('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(last - first + 1))
        if status == 206:
            self.send_header('Content-Range', f'bytes {first}-{last}/{size}')
        self.end_headers()
        stream.seek(first)
        remaining = last - first + 1
        while remaining:
            data = stream.read(min(65536, remaining))
            if not data:
                break
            self.wfile.write(data)
            remaining -= len(data)

    def do_GET(self):
        if self.headers.get('Host') != self.server.host:
            return self.json(403, {'error': '仅接受本机地址'})
        request = urlsplit(self.path)
        path = request.path
        try:
            if path == '/':
                return self.send_file(HERE / 'index.html')
            if path == '/api/runs':
                profiles = [{'id': key, 'label': value['label']}
                            for key, value in self.server.runs.model_profiles.items()]
                return self.json(200, {'token': self.server.token, 'runs': self.server.runs.index(),
                                       'model_profiles': profiles,
                                       'shared_core': getattr(self.server, 'shared_core', None) is not None})
            if path == '/api/compare':
                query = parse_qs(request.query)
                desktop_baseline = 'baseline' in query
                left_key = query.get('baseline' if desktop_baseline else 'phone', [''])[0]
                replay_key = query.get('replay', [''])[0]
                left_prefix = 'replay/' if desktop_baseline else 'phone/'
                if not left_key.startswith(left_prefix) or not replay_key.startswith('replay/'):
                    raise ValueError('请选择两次要对照的运行')
                baseline = self.server.runs.record(self.server.runs.folder(left_key))
                replay = self.server.runs.record(self.server.runs.folder(replay_key))
                compare = self.server.annotations.compare
                return self.json(200, compare(baseline, replay, desktop_baseline=True)
                                 if desktop_baseline else compare(baseline, replay))
            if path.startswith('/api/trace/replay/'):
                folder = self.server.runs.folder(path.removeprefix('/api/trace/'))
                row = self.server.runs.record(folder)
                frame = int(parse_qs(request.query).get('frame', ['0'])[0])
                if not 1 <= frame <= row['video']['frames']:
                    raise ValueError('帧号超出录像范围')
                if row['state'] != 'completed' or not row.get('trace'):
                    return self.json(404, {'error': '此运行没有已完成的逐帧记录'})
                trace = inside(folder, folder / 'trace.ndjson')
                with trace.open(encoding='utf-8') as stream:
                    for number, line in enumerate(stream, start=1):
                        if number == frame:
                            entry = json.loads(line)
                            if entry['frame'] != frame:
                                raise ValueError('逐帧记录的帧序不一致')
                            return self.json(200, entry)
                return self.json(404, {'error': '本次回放未处理这一帧'})
            if path.startswith('/api/review/'):
                folder = self.server.runs.folder(path.removeprefix('/api/review/'))
                clip = parse_qs(request.query).get('clip', [None])[0]
                return self.json(200, {'review': self.server.annotations.review(self.server.runs.record(folder), clip)})
            if path.startswith('/api/export/'):
                key, _, format_name = path.removeprefix('/api/export/').rpartition('.')
                if format_name not in {'json', 'csv'}:
                    return self.json(404, {'error': '未知导出格式'})
                folder = self.server.runs.folder(key)
                report = self.server.annotations.review(self.server.runs.record(folder))
                if report is None:
                    return self.json(404, {'error': '请先保存标注'})
                if format_name == 'csv':
                    body, media = csv_report(report), 'text/csv; charset=utf-8'
                else:
                    body = (json.dumps(report, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
                    media = 'application/json; charset=utf-8'
                self.send_response(200)
                self.send_header('Content-Type', media)
                self.send_header('Content-Disposition', f'attachment; filename="{report["clip_id"]}-{folder.name}.{format_name}"')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            if path.startswith('/media/'):
                _, _, kind, mode, run, *pieces = path.split('/')
                folder = self.server.runs.folder(f'{mode}/{run}')
                row = self.server.runs.record(folder)
                if kind == 'video' and not pieces:
                    return self.send_file(inside(self.server.runs.root, row['video']['path']), row['video']['sha256'])
                if kind == 'crop':
                    match = next((entry for entry in row['events'] if entry['crop'] == '/'.join(pieces)), None)
                    if match is not None:
                        return self.send_file(inside(folder / 'data', folder / 'data' / Path(*pieces)), match['crop_sha256'])
            return self.json(404, {'error': '内容不存在'})
        except (BrokenPipeError, ConnectionResetError):
            return
        except (OSError, ValueError, KeyError) as error:
            return self.json(400, {'error': str(error)})

    def do_POST(self):
        if (self.headers.get('Host') != self.server.host or self.headers.get('Origin') != 'http://' + self.server.host
                or self.headers.get('X-Run-Token') != self.server.token):
            return self.json(403, {'error': '请求未通过本机校验'})
        try:
            if self.path.startswith('/api/shared-passages/replay/'):
                core = getattr(self.server, 'shared_core', None)
                if core is None:
                    return self.json(503, {'error': '尚未配置共享事件核心'})
                folder = self.server.runs.folder(self.path.removeprefix('/api/shared-passages/'))
                row = self.server.runs.record(folder)
                if row['state'] != 'completed' or not row.get('trace'):
                    return self.json(409, {'error': '请选择带有逐帧记录的已完成电脑回放'})
                trace = inside(folder, folder / 'trace.ndjson')
                with trace.open(encoding='utf-8') as stream:
                    passages = replay_shared_passages(stream, *core, max_gap_ns=250_000_000)
                return self.json(200, {'source': 'shared_event_core', 'crossings': passages})
            if self.path.startswith('/api/cancel/'):
                result = self.server.runs.cancel(self.path.removeprefix('/api/cancel/'))
                return self.json(202, result)
            if self.path.startswith(('/api/run/', '/api/review/', '/api/import-labels/', '/api/playback/')):
                is_review = self.path.startswith(('/api/review/', '/api/import-labels/'))
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= (1048576 if is_review else 16384):
                    raise ValueError('无效的请求长度')
                values = json.loads(self.rfile.read(size))
                if not isinstance(values, dict):
                    raise ValueError('输入必须为 JSON 对象')
                if self.path.startswith('/api/playback/'):
                    return self.json(200, {'event': self.server.runs.mark_playback(
                        self.path.removeprefix('/api/playback/'), values,
                    )})
                if self.path.startswith('/api/import-labels/'):
                    folder = self.server.runs.folder(self.path.removeprefix('/api/import-labels/'))
                    result = self.server.annotations.import_labels(self.server.runs.record(folder), values.get('report'),
                                                                   revision=values.get('revision'))
                    return self.json(200, {'review': result})
                if is_review:
                    folder = self.server.runs.folder(self.path.removeprefix('/api/review/'))
                    result = self.server.annotations.save(self.server.runs.record(folder), values)
                    return self.json(200, {'review': result})
                key = self.server.runs.create(self.path.removeprefix('/api/run/'), values)
                return self.json(201, {'key': key})
            return self.json(404, {'error': '操作不存在'})
        except (ReplayNotActive, RevisionConflict) as error:
            return self.json(409, {'error': str(error)})
        except (OSError, KeyError, ValueError, TypeError, subprocess.CalledProcessError) as error:
            return self.json(400, {'error': str(error)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=HERE / 'runs')
    parser.add_argument('--edge-python', type=Path, required=True)
    parser.add_argument('--edge-revision', required=True, help='记录交接方指定的边缘源码 SHA')
    parser.add_argument('--edge-checkout', type=Path, help='核验 Git HEAD 并从检出目录加载边缘与契约源码')
    parser.add_argument('--shared-java', type=Path)
    parser.add_argument('--shared-classes', type=Path)
    parser.add_argument('--model-profiles', type=Path, help='加载本地电脑回放模型预设')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    if not re.fullmatch('[a-f0-9]{40}', args.edge_revision):
        parser.error('edge-revision 需要完整提交 SHA')
    root = args.workspace.resolve(strict=True)
    if bool(args.shared_java) != bool(args.shared_classes):
        parser.error('--shared-java 和 --shared-classes 需要一起指定')
    shared_core = None
    if args.shared_java:
        java = inside(root, args.shared_java)
        classes = inside(root, args.shared_classes)
        inside(classes, classes / 'fridge/edge/PassageReplay.class')
        shared_core = (java, classes)
    output = inside(root, args.output, strict=False)
    if not output.is_relative_to(HERE) or output == HERE:
        parser.error('输出应位于工具目录的独立子目录中')
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    checkout = inside(root, args.edge_checkout) if args.edge_checkout else None
    edge_path = os.environ.get('PYTHONPATH', '')
    if checkout is not None:
        edge_path = os.pathsep.join(str(inside(checkout, checkout / name))
                                    for name in (EDGE_PATHS[0], EDGE_PATHS[1] + '/src'))
    server.runs = Runs(root, output, inside(root, args.edge_python), edge_path, args.edge_revision, checkout)
    if args.model_profiles:
        server.runs.model_profiles = load_model_profiles(root, args.model_profiles)
    server.annotations = Annotations(output / '_annotations', read, write, Lock())
    server.host = f'127.0.0.1:{server.server_port}'
    server.token = secrets.token_urlsafe(24)
    server.shared_core = shared_core
    print(f'http://{server.host}/', flush=True)
    with server:
        server.serve_forever()


if __name__ == '__main__':
    main()
