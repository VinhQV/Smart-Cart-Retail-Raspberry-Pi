"""Build the V3 trigger-live rollback without replacing previous delivered ZIPs."""
from build_v3_dma_bundle import ROOT, build_bundle


if __name__ == '__main__':
    build_bundle(
        ROOT/'output/v3_trigger_live_restore.zip',
        extra_sources=[ROOT/'docs/V3_TRIGGER_LIVE.md'],
        prefix='V3_TRIGGER_LIVE',
        readme=(
            'V3 trigger-live restore: default AI policy is live.\n'
            'ToF activates latest-frame inference alternating CAM0 and CAM2 on one interpreter.\n'
            'No PassageBuffer, frame ranking, selected-image recovery or weight wake in live mode.\n'
            'Retains DMA HX711, fresh ToF qualification, model metadata and stable weight checks.\n'
            'Stop V3 first. Extract into /home/vinh/release_tof_dual_v2.\n'
            'No calibration, model, backend or compiled binary is included.\n'
            'On Pi:\n'
            '  cd ~/release_tof_dual_v2\n'
            '  python3 -m zipfile -e v3_trigger_live_restore.zip .\n'
            '  bash v3/run_v3.sh --show-ai --ai-policy live --weight-clock dma --no-weight-wake --trace-passages\n'
            'Expected: V3 BUILD | trigger_live_20261013 and V3 POLICY | live | ... | buffer OFF.\n'
            'See docs/V3_TRIGGER_LIVE.md for flow, log findings and hardware limitations.\n'
        ))
