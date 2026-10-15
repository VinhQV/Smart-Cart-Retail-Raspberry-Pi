"""Package object-only realtime recognition and signed-weight actions."""
from build_v3_dma_bundle import ROOT, build_bundle


if __name__ == '__main__':
    build_bundle(
        ROOT/'output/v3_object_realtime_fix.zip',
        extra_sources=[ROOT/'docs'/name for name in (
            'V3_OBJECT_REALTIME.md','V3_BUFFER_RECOVERY_FIX.md','V3_WEIGHT_TIMED_CAPTURE.md')],
        prefix='V3_OBJECT_REALTIME',
        readme=(
            'V3 object-only realtime mode. Build object_realtime_20261013.\n'
            'ToF -> immediate latest-frame AI on two cameras, one interpreter.\n'
            'No hand association. AI names product; fresh stable positive delta = ADD, negative = REMOVE.\n'
            'Results can commit while ToF is still TRIGGER. CLEAR rearms the next turn.\n'
            'Async buffer supplements brief appearances; at most two active recovery invokes.\n'
            'No catalog weight matching in realtime; scale baseline/reset/freshness checks remain.\n'
            'Stop V3 first; extract into /home/vinh/release_tof_dual_v2.\n'
            'No model, calibration, backend or compiled binary is included.\n'
            'On Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  python3 -m zipfile -e v3_object_realtime_fix.zip .\n'
            '  bash v3/run_v3.sh --show-ai --ai-policy realtime --weight-clock dma --trace-passages '
            '--save-failed-clips --debug-dir v3/data/failed_object_realtime\n'
            'Expected: V3 POLICY | realtime and V3 FLOW says chot duoc truoc CLEAR.\n'
            'See docs/V3_OBJECT_REALTIME.md for flow and validation limits.\n'
        ))
