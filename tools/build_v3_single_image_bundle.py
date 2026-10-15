"""Package the user's one-strong-image plus stable-weight confirmation policy."""
from build_v3_dma_bundle import ROOT,build_bundle


if __name__ == '__main__':
    build_bundle(
        ROOT/'output/v3_single_image_fix.zip',
        extra_sources=[ROOT/'docs/V3_SINGLE_IMAGE.md',ROOT/'docs/V3_VISUAL_EVIDENCE_FIX.md',
                       ROOT/'tests/test_v3_single_image_result.py',ROOT/'tests/runtime_paths.py'],
        prefix='V3_SINGLE_IMAGE',
        readme=(
            'Build single_image_20261013. Offline Pi 4 update.\n'
            'Realtime default: one strong image, confidence >=0.80, no mandatory other-view check.\n'
            'Stable signed HX711 load and real baseline remain mandatory.\n'
            'No hand/second image/CLEAR needed to confirm; one result per ToF cycle.\n'
            'Known strong conflicts before commit still block; later conflicts cannot undo an early result.\n'
            'Use --identity-frames 2 to retain two-image verification.\n'
            'No models/calibration/backend/binaries are included.\n'
            'Stop V3 first. On Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  python3 -m zipfile -e v3_single_image_fix.zip .\n'
            '  bash v3/run_v3.sh --show-ai --ai-policy realtime --identity-frames 1 '
            '--weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_single\n'
            '620 desktop tests pass. Hardware success rate is not measured or guaranteed.\n'
            'See docs/V3_SINGLE_IMAGE.md for the 10 ADD + 10 REMOVE measurement.\n'
        ))
