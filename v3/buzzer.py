"""Non-blocking active-high transaction buzzer; never uses HX711 DMA waves."""
from collections import deque
import queue
import threading
from pigpio_connection import connect_local_pigpio


class TransactionBuzzer:
    def __init__(self, gpio=11, seconds=.12, *, connect=connect_local_pigpio, log=print):
        if not 0 <= gpio <= 27 or not .02 <= seconds <= 1:
            raise ValueError('Invalid buzzer GPIO or pulse duration')
        self.gpio, self.seconds, self.connect, self.log = gpio, seconds, connect, log
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.events = queue.Queue(maxsize=64)
        self.seen, self.order = set(), deque()
        self.thread = threading.Thread(target=self._run, name='v3-buzzer', daemon=True)
        self.thread.start()

    def notify(self, session, event):
        key = (str(session), str(event))
        with self.lock:
            if self.stop.is_set() or key in self.seen:
                return False
            try:
                self.events.put_nowait(key)
            except queue.Full:
                self.log('V3 CÒI | hàng đợi đầy; bỏ tiếng báo')
                return False
            self.seen.add(key)
            self.order.append(key)
            if len(self.order) > 1024:
                self.seen.remove(self.order.popleft())
            return True

    @staticmethod
    def _write(pi, gpio, level):
        result = pi.write(gpio, level)
        if isinstance(result, int) and result < 0:
            raise OSError(f'pigpio write failed: {result}')

    def _run(self):
        pi = None
        try:
            pi, _ = self.connect()
            # pigpio.write sets output mode, without altering other GPIO/waves.
            self._write(pi, self.gpio, 0)
            self.log(f'V3 CÒI | BCM{self.gpio} | ADD/REMOVE đã xác nhận: 1 tiếng')
            while not self.stop.is_set():
                try:
                    self.events.get(timeout=.1)
                except queue.Empty:
                    continue
                if self.stop.is_set():
                    break
                self._write(pi, self.gpio, 1)
                try:
                    self.stop.wait(self.seconds)
                finally:
                    self._write(pi, self.gpio, 0)
                # Distinguish consecutive accepted transactions.
                self.stop.wait(.08)
        except Exception as exc:
            self.log(f'V3 CÒI | không phát được tiếng: {exc}; giao dịch vẫn hoạt động')
        finally:
            self.stop.set()
            if pi is not None:
                try:
                    self._write(pi, self.gpio, 0)
                except Exception:
                    pass
                pi.stop()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=2)
