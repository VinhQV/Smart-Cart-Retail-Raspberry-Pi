"""Package the restored async selected-buffer V3 without replacing old ZIPs."""
from build_v3_dma_bundle import ROOT, build_bundle


if __name__ == '__main__':
    build_bundle(
        ROOT/'output/v3_buffer_recovery_fix.zip',
        extra_sources=[ROOT/'docs'/name for name in (
            'V3_SELECTED_CAPTURE.md','V3_WEIGHT_TIMED_CAPTURE.md',
            'V3_TOF_GUARD_FIX.md','V3_BUFFER_RECOVERY_FIX.md')],
        prefix='V3_BUFFER_RECOVERY',
        readme=(
            'V3 selected buffer restored as offline default. Build buffer_recovery_20261013.\n'
            'Ranking runs on one separate worker, using immutable frame snapshots.\n'
            'Filter independent timestamps before shortlisting; prioritize strong-view neighbors after both phase views checked.\n'
            'DMA scale, qualified ToF, stable weight and identity conflict checks retained.\n'
            'run_v3.sh disables weight-only wake; ToF opens turns.\n'
            'Failed clips use a fresh session directory and include inferred frames (up to 12/camera).\n'
            'Stop V3 first, extract into /home/vinh/release_tof_dual_v2.\n'
            'No model, calibration, backend or compiled binary is included.\n'
            'On Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  python3 -m zipfile -e v3_buffer_recovery_fix.zip .\n'
            '  bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --no-weight-wake '
            '--trace-passages --save-failed-clips --debug-dir v3/data/failed_buffer_recovery\n'
            'Expected V3 POLICY: selected, rank=async, weight-wake=False.\n'
            'See docs/V3_BUFFER_RECOVERY_FIX.md for regression coverage and hardware/model limitations.\n'
        ))
