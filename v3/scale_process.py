"""Isolate HX711 GPIO clocking from the camera/ToF/AI Python process."""
import json
import inspect
import multiprocessing
import os
from pathlib import Path
import queue
import signal
import threading
import time
import traceback

from fusion_weight import HX711Worker, WeightTracker

COUNTERS = ("clock_faults", "ready_timeouts", "adc_resets", "saturated_samples", "discarded_settling",
            "clock_high_max_us")


def reserve_scale_cpu():
    """Call before model/camera threads spawn. Return CPU and restore callback."""
    if not hasattr(os, "sched_getaffinity") or not hasattr(os, "sched_setaffinity"):
        return None, lambda: None
    original = os.sched_getaffinity(0)
    if len(original) < 3:
        return None, lambda: None
    cpu = max(original)
    os.sched_setaffinity(0, original - {cpu})
    return cpu, lambda: os.sched_setaffinity(0, original)


def gpio_process(path, stop, messages, clock_backend="python", cpu=None):
    worker = None
    previous_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
    last_status = float('-inf')
    last_signature = None
    dropped = 0
    def send(message):
        nonlocal dropped
        try:
            messages.put_nowait(message)
        except queue.Full:
            dropped += 1
    def sample(raw, stamp, valid_since):
        send(("sample", raw, stamp, valid_since))
    def status(reader):
        nonlocal last_status, last_signature
        now = time.monotonic()
        signature = (reader.tracker.valid_since, reader.last_error, dropped,
                     *(getattr(reader, name, 0) for name in COUNTERS if name != "clock_high_max_us"))
        # Publish faults/discontinuities immediately, not after the next 500ms heartbeat.
        if signature != last_signature or now - last_status >= .5:
            last_status = now
            last_signature = signature
            if getattr(reader, "frame_clock", None) is not None:
                reader.clock_high_max_us = reader.frame_clock.max_high_us
            send(("status", reader.last_error, reader.tracker.valid_since,
                  {name: getattr(reader, name, 0) for name in COUNTERS}, dropped))
    try:
        if cpu is not None:
            os.sched_setaffinity(0, {cpu})
        # No GPIO read thread competes with Python in this child process.
        print(f"V3 HX711 CHILD | GPIO init | {path}", flush=True)
        worker = HX711Worker(path, start_thread=False, sample_callback=sample, status_callback=status)
        if clock_backend == "native":
            from native_clock import NativeFrameClock
            worker.frame_clock = NativeFrameClock(worker.dt_pin, worker.sck_pin)
            # Previous shutdown may have interrupted a frame. Establish A/128
            # once, then drain the same 400ms settling window as fault recovery.
            worker._reset_adc()
        elif clock_backend == "dma":
            from dma_clock import DMAFrameClock
            worker.frame_clock = DMAFrameClock(worker.dt_pin, worker.sck_pin)
            worker._reset_adc()
        elif clock_backend != "python":
            raise ValueError(f"Unknown HX711 clock backend: {clock_backend}")
        worker.stopping = stop
        print(f"V3 HX711 CHILD | clock={clock_backend} | cpu={cpu if cpu is not None else 'shared'}", flush=True)
        messages.put(("ready", worker.dt_pin, worker.sck_pin, clock_backend), timeout=2)
        worker._run()
    except Exception as exc:
        traceback.print_exc()
        try:
            messages.put(("fatal", str(exc)), timeout=1)
        except queue.Full:
            pass
    finally:
        try:
            if worker:
                worker.close()
        finally:
            # Flush startup errors even if GPIO cleanup fails.
            messages.close()
            messages.join_thread()
            signal.signal(signal.SIGINT, previous_sigint)


class ProcessScale:
    def __init__(self, path, process_target=gpio_process, startup_timeout=45.,
                 clock_backend="dma", cpu=None):
        if process_target is gpio_process:
            required = {"start_thread", "sample_callback", "status_callback"}
            if clock_backend in ("native", "dma"):
                required.add("frame_clock")
            if not required <= set(inspect.signature(HX711Worker).parameters):
                raise RuntimeError("Pi fusion_weight.py is outdated for process mode. "
                                   "Copy updated pi/fusion_weight.py and v3/ together.")
        calibration = json.loads(Path(path).read_text(encoding="utf-8"))
        self.tracker = WeightTracker(calibration["calibration_factor"])
        self.last_error = "waiting for first sample"
        for name in COUNTERS:
            setattr(self, name, 0)
        self.ipc_drops = 0
        self.clock_backend = clock_backend
        context = multiprocessing.get_context("spawn")
        self.stop = context.Event()
        self.messages = context.Queue(maxsize=128)
        self.closed = threading.Event()
        process_args = (str(path), self.stop, self.messages)
        if process_target is gpio_process:
            process_args += (clock_backend, cpu)
        self.process = context.Process(target=process_target, args=process_args,
                                       name="v3-hx711-gpio", daemon=True)
        self.receiver = None
        self.process.start()
        try:
            deadline = time.monotonic() + startup_timeout
            print(f"V3 HX711 | waiting for GPIO process pid={self.process.pid}", flush=True)
            while True:
                try:
                    message = self.messages.get(timeout=min(.5, max(.01, deadline-time.monotonic())))
                    break
                except queue.Empty:
                    if not self.process.is_alive():
                        raise RuntimeError(f"HX711 process exited before ready (exit {self.process.exitcode}); "
                                           "see child traceback above; check fusion_weight.py version and GPIO") from None
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"HX711 GPIO process startup timed out after {startup_timeout:g}s "
                                           f"(pid {self.process.pid}); inspect V3 HX711 CHILD log and other GPIO users") from None
            if message[0] != "ready":
                raise RuntimeError("HX711 process startup: " + str(message))
            self.dt_pin, self.sck_pin = message[1:3]
            # Old/custom diagnostic targets may still send a 3-field ready.
            self.clock_backend = message[3] if len(message) > 3 else "python"
            self.receiver = threading.Thread(target=self._receive, name="v3-hx711-receiver", daemon=True)
            self.receiver.start()
        except BaseException:
            self.close()
            raise

    def accept(self, message):
        if message[0] == "sample":
            _, raw, stamp, valid_since = message
            if valid_since > self.tracker.valid_since:
                self.tracker.mark_discontinuity(valid_since)
            self.tracker.append(raw, stamp)
            self.last_error = None
        elif message[0] == "status":
            _, error, valid_since, counters, dropped = message
            if valid_since > self.tracker.valid_since:
                self.tracker.mark_discontinuity(valid_since)
            self.last_error = error
            for name, value in counters.items():
                setattr(self, name, value)
            if dropped != self.ipc_drops:
                self.tracker.mark_discontinuity(time.monotonic())
            self.ipc_drops = dropped
        elif message[0] == "fatal":
            self.last_error = message[1]
            self.tracker.mark_discontinuity(time.monotonic())

    def _receive(self):
        while not self.closed.is_set():
            try:
                self.accept(self.messages.get(timeout=.2))
            except queue.Empty:
                if not self.process.is_alive():
                    self.last_error = f"HX711 process stopped (exit {self.process.exitcode})"
                    self.tracker.mark_discontinuity(time.monotonic())
                    return

    def close(self):
        self.stop.set()
        self.process.join(timeout=3)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=2)
        self.closed.set()
        if self.receiver:
            self.receiver.join(timeout=1)
        self.messages.close()


def scale_diagnostics(worker):
    return (f"clock={getattr(worker, 'clock_backend', 'python')} | "
            f"high_max_us={getattr(worker, 'clock_high_max_us', 0):.1f} | "
            f"clock_faults={getattr(worker, 'clock_faults', 0)} | "
            f"timeouts={getattr(worker, 'ready_timeouts', 0)} | "
            f"resets={getattr(worker, 'adc_resets', 0)} | "
            f"saturated={getattr(worker, 'saturated_samples', 0)} | "
            f"settling_discarded={getattr(worker, 'discarded_settling', 0)} | "
            f"ipc_drops={getattr(worker, 'ipc_drops', 0)} | error={worker.last_error or 'none'}")
