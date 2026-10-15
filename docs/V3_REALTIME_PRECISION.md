# V3 realtime refinements from the Pi log

Build: `realtime_precision_20261013`.

## Evidence

The user confirmed this log tested only Poca. The run confirmed 3 ADD and
1 REMOVE; these counts do not establish a success percentage, because the
number of genuine completed physical operations is not annotated. HX711
DMA reported no new clock faults, timeouts or saturation; resets stayed 1.
The empty indicated load was around -4.1g. This offset does not change the
AFTER-minus-BEFORE delta: a displayed load around +34g can be a +38g ADD.
No automatic tare or calibration change is introduced.

CAM2 temporarily disappeared (`errno=19`) before the first turn, then
reconnected. Software already retries it; the underlying USB disappearance
has not been diagnosed or claimed fixed.

The model confused Poca with sua Vina (including a 0.882 prediction in turn
2) and sua dac. The strong cross-view conflict in turn 2 was correctly
rejected. The model remains unchanged. Actual failed frames are required
to examine pose, motion blur, partial packaging and preprocessing/model
behavior; the firmware must not hardcode Poca or guess the label from grams.

## Fixes

1. Prioritizing a second image from a strong view previously depended on the
   number of *all* analyzed frames in that view. After several empty gate
   probes, turn 4 found Poca 0.883 but its verification calls went back to
   empty cart frames. The buffer now separately records actual product
   supports, with the existing 0.65 threshold and independent timestamps.
   A view lacking two supports can receive a nearby verification image
   after both views in the weight phase have been checked.
2. An empty probe no longer creates a 120ms exclusion zone around a usable
   neighbor. Exact analyzed frames remain excluded; empty/weak probes use
   30ms spacing, and actual product supports retain 120ms independence.
   Support history is isolated in async snapshots and reset on turn finish.
3. Turn 6 logged a REMOVE window such as `[+1.075,+0.618]`: the lift happened
   after an earlier ToF CLEAR. REMOVE now uses the lift/current exit interval
   if CLEAR predates the lift, always keeping start <= end. Capture keeps
   fresh exit frames beyond the obsolete CLEAR tail when the weight phase
   calls for them. Latest-frame AI can wake again for a bounded interval
   (up to anchor+750ms) inside that already-ToF-triggered unfinished turn.
4. Turn 6 then split into turn 7 with no BEFORE baseline. Realtime can now
   resume an unfinished turn across a gap <=1.25s *only* when it has a valid
   original BEFORE, healthy unchanged ADC epoch, no invalid identity,
   confirmed weight activity after the early CLEAR, and no fresh separating
   baseline before the new ENTER. It retains the original start/deadline,
   weights, evidence and inference budget. A valid new baseline or ADC fault
   starts a separate turn rather than silently joining operations.
5. On CLEAR, realtime stops scheduling further latest-frame tail invocations.
   An in-flight invoke completes normally, and buffered exit frames are
   processed by the same interpreter. Late-lift recovery may extend live
   sampling again as above. This removes unnecessary empty-tail work; it
   does not change the model's own inference latency.
6. Relative debug paths now resolve from the project root. Previously the
   launch script changed into `pi`, so `--debug-dir v3/data/...` saved under
   `/home/vinh/release_tof_dual_v2/pi/v3/data/...`. New runs print the absolute
   session path under `/home/vinh/release_tof_dual_v2/v3/data/...`.

Object-only recognition, DMA reader, confidence thresholds, cross-view
conflict rejection, stable signed-weight confirmation and duplicate-action
latching remain in realtime. Results can still be returned before CLEAR.

## Run

Stop V3, extract at the project root:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_realtime_precision_fix.zip .
bash v3/run_v3.sh --show-ai --ai-policy realtime --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_precision
```

Compare live/buffer timestamps, supports per camera, RESUME reasons and
final signed delta for fast/slow ADD and REMOVE. A successful late REMOVE
should retain its original BEFORE instead of opening a missing-baseline
turn solely because of the exit ENTER. New failure sessions are bounded
to 20 turns and at most 12 images per view per turn.

For the user's existing failure images, run this on Windows:

```powershell
scp -r vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/pi/v3/data/failed_object_realtime/session_1791895554392022157 "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\"
```

After files are available locally, replay with the same model and compare
the images/boxes for the known true Poca against sua Vina/sua dac predictions.
No failure images were locally available when implementing these fixes.

## Validation limits

Desktop tests cover late-CLEAR ordered windows and capture, continuation
without a new baseline, refusal to join across a separating plateau/reset,
strong-view priority after many empty probes, independence around empty
probes, absolute debug paths and stopping empty live tails. Existing tests
also cover no-hand and before-CLEAR confirmation with one model-owner thread.
These tests do not measure real Pi recognition accuracy, correct physical
USB failures, or prove that real-world motion windows contain two clear
product views. Model errors and sustained hand pressure remain limitations.
