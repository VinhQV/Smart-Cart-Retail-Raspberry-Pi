"""Pi 4 HX711 clock via pigpio DMA; decode timestamped bank notifications."""
import os
from pathlib import Path
import select
import struct
import time
from pigpio_connection import connect_local_pigpio


def tick_delta(later, earlier):
    return ((later-earlier+(1 << 31)) & 0xffffffff)-(1 << 31)


class FrameDecoder:
    """Never read a live GPIO level in place of the sampled bit at an edge."""
    record = struct.Struct("<HHII")

    def __init__(self, dt, sck, start_tick):
        self.dt_mask, self.sck_mask = 1 << dt, 1 << sck
        self.start_tick = start_tick
        self.last_seq = None
        self.high_at = None
        self.first_rise = self.last_rise = None
        self.falls = self.bits = 0
        self.max_high_us = 0.
        self.pending = bytearray()

    def feed(self, payload):
        self.pending.extend(payload)
        while len(self.pending) >= self.record.size:
            seq, flags, tick, levels = self.record.unpack_from(self.pending)
            del self.pending[:self.record.size]
            if tick_delta(tick, self.start_tick) < 0:
                continue  # delayed records from the preceding conversion/reset
            if self.last_seq is not None and (seq-self.last_seq) & 0xffff != 1:
                raise TimeoutError("HX711 DMA notification gap; frame discarded")
            self.last_seq = seq
            if flags:
                continue  # watchdog/keepalive/event is not a sampled clock edge
            if levels & self.sck_mask:
                if self.high_at is None:
                    if self.last_rise is not None and not 30 <= tick_delta(tick, self.last_rise) <= 80:
                        raise TimeoutError("HX711 DMA unexpected clock spacing; frame discarded")
                    self.high_at = tick
                    self.last_rise = tick
                    if self.first_rise is None:
                        self.first_rise = tick
            elif self.high_at is not None:
                duration = tick_delta(tick, self.high_at)
                self.high_at = None
                self.max_high_us = max(self.max_high_us, duration)
                if not 0 < duration <= 50:
                    raise TimeoutError(f"HX711 DMA clock HIGH {duration}us; frame discarded")
                self.falls += 1
                if self.falls <= 24:
                    self.bits = (self.bits << 1) | bool(levels & self.dt_mask)
                if self.falls == 25:
                    if not 1180 <= tick_delta(tick, self.first_rise) <= 1260:
                        raise TimeoutError("HX711 DMA unexpected 25-clock duration; frame discarded")
                    return int(self.bits)
        return None


class DMAFrameClock:
    def __init__(self, dt_pin, sck_pin, module=None):
        model = Path("/proc/device-tree/model")
        if not model.is_file() or "Raspberry Pi 4" not in model.read_text().rstrip("\0"):
            raise RuntimeError("HX711 DMA clock currently supports Raspberry Pi 4 only")
        if not 0 <= dt_pin <= 27 or not 0 <= sck_pin <= 27 or dt_pin == sck_pin:
            raise ValueError("Invalid HX711 BCM pins")
        if module is None:
            try:
                import pigpio as module
            except ImportError as exc:
                raise RuntimeError("Missing pigpio. Stop V3 and run: bash v3/setup_hx711_dma.sh") from exc
        self.pi, self.host = connect_local_pigpio(module)
        self.wave_id = self.notify = self.fd = None
        self.sent = False
        self.closed = False
        self.dt, self.sck = dt_pin, sck_pin
        self.max_high_us = 0.
        self.last_sample_stamp = None
        try:
            self.pi.set_mode(dt_pin, module.INPUT)
            self.pi.set_mode(sck_pin, module.OUTPUT)
            self.pi.write(sck_pin, 0)
            self.notify = self.pi.notify_open()
            if self.notify < 0:
                raise RuntimeError("Cannot open pigpio notification handle")
            self.fd = os.open(f"/dev/pigpio{self.notify}", os.O_RDONLY | os.O_NONBLOCK)
            self.pi.notify_begin(self.notify, (1 << dt_pin) | (1 << sck_pin))
            self.pi.wave_add_new()  # never wave_clear: retain other clients' waves
            pulses = [module.pulse(0, 1 << sck_pin, 200)]
            for _ in range(25):
                pulses += [module.pulse(1 << sck_pin, 0, 20),
                           module.pulse(0, 1 << sck_pin, 30)]
            self.pi.wave_add_generic(pulses)
            self.wave_id = self.pi.wave_create()
            if self.wave_id < 0:
                raise RuntimeError("Cannot allocate HX711 DMA waveform")
        except BaseException:
            self.close()
            raise

    def read_frame(self):
        if self.fd is None:
            raise RuntimeError("HX711 DMA reader is closed")
        if self.pi.wave_tx_busy():
            raise RuntimeError("pigpio waveform engine busy; do not share it with another waveform client")
        if self.pi.read(self.dt):
            return None
        # Drain old records; tick filter also rejects old reports delivered later.
        while True:
            try:
                if not os.read(self.fd, 4096):
                    raise RuntimeError("pigpio notification pipe closed")
            except BlockingIOError:
                break
        sync_before = time.monotonic()
        start_tick = self.pi.get_current_tick()
        sync_after = time.monotonic()
        if sync_after-sync_before > .05:
            raise ValueError("pigpio timing sync too slow; cannot timestamp HX711 sample reliably")
        decoder = FrameDecoder(self.dt, self.sck, start_tick)
        self.pi.wave_send_once(self.wave_id)
        self.sent = True
        deadline = time.monotonic()+.3
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([self.fd], [], [], .02)
                if not ready:
                    continue
                payload = os.read(self.fd, 4096)
                if not payload:
                    raise RuntimeError("pigpio notification pipe closed")
                value = decoder.feed(payload)
                if value is not None:
                    # Timestamp the hardware transfer, not delayed FIFO delivery.
                    stamp = (sync_before+sync_after)/2 + tick_delta(decoder.first_rise,start_tick)/1e6
                    self.last_sample_stamp = min(stamp,time.monotonic())
                    return value
            raise TimeoutError(f"HX711 DMA incomplete notification frame: {decoder.falls}/25 clocks")
        finally:
            self.max_high_us = max(self.max_high_us, decoder.max_high_us)
            if self.sent and self.pi.wave_tx_at() == self.wave_id and self.pi.wave_tx_busy():
                self.pi.wave_tx_stop()
                self.pi.write(self.sck, 0)
            self.sent = False

    def close(self):
        if self.closed:
            return
        self.closed = True
        cleanup = []
        if self.pi.connected:
            try:
                if self.sent and self.pi.wave_tx_at() == self.wave_id:
                    cleanup.append((self.pi.wave_tx_stop, ()))
            except Exception:
                pass  # an RPC failure must still release the local FIFO below
            if self.notify is not None and self.notify >= 0:
                cleanup.append((self.pi.notify_close, (self.notify,)))
            if self.wave_id is not None and self.wave_id >= 0:
                cleanup.append((self.pi.wave_delete, (self.wave_id,)))
            cleanup.append((self.pi.write, (self.sck, 0)))
        for function, args in cleanup:
            try:
                function(*args)
            except Exception:
                pass  # daemon loss must not leak local pipe resources
        if self.fd is not None:
            os.close(self.fd)
        self.fd = self.notify = self.wave_id = None
        self.pi.stop()
