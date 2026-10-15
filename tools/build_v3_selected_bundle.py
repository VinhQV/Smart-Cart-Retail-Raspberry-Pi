"""Package the selected-frame V3 update, preserving the older delivered ZIP."""
from build_v3_dma_bundle import ROOT, build_bundle
import argparse


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument('--slow-fix',action='store_true')
    variant.add_argument('--localhost-fix',action='store_true')
    variant.add_argument('--capture-verify-fix',action='store_true')
    variant.add_argument('--phase-fix',action='store_true')
    variant.add_argument('--weight-timed-fix',action='store_true')
    variant.add_argument('--tof-guard-fix',action='store_true')
    args = parser.parse_args()
    filename = ('v3_tof_guard_fix.zip' if args.tof_guard_fix else
                'v3_weight_timed_fix.zip' if args.weight_timed_fix else
                'v3_phase_capture_fix.zip' if args.phase_fix else
                'v3_capture_verify_fix.zip' if args.capture_verify_fix else
                'v3_pigpio_localhost_fix.zip' if args.localhost_fix else
                'v3_selected_capture_slow_fix.zip' if args.slow_fix else
                'v3_selected_capture_update.zip')
    build_bundle(
        ROOT/'output'/filename,
        extra_sources=[ROOT/'docs/V3_SELECTED_CAPTURE.md',ROOT/'docs/V3_WEIGHT_TIMED_CAPTURE.md',
                       ROOT/'docs/V3_TOF_GUARD_FIX.md'],
        prefix='V3_SELECTED',
        readme=(
            'V3 Pi 4 selected-frame recognition update.\n'
            'Local pigpiod connection supports IPv4 127.0.0.1 and IPv6 ::1.\n'
            'Cached thumbnails; short passages prefer subject detail; up to two late identity verification calls.\n'
            'Phase probes prioritize post-trigger frames; transient ToF gaps <=350ms keep BEFORE only without a separating stable plateau.\n'
            'Weight-guided capture: ADD before load contact; REMOVE after lift until CLEAR; stable final delta decides action.\n'
            'Continuous ENTER honors --tof-hits per sensor using fresh samples; retains first-hit buffer anchor.\n'
            'Empty weight-guided passages stop probing after two calls until a weight phase or product hint exists.\n'
            'V3 COUNTERS separates opened passages from confirmed ADD/REMOVE.\n'
            'Slow passages: reserve late AI calls, require recent identity, default limit 30s.\n'
            'Stop V3, extract into /home/vinh/release_tof_dual_v2.\n'
            'No calibration, model, backend or compiled binary is included.\n'
            'On Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  bash v3/setup_hx711_dma.sh && bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma '
            '--no-weight-wake --tof-hits 2 --trace-passages --save-failed-clips --debug-dir v3/data/failed_tof_guard\n'
            'See docs/V3_SELECTED_CAPTURE.md for limits and comparison commands.\n'
            'See docs/V3_WEIGHT_TIMED_CAPTURE.md for the confirmed ToF/weight geometry and validation.\n'
            'See docs/V3_TOF_GUARD_FIX.md for isolated-hit filtering and remaining model conflicts.\n'
            'Validate ToF continuous mode, DMA counters and latency on the real Pi.\n'
        ))
