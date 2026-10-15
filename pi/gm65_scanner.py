"""Doc GM65 cho V2: tim cong, kiem barcode va ket noi lai."""
from collections import deque
import glob
import os
import threading
import time


def log(message):
    print(time.strftime('%H:%M:%S')+' | '+message, flush=True)


def find_gm65_port(preferred_port: str) -> str:
    """Find GM65 by stable USB identity, then fall back to tty devices."""
    candidates = [preferred_port]
    candidates.extend(sorted(glob.glob("/dev/serial/by-id/*USBKey*")))
    candidates.extend(sorted(glob.glob("/dev/ttyACM*")))
    candidates.extend(sorted(glob.glob("/dev/ttyUSB*")))

    checked: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in checked:
            continue
        checked.add(candidate)
        if os.path.exists(candidate):
            return candidate

    raise FileNotFoundError("Khong tim thay GM65 tren USB")


class Scanner:
    def __init__(self, args):
        self.args, self.device = args, None
        self.next_connect = self.last_byte = 0.
        self.buffer, self.lines = bytearray(), deque()
        self.last, self.warned = ('', 0.), False
        self.halt = threading.Event()
        self.io_lock = threading.Lock()
        self.queue_lock = threading.Lock()
        self.thread = None
        self.epoch = 0
        self.last_read_stamp = None

    def start(self):
        """Doc USB tren thread rieng; vong AI chi lay barcode da nhan."""
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name='gm65', daemon=True)
            self.thread.start()

    def _run(self):
        while not self.halt.is_set():
            with self.io_lock:
                epoch = self.epoch
                value = self._read_sync(time.monotonic())
                stamp = time.monotonic()
                if value:
                    with self.queue_lock:
                        if epoch == self.epoch:
                            self.lines.append((value, stamp, epoch))
                            while len(self.lines) > 32:
                                self.lines.popleft()
            self.halt.wait(.01)

    def read(self, now):
        if self.thread is None:
            value = self._read_sync(now)
            self.last_read_stamp = now if value else None
            return value
        with self.queue_lock:
            while self.lines:
                value, stamp, epoch = self.lines.popleft()
                if epoch == self.epoch and stamp > now:
                    # Reader co the vua queue sau stamp cua caller; de vong
                    # sau lay ma, khong danh mat lan quet vi race thoi gian.
                    self.lines.appendleft((value, stamp, epoch))
                    return None
                if epoch == self.epoch and 0 <= now - stamp <= 15.:
                    self.last_read_stamp = stamp
                    return value
        return None

    def _read_sync(self, now):
        try:
            import serial
            if self.device is None:
                if now < self.next_connect:
                    return None
                self.next_connect = now+3
                self.device = serial.Serial(find_gm65_port(self.args.port),
                                             self.args.baud, timeout=.05)
                self.device.reset_input_buffer()
                log('GM65 | San sang')
                self.warned = False
            # GM65 terminates a decoded barcode with CR/LF.  readline() is
            # deliberately used instead of polling in_waiting: on some Linux
            # USB-serial drivers in_waiting briefly reports zero even though a
            # complete scanner packet is ready, making users scan many times.
            raw = self.device.readline()
            if raw:
                value = raw.decode('ascii', errors='replace').strip()
                if not value.isascii() or not value.isdigit() or not 8 <= len(value) <= 14:
                    log('TU CHOI | Can barcode san pham, khong dung QR/URL')
                elif value == self.last[0] and now-self.last[1] < self.args.dedupe_seconds:
                    log('BO QUA | Quet lap qua nhanh')
                else:
                    self.last = (value, now)
                    return value
        except (ImportError, OSError, RuntimeError):
            self._disconnect()
            self.next_connect = now+3
            if not self.warned:
                log('GM65 | Chua ket noi; AI van hoat dong')
                self.warned = True
        return None

    def begin_transaction(self):
        """Start a fresh user-authorized scan and forget earlier duplicates."""
        with self.io_lock:
            self.last = ('', 0.)
            self.buffer.clear()
            with self.queue_lock:
                self.epoch += 1
                self.lines.clear()
                self.last_read_stamp = None
            if self.device is not None:
                try:
                    self.device.reset_input_buffer()
                except (AttributeError, OSError):
                    pass

    def _disconnect(self):
        if self.device is not None:
            self.device.close()
        self.device = None
        self.buffer.clear()

    def close(self):
        self.halt.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=1.)
        with self.io_lock:
            self._disconnect()
            with self.queue_lock:
                self.lines.clear()
