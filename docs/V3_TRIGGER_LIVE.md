# V3: return to ToF-triggered live AI

Build: `trigger_live_20261013`. Default offline policy: `live`.

The user requested abandoning selected-buffer inference and returning to the
earlier flow: ToF activates the shared model on fresh frames from two cameras.
This restores that flow while retaining the working DMA scale reader and
model/class metadata checks. It is not a byte-for-byte rollback to an old ZIP
that would also remove the scale-reader fixes.

## Log findings (Pi test of tof_guard_20261013)

- The supplied log still runs `policy=selected`. It confirmed four ADDs and
  two REMOVEs, but that is a count, not an accuracy measurement.
- Selection alone sometimes takes 500–792ms before submitting an image.
  Several REMOVE attempts found only one sufficiently strong independent
  Poca image; further selected calls found empty frames or low scores.
- A genuine REMOVE was confirmed at turn 11 after two gate frames scored
  Poca 0.850 and 0.874, with -37.2g, taking 3.20s from ENTER. Other attempts
  were closed by the next ENTER without sufficient identity evidence.
- Some selected frames instead predicted sua Vina around 0.86–0.92 while
  the final delta was approximately +37g, not its configured 197.7g.
  The weight mismatch correctly prevented confirmation. Without the actual
  image and known product, the log cannot establish why the model predicted
  that label or whether it was seeing another item.
- HX711 stayed at clock_faults=0, timeouts=0, saturated=0 and resets=1;
  there is no new clock reset in this run. This does not prove analog
  calibration or every physical load measurement is perfect.
- Failed-clip storage already reached its 20-turn quota. The supplied log
  does not contain the new failing images.

## Restored live flow

1. Two acquisition workers keep cameras running at 640x480, requested 30fps.
   Live mode retains only the latest frame per camera in the application
   ring. The four driver buffers remain for the existing USB capture setup.
2. ToF ENTER opens a recognition turn. The shared interpreter alternates
   CAM0/CAM2, taking each camera's latest fresh frame immediately before
   inference. No ranking, historical-image selection or buffer submissions
   run on the live path. Warmup still runs once at startup.
3. While ToF is TRIGGER, AI continues on fresh frames. CLEAR uses the earlier
   configurable live tail (default 0.45s) so exit frames and an already-running
   inference can complete; there is no selected-frame replay afterward.
4. Live mode never instantiates PassageBuffer or WeightWake, even if old
   --buffer-* or --save-failed-clips options are supplied. Only ToF opens a
   turn. The selected implementation remains available only if explicitly
   requested with --ai-policy selected.
5. Candidate identity is accumulated from the actual live results. A stable
   BEFORE/AFTER delta determines ADD or REMOVE. Existing checks still require
   both views checked, independent identity support, expected weight match,
   and no conflicting labels or camera/scale interruption.
6. Empty turns finalize only after live tail/in-flight inference and queued
   results have completed, plus the existing fresh stable no-change evidence.
   They do not increment confirmed ADD/REMOVE counters.

No new model is trained or substituted. Calibration remains on the Pi. No
backend or GM65 is used in this offline flow. The switch removes measured
selection overhead; it cannot make a 250–500ms model run at 30 AI FPS, or
guarantee a very brief visible product is sampled in both views. A label
error on clear fresh images still needs model/data investigation. A crossing
seen by ToF for only one fresh range is rejected by the retained two-hit guard.

## Install

Stop the existing V3 process using Q or Ctrl+C. Copy the ZIP to the Pi project
root, then run:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_trigger_live_restore.zip .
bash v3/run_v3.sh --show-ai --ai-policy live --weight-clock dma --no-weight-wake --trace-passages
```

The existing DMA daemon/native helper setup is retained. If not yet set up,
run `bash v3/setup_hx711_dma.sh` before V3.

Verify the new build marker and `V3 POLICY | live | ... | buffer OFF`.
Recognition logs should say `V3 LIVE`; live mode does not print `V3 SELECT`,
`V3 BUFFER` or `V3 WEIGHT PHASE`. Wait for a stable empty load before testing
single-item ADD and REMOVE, fast and slow.

576 desktop tests passed, including live ADD/REMOVE with buffer constructors,
camera history access and buffer submissions forbidden, plus waiting for an
in-flight live result. Real Pi timing and recognition have not been validated
for this update.
