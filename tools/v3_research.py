#!/usr/bin/env python3
"""Observe the unchanged V3 Final; explicit ground truth, durable experiment journal.

Python standard library only on the Pi. Dashboard: http://127.0.0.1:8765
No changes to recognition, calibration, journals or backend requests.
"""
import argparse
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import random
import re
import signal
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
PRODUCTS = ['BIMBIMPOCA', 'CAFEG7', 'giay uot', 'sua Vina', 'sua dac']
VERSION = 'research-observer-1.0'


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def make_plan(repetitions=50, seed=20261020):
    pairs = [(p, r) for p in PRODUCTS for r in range(1, repetitions+1)]
    random.Random(seed).shuffle(pairs)
    return [dict(slot=f'{PRODUCTS.index(p)+1}-{r:02}-{a}', product=p,
                 repetition=r, action=a, order=i*2+j+1)
            for i, (p, r) in enumerate(pairs) for j, a in enumerate(('ADD', 'REMOVE'))]


def read_journal(path):
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f'Journal damaged at line {n}; preserve and repair before resume') from exc
    return rows


def parse_line(line):
    """Multiple threads can concatenate log lines; parse each recognized segment."""
    segments = re.split(r'(?=V3 FINAL LATENCY \||V3 FINAL ACK \||V3 ToF \||V3 WEIGHT PHASE \||V3 FINAL \||V3 FINAL STATUS \||V3 FINAL READY \||V3 FINAL REJECTED \||V3 BUFFER \||V3 LIVE \||V3 HX711 \||CTRL\+C)', line)
    result = []
    for s in segments:
        s = s.strip()
        if not s:
            continue
        m = re.search(r'V3 FINAL ACK \| (ĐÃ THÊM|ĐÃ XÓA): (.*?) \| ([+-]?[\d.]+) g \| session (\S+) \| event (\S+)', s)
        if m:
            result.append(dict(kind='ack', action='ADD' if m[1]=='ĐÃ THÊM' else 'REMOVE',
                               product=m[2], weight_g=float(m[3]), session=m[4], event=m[5]))
        elif s.startswith('V3 FINAL LATENCY |'):
            m = re.search(r'event=(\S+)', s)
            if m:
                d = dict(kind='latency', event=m[1])
                for key, value in re.findall(r'(\w+)=([^ |]+)', s):
                    if key == 'event':
                        continue
                    d[key] = float(value[:-1]) if re.fullmatch(r'[\d.]+s', value) else value
                result.append(d)
        elif s.startswith('V3 ToF |'):
            m = re.search(r'\| (ENTER|CLEAR) \| (.*?) \| stamp=([\d.]+)', s)
            if m:
                result.append(dict(kind='tof', edge=m[1], ranges=m[2], stamp=float(m[3])))
        elif s.startswith('V3 WEIGHT PHASE |'):
            m = re.search(r'#(\d+) \| (ADD|REMOVE) \| change t=([\d.]+)s', s)
            if m:
                result.append(dict(kind='phase', passage=int(m[1]), action=m[2], change_s=float(m[3])))
        elif s.startswith('V3 BUFFER |'):
            m = re.search(r'lượt (\d+) \| (cart|gate) frame=(\d+) \| (.*?) \| .*?submit->result (\d+)ms \| frame->result (\d+)ms', s)
            if m:
                result.append(dict(kind='buffer', passage=int(m[1]), camera=m[2], frame=int(m[3]),
                                   detections=m[4], request_ms=int(m[5]), frame_ms=int(m[6])))
        elif s.startswith('V3 LIVE |'):
            m = re.search(r'AI (\d+)ms \| capture->result (\d+)ms', s)
            if m:
                result.append(dict(kind='live', ai_ms=int(m[1]), capture_ms=int(m[2])))
        elif s.startswith('V3 FINAL READY |'):
            result.append(dict(kind='ready', text=s))
        elif s.startswith('V3 FINAL REJECTED |'):
            result.append(dict(kind='rejected', text=s))
        elif s.startswith(('V3 FINAL |', 'V3 FINAL STATUS |')):
            if 'CHƯA XÁC NHẬN' in s:
                result.append(dict(kind='manual', text=s))
            elif 'CHỜ GM65' in s or 'GM65 đã nhận mã' in s:
                result.append(dict(kind='barcode', text=s))
        elif s.startswith('CTRL+C'):
            result.append(dict(kind='reset', text=s))
        elif 'V3 failed:' in s or 'Traceback (most recent call last)' in s:
            result.append(dict(kind='fault', text=s))
        elif s.startswith('V3 HX711 |') and (re.search(r'(clock_faults|timeouts|saturated|ipc_drops)=[1-9]', s) or re.search(r'error=(?!none)\S+', s)):
            result.append(dict(kind='fault', text=s))
    return result


class Study:
    def __init__(self, folder, backend, repetitions=50, seed=20261020, deadline=15.):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        manifest = self.folder / 'manifest.json'
        if manifest.exists():
            self.manifest = json.loads(manifest.read_text(encoding='utf-8'))
            if self.manifest['backend_url'] != backend:
                raise ValueError('Backend differs from saved study; use a new study directory')
            old_hashes = self.manifest['fingerprint']
            changed = [p for p, h in old_hashes.items() if digest(ROOT / p) != h]
            if changed:
                raise ValueError('Firmware changed since study start: '+', '.join(changed))
        else:
            files = sorted({p.relative_to(ROOT).as_posix() for directory in ('v3', 'pi')
                            for p in (ROOT/directory).glob('*.py')})
            files += ['v3/run_v3.sh', 'v3/run_v3_final.sh',
                      'pi/models/gate_v3_final_320.tflite', 'pi/ai_10products_mapping.json',
                      'pi/hx711_calibration.json']
            self.manifest = dict(schema=VERSION, study_id=str(uuid.uuid4()), created_utc=now(),
                                 backend_url=backend, deadline_s=deadline, seed=seed,
                                 repetitions=repetitions, products=PRODUCTS, plan=make_plan(repetitions, seed),
                                 fingerprint={f: digest(ROOT/f) for f in files},
                                 host=dict(system=platform.platform(), python=platform.python_version()),
                                 protocol='One object per trial; alternating ADD/REMOVE pairs; randomized pair order; first valid attempt per slot is primary; failures remain failures; invalid trials need an external protocol reason.')
            manifest.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        loaded = read_journal(self.folder/'journal.jsonl')
        self.seq = max([r['seq'] for r in loaded] or [0])
        self.rows = [r for r in loaded if r['type']!='raw']
        del loaded
        self.file = (self.folder/'journal.jsonl').open('a', encoding='utf-8', buffering=1)
        self.raw = (self.folder/'firmware.log').open('a', encoding='utf-8', buffering=1)
        self.run = str(uuid.uuid4())
        self.active = None
        self.alive = False
        self.last_status = 'Chờ V3 khởi động'
        self.token = uuid.uuid4().hex
        starts = {r['trial']: r for r in self.rows if r['type']=='start'}
        closed = {r['trial'] for r in self.rows if r['type']=='finish'}
        for tid in starts.keys()-closed:
            self.append('interrupted', trial=tid, reason='Observer stopped; operator must adjudicate this trial')
        self.append('run', run=self.run, fingerprint=self.manifest['fingerprint'])

    def append(self, kind, **fields):
        self.seq += 1
        row = dict(seq=self.seq, utc=now(), monotonic=time.monotonic(), type=kind, **fields)
        self.file.write(json.dumps(row, ensure_ascii=False)+'\n')
        self.file.flush()
        # Sync human boundaries, not every debug line: avoid stalling the V3 pipe.
        if kind not in ('raw', 'event'):
            os.fsync(self.file.fileno())
        if kind != 'raw':
            self.rows.append(row)
        return row

    def state(self):
        with self.lock:
            closed = {r['trial']: r for r in self.rows if r['type']=='finish'}
            starts = {r['trial']: r for r in self.rows if r['type']=='start'}
            completed = {starts[t]['slot'] for t, r in closed.items() if not r['invalid']}
            pending = [dict(trial=t, **{k:v for k,v in r.items() if k in ('slot','product','action')})
                       for t,r in starts.items() if t not in closed and t != self.active]
            active = starts.get(self.active)
            events = [r for r in self.rows if r.get('trial')==self.active and r['type']=='event'] if self.active else []
            return dict(alive=self.alive, status=self.last_status,
                        active=active, events=events[-20:], pending=pending,
                        completed=len(completed), target=len(self.manifest['plan']),
                        next=next((p for p in self.manifest['plan'] if p['slot'] not in completed), None),
                        deadline_s=self.manifest['deadline_s'], token=self.token,
                        elapsed=(time.monotonic()-active['monotonic']) if active else 0)

    def control(self, data):
        with self.lock:
            command = data['command']
            if command == 'start':
                state = self.state()
                if not self.alive or self.active or state['pending']:
                    raise ValueError('V3 chưa chạy hoặc còn lượt chưa kết thúc/đối chiếu')
                slot = state['next']
                if not slot:
                    raise ValueError('Đã hoàn tất kế hoạch')
                self.active = str(uuid.uuid4())
                self.append('start', trial=self.active, run=self.run, **slot,
                            conditions=str(data.get('conditions','')).strip())
            elif command == 'finish':
                trial = data.get('trial') or self.active
                starts = {r['trial']:r for r in self.rows if r['type']=='start'}
                if trial not in starts or any(r['type']=='finish' and r['trial']==trial for r in self.rows):
                    raise ValueError('Không có lượt mở này')
                invalid = data.get('invalid') is True
                reason = str(data.get('reason', '')).strip()
                if invalid and not reason:
                    raise ValueError('Lượt sai quy trình cần lý do; lỗi hệ thống là lượt hợp lệ thất bại')
                if data.get('performed') is not True and not invalid:
                    raise ValueError('Xác nhận đã thực hiện thao tác; không thực hiện thì chọn sai quy trình')
                if trial == self.active and not invalid:
                    events = [r['data']['kind'] for r in self.rows if r['type']=='event' and r.get('trial')==trial]
                    if not any(k in events for k in ('ack','manual','rejected','fault','reset')) and time.monotonic()-starts[trial]['monotonic'] < self.manifest['deadline_s']:
                        raise ValueError('Chưa có kết quả: chờ hết hạn ghi nhận trước khi kết thúc lượt thất bại')
                self.append('finish', trial=trial, invalid=invalid, reason=reason,
                            performed=data.get('performed') is True,
                            assisted=data.get('assisted') is True,
                            frontend=data.get('frontend') if isinstance(data.get('frontend'), bool) else None)
                if self.active == trial:
                    self.active = None
            else:
                raise ValueError('Unknown command')
            return self.state()

    def feed(self, line):
        with self.lock:
            self.raw.write(line+'\n')
            parsed = parse_line(line)
            raw = self.append('raw', run=self.run, text=line, trial=self.active)
            for event in parsed:
                self.append('event', run=self.run, trial=self.active, raw_seq=raw['seq'], data=event)
                if event['kind'] in ('ready','manual','barcode','fault','ack','reset'):
                    self.last_status = event.get('text') or f"ACK {event['action']} {event['product']}"


HTML = '''<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>V3 Research • 500 lượt</title><style>
body{font:17px Arial;background:#f2f5f8;color:#172d44;max-width:1050px;margin:30px auto;padding:15px}h1{font-size:28px}section{background:white;padding:24px;margin:16px 0;border-radius:12px;border:1px solid #d9e1e9}button{font:inherit;padding:14px 20px;margin:6px;border:0;border-radius:7px;background:#245ba6;color:white;cursor:pointer}button:disabled{opacity:.4}input[type=text],textarea{font:inherit;padding:10px;box-sizing:border-box;width:100%;margin:8px 0}label{display:block;margin:12px 0}.warn{color:#a83222}pre{font:13px monospace;white-space:pre-wrap;max-height:270px;overflow:auto}#next{font-size:25px;font-weight:bold}small{color:#526274}progress{width:100%;height:18px}</style>
<h1>SmartCart V3 · Thử nghiệm ADD / REMOVE</h1><p id="progress"></p><progress id="bar"></progress>
<section><small>THAO TÁC THỰC TẾ ĐƯỢC ĐỊNH TRƯỚC</small><p id="next"></p>
<label>Điều kiện / phiên / tư thế sản phẩm<input id="conditions" type="text" placeholder="Ví dụ: phòng đèn LED; nhãn hướng CAM2; ánh sáng, vị trí cố định"></label>
<p>Khôi phục giỏ vật lý và giỏ backend cho khớp. Chờ V3 sẵn sàng, ToF CLEAR, cân ổn định.</p>
<button id="start" onclick="act('start')">BẮT ĐẦU LƯỢT → sau đó mới thao tác</button>
<p id="timer"></p><p id="status"></p></section>
<section><h2>Kết thúc và xác nhận quan sát</h2>
<label><input id="performed" type="checkbox"> Tôi đã thực hiện đúng sản phẩm và chiều thao tác đã chỉ định</label>
<label><input id="assisted" type="checkbox"> Có can thiệp / quét GM65 trong lượt này</label>
<label>Frontend: <select id="frontend"><option value="">Chưa kiểm chứng</option><option value="true">Cập nhật đúng</option><option value="false">Sai / chưa cập nhật</option></select></label>
<label><input id="invalid" type="checkbox"> Sai quy trình bên ngoài hệ thống (không dùng để loại lượt hệ thống lỗi)</label>
<input id="reason" type="text" placeholder="Ghi chú lỗi / lý do sai quy trình">
<button id="finish" onclick="act('finish')">LƯU KẾT QUẢ LƯỢT</button>
<p>Hạn ghi nhận ACK: 15 giây từ lúc bấm bắt đầu. Chờ hệ thống xử lý xong trước khi lưu. Nếu thất bại, vẫn lưu và đối chiếu giỏ trước lượt tiếp.</p>
<div id="pending"></div><p id="error" class="warn"></p></section>
<section><h2>Sự kiện trong lượt</h2><pre id="events"></pre><small>Backend ACK ≠ xác nhận frontend. Bộ ghi không điều khiển hay bỏ qua kiểm tra của V3. Dùng Q tại cửa sổ V3 để thoát giữ phiên.</small></section>
<script>let state,token;const $=id=>document.getElementById(id);async function refresh(){state=await(await fetch('/state')).json();token=state.token;
$('progress').textContent=`Đã lưu ${state.completed} / ${state.target} lượt hợp lệ`; $('bar').max=state.target;$('bar').value=state.completed;
let p=state.active||state.next;$('next').textContent=p?`${p.product} · ${p.action} · lần ${p.repetition} / 50`:'Hoàn tất kế hoạch';
$('start').disabled=!!state.active||!state.alive||state.pending.length>0||!state.next;$('finish').disabled=!state.active;
$('timer').textContent=state.active?`Đang ghi ${state.elapsed.toFixed(1)} s / ${state.deadline_s} s`:'Chưa bắt đầu lượt';
$('status').textContent=state.status;$('events').textContent=state.events.map(e=>JSON.stringify(e.data)).join('\\n');
$('pending').replaceChildren();for(let p of state.pending){let b=document.createElement('button');b.textContent=`Đối chiếu lượt gián đoạn ${p.product} ${p.action}`;b.onclick=()=>act('finish',p.trial);$('pending').append(b)}}
async function act(command,trial){try{let f=$('frontend').value;let r=await fetch('/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token,command,trial,conditions:$('conditions').value,performed:$('performed').checked,assisted:$('assisted').checked,frontend:f===''?null:f==='true',invalid:$('invalid').checked,reason:$('reason').value})});let d=await r.json();if(!r.ok)throw Error(d.error);$('error').textContent='';if(command==='finish'){for(let i of ['performed','assisted','invalid'])$(i).checked=false;$('reason').value='';$('frontend').value=''}await refresh()}catch(e){$('error').textContent=e.message}}
refresh();setInterval(refresh,1500);</script></html>'''


def serve(study, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, code, data):
            content = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            # Prevent DNS rebinding. Dashboard is local-only; use SSH port forwarding.
            if self.headers.get('Host','') not in (f'127.0.0.1:{port}', f'localhost:{port}'):
                return self.send_json(403, {'error':'Local access only'})
            if self.path == '/state':
                return self.send_json(200, study.state())
            if self.path != '/':
                return self.send_json(404, {'error':'Not found'})
            body = HTML.replace('15 giây', f"{study.manifest['deadline_s']:g} giây").encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            try:
                if self.path != '/control':
                    raise ValueError('Unknown path')
                data = json.loads(self.rfile.read(min(10000, int(self.headers.get('Content-Length','0')))))
                if data.pop('token',None) != study.token:
                    return self.send_json(403, {'error':'Invalid token; reload dashboard'})
                self.send_json(200, study.control(data))
            except (KeyError, ValueError) as exc:
                self.send_json(400, {'error':str(exc)})
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('backend_url')
    parser.add_argument('--study', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--deadline', type=float, default=15.)
    args, extra = parser.parse_known_args()
    if extra not in ([], ['--show-ai']):
        parser.error('Only --show-ai is forwarded; fixed V3 settings for reproducibility')
    if not 5 <= args.deadline <= 120:
        parser.error('Deadline must be between 5 and 120 seconds')
    if sys.platform != 'linux':
        parser.error('Run collector on the Pi; generate reports on Windows')
    # One observer per study; kernel releases this lock after a crash.
    import fcntl
    args.study.mkdir(parents=True, exist_ok=True)
    lock = (args.study/'.observer.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error('This study already has a running observer')
    study = Study(args.study, args.backend_url, deadline=args.deadline)
    server = serve(study, args.port)
    print(f'RESEARCH | http://127.0.0.1:{args.port} | {args.study.resolve()}', flush=True)
    print('RESEARCH | Original V3 command follows. Q keeps cart session; Ctrl+C resets cart as in original V3.', flush=True)
    command = ['bash', str(ROOT/'v3/run_v3_final.sh'), args.backend_url, *extra]
    env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
    # Keep SIGINT handler (not SIG_IGN): child retains original Ctrl+C behavior.
    signal.signal(signal.SIGINT, lambda *_: None)
    try:
        with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding='utf-8', errors='replace', bufsize=1, env=env) as child:
            study.alive = True
            for line in child.stdout:
                study.feed(line.rstrip('\r\n'))
                print(line, end='', flush=True)
            code = child.wait()
            with study.lock:
                study.alive = False
                study.append('exit', run=study.run, code=code)
            print('RESEARCH | V3 stopped. Close/adjudicate the last trial in dashboard; Enter here to finish.', flush=True)
            input()
    finally:
        server.shutdown()
        study.raw.close()
        study.file.close()


if __name__ == '__main__':
    main()
