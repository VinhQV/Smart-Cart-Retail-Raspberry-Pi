"""Bounded, async recovery on exact frames from a dual-camera ToF passage."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import time

import cv2
import numpy as np

from single_model import gate_rows
from frame_quality import thumbnail, quality_from_gray, foreground_mask, corner_fragment, EVIDENCE_GAP
from product_labels import CLASS_NAMES_11


def sharpness(packet):
    # A ranking hint only; sharp background never counts as product evidence.
    image = cv2.resize(packet.frame, (160, 120))
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_32F).var())


class PassageBuffer:
    def __init__(self, cameras, max_frames=24, max_calls=6, max_seconds=3., tail=.35,
                 class_names=None, selected_mode=False, pre_seconds=.35,
                 verification_calls=0, verification_confidence=.8, weight_guided=False,
                 async_rank=False):
        self.cameras = dict(zip(("cart", "gate"), cameras))
        self.names = list(class_names or CLASS_NAMES_11)
        self.selected_mode, self.pre_seconds = selected_mode, pre_seconds
        self.weight_guided,self.weight_focus = weight_guided,None
        self.capture_floor = float('-inf')
        self.foreground = {}
        self.motion_masks = {}
        self.submitted_at = None
        self.last_inferred = {}
        self.thumbnails = {}
        self.references = {}
        self.strong_hints = {}
        self.verification_calls = verification_calls if selected_mode else 0
        self.verification_confidence = verification_confidence
        self.verification_empty = False
        self.weight_focus = None
        self.max_frames, self.max_calls, self.max_seconds, self.tail = max_frames, max_calls, max_seconds, tail
        self.serial = 0
        self.token = None
        self.pending = None
        self.frames = {source: OrderedDict() for source in self.cameras}
        self.analyzed = set()
        self.supported = {}
        self.raw_detections = {}
        self.kept_detections = {}
        self.hints = {}
        self.hand_hints = {}
        self.quality = {}
        self.last_capture = {}
        self.started = self.clear_at = self.recovery_started = None
        self.calls = 0
        self.selected = {source: 0 for source in self.cameras}
        self.restart_epoch = None
        self.last_debug_token = None
        self.rank_executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix='v3-frame-rank') if async_rank else None
        self.rank_pending = None

    def _rank_snapshot(self):
        # The rank thread owns these dictionaries. Capture/phase updates never
        # mutate the work it is reading, and it never invokes the interpreter.
        snapshot = copy.copy(self)
        snapshot.frames = {source:OrderedDict(frames) for source,frames in self.frames.items()}
        snapshot.analyzed = set(self.analyzed)
        snapshot.supported = dict(self.supported)
        snapshot.raw_detections = dict(self.raw_detections)
        snapshot.kept_detections = dict(self.kept_detections)
        for name in ('quality','foreground','motion_masks','thumbnails','references',
                     'hints','hand_hints','strong_hints','last_inferred','selected','last_capture'):
            setattr(snapshot,name,dict(getattr(self,name)))
        return snapshot

    @staticmethod
    def _rank(snapshot,changed_only,verifying):
        start = time.perf_counter()
        candidate = snapshot.choose(changed_only=changed_only,verification_only=verifying)
        if candidate and snapshot.selected_mode:
            source,packet = candidate
            snapshot.motion_masks[(source,packet.sequence,packet.stamp)] = foreground_mask(
                snapshot.small_frame(source,packet),snapshot.reference_frame(source))
        return candidate,(time.perf_counter()-start)*1000

    def _cancel_rank(self):
        if self.rank_pending:
            self.rank_pending[2].cancel()
        self.rank_pending = None

    def close(self):
        self.finish()
        if self.rank_executor:
            self.rank_executor.shutdown(wait=True,cancel_futures=True)

    def begin(self, stamp, token=None, floor=None):
        if self.token is not None and self.clear_at is None and (token is None or token == self.token):
            return
        self.finish()
        self.serial += 1
        self.token = token if token is not None else self.serial
        self.started, self.clear_at, self.recovery_started = stamp, None, None
        self.weight_focus = None
        self.capture_floor = max(stamp-self.pre_seconds, floor if floor is not None else float('-inf'))
        self.calls = 0
        self.selected = {source: 0 for source in self.cameras}
        self.frames = {source: OrderedDict() for source in self.cameras}
        self.analyzed, self.hints, self.last_capture = set(), {}, {}
        self.supported = {}
        self.raw_detections = {}
        self.kept_detections = {}
        self.hand_hints, self.quality = {}, {}
        self.last_inferred = {}
        self.foreground = {}
        self.motion_masks = {}
        self.thumbnails, self.references, self.strong_hints = {}, {}, {}
        self.verification_empty = False
        self.restart_epoch = tuple(camera.restarts() for camera in self.cameras.values())
        self.collect(time.monotonic())

    def clear(self, stamp):
        if self.token is not None:
            self.clear_at = stamp

    def resume(self):
        if self.token is not None:
            self.clear_at = self.recovery_started = None
            self.verification_empty = False

    def focus_weight(self, window):
        if window is not None and window != self.weight_focus:
            previous = self.weight_focus
            self.weight_focus = window
            if previous is None or (previous.direction,previous.anchor) != (window.direction,window.anchor):
                print(f"V3 WEIGHT PHASE | #{self.token} | {window.direction.upper()} | "
                      f"change t={window.anchor-self.started:+.3f}s | "
                      f"buffer [{window.start-self.started:+.3f}, {window.end-self.started:+.3f}]s",flush=True)

    def collect(self, now):
        if self.token is None:
            return
        if tuple(camera.restarts() for camera in self.cameras.values()) != self.restart_epoch:
            self.finish()
            return
        end = min(now,max(self.clear_at+self.tail,self.weight_focus.end if self.weight_focus else self.clear_at)) if self.clear_at is not None else now
        for source, camera in self.cameras.items():
            for packet in camera.window(self.capture_floor, end):
                key = (packet.sequence, packet.stamp)
                interval = .025 if self.selected_mode else .10
                if key in self.frames[source] or packet.stamp - self.last_capture.get(source, float('-inf')) < interval - 1e-6:
                    continue
                self.frames[source][key] = packet
                self.last_capture[source] = packet.stamp
                while len(self.frames[source]) > self.max_frames:
                    # Preserve early/tail frames and neighbors of a real hint.
                    keys = list(self.frames[source])
                    hint = self.hints.get(source)
                    protected = set(keys[:4] + keys[-4:])
                    if hint:
                        protected.update(key for key in keys if abs(key[1]-hint[1]) <= .3)
                    if self.weight_focus:
                        anchor = self.weight_focus.anchor
                        if self.weight_focus.direction == 'add':
                            protected.update(key for key in keys if anchor-.7 <= key[1] <= anchor+.1)
                        else:
                            protected.update(keys[-min(12,self.max_frames//2):])
                    removable = [key for key in keys if key not in protected]
                    if self.selected_mode and removable:
                        # Keep temporal coverage without computing image quality
                        # for every eviction on the main ToF/weight loop.
                        positions = {key:index for index,key in enumerate(keys)}
                        victim = min(removable, key=lambda key:
                                     keys[positions[key]+1][1]-keys[positions[key]-1][1])
                    else:
                        victim = removable[0] if removable else keys[len(keys)//2]
                    del self.frames[source][victim]
                    self.foreground.pop((source,*victim),None)
                    self.quality.pop((source,*victim),None)
                    self.motion_masks.pop((source,*victim),None)
                    self.thumbnails.pop((source,*victim),None)

    def note(self, source, packet, raw_rows):
        if self.token is None or packet.stamp < self.capture_floor:
            return
        self.analyzed.add((source, packet.sequence, packet.stamp))
        self.kept_detections[(source,packet.sequence,packet.stamp)] = list(raw_rows)
        self.last_inferred[source] = packet
        score = max((score for _, class_id, score in raw_rows
                     if self.names[class_id] != "tay"), default=0.)
        if score >= min(.65,self.verification_confidence):
            self.supported[(source,packet.sequence,packet.stamp)] = score
        if score >= .5:
            previous = self.hints.get(source)
            if previous is None or score > previous[0]:
                self.hints[source] = (score, packet.stamp)
        if score >= self.verification_confidence:
            self.strong_hints[source] = (score, packet.stamp)
        hand_score = max((score for _, class_id, score in raw_rows
                          if self.names[class_id] == "tay"), default=0.)
        if hand_score >= .55:
            previous = self.hand_hints.get(source)
            if previous is None or hand_score > previous[0]:
                self.hand_hints[source] = (hand_score, packet.stamp)

    def motion_score(self, source, packet):
        key = (source, packet.sequence, packet.stamp)
        if key not in self.quality:
            first = next(iter(self.frames[source].values()))
            reference = cv2.resize(first.frame, (80, 60))
            image = cv2.resize(packet.frame, (80, 60))
            delta = cv2.cvtColor(cv2.absdiff(reference, image), cv2.COLOR_BGR2GRAY)
            self.quality[key] = float((delta > 15).mean())
        return self.quality[key]

    def small_frame(self, source, packet):
        key = (source, packet.sequence, packet.stamp)
        if key not in self.thumbnails:
            self.thumbnails[key] = thumbnail(packet.frame)
        return self.thumbnails[key]

    def reference_frame(self, source):
        if source not in self.references:
            self.references[source] = self.small_frame(source,next(iter(self.frames[source].values())))
        return self.references[source]

    def foreground_score(self, source, packet):
        key = (source, packet.sequence, packet.stamp)
        if key not in self.foreground:
            self.foreground[key] = quality_from_gray(self.small_frame(source,packet),
                                                     self.reference_frame(source))
        return self.foreground[key]

    def filter_rows(self, source, packet, rows):
        self.raw_detections[(source,packet.sequence,packet.stamp)] = list(rows)
        if not self.selected_mode:
            return list(rows)
        key = (source,packet.sequence,packet.stamp)
        if key not in self.motion_masks:
            self.motion_masks[key] = foreground_mask(self.small_frame(source,packet),
                                                      self.reference_frame(source))
        mask = self.motion_masks[key]
        height,width = packet.frame.shape[:2]
        kept = []
        for box,class_id,score in rows:
            if self.names[class_id] == 'tay':
                kept.append((box,class_id,score))
                continue
            if corner_fragment(box,packet.frame.shape):
                print(f"V3 SELECT | bỏ mảnh vật cắt góc: {self.names[class_id]} "
                      f"{score:.2f} | {source} frame={packet.sequence}",flush=True)
                continue
            x,y,w,h = box
            left,right = np.clip([int(x*160/width),int((x+w)*160/width)+1],0,160)
            top,bottom = np.clip([int(y*120/height),int((y+h)*120/height)+1],0,120)
            region = mask[top:bottom,left:right]
            if region.size and np.count_nonzero(region) >= 3 and region.mean() >= .025:
                kept.append((box,class_id,score))
            else:
                print(f"V3 SELECT | bỏ bằng chứng tĩnh: {self.names[class_id]} "
                      f"{score:.2f} | {source} frame={packet.sequence}",flush=True)
        return kept

    def scene_changed(self, source, packet):
        previous = self.last_inferred.get(source)
        if previous is None:
            return True
        if packet.stamp <= previous.stamp+.12:
            return False
        change = cv2.absdiff(self.small_frame(source,previous),self.small_frame(source,packet))
        return float((change > 18).mean()) >= .02

    def support_stamps(self,source):
        return sorted(stamp for camera,_,stamp in self.supported if camera == source and (
            self.weight_focus is None or self.weight_focus.start <= stamp <= self.weight_focus.end))

    def support_hits(self,source):
        accepted = []
        for stamp in self.support_stamps(source):
            if all(abs(stamp-other) >= EVIDENCE_GAP-1e-6 for other in accepted):
                accepted.append(stamp)
        return len(accepted)

    def independent(self,source,stamp):
        # Empty/weak probes are not identity evidence. They must not create
        # 120ms exclusion zones around the brief real product appearance.
        probe_gap = .03 if self.selected_mode else .12
        return (all(camera != source or abs(stamp-seen) >= probe_gap-1e-6
                    for camera,_,seen in self.analyzed)
                and all(abs(stamp-seen) >= EVIDENCE_GAP-1e-6 for seen in self.support_stamps(source)))

    def choose(self, changed_only=False, verification_only=False):
        available = [(source, packet) for source, frames in self.frames.items() for packet in frames.values()
                     if (source, packet.sequence, packet.stamp) not in self.analyzed
                     and (not changed_only or self.scene_changed(source,packet))]
        if not available:
            return None
        latest_stamps = {source: max((p.stamp for p in frames.values()),default=self.started)
                         for source,frames in self.frames.items()}
        if self.weight_guided and self.weight_focus is None:
            available = [item for item in available if item[1].stamp >= self.started]
            if not available:
                return None  # ToF is above camera: do not invoke on pre-ENTER images.
        if self.weight_guided and self.weight_focus is not None and verification_only:
            available = [item for item in available if
                         self.weight_focus.start <= item[1].stamp <= self.weight_focus.end]
            if not available:
                return None
        if self.weight_guided and self.weight_focus is not None:
            focus = self.weight_focus
            eligible = [item for item in available if focus.start <= item[1].stamp <= focus.end]
            if eligible:
                available = eligible
            else:
                return None
            shortlist = []
            for source in self.cameras:
                packets = [item for item in available if item[0] == source]
                if not packets:
                    continue
                hint = (self.strong_hints.get(source) or self.hints.get(source)
                        or max(self.hints.values(),default=None))
                hint = hint if hint and focus.start <= hint[1] <= focus.end else None
                # Apply independence BEFORE the temporal shortlist. Otherwise
                # five adjacent frames crowd out a valid image at +/-120ms.
                packets = [item for item in packets if self.independent(source,item[1].stamp)]
                if not packets:
                    continue
                if verification_only:
                    packets = [item for item in packets if any(
                        focus.start <= strong[1] <= focus.end and abs(item[1].stamp-strong[1]) <= .45
                        for strong in self.strong_hints.values())]
                    if not packets:
                        continue
                if hint:
                    target = hint[1]
                elif focus.direction == 'add':
                    target = focus.anchor-.25
                elif self.clear_at is not None:
                    target = focus.anchor+(self.clear_at-focus.anchor)*.65
                else:
                    target = min(latest_stamps[source],focus.anchor+.25+.20*self.selected[source])
                # Rank the whole bounded phase. The old three-frame temporal
                # shortlist often contained only the withdrawing hand, while
                # the real package was already present elsewhere in the ring.
                if hint:
                    near = [item for item in packets if abs(item[1].stamp-target) <= .45]
                    packets = near or packets
                shortlist.extend(packets)
            available = shortlist
            if verification_only:
                available = [item for item in available if self.foreground_score(*item)[0]]
        elif verification_only:
            hints = [hint for hint in self.strong_hints.values()
                     if self.clear_at is None or hint[1] >= self.clear_at-1.5]
            available = [item for item in available if any(abs(item[1].stamp-hint[1]) <= .45
                                                          for hint in hints)]
            available = [item for item in available if self.independent(item[0],item[1].stamp)]
            shortlist = []
            for source in self.cameras:
                packets = [item for item in available if item[0] == source]
                shortlist.extend(sorted(packets,key=lambda item:min(abs(item[1].stamp-hint[1])
                                     for hint in hints))[:3])
            available = shortlist
            available = [item for item in available if self.foreground_score(*item)[0]]
            if not available:
                return None
        elif self.selected_mode:
            # Prebuffer is recovery material, not six attempts on empty frames
            # before the first ToF obstruction. Examine the passage first.
            pre_trigger = [item for item in available if self.started-.35 <= item[1].stamp < self.started-.10]
            active = [item for item in available if item[1].stamp >= self.started-.10]
            if active:
                available = active
            # Bound expensive ranking and cover the timeline before fine detail.
            # Once a product hint exists, sample its neighbors instead.
            shortlist = []
            for source in self.cameras:
                packets = [item for item in available if item[0] == source]
                if not packets:
                    continue
                hint = self.hints.get(source) or max(self.hints.values(),default=None)
                count = self.selected[source]
                if hint:
                    target = hint[1]
                elif count == 0:
                    target = self.started+.12
                elif count == 1:
                    target = self.started+.30
                else:
                    target = (self.started+min(.65,max(.10,(latest_stamps[source]-self.started)*.65))
                              if latest_stamps[source]-self.started <= 2. else latest_stamps[source]-.15)
                candidates = sorted(packets,key=lambda item:abs(item[1].stamp-target))
                # Empty probes need a new frame, not a 120ms exclusion zone
                # which can suppress the entire brief product appearance.
                candidates = [item for item in candidates if self.independent(source,item[1].stamp)]
                if not hint and count >= 2:
                    # A camera mounted ahead of ToF can see the item first.
                    # Recover near-trigger prebuffer, never the old -650ms tail.
                    earlier = sorted((item for item in pre_trigger if item[0] == source),
                                     key=lambda item:abs(item[1].stamp-(self.started-.15)))
                    shortlist.extend(candidates[:3]+earlier[:2])
                else:
                    shortlist.extend(candidates[:5])
            if shortlist:
                available = shortlist
        if not available:
            return None
        # Prefer neighbors of an actual detection; otherwise cover time/views.
        def rank(item):
            source, packet = item
            hint = (self.hints.get(source) or max(self.hints.values(), default=None)
                    or self.hand_hints.get(source) or max(self.hand_hints.values(), default=None))
            neighbors = [stamp for seen_source, _, stamp in self.analyzed if seen_source == source]
            coverage = min((abs(packet.stamp-stamp) for stamp in neighbors), default=10.)
            if self.selected_mode:
                moving, exposure, detail, area = self.foreground_score(source,packet)
                product_hint = self.hints.get(source) or max(self.hints.values(),default=None)
                latest = latest_stamps[source]
                near_clear = self.clear_at is not None and (
                    product_hint is None or self.clear_at-product_hint[1] > 1.5)
                slow = latest-self.started > 2.
                temporal = (-int((latest-packet.stamp)/.5) if near_clear or product_hint is None
                            else -int(abs(packet.stamp-product_hint[1])/.20))
                # On short passages the product may already be out of view.
                # Recency must not put a blurry hand ahead of a clear earlier item.
                if product_hint is None and not slow:
                    return (moving, exposure >= .6, detail, area, int(coverage/.20), temporal)
                return (moving, exposure >= .6, detail, temporal, area, int(coverage/.20))
            return (bool(hint), hint[0] if hint else 0.,
                    -int(abs(packet.stamp-hint[1])/.20) if hint else 0,
                    self.motion_score(source, packet), int(coverage/.20), sharpness(packet))
        # Do not spend the whole fallback on only one angle.
        counts = {source: sum(seen_source == source and (self.weight_focus is None or
                              self.weight_focus.start <= stamp <= self.weight_focus.end)
                              for seen_source, _, stamp in self.analyzed)
                  for source in self.cameras}
        missing = [item for item in available if counts[item[0]] == 0]
        candidates = missing or available
        strong_neighbors = [item for item in candidates if item[0] in self.strong_hints
                            and (self.weight_focus is None or self.weight_focus.start <=
                                 self.strong_hints[item[0]][1] <= self.weight_focus.end)
                            and abs(item[1].stamp-self.strong_hints[item[0]][1]) <= .45
                            and self.support_hits(item[0]) < 2]
        if not missing and strong_neighbors and self.selected_mode:
            candidates = strong_neighbors
        else:
            least = min(self.selected[source] for source, _ in candidates)
            candidates = [item for item in candidates if self.selected[item[0]] == least]
        # Keep distinct timestamps so adjacent near-identical frames do not dominate.
        spaced = [item for item in candidates if self.independent(item[0],item[1].stamp)]
        if verification_only and not spaced:
            return None  # An adjacent/duplicate image cannot establish independent support.
        if not candidates:
            return None
        return max(spaced or candidates, key=rank)

    def can_verify(self, now):
        return (self.selected_mode and bool(self.strong_hints) and not self.verification_empty
                and self.max_calls <= self.calls < self.max_calls+self.verification_calls
                and self.recovery_started is not None
                and now-self.recovery_started < self.max_seconds+1.5)

    def advance(self, runtime, now, need_more=True, poll=True, allow_active=False):
        completed = []
        if self.pending is not None:
            if not poll:
                return completed  # Never consume a result in a scheduling-only call.
            token, source, packet, future = self.pending
            if not future.done():
                return completed
            self.pending = None
            if not future.cancelled():
                raw_rows = future.result()
                if token == self.token:
                    raw_rows = self.filter_rows(source,packet,raw_rows)
                    self.note(source, packet, raw_rows)
                    rows = list(raw_rows) if source == "cart" else gate_rows(raw_rows, runtime.owner.names)
                    completed.append((source, packet, rows, token))
                    products = ", ".join(f"{runtime.owner.names[class_id]} {score:.3f}"
                                         for _, class_id, score in raw_rows) or "không có detection"
                    print(f"V3 BUFFER | lượt {token} | {source} frame={packet.sequence} | "
                          f"{products} | {self.calls}/{self.max_calls}+{self.verification_calls} calls | "
                          f"submit->result {(time.perf_counter()-self.submitted_at)*1000:.0f}ms | "
                          f"frame->result {(now-packet.stamp)*1000:.0f}ms", flush=True)
        active = (allow_active and self.clear_at is None and bool(self.hints)
                  and self.calls < 2 and all(len(frames) >= 4 for frames in self.frames.values()))
        if self.selected_mode:
            # Default six-call budget: two initial + two scene-change probes;
            # always reserve two calls for late visibility / verification.
            early_limit = min(2,self.max_calls//2)
            active_limit = max(early_limit,self.max_calls-2)
            active = (allow_active and self.clear_at is None and self.calls < active_limit
                      and any(self.frames.values()))
            if self.weight_guided and self.weight_focus is None and self.calls >= early_limit:
                active = False
            if active and not self.hints and now-self.started < .18:
                if self.rank_executor:
                    active = any(packet.stamp >= self.started for frames in self.frames.values()
                                 for packet in list(frames.values())[-3:])
                else:
                    active = any(self.foreground_score(source,packet)[0]
                                 for source,frames in self.frames.items()
                                 for packet in list(frames.values())[-3:])
        ready = self.clear_at is not None and (now >= self.clear_at+self.tail
                                               or self.selected_mode and any(self.frames.values()))
        if not need_more or self.token is None or not (active or ready):
            if self.token is None or not need_more and not poll:
                self._cancel_rank()
            return completed
        if self.recovery_started is None and ready:
            self.recovery_started = now
            print(f"V3 BUFFER | lượt {self.token} | đã lưu "
                  f"CAM0 {len(self.frames['cart'])}, CAM2 {len(self.frames['gate'])} ảnh", flush=True)
        if self.weight_guided and self.weight_focus is None and not self.hints and self.calls >= min(2,self.max_calls):
            self._cancel_rank()
            return completed
        verifying = self.can_verify(now)
        if not verifying and (self.calls >= self.max_calls or (self.recovery_started is not None
                                           and now-self.recovery_started >= self.max_seconds)):
            self._cancel_rank()
            return completed
        changed_only = (self.selected_mode and self.clear_at is None
                        and self.calls >= min(2,self.max_calls//2))
        if self.rank_executor:
            if self.rank_pending is None:
                snapshot = self._rank_snapshot()
                future = self.rank_executor.submit(self._rank,snapshot,changed_only,verifying)
                self.rank_pending = (self.token,snapshot,future)
                return completed
            token,snapshot,future = self.rank_pending
            if not future.done():
                return completed
            self.rank_pending = None
            candidate,selection_ms = future.result()
            if token != self.token:
                return completed
            if candidate:
                source,packet = candidate
                key = (source,packet.sequence,packet.stamp)
                focus = self.weight_focus
                if (key in self.analyzed or not self.independent(source,packet.stamp)
                        or packet.stamp < self.capture_floor
                        or focus and not focus.start <= packet.stamp <= focus.end
                        or snapshot.weight_focus is not None and focus is None):
                    return completed  # Old phase result cannot enter the model queue.
                for name in ('quality','foreground','motion_masks','thumbnails'):
                    cache = getattr(self,name)
                    cache.update({key:value for key,value in getattr(snapshot,name).items()
                                  if (key[1],key[2]) in self.frames[key[0]]})
                self.references.update(snapshot.references)
        else:
            candidate,selection_ms = self._rank(self,changed_only,verifying)
        if candidate:
            source, packet = candidate
            self.calls += 1
            self.selected[source] += 1
            self.submitted_at = time.perf_counter()
            future = (runtime.submit_recovery(source,packet,self.token)
                      if callable(getattr(type(runtime),'submit_recovery',None)) else runtime.submit_buffer(packet))
            self.pending = (self.token, source, packet, future)
            if self.selected_mode:
                print(f"V3 SELECT | #{self.token} | {source} frame={packet.sequence} | "
                      f"t={packet.stamp-self.started:+.3f}s | rank {selection_ms:.1f}ms",flush=True)
        elif verifying:
            self.verification_empty = True
        return completed

    def finish(self):
        self._cancel_rank()
        if self.pending:
            self.pending[3].cancel()
        self.pending = None
        self.token = None
        self.frames = {source: OrderedDict() for source in self.cameras}
        self.quality = {}
        self.foreground = {}
        self.motion_masks = {}
        self.last_inferred = {}
        self.thumbnails, self.references, self.strong_hints = {}, {}, {}
        self.weight_focus = None
        self.supported = {}
        self.raw_detections = {}
        self.kept_detections = {}

    def exhausted(self, now):
        if self.rank_pending is not None:
            return False
        if (self.weight_guided and self.weight_focus is None and not self.hints
                and self.clear_at is not None and self.pending is None and self.calls >= min(2,self.max_calls)):
            return True
        return (self.pending is None and self.recovery_started is not None
                and not self.can_verify(now)
                and (self.calls >= self.max_calls or now-self.recovery_started >= self.max_seconds))

    def save_debug(self, directory, reason, tracker=None, offset=None):
        """Optional, bounded failure evidence; never alters the inference frames."""
        if self.token is None or self.last_debug_token == self.token:
            return
        self.last_debug_token = self.token
        directory = Path(directory)
        try:
            directory.mkdir(parents=True, exist_ok=True)
            if len(list(directory.glob("passage_*"))) >= 20:
                print("V3 DEBUG | Đã đủ 20 lượt lỗi; dừng lưu thêm ảnh", flush=True)
                return
            destination = directory / f"passage_{time.time_ns()}_{self.token}"
            destination.mkdir()
            report = {"token":self.token, "started":self.started, "clear_at":self.clear_at,
                      "reason":reason, "labels":self.names, "product_hints":self.hints,
                      "hand_hints":self.hand_hints,
                      "weight_focus":vars(self.weight_focus) if self.weight_focus else None,
                      "frames":[]}
            for source, frame_map in self.frames.items():
                packets = list(frame_map.values())
                if not packets:
                    continue
                inferred = [packet for packet in packets
                            if (source,packet.sequence,packet.stamp) in self.analyzed]
                chosen = {}
                # Old 12-image dumps omitted the brief package appearance.
                # Keep the entire default 32-frame archive, with an explicit
                # upper bound for users configuring larger capture buffers.
                timeline = [packets[index] for index in np.linspace(0,len(packets)-1,min(32,len(packets)),dtype=int)]
                for packet in [packets[0],*inferred,packets[-1],*timeline]:
                    chosen[(packet.sequence,packet.stamp)] = packet
                    if len(chosen) >= 32:
                        break
                for packet in sorted(chosen.values(),key=lambda packet:packet.stamp):
                    name = f"{source}_{packet.sequence}.jpg"
                    if not cv2.imwrite(str(destination/name),packet.frame,[cv2.IMWRITE_JPEG_QUALITY,95]):
                        raise OSError(f"Cannot save {name}")
                    key = (source,packet.sequence,packet.stamp)
                    def encode(rows):
                        return [dict(label=self.names[cid],score=float(score),box=list(map(float,box)))
                                for box,cid,score in rows]
                    report["frames"].append(dict(source=source,sequence=packet.sequence,
                                                 stamp=packet.stamp,file=name,
                                                 inferred=key in self.analyzed,
                                                 raw_detections=encode(self.raw_detections.get(key,())),
                                                 kept_detections=encode(self.kept_detections.get(key,()))))
            if tracker is not None:
                report["factor"] = tracker.factor
                report["zero_offset"] = offset
                report["valid_since"] = tracker.valid_since if tracker.valid_since != float('-inf') else None
                now = time.monotonic()
                with tracker.lock:
                    report["weight_samples"] = [dict(stamp=row.stamp,raw=row.raw) for row in tracker.rows
                                                if self.started-1. <= row.stamp <= now]
            (destination/"event.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
            print(f"V3 DEBUG | Đã lưu ảnh lượt lỗi: {destination}", flush=True)
        except (OSError,cv2.error) as exc:
            print(f"V3 DEBUG | Không lưu được ảnh: {exc}", flush=True)
