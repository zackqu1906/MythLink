"""LAN tablet capture. Run: python -m tools.tablet_stroke_lab.server."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import secrets
import socket
import threading
import time
from urllib.parse import urlparse
import uuid

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).parent


def transitions(events):
    """Endpoint constraints only: never fabricate in-air points."""
    result, up, active = [], None, False
    for e in events:
        if e['kind'] == 'down':
            if up is not None:
                result.append(dict(start_ms=up['host_ms'], end_ms=e['host_ms'],
                    duration_ms=e['host_ms']-up['host_ms'],
                    start=[up['x'], up['y']], end=[e['x'], e['y']],
                    dx=e['x']-up['x'], dy=e['y']-up['y'],
                    z=None, continuous_air_trajectory=None))
            active, up = True, None
        elif e['kind'] == 'up' and active:
            up, active = e, False
        elif e['kind'] == 'cancel':
            up, active = None, False
    return result


def validate_trial(data):
    uuid.UUID(data['id'])
    events = data['events']
    if not isinstance(events, list) or not 2 <= len(events) <= 100000:
        raise ValueError('轨迹为空或过长')
    previous, active = -math.inf, False
    for e in events:
        if e['kind'] not in ('down', 'move', 'up', 'cancel'):
            raise ValueError('未知触摸事件')
        for key in ('host_ms', 'client_ms', 'x', 'y'):
            if not isinstance(e[key], (int, float)) or not math.isfinite(e[key]):
                raise ValueError('轨迹包含无效数值')
        if e['client_ms'] < previous:
            raise ValueError('触摸时间顺序错误')
        previous = e['client_ms']
        if e['kind'] == 'down':
            if active:
                raise ValueError('重叠触摸')
            active = True
        else:
            if not active:
                raise ValueError('触摸缺少起点')
            if e['kind'] in ('up', 'cancel'):
                active = False
    if active:
        raise ValueError('触摸尚未结束')


class Lab:
    def __init__(self, output):
        self.output = output
        self.lock = threading.RLock()
        self.worker = None
        self.stop = threading.Event()
        self.path = None
        self.phase = 'idle'
        self.error = ''
        self.count = 0
        self.last = None
        self.hardware = {}
        self.stats = {}
        self.session_id = None

    def status(self):
        with self.lock:
            return dict(phase=self.phase, error=self.error, count=self.count,
                age_ms=None if self.last is None else time.monotonic()*1000-self.last,
                session_id=self.session_id, hardware=self.hardware, stats=self.stats)

    def connect(self, name):
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError('戒指连接或采集正在进行')
            if not isinstance(name, str) or not name.strip():
                raise ValueError('请输入戒指名称')
            self.session_id = datetime.now().strftime('%Y%m%d-%H%M%S-') + secrets.token_hex(3)
            self.path = self.output / self.session_id
            self.path.mkdir(parents=True)
            self.phase, self.error, self.count, self.last = 'connecting', '', 0, None
            self.hardware, self.stats = {}, {}
            self.stop.clear()
            self.worker = threading.Thread(target=lambda: asyncio.run(self.capture(name)), daemon=True)
            self.worker.start()
        return self.status()

    async def capture(self, name):
        session = None
        anchor = None
        previous_device = None
        wrap = 0
        packet_host = 0
        started = datetime.now(timezone.utc).isoformat()
        try:
            from tools.imu_speech_lab.raw_sdk import RawSession
            with (self.path/'imu.jsonl').open('w', encoding='utf-8', buffering=1) as imu, (self.path/'wire.jsonl').open('w', encoding='utf-8', buffering=1) as wire:
                def on_wire(direction, data):
                    nonlocal packet_host
                    packet_host = time.monotonic()*1000
                    wire.write(json.dumps(dict(host_ms=packet_host, direction=direction, hex=data.hex()))+'\n')

                def on_imu(sample):
                    nonlocal anchor, previous_device, wrap
                    raw_t = sample.uptime_ms
                    if previous_device is not None and raw_t < previous_device - 2**31:
                        wrap += 2**32
                    device_t = raw_t + wrap
                    previous_device = raw_t
                    if anchor is None:
                        # First sample is 45 ms before packet end (10 samples, 200 Hz).
                        anchor = packet_host - (device_t + 45)
                    record = asdict(sample)
                    record.update(host_receive_ms=packet_host, device_unwrapped_ms=device_t,
                                  host_estimate_ms=device_t+anchor)
                    imu.write(json.dumps(record)+'\n')
                    with self.lock:
                        self.count += 1
                        self.last = packet_host

                session = RawSession(on_imu, lambda _: None, on_wire)
                await session.connect(name)
                await session.start(microphone=False)
                with self.lock:
                    self.hardware = session.hardware
                    self.phase = 'recording'
                while not self.stop.is_set():
                    self.stats = dict(session.stats)
                    if session.error:
                        raise RuntimeError(session.error)
                    if not session.connected or self.last is None or time.monotonic()*1000-self.last > 3000:
                        raise RuntimeError('戒指断开或超过 3 秒没有 IMU；本次数据已保留，请重新连接')
                    await asyncio.sleep(.1)
                await session.disconnect()
                session = None
        except Exception as exc:
            self.error = str(exc)
        finally:
            if session:
                self.hardware, self.stats = session.hardware, dict(session.stats)
                try:
                    await session.disconnect()
                except Exception:
                    pass
            with self.lock:
                self.phase = 'error' if self.error else 'stopped'
                metadata = dict(schema=1, started_utc=started, **self.status(),
                    units=dict(accel='m/s² (includes gravity)', gyro='deg/s', coordinates='normalized screen: x right, y down'),
                    ring_host_anchor_ms=anchor,
                    timing_note='Ring host estimate anchored to first packet arrival; BLE latency and clock drift remain. Browser sync RTT is NOT total timing accuracy. Keep wire/device timestamps for realignment.',
                    air_note='Only lift and landing endpoints measured. No in-air XY path or Z ground truth.')
                (self.path/'metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')

    def save_trial(self, data):
        validate_trial(data)
        sid = data['session_id']
        if not isinstance(sid, str) or '/' in sid or '\\' in sid or '..' in sid:
            raise ValueError('无效会话')
        path = self.output / sid
        if not path.is_dir():
            raise ValueError('采集会话不存在；请保留本地备份')
        data['transitions'] = transitions(data['events'])
        data['server_saved_ms'] = time.monotonic()*1000
        data['quality'] = dict(cancelled=any(e['kind']=='cancel' for e in data['events']),
            air_ground_truth='endpoints_only', requires_timing_review=True)
        dest = path / (str(uuid.UUID(data['id'])) + '.json')
        with self.lock:
            if not dest.exists():
                temp = dest.with_suffix('.tmp')
                temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                temp.replace(dest)
        return dict(saved=True, file=str(dest), transitions=len(data['transitions']))


def handler(lab, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, data, code=200, mime='application/json; charset=utf-8'):
            body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            route = urlparse(self.path).path
            if route in ('/', '/app.js', '/style.css'):
                name = {'/':'index.html', '/app.js':'app.js', '/style.css':'style.css'}[route]
                mime = {'/':'text/html', '/app.js':'text/javascript', '/style.css':'text/css'}[route]
                return self.reply((STATIC/name).read_bytes(), mime=mime+'; charset=utf-8')
            if self.headers.get('X-Lab-Token') != token:
                return self.reply(dict(error='请使用电脑提供的完整链接打开'), 403)
            if route == '/api/clock':
                return self.reply(dict(host_ms=time.monotonic()*1000))
            if route == '/api/status':
                return self.reply(lab.status())
            self.reply(dict(error='Not found'), 404)

        def do_POST(self):
            if self.headers.get('X-Lab-Token') != token:
                return self.reply(dict(error='链接令牌失效，请使用电脑提供的最新链接'), 403)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 16000000:
                    raise ValueError('请求大小无效')
                data = json.loads(self.rfile.read(size))
                route = urlparse(self.path).path
                if route == '/api/connect':
                    result = lab.connect(data.get('name'))
                elif route == '/api/stop':
                    lab.stop.set()
                    result = dict(stopping=True)
                elif route == '/api/trial':
                    result = lab.save_trial(data)
                else:
                    return self.reply(dict(error='Not found'), 404)
                self.reply(result)
            except (ValueError, KeyError, TypeError) as exc:
                self.reply(dict(error=str(exc)), 400)
            except Exception as exc:
                self.reply(dict(error=str(exc)), 500)
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--output', type=Path, default=ROOT/'data'/'tablet_stroke_lab')
    args = parser.parse_args()
    token = secrets.token_urlsafe(24)
    lab = Lab(args.output)
    server = ThreadingHTTPServer((args.host, args.port), handler(lab, token))
    addresses = {'127.0.0.1'}
    addresses.update(socket.gethostbyname_ex(socket.gethostname())[2])
    for address in sorted(addresses):
        print(f'http://{address}:{args.port}/#token={token}', flush=True)
    print('Tablet and PC must share LAN. Ctrl+C stops and preserves recording.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        lab.stop.set()
        if lab.worker:
            lab.worker.join(timeout=35)
        server.server_close()


if __name__ == '__main__':
    main()
