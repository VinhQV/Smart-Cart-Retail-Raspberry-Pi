"""Readable console for the original V3; records raw output without changing decisions."""
import argparse
from datetime import datetime
from pathlib import Path
import re
import signal
import subprocess
import sys
import os

ROOT = Path(__file__).resolve().parents[1]


class ReadableLog:
    def __init__(self):
        self.last = None
        self.phase = None
        self.counts = None
        self.latency = {}
        self.acknowledged = set()

    def _once(self, message):
        if message == self.last:
            return []
        self.last = message
        return [message]

    def format(self, raw):
        line = raw.strip()
        if not line:
            return []
        if line.startswith('V3 FINAL LATENCY |'):
            event = re.search(r'event=([^ |]+)', line)
            seconds = re.search(r'enter_to_now=([\d.]+)s', line)
            if event and seconds:
                self.latency[event[1]] = seconds[1]
            return []
        if line.startswith('V3 FINAL ACK |'):
            match = re.search(r'(ĐÃ THÊM|ĐÃ XÓA): (.*?) \| ([+-]?[\d.]+) g', line)
            if not match:
                return [line]
            event = re.search(r'event ([^ |]+)', line)
            if event:
                if event[1] in self.acknowledged:
                    return []
                self.acknowledged.add(event[1])
            elapsed = self.latency.get(event[1]) if event else None
            action = 'ADD' if match[1] == 'ĐÃ THÊM' else 'REMOVE'
            self.phase = None
            message = f'{action} OK | {match[2]} | {match[3]} g | backend đã xác nhận'
            self.last = message
            return [message + (f' | {elapsed} giây' if elapsed else '')]
        if line.startswith('V3 WEIGHT PHASE |'):
            match = re.search(r'#(\d+) \| (ADD|REMOVE) \|', line)
            if match and self.phase != (match[1], match[2]):
                self.phase = (match[1], match[2])
                return self._once(f'LƯỢT #{match[1]} | đang xét {match[2]} | chưa cập nhật backend')
            return []
        if line.startswith('V3 FINAL STATUS |'):
            status, _, counts = line.removeprefix('V3 FINAL STATUS | ').rpartition(' | server ACK ')
            rows = []
            if status.startswith(('CHỜ', 'CHƯA XÁC NHẬN', 'Thiếu', 'Cần cấu hình')):
                rows += self._status(status)
            if counts and counts != self.counts:
                self.counts = counts
                rows.append('TỔNG BACKEND ĐÃ XÁC NHẬN | '+counts)
            return rows
        if line.startswith('V3 FINAL READY |'):
            self.phase = None
            count = re.search(r'\| (\d+) món đã xác nhận', line)
            return self._once('SẴN SÀNG | giỏ backend có '+count[1]+' món' if count else line)
        if line.startswith('V3 FINAL |'):
            message = line.removeprefix('V3 FINAL | ').strip()
            if message.startswith('không mở lượt khi '):
                return []  # The blocking reason is already displayed by _status.
            if message.startswith('C:'):
                return ['PHÍM | C: hủy lượt sau khi khôi phục giỏ | S: xem giỏ | Q: thoát | Ctrl+C: reset phiên']
            if message.startswith('2 camera'):
                return ['KHỞI ĐỘNG | '+message.split(' | Q:')[0]]
            return self._status(message)
        if line.startswith('V3 FINAL CART |'):
            return ['GIỎ BACKEND | '+line.removeprefix('V3 FINAL CART | ')]
        if line.startswith('V3 FINAL DIAG |'):
            return ['CHI TIẾT GM65 | '+line.removeprefix('V3 FINAL DIAG | ')]
        if line.startswith('FRONTEND GM65 |'):
            # This is an anomaly-popup ACK, not a product scan or a cart ACK.
            if 'detected=True acknowledged' in line:
                return self._once('FRONTEND | đã nhận cảnh báo khóa giao dịch; sản phẩm chưa được xác nhận bởi cảnh báo này')
            if 'detected=False acknowledged' in line:
                return self._once('FRONTEND | đã gỡ cảnh báo khóa')
            return [line]
        if line.startswith('V3 BUILD |'):
            return [line]
        if line.startswith('V3 MODEL |'):
            match = re.search(r'\| (\d+ sản phẩm \+ tay[^|]*)', line)
            return ['MODEL | '+match[1].strip()] if match else [line]
        if line.startswith('V3 HX711 |'):
            if re.search(r'(clock_faults|timeouts|saturated|ipc_drops)=[1-9]', line) or re.search(r'error=(?!none)(\S+)', line):
                return self._once('CẢNH BÁO CÂN | '+line.removeprefix('V3 HX711 | '))
            return []
        if line.startswith('CTRL+C'):
            if line.startswith('CTRL+C RESET OK'):
                self.phase = self.counts = None
                self.latency.clear()
                self.acknowledged.clear()
                return ['RESET OK | phiên cũ đã kết thúc; phiên mới có giỏ trống']
            return [line]
        if line.startswith('V3 failed:'):
            return ['LỖI KHỞI ĐỘNG V3 | '+line.removeprefix('V3 failed: ')]
        if line.startswith(('V3 ToF', 'V3 STATUS |', 'V3 COUNTERS |', 'V3 BUFFER |',
                            'V3 SELECT |', 'V3 LIVE |', 'V3 POLICY |', 'V3 FLOW |',
                            'V3 CONFIRM |', 'V3 RECOVERY |', 'V3 LABELS |', 'V3 CÂN |', 'V3 LOCAL |',
                            'V3 HX711 CHILD |', 'V3 PASSAGE |', 'V3 ROI |',
                            'V3 | Một model', 'ToF gate:', 'MODEL |', 'MODEL ID |')):
            return []
        # Keep unknown messages, tracebacks and driver warnings visible. A new
        # error must not disappear just because the formatter does not know it.
        return [line]

    def _status(self, message):
        if message.startswith('CHƯA XÁC NHẬN |'):
            return self._once('KHÓA GIAO DỊCH | '+message.removeprefix('CHƯA XÁC NHẬN | '))
        if message.startswith(('CHỜ GM65', 'GM65 đã nhận mã')):
            return self._once('GM65 | '+message)
        return self._once(message)


def render(stream, console):
    for line in stream:
        for message in console.format(line):
            print(message, flush=True)


def run_child(command, log_path):
    """Child inherits terminal stdin for Q/C/S; only its output is formatted."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    console = ReadableLog()
    with log_path.open('x', encoding='utf-8') as raw:
        # A caught signal is reset on exec. Do not use SIG_IGN: the original V3
        # must still receive Ctrl+C to execute its existing session-reset flow.
        previous = signal.signal(signal.SIGINT, lambda *_: None)
        try:
            env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
            with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                  errors='replace') as process:
                for line in process.stdout:
                    raw.write(line)
                    raw.flush()
                    for message in console.format(line):
                        print(message, flush=True)
                return process.wait()
        finally:
            signal.signal(signal.SIGINT, previous)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--read-log', type=Path, help='Display an existing log; does not start V3')
    parser.add_argument('--log-file', type=Path)
    parser.add_argument('backend_url', nargs='?')
    parser.add_argument('v3_options', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.read_log:
        with args.read_log.open(encoding='utf-8-sig', errors='replace') as stream:
            render(stream, ReadableLog())
        return 0
    if not args.backend_url or not args.backend_url.startswith(('http://', 'https://')):
        parser.error('Provide the current backend URL, or --read-log FILE')
    if os.name == 'nt':
        parser.error('Run live V3 on the Pi. --read-log can be used on Windows.')
    path = args.log_file or ROOT / 'pi/data/v3_logs' / (
        datetime.now().strftime('v3_%Y%m%d_%H%M%S_')+str(os.getpid())+'.log')
    print('LOG ĐẦY ĐỦ | '+str(path.resolve()), flush=True)
    return run_child(['bash', str(ROOT/'v3/run_v3_final.sh'), args.backend_url, *args.v3_options], path)


if __name__ == '__main__':
    raise SystemExit(main())
