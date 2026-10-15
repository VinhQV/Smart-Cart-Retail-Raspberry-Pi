# V3 ToF qualification and empty-passage budget

Build marker: `V3 BUILD | tof_guard_20261013`.

## Observed evidence

The user's Pi log already had `weight-wake=False`, yet repeated ENTER/CLEAR
events opened turns with unchanged load. Many passages lasted about 100–210ms;
all three sensors reported occasional values below 500mm. The log exposes only
edges, so it cannot establish the physical cause or the number of raw low
samples. It is consistent with brief low-range spikes plus CLEAR debounce.

The continuous worker previously hardcoded a one-hit gate and ignored the
configured `--tof-hits 2`. This is a software defect. Six AI calls were also
spent after CLEAR on empty passages, bypassing the two-call active guard.

HX711 DMA diagnostics remained at `clock_faults=0`, `timeouts=0`,
`saturated=0`, `resets=1`; no additional resets were reported. This does not
prove the analog load-cell signal is perfect, but does not support another
GPIO clock-reset failure in this run. One camera disconnected (`errno=19`).

Real product passages still showed contradictory predictions: Poca at 0.846
on CAM0, paper wipes at 0.873 on CAM2. The existing conflict rejection is
appropriate. ToF filtering cannot correct those model predictions.

## Changes

- Continuous ENTER requires `--tof-hits` consecutive **fresh readings from
  the same sensor** (default 2), rather than pooled/cached readings. Polls
  without `data_ready` never add hits. A clear reading resets the candidate.
  A gap greater than max(100ms, three measurement budgets) resets the pair.
- The first hit remains the ENTER buffer anchor; the event is emitted only
  after qualification. This adds one measurement of detection delay with two
  hits, while preserving earlier frames already held in the camera ring.
  A crossing visible to ToF for only one fresh reading will be rejected.
- CLEAR still needs five complete fresh batches from all sensors.
- Single and legacy modes retain batch-based RangeGate behavior. The base
  hardware factory hook returns the original RangeGate for V2.
- Weight-guided passages with no weight phase and no product hint stop after
  at most two AI probes, including after CLEAR. Pending results are delivered;
  a later weight phase or product hint restores the remaining budget. Final
  no-change output still requires fresh stable scale evidence.
- `V3 COUNTERS` prints opened turns separately from confirmed ADD/REMOVE.
  Only a successful final transaction increments confirmed counts.
- `V3 ToF GUARD` prints isolated-hit rejection counts per sensor. These are
  diagnostic counts, not proof of the underlying optical/electrical cause.

No model, confidence threshold, weight tolerance, calibration or backend
behavior is changed. Identity conflicts still prevent confirmation.

## Install and run on Pi

Stop V3 first. Extract the code update into the project root, then run:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_tof_guard_fix.zip .
bash v3/setup_hx711_dma.sh
bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --no-weight-wake --tof-hits 2 --trace-passages --save-failed-clips --debug-dir v3/data/failed_tof_guard
```

Keep the basket empty and hands away until the scale is stable. Observe idle
for 30 seconds: confirmed ADD/REMOVE must stay zero. Rejected isolated hits
may increase. If opened turns still increase with nobody near the sensors,
the interference survives two fresh hits; do not interpret those turns as
shopping transactions. For a comparison use `--tof-mode legacy --tof-hits 2`
with the same other options. This uses sequential ranging and is slower;
compare idle triggers before drawing conclusions about continuous ranging.

Test one product at a time, fast and slow ADD then REMOVE, using the actual
camera views. Review phase windows, selected timestamps and per-view labels.
Debug clips are bounded to 20 failed turns per directory. Sustained false
triggers can fill this quota; use a fresh directory for a new test session.
Copy the resulting folder back for frame-level replay if recognition fails.
If USB camera disconnects recur, collect kernel USB messages as well.

Desktop simulation verifies fresh-hit logic, original buffer timestamps,
full fresh CLEAR, empty-probe budget reopening and confirmed counters.
Real Pi latency, optical false triggers and model accuracy need hardware
validation. The update does not guarantee 100% recognition.
