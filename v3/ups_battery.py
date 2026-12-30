"""Waveshare 2S UPS HAT INA219 at 0x42; voltage-derived percentage.

Shares the SAME Blinka I2C instance/lock with ToF. Never opens /dev/i2c-1
while the V3 software I2C owner is active. No current/shunt calibration writes.
"""
from contextlib import contextmanager
import math
import threading
import time

UPS_ADDRESS = 0x42


def percentage(voltage):
    # Waveshare 2S reference: (bus_voltage - 6.0) / 2.4 * 100.
    # Reject absent/implausible data instead of displaying a fabricated 0%.
    if not math.isfinite(voltage) or not 5.0 <= voltage <= 9.0:
        raise ValueError('UPS voltage outside expected 2S range (5–9 V)')
    return round(max(0., min(100., (voltage-6.)/2.4*100)), 1)


class UPSBattery:
    def __init__(self, i2c):
        self.i2c = i2c
        self.configured = False

    @contextmanager
    def _bus(self):
        deadline = time.monotonic()+.1
        while not self.i2c.try_lock():
            if time.monotonic() >= deadline:
                raise TimeoutError('UPS waiting for shared I2C lock')
            time.sleep(.001)
        try:
            yield
        finally:
            self.i2c.unlock()

    def _read(self, register):
        data = bytearray(2)
        self.i2c.writeto_then_readfrom(UPS_ADDRESS, bytes([register]), data)
        return int.from_bytes(data, 'big')

    def read(self):
        with self._bus():
            if not self.configured:
                # Read first to verify ACK before writing anything. INA219:
                # 32 V bus, +/-320 mV shunt, 12-bit, continuous shunt+bus.
                self._read(0x00)
                self.i2c.writeto(UPS_ADDRESS, bytes([0x00, 0x39, 0x9f]))
                self.configured = True
                return None  # Wait for a fresh conversion, outside the bus lock.
            raw = self._read(0x02)
        if not raw & 2:
            raise ValueError('UPS conversion not ready')
        voltage = (raw >> 3)*.004
        return {'voltage_v': round(voltage, 3), 'percent': percentage(voltage),
                'estimated': True, 'address': '0x42', 'method': 'voltage_2s_6.0_8.4',
                'sampled_at': time.time()}


class BatteryMonitor:
    def __init__(self, i2c, interval=5., log=print):
        self.reader = UPSBattery(i2c)
        self.interval, self.log = interval, log
        self.halt = threading.Event()
        self.lock = threading.Lock()
        self.latest = None
        self.error = None
        self.thread = threading.Thread(target=self._run, name='v3-ups', daemon=True)
        self.thread.start()

    def _run(self):
        last_error = None
        while not self.halt.is_set():
            delay = self.interval
            try:
                sample = self.reader.read()
                if sample is None:
                    delay = .02
                else:
                    with self.lock:
                        self.latest, self.error = sample, None
                    self.log(f"V3 PIN | UPS 0x42 | {sample['voltage_v']:.3f} V | "
                             f"{sample['percent']:.1f}% (ước tính)")
                    last_error = None
            except Exception as exc:
                with self.lock:
                    self.latest, self.error = None, str(exc)
                if str(exc) != last_error:
                    self.log(f'V3 PIN | không đọc được UPS 0x42: {exc}')
                last_error = str(exc)
                self.reader.configured = False
            self.halt.wait(delay)

    def snapshot(self):
        with self.lock:
            return (dict(self.latest) if self.latest else None), self.error

    def close(self):
        self.halt.set()
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            raise RuntimeError('UPS I2C reader did not stop')
        # The ToF owner closes the shared bus AFTER this monitor stops.


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interval', type=float, default=5.)
    args = parser.parse_args()
    if not math.isfinite(args.interval) or not 1 <= args.interval <= 60:
        parser.error('interval must be 1–60 seconds')
    import board
    import adafruit_bitbangio
    i2c = adafruit_bitbangio.I2C(board.SCL, board.SDA)
    monitor = BatteryMonitor(i2c, args.interval)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        monitor.close()
        i2c.deinit()


if __name__ == '__main__':
    main()
