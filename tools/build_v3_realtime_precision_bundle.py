"""Package the log-grounded realtime refinements without changing model/calibration."""
from build_v3_dma_bundle import ROOT, build_bundle


if __name__ == '__main__':
    build_bundle(
        ROOT/'output/v3_realtime_precision_fix.zip',
        extra_sources=[ROOT/'docs'/name for name in (
            'V3_REALTIME_PRECISION.md','V3_OBJECT_REALTIME.md','V3_BUFFER_RECOVERY_FIX.md')],
        prefix='V3_REALTIME_PRECISION',
        readme=(
            'V3 realtime refinements. Build realtime_precision_20261013.\n'
            'Immediate object-only AI, signed stable load and before-CLEAR confirmation retained.\n'
            'Strong-view verification counts actual independent product supports, not empty probes.\n'
            'Empty probes do not suppress valid product neighbors at 120ms.\n'
            'Lift after an early CLEAR keeps an ordered image window and late exit capture.\n'
            'Bounded realtime RESUME preserves BEFORE only with late weight activity and no fresh separating baseline.\n'
            'Stop latest-frame tail after CLEAR; pending AI finishes and buffer recovery takes priority.\n'
            'Relative debug paths are anchored at the project root and printed as absolute paths.\n'
            'No model, calibration, backend or compiled binary is included.\n'
            'Stop V3 first; on Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  python3 -m zipfile -e v3_realtime_precision_fix.zip .\n'
            '  bash v3/run_v3.sh --show-ai --ai-policy realtime --weight-clock dma --trace-passages '
            '--save-failed-clips --debug-dir v3/data/failed_precision\n'
            'See docs/V3_REALTIME_PRECISION.md for validation and model-image requirements.\n'
        ))
