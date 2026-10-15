# V3 restored buffer and async recognition recovery

Build marker: `V3 BUILD | buffer_recovery_20261013`.

The user requested restoring the selected buffer after testing the live
rollback. Offline defaults to `selected` again. `--ai-policy live` remains
available for comparison. The launch script opens turns only through ToF;
weight samples guide timing and final ADD/REMOVE verification.

## Fixes grounded in the latest supplied log and code

The previous Pi selected-mode log showed ranking up to 792ms on the main
loop, failed REMOVE attempts with one strong Poca image, and model outputs
such as sua Vina against an approximately 37g delta. Its DMA counters did
not show additional clock faults or resets.

1. **Ranking no longer holds the ToF/scale loop.** Production selected mode
   uses one worker for choosing an image and preparing its motion mask.
   It gets separate copies of frame maps, phase state, hints and caches,
   while original frame objects remain immutable. The main loop collects
   frames and handles ToF/weight while the rank future is unfinished. There
   is at most one current rank request and one pending model request.
   A cancelled running rank task may finish in isolation before a new job.
   The interpreter remains on the existing single model-owner thread.
2. **Do not submit stale work.** Finish/restart/new ENTER cancels the rank
   reference. Before submitting a result, recheck the turn token, already
   analyzed frames, capture floor and current weight window. Results outside
   a new ADD/REMOVE window are discarded without spending an AI call.
   Result-only polling preserves a pending rank job; scheduling stops when
   the transaction already has sufficient identity or is invalid.
3. **Independent frames enter the shortlist first.** The weight-guided
   branch previously shortlisted the five closest timestamps before the
   120ms independence check, so adjacent frames could hide a usable one
   just outside that shortlist. Independence is applied before shortlisting.
   Weak predictions below the support threshold use 30ms spacing, not a
   120ms exclusion that can erase a brief appearance. Identity validation
   still requires actual independent accepted evidence.
4. **Prioritize a second image of the useful view.** Once both camera views
   were examined *inside the current weight window*, a strong view can get
   another nearby independent image before another empty-view probe. Early
   descending-hand frames outside REMOVE do not count as having checked
   that phase's view. Normal recovery and extra verification still have
   bounded call budgets; no duplicate image is treated as new evidence.
5. **Bound verification ranking.** Weight-guided and verification shortlists
   use at most three temporally eligible candidates per view before image
   quality scoring. Other unweighted initial probes retain their previous
   five-candidate limit. Expensive image work is never done for eviction.
6. **Restore usable failure evidence.** Each run gets a new debug session
   subdirectory, so the previous full 20-turn directory does not prevent new
   evidence. Each saved turn preserves reference/tail and all available
   inferred frames, with at most 12 images per camera and 20 failed turns
   per session. Debug image selection uses timestamps, not scoring all
   archived images on the main loop. Old sessions are not deleted.

The phase geometry remains: ToF sees the hand first; ADD selects near/before
contact with the load, REMOVE after lift through exit; final stable weight
sets the direction. Confidence thresholds, weight tolerance, metadata class
order and cross-view conflict rejection are unchanged. The update does not
convert a high-confidence wrong label into Poca based only on grams.

## Install and validate on Pi

Stop the previous V3 process. Copy the ZIP to the project root:

```bash
cd ~/release_tof_dual_v2
python3 -m zipfile -e v3_buffer_recovery_fix.zip .
bash v3/run_v3.sh --show-ai --ai-policy selected --weight-clock dma --no-weight-wake --trace-passages --save-failed-clips --debug-dir v3/data/failed_buffer_recovery
```

The existing DMA setup, model and Pi calibration remain required. Expect
`V3 POLICY | selected | ... | weight-wake=False | rank=async` and the new
build marker. A `V3 DEBUG` line identifies the current session folder.

Wait for a fresh stable empty load, then test single-item ADD/REMOVE,
including slow insertion and quick withdrawal. Compare selected frame
timestamps, rank time, model time, final weight and result latency against
the old log. Background ranking prevents synchronous stalls but does not
guarantee faster end-to-end results on Pi: actual compute cost, CPU sharing
and model accuracy still matter. Very short or occluded appearances may
not supply two independent product images.

If a clear Poca view still produces sua Vina or paper wipes, copy the new
failure session back for replay/model evaluation. No actual failed images
were available locally when implementing this update; model confusion
cannot be established or corrected from timestamps/confidences alone.

Desktop regression coverage includes snapshot isolation, capture while a
real rank thread is blocked, stale-turn and stale-phase rejection, preserved
result-only polling, weak-probe spacing, REMOVE neighbor selection, and an
end-to-end asynchronous REMOVE with one real model-owner worker and fake
hardware/model outputs. This is not validation of real Pi recognition.
