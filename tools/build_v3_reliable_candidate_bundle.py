"""Build the image-backed, code-only Pi recognition improvement."""
from build_v3_dma_bundle import ROOT,build_bundle


if __name__ == '__main__':
    build_bundle(
        ROOT/'output/v3_reliable_candidate_fix.zip',
        extra_sources=[ROOT/'docs/V3_RELIABLE_CANDIDATE.md',ROOT/'docs/V3_SINGLE_IMAGE.md',
                       ROOT/'tests/test_v3_reliable_candidate.py',ROOT/'tests/test_v3_roi_retry.py',
                       ROOT/'tests/runtime_paths.py'],
        prefix='V3_RELIABLE_CANDIDATE',
        readme=(
            'Build reliable_candidate_20261013. Offline Pi 4; code-only update.\n'
            'One strong image + fresh stable signed weight; no hand/second image/CLEAR required.\n'
            'Keep ADD evidence in the same bounded ToF turn while the item lands slowly.\n'
            'Bounded same-image foreground crop recovery, one existing interpreter, two extra invokes max/turn.\n'
            'Full-image threshold 0.80; crop threshold >=0.85. No confidence reduction.\n'
            'Reuse confirmed AFTER only with fresh continuous matching samples and unchanged ADC epoch.\n'
            'Reset, stale frames, wrong tokens, duplicate actions and known strong conflicts remain blocked.\n'
            '635 desktop tests pass; recorded-image recovery does not establish live 90% accuracy.\n'
            'No model, calibration, backend, images or compiled binaries are included.\n'
            'Stop V3; on Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  python3 -m zipfile -e v3_reliable_candidate_fix.zip .\n'
            '  bash v3/run_v3.sh --show-ai --ai-policy realtime --identity-frames 1 --roi-retries 2 '
            '--weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_candidate\n'
            'Use --roi-retries 0 to disable the added crop work.\n'
            'See docs/V3_RELIABLE_CANDIDATE.md for evidence, limitations and verification.\n'
        ))
