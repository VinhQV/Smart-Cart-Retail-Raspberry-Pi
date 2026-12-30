#!/usr/bin/env python3
"""Temporary V3 Final test with ONE physically connected VL53L0X at 0x29.

Original V3 files, transaction checks and persistent state remain in use.
This entry point deliberately does not reset/address multiple ToF sensors.
Never run it with two or more VL53L0X sensors connected to the bus.
"""
import argparse
import importlib.util
from pathlib import Path
import subprocess
import sys
import time


def single_worker_factory(worker_type):
    def create(max_mm, clear, poll, xshut_gpios, mode, budget_us, hits=2):
        if mode != 'continuous':
            raise ValueError('Single-ToF test requires --tof-mode continuous')
        # None selects the original driver's ONE sensor at its default 0x29.
        # No low-XSHUT check or address reassignment is appropriate here.
        worker = worker_type(max_mm, clear, poll, None, mode, budget_us, hits=hits)
        if len(worker.sensors) != 1:
            worker.close()
            raise RuntimeError('Expected exactly one ToF driver')
        print('TEST 1 ToF | I2C 0x29 | single real sensor | no address reassignment',
              flush=True)
        return worker
    return create


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('backend_url', help='Existing V3 backend URL')
    selected, extra = parser.parse_known_args(argv)
    if sys.platform != 'linux':
        parser.error('Run this test on the Raspberry Pi')
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'pi'))
    sys.path.insert(0, str(root / 'v3'))
    spec = importlib.util.spec_from_file_location('v3_original_entry', root / 'v3/run.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    common, engine = runner.arguments([
        '--backend-url', selected.backend_url,
        '--ai-policy', 'realtime', '--identity-frames', '1', '--roi-retries', '2',
        '--weight-reader', 'process', '--weight-clock', 'dma', '--no-weight-wake',
        *extra,
    ])
    if engine.tof_mode != 'continuous':
        parser.error('Only --tof-mode continuous is supported by this test')
    print('TEST 1 ToF | Connect ONLY ONE ToF, XSHUT=BCM17 (physical pin 11).', flush=True)
    print('TEST 1 ToF | Original V3 UI may still say "3 ToF"; this test uses ONE.', flush=True)
    subprocess.run(['sudo', 'pinctrl', 'set', '17', 'op', 'dh'], check=True)
    time.sleep(.2)
    import cv2
    import offline
    offline.FastToFWorker = single_worker_factory(offline.FastToFWorker)
    cv2.setNumThreads(common.opencv_threads)
    offline.main(engine, runner.V3Runtime(common.live_tail_seconds))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (RuntimeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f'TEST 1 ToF failed: {exc}') from None
