"""Code-only update grounded in the user's saved camera frames."""
from build_v3_dma_bundle import ROOT,build_bundle


if __name__ == '__main__':
    build_bundle(
        ROOT/'output/v3_visual_evidence_fix.zip',
        extra_sources=[ROOT/'docs/V3_VISUAL_EVIDENCE_FIX.md',
                       ROOT/'docs/V3_REALTIME_PRECISION.md',
                       ROOT/'docs/V3_OBJECT_REALTIME.md',
                       ROOT/'tests/test_v3_visual_evidence.py',ROOT/'tests/runtime_paths.py'],
        prefix='V3_VISUAL_EVIDENCE',
        readme=(
            'Build visual_evidence_20261013. Pi 4 offline code-only update.\n'
            'ToF starts immediate ring-frame AI on one interpreter; no hand required.\n'
            'Visible foreground detail replaces latest-only frames and tiny sharp noise.\n'
            'Recovery ranks the whole weight phase instead of a three-frame shortlist.\n'
            'Reject tiny two-edge corner fragments; retain confidence/conflict/reset guards.\n'
            'Two same-view supports spaced >=100ms; no duplicate/adjacent-frame confirmation.\n'
            'Stable signed load can confirm ADD/REMOVE before CLEAR.\n'
            'Failure dumps retain up to 32 frames per view plus raw/kept detections.\n'
            'No models, calibration, backend or compiled binaries included.\n'
            'Stop V3. On Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  python3 -m zipfile -e v3_visual_evidence_fix.zip .\n'
            '  bash v3/run_v3.sh --show-ai --ai-policy realtime --weight-clock dma '
            '--trace-passages --save-failed-clips --debug-dir v3/data/failed_visual\n'
            'See docs/V3_VISUAL_EVIDENCE_FIX.md for real-image findings and limits.\n'
            'Desktop replay/test results do not establish live Pi speed or 100% accuracy.\n'
        ))
