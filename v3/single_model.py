"""One LiteRT owner for transaction requests and ToF-triggered latest-frame AI."""
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
import queue
import threading
import time

import numpy as np
from live_frames import LiveFramePicker
from roi_retry import retry_rows


def gate_rows(rows, names, confidence=.4):
    result = []
    for (x, y, width, height), class_id, score in rows:
        if score >= confidence:
            result.append((names[class_id], float(score),
                           np.array((x, y, x + width, y + height), dtype=np.float32)))
    return result


@dataclass(frozen=True)
class LiveResult:
    source: str
    packet: object
    rows: tuple
    completed_at: float
    inference_seconds: float
    token: object = None


class CartAdapter:
    def __init__(self, owner):
        self.owner = owner

    def detect(self, image):
        # Fusion requests use exact frozen BEFORE/AFTER frames, never substitute
        # a newer image and silently invalidate its timestamp/evidence.
        return [row for row in self.owner.detect(image) if row[2] >= .5]


class GateAdapter:
    def __init__(self, owner):
        self.owner = owner
        self.names = owner.names
        self.size = owner.size
        self.input_info = owner.input_info

    def detect(self, image, imgsz, conf):
        if imgsz != self.size:
            raise ValueError("Shared model input size mismatch")
        return gate_rows(self.owner.detect(image), self.names, conf)


class SingleModelOwner:
    def __init__(self, factory, names, tail_seconds=.45, max_frame_age=.25,
                 cache_size=24, log_interval=1., selected_only=False, warmup_calls=1,
                 appearance_live=False,crop_retries=0,result_confidence=.8):
        self.factory, self.names = factory, list(names)
        self.selected_only, self.warmup_calls = selected_only, warmup_calls
        self.tail_seconds, self.max_frame_age = tail_seconds, max_frame_age
        self.cache_size, self.log_interval = cache_size, log_interval
        self.lock = threading.Lock()
        self.halt = threading.Event()
        self.requests = queue.Queue(maxsize=4)
        self.buffer_requests = queue.Queue(maxsize=2)
        self.results = queue.Queue(maxsize=8)
        self.cache = OrderedDict()
        self.binding = None
        self.last_sequence = {}
        self.last_restart = {}
        self.live_picker = LiveFramePicker() if appearance_live else None
        self.last_present = False
        self.last_live_stamp = {}
        self.last_pick_ms = {}
        self.live_turn = None
        self.picker_reset = None
        self.crop_retries,self.result_confidence = crop_retries,result_confidence
        self.crop_used = 0
        self.crop_references = {}
        self.retry_cache = OrderedDict()
        self.active_until = 0.
        # Realtime is armed by an accepted ENTER, not merely the electrical
        # ToF level (which can remain present during GM65 or a backend POST).
        self.live_enabled = not appearance_live
        self.live_inflight = False
        self.next_camera = 0
        self.last_log = {}
        self.error = None
        self.ready = Future()
        self.thread = threading.Thread(target=self._run, name="v3-single-model", daemon=True)
        self.thread.start()
        try:
            self.ready.result(timeout=120)
        except BaseException:
            self.halt.set()
            raise

    def bind(self, cart, gate, tof):
        with self.lock:
            self.binding = (cart, gate, tof)

    def extend_live(self, until):
        with self.lock:
            self.live_enabled = True
            self.active_until = max(self.active_until, until)

    def begin_live(self, stamp, token):
        with self.lock:
            self.live_enabled = True
            if token != self.live_turn:
                self.live_turn = token
                references = {}
                if self.live_picker and self.binding:
                    for source,camera in zip(('cart','gate'),self.binding[:2]):
                        if hasattr(camera,'window'):
                            before = camera.window(stamp-.8,stamp-.22)
                            if before:
                                references[source] = before[0]
                # Freeze BEFORE at ENTER, not after an old invoke completes and
                # the capture ring has already overwritten the empty basket.
                self.picker_reset = (stamp,references)
                self.crop_references = references
                self.crop_used = 0
                self.retry_cache.clear()
            self.active_until = max(self.active_until,time.monotonic()+self.tail_seconds)

    def stop_live(self):
        with self.lock:
            self.live_enabled = False
            self.active_until = 0.

    def live_complete(self):
        with self.lock:
            return (not self.live_inflight and time.monotonic() >= self.active_until
                    and self.results.empty())

    def detect(self, image):
        future = Future()
        with self.lock:
            if self.error:
                raise RuntimeError(self.error)
            if self.halt.is_set():
                raise RuntimeError("V3 inference owner is stopped")
            cached = self.cache.get(id(image))
            if cached is not None and cached[0] is image:
                return cached[1]
            try:
                self.requests.put_nowait((image, future))
            except queue.Full as exc:
                raise RuntimeError("V3 inference request queue is full") from exc
        return future.result()

    def submit_buffer(self, packet, source=None, token=None):
        future = Future()
        with self.lock:
            if self.error or self.halt.is_set():
                raise RuntimeError(self.error or "V3 inference owner is stopped")
            self.buffer_requests.put_nowait((packet.frame, future,source,token))
        return future

    def _infer(self, detector, image, source=None, token=None):
        with self.lock:
            cached = self.cache.get(id(image))
        if cached is not None and cached[0] is image:
            rows = cached[1]
        else:
            rows = tuple((tuple(box), int(class_id), float(score))
                         for box, class_id, score in detector.detect(image))
            with self.lock:
                self.cache[id(image)] = (image, rows)
                self.cache.move_to_end(id(image))
                while len(self.cache) > self.cache_size:
                    self.cache.popitem(last=False)
        with self.lock:
            key = (id(image),source,token)
            recovered = self.retry_cache.get(key)
            if recovered is not None and recovered[0] is image:
                return recovered[1]
            reference = self.crop_references.get(source) if token == self.live_turn else None
            allowed = source is not None and reference is not None and self.crop_used < self.crop_retries
        if allowed:
            started = time.perf_counter()
            enhanced,attempted,bounds = retry_rows(detector,image,reference.frame,rows,self.names,
                                                  confidence=self.result_confidence)
            if attempted:
                with self.lock:
                    if token == self.live_turn:
                        self.crop_used += 1
                        self.retry_cache[key] = (image,enhanced)
                        while len(self.retry_cache)>self.cache_size:
                            self.retry_cache.popitem(last=False)
                products = ', '.join(f'{self.names[cid]} {score:.2f}' for _,cid,score in enhanced
                                     if self.names[cid]!='tay' and score>=self.result_confidence) or 'chưa đủ tin cậy'
                print(f'V3 ROI | #{token} | {source} | same image | roi={bounds} | '
                      f'{(time.perf_counter()-started)*1000:.0f}ms | {products}',flush=True)
                rows = enhanced
        return rows

    def _latest_candidate(self):
        if self.selected_only:
            return None  # Offline policy submits ranked frames, never unselected live images.
        with self.lock:
            binding = self.binding
        if binding is None:
            return None
        cart, gate, tof = binding
        _, error = tof.snapshot()
        now = time.monotonic()
        # Read gate state without consuming ToF edges owned by BurstCollector.
        with tof.lock:
            present = tof.gate.present
        with self.lock:
            reset = self.picker_reset
            self.picker_reset = None
            token = self.live_turn
        if self.live_picker and (reset is not None or present and not self.last_present and self.live_turn is None):
            self.live_picker.reset(*reset) if reset is not None else self.live_picker.reset(now)
            self.last_live_stamp.clear()
        self.last_present = present
        if error:
            with self.lock:
                self.active_until = 0.
            return None
        with self.lock:
            if not self.live_enabled:
                return None
            if present:
                self.active_until = max(self.active_until, now + self.tail_seconds)
            if now >= self.active_until:
                return None
        cameras = (("cart", cart), ("gate", gate))
        for offset in range(2):
            index = (self.next_camera + offset) % 2
            source, camera = cameras[index]
            packet, _, error = camera.snapshot()
            restart = camera.restarts()
            if self.last_restart.get(source, restart) != restart:
                self.last_sequence.pop(source, None)
                self.last_live_stamp.pop(source,None)
                if self.live_picker:
                    self.live_picker.references.pop(source,None)
                    self.live_picker.reference_packets.pop(source,None)
                    with self.lock:
                        self.crop_references.pop(source,None)
            self.last_restart[source] = restart
            if (error or packet is None or not 0 <= now - packet.stamp <= self.max_frame_age
                    or self.last_sequence.get(source) == (packet.sequence, packet.stamp)):
                continue
            if self.live_picker:
                pick_start = time.perf_counter()
                packet = self.live_picker.choose(source,camera,packet,self.last_live_stamp.get(source))
                self.last_pick_ms[source] = (time.perf_counter()-pick_start)*1000
                if packet is None:
                    continue
                self.last_live_stamp[source] = packet.stamp
            with self.lock:
                # Picking happens outside the lock. ENTER/stop may have
                # arrived while quality was being computed.
                if token != self.live_turn or not self.live_enabled:
                    return None
                self.last_sequence[source] = (packet.sequence, packet.stamp)
                self.next_camera = 1 - index
                self.live_inflight = True
            return source, packet, token
        return None

    def _run(self):
        pending = None
        try:
            # Allocation, warmup and EVERY invoke are on this one owner thread.
            detector = self.factory()
            self.size, self.input_info = detector.input_size, detector.input_info
            start = time.monotonic()
            warmup = np.zeros((480, 640, 3), dtype=np.uint8)
            for _ in range(self.warmup_calls):
                detector.detect(warmup)
            print(f"V3 | Một model, một interpreter | warmup {time.monotonic()-start:.3f}s | "
                  f"input {self.size} | policy={'selected' if self.selected_only else 'live'} | "
                  "AI chỉ chạy theo ToF/giao dịch", flush=True)
            self.ready.set_result(True)
            while not self.halt.is_set():
                try:
                    pending = self.requests.get_nowait()
                except queue.Empty:
                    pending = None
                if pending is not None:
                    image, future = pending
                    future.set_result(self._infer(detector, image))
                    pending = None
                    continue
                try:
                    pending = self.buffer_requests.get_nowait()
                except queue.Empty:
                    pending = None
                if pending is not None:
                    image, future,source,token = pending
                    if future.set_running_or_notify_cancel():
                        future.set_result(self._infer(detector, image,source,token))
                    pending = None
                    continue
                candidate = self._latest_candidate()
                if candidate is None:
                    self.halt.wait(.005)
                    continue
                source, packet, token = candidate
                start = time.monotonic()
                rows = self._infer(detector, packet.frame)
                completed = time.monotonic()
                result = LiveResult(source, packet, rows, completed, completed - start, token)
                with self.lock:
                    current = token == self.live_turn
                    if current:
                        try:
                            self.results.put_nowait(result)
                        except queue.Full:
                            try:
                                self.results.get_nowait()
                            except queue.Empty:
                                pass  # The transaction loop drained it concurrently.
                            self.results.put_nowait(result)
                    self.live_inflight = False
                if not current:
                    continue
                if completed - self.last_log.get(source, float('-inf')) >= self.log_interval:
                    self.last_log[source] = completed
                    products = ", ".join(f"{self.names[class_id]} {score:.2f}"
                                         for _, class_id, score in rows if score >= .5) or "chưa thấy nhãn"
                    print(f"V3 LIVE | {'CAM0' if source == 'cart' else 'CAM2'} | {products} | "
                          f"AI {result.inference_seconds*1000:.0f}ms | "
                          f"capture->result {(completed-packet.stamp)*1000:.0f}ms"
                          + (f" | ring frame={packet.sequence} | turn={token} | pick {self.last_pick_ms.get(source,0):.1f}ms"
                             if self.live_picker else ''),flush=True)
        except Exception as exc:
            self.error = f"V3 inference failed: {exc}"
            if not self.ready.done():
                self.ready.set_exception(exc)
            if pending is not None and not pending[1].done():
                pending[1].set_exception(RuntimeError(self.error))
        finally:
            self.halt.set()
            for requests in (self.requests, self.buffer_requests):
                while True:
                    try:
                        request = requests.get_nowait()
                        future = request[1]
                    except queue.Empty:
                        break
                    if not future.done():
                        future.set_exception(RuntimeError(self.error or "V3 inference stopped"))

    def drain(self):
        if self.error:
            raise RuntimeError(self.error)
        rows = []
        while True:
            try:
                result = self.results.get_nowait()
                with self.lock:
                    if result.token == self.live_turn:
                        rows.append(result)
            except queue.Empty:
                return rows

    def close(self):
        self.halt.set()
        self.thread.join(timeout=10)
        if self.thread.is_alive():
            raise RuntimeError("V3 model owner did not stop")
        with self.lock:
            self.binding = None
            self.cache.clear()
            self.retry_cache.clear()
            self.crop_references.clear()


class V3Runtime:
    def __init__(self, tail_seconds=.45):
        self.tail_seconds = tail_seconds
        self.owner = None

    def start(self, args):
        from cart_detector import ProductDetector
        from model_labels import load_model_labels
        names = load_model_labels(args.cart_model, online=bool(getattr(args, "backend_url", None)))
        print(f"V3 MODEL | {args.cart_model} | dùng chung CAM0 và CAM2 | "
              f"{len(names)-1} sản phẩm + tay (ID {names.index('tay')}) | nhãn từ metadata", flush=True)
        print(f"V3 LABELS | {dict(enumerate(names))}", flush=True)
        self.owner = SingleModelOwner(
            lambda: ProductDetector(str(args.cart_model), args.threads, .4, .5,
                                    class_names=names),
            names, tail_seconds=self.tail_seconds,
            selected_only=getattr(args, 'ai_policy', 'live') == 'selected',
            warmup_calls=getattr(args, 'warmup_calls', 1),
            appearance_live=getattr(args, 'ai_policy', 'live') == 'realtime',
            crop_retries=getattr(args,'roi_retries',0) if getattr(args,'ai_policy','live')=='realtime' else 0,
            result_confidence=getattr(args,'result_confidence',.8))
        return CartAdapter(self.owner), GateAdapter(self.owner)

    def bind(self, cart, gate, tof):
        self.owner.bind(cart, gate, tof)

    def extend_live(self, until):
        self.owner.extend_live(until)

    def begin_live(self, stamp, token):
        self.owner.begin_live(stamp,token)

    def stop_live(self):
        self.owner.stop_live()

    def live_complete(self):
        return self.owner.live_complete()

    def submit_buffer(self, packet):
        return self.owner.submit_buffer(packet)

    def submit_recovery(self, source, packet, token):
        return self.owner.submit_buffer(packet,source,token)

    def drain(self):
        return [(row.source, row.packet,
                 list(row.rows) if row.source == "cart" else gate_rows(row.rows, self.owner.names))
                for row in self.owner.drain()]

    def close(self):
        if self.owner is not None:
            self.owner.close()
