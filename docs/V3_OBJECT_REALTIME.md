# V3 object-only realtime flow

Build marker: `V3 BUILD | object_realtime_20261013`.
Default offline mode: `--ai-policy realtime`.

## User's updated specification

ToF activates recognition on two cameras. Identify the product itself;
neither a visible hand nor proximity to a hand is required. HX711 load
increase means ADD, load decrease means REMOVE. Recognition and final
action do not require waiting for ToF CLEAR. One shared model is retained,
and the current experiment remains offline.

## Implementation

- Capture and ToF run continuously. At ENTER the model begins immediately
  on fresh latest frames, alternating CAM0 and CAM2. A candidate product
  name is shown as soon as accepted AI evidence arrives. Startup warmup
  is the only normal inference before ToF activation.
- The normal ring buffer retains images of short passages. Async image
  ranking may supplement live recognition once a weight phase exists;
  at most two recovery calls run while ToF is active. Further bounded
  recovery can finish after CLEAR if evidence was missing. All invokes
  still run on the same model-owner thread; no concurrent interpreter use.
- Live and buffered product boxes are checked against the pre-passage
  scene change when a reference is available. This helps exclude old,
  stationary basket items. It uses image motion, not a hand detector.
  An unchanged/low-contrast object can still be missed by this heuristic.
- LocalResult's new product-only mode removes both hand/item association
  and the old post-CLEAR no-hand rejection. The `tay` model class is ignored
  as a product. The model itself is not retrained or replaced.
- Product identity requires a strong score (default >=0.8), two independent
  support images (support >=0.65; same-camera spacing >=120ms), and both
  views checked. Only one view needs to identify the product; the other
  may be empty. Conflicting strong labels and multiple products are not
  guessed from weight. A candidate name precedes final confirmation.
- BEFORE is a fresh stable load before ENTER. AFTER can be a stable plateau
  from samples after ENTER while ToF remains TRIGGER. Existing sample-count,
  >=350ms duration, spread, continuity, freshness and ADC-epoch checks are
  retained. A single changing or stale sample does not commit an action.
- Stable AFTER minus BEFORE >=10g means ADD; <=-10g means REMOVE. Changes
  below this existing noise threshold do not count as an action. Catalog
  product mass does not gate realtime results, and the product weight JSON
  is not required by this mode. Calibration factor/sign are still required.
- Once confirmed before CLEAR, a latch prevents duplicate ENTERs from
  reopening the same turn. CLEAR rearms the next operation; it is not a
  prerequisite to running AI or publishing the completed action.
- Weight-only wake is disabled in realtime. The reader remains DMA/process
  on Pi 4. Previous `selected` and `live` policies remain explicit comparison
  modes with their previous stricter final-result semantics.

## Install and test

Stop the previous process with Q/Ctrl+C, copy the ZIP to the Pi project root:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_object_realtime_fix.zip .
bash v3/run_v3.sh --show-ai --ai-policy realtime --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_object_realtime
```

Use the existing DMA setup, scale calibration and gate_v3_5products_320
model. Verify the new build marker and `V3 POLICY | realtime`. The model
owner also logs `policy=live`, describing its latest-frame scheduling; this
is expected inside the offline realtime policy.

Wait for a fresh stable empty basket. Place one product without requiring
a hand in the camera view, then keep ToF occupied after the load stabilizes.
Expect the product name and ADD before CLEAR. Repeat for REMOVE. No-change,
unstable load, missing baseline, ADC reset and conflicting identity must
not produce a completed action. Check that holding the same TRIGGER does
not increment the action count repeatedly.

## Evidence and remaining limits

597 desktop tests passed. Coverage includes object-only positive/negative
load confirmation before CLEAR, ignoring a distant hand, sign-only mass
semantics, duplicate latching/rearming, noisy load and ADC reset rejection,
and a full realtime camera/ToF/scale loop with real rank/model-owner threads
and synthetic detector/hardware outputs, with no CLEAR emitted at all.
No Pi hardware timing or real-product accuracy was validated for this build.

Camera capture FPS is not inference FPS. The supplied model previously took
hundreds of milliseconds per invoke on Pi 4. Immediate latest-frame scheduling
avoids waiting for CLEAR/ranking before the first recognition, but does not
make that model run at 30 AI FPS. Buffer recovery can take longer.

Committing before hand withdrawal cannot distinguish sustained hand pressure
from a genuine load change using weight sign alone. Pressing/leaning on the
basket can therefore produce a wrong action if a product is visible too.
Releasing the load or moving the cart can also invalidate a provisional
plateau. This is a physical limitation of the requested sign-only rule,
not something proven eliminated by desktop tests. With catalog matching
removed, a confidently wrong model label will not be rescued by an expected
mass check; new failure frames are needed to assess model confusion.
