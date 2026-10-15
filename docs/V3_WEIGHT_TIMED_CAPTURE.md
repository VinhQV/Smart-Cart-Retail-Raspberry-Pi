# V3: ToF arm, weight-timed ADD/REMOVE capture

## Geometry confirmed by the user

ToF is above the two cameras. A hand reaches ToF before it reaches the
camera recognition zone. ToF remains TRIGGER while the hand is inside;
one ENTER through one CLEAR is one normal operation. For both ADD and
REMOVE the load changes before CLEAR. CLEAR means the hand withdrew.

Previous fixed ENTER+120/300ms targets could see only an approaching
hand during REMOVE. The latest Pi log successfully confirmed ADD #1 and
#4, while REMOVE #2 used early empty/hand frames and did not name the item.
These observations motivate timing changes; they do not prove accuracy
on unseen images or guarantee which exact frame contains the product.

## Implemented sequence

1. Keep a fresh stable BEFORE load from before ENTER. Preserve the original
   value for the entire operation, including ADC epoch checks.
2. ENTER arms continuous capture on both cameras. Initial probes never
   use pre-ENTER images under this normal geometry. At most two early
   calls can run before a weight phase exists; the remaining budget waits
   for the load change instead of being spent on the descending hand.
3. `WeightPhase` consumes timestamped samples relative to BEFORE, including
   historical samples if a model/ranking call delayed the main loop. Two
   consecutive samples with a consistent delta >=10g establish a provisional
   phase. Gaps >250ms break the pair; an ADC epoch change invalidates it.
   Multiple load levels/signs can be recorded (bounded to 12 marks).
4. ADD: use frames from ENTER or the final 1s before the positive weight
   change, whichever is later, through change+200ms. Those frames show the
   incoming item before/around contact with the basket.
5. REMOVE: use frames from lift−120ms (never earlier than ENTER) through
   CLEAR+100ms. While active, inspect more recent frames after lift; after
   CLEAR inspect the rising/exiting segment, not ENTER+120ms. Preserve
   recent exit frames in the archive. Quality ranks at most five candidates
   per camera inside the phase window.
6. The stable current load selects the sign/nearest recorded load level
   when available. Temporary hand pressure can initially suggest ADD and
   then switch to REMOVE; the first sign never commits the action.
7. Identity support and camera checks are restricted to the selected phase
   window. Early pressure/hand frames outside that window cannot provide
   the final SKU or conflict with it. Multiple/conflicting products *inside*
   the action window still reject the transaction. Camera faults remain
   terminal evidence regardless of window changes.
8. After CLEAR, a plateau can include samples from before CLEAR, provided
   it started after ENTER and meets the tracker's existing >=5 samples,
   >=350ms, spread/freshness/continuity checks. Require two matching fresh
   post-CLEAR samples too; otherwise use the previous fully post-CLEAR
   settling path. This avoids a fixed extra 350ms wait for an already
   stable load, while refusing a plateau changed by hand release.
9. AI identifies the SKU; stable AFTER−BEFORE determines ADD/REMOVE, and
   expected product weight verifies the one-item decision. Require two
   independent support images and both views checked. No label guessing
   from grams, confidence reduction, or backend call is introduced.

ADD images are associated with contact, so an item already deposited is
not forgotten merely because the hand remained inside for several seconds.
Weight-only wake (missed ToF) still permits the prebuffer needed before
the load-change anchor. Capture bounds are heuristics and need real clips
for unusually long camera-to-basket travel, occlusion, small products,
or vibration. Multi-action/multi-item gestures remain outside one-item
automatic confirmation. Previous short-gap recovery remains bounded;
continuous ENTER→CLEAR is the expected normal sensor behavior.

## Install

Stop V3. In Windows PowerShell:

```powershell
scp "E:\SmartRetailCart_RaspberryPi\release_tof_dual_v2\output\v3_weight_timed_fix.zip" vinh@192.168.1.36:/home/vinh/release_tof_dual_v2/
```

On Pi:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_weight_timed_fix.zip .
bash v3/setup_hx711_dma.sh && bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --trace-passages --save-failed-clips --debug-dir v3/data/failed_weight_timed
```

Expected marker: `V3 BUILD | weight_timed_capture_20261013`.
`V3 WEIGHT PHASE` logs ADD/REMOVE provisionally, the sample-change time
and capture interval relative to ENTER. Only `KẾT QUẢ` is confirmation.
Failure event.json now includes the chosen weight_focus and raw load samples.
No calibration/model/compiled binary is in the package.

## Validation

Tests cover ADD before CLEAR, REMOVE visible late after an early hand-only
segment, temporary positive pressure before a negative final delta,
historical sample replay, one spike, sample gaps, epoch reset, pre-CLEAR
stability plus fresh post-CLEAR corroboration, hand-release instability,
early out-of-window false labels, in-window conflicts, wrong product
weight, and a five-second hand dwell after depositing an item. Actual
offline-loop tests use both cameras/ToF/fake model plus load timelines and
confirm one result for ADD, REMOVE, short ToF jitter and weight-only wake.
Synthetic tests do not validate model accuracy on actual Pi frames.

On Pi, record ten separate ADD and REMOVE trials, hand-only entries and
slow gestures, with a stable plateau between distinct operations. Check
phase-window timestamps, accepted identity frames, final sign/gram match,
latency, DMA counters and USB reconnects. Share failed clips when the
model cannot identify the chosen real frames; replay instructions remain
in docs/V3_SELECTED_CAPTURE.md.
