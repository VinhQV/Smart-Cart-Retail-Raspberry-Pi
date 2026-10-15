"""Bounded CAM2 passage capture; no model, GPIO or cart mutations here."""

from dataclasses import dataclass
import threading


def temporal_packets(packets, count, covered=()):
    """Chon theo THOI GIAN, uu tien khoang chua co AI, khong chi theo FPS."""
    if count <= 0 or not packets:
        return []
    unique = {packet.sequence: packet for packet in packets}
    remaining = sorted(unique.values(), key=lambda packet: packet.stamp)
    if len(remaining) <= count:
        return remaining
    selected = []
    stamps = list(covered)
    if not stamps:
        # Bat dau o giua, sau do phu ca dau/cuoi va cac khoang trong.
        middle = (remaining[0].stamp + remaining[-1].stamp) / 2
        first = min(remaining, key=lambda packet: abs(packet.stamp - middle))
        selected.append(first)
        stamps.append(first.stamp)
        remaining.remove(first)
    while remaining and len(selected) < count:
        packet = max(remaining, key=lambda item: min(abs(item.stamp - stamp)
                                                    for stamp in stamps))
        selected.append(packet)
        stamps.append(packet.stamp)
        remaining.remove(packet)
    return sorted(selected, key=lambda packet: packet.stamp)


class PassageFrames:
    """Giu anh dau/giua/cuoi; khi day thi giam mat do anh cu de nhuong anh moi."""

    def __init__(self, max_frames=96, max_bytes=96 * 1024 * 1024):
        if max_frames < 4 or max_bytes <= 0:
            raise ValueError("Invalid CAM2 buffer limits")
        self.max_frames = max_frames
        self.max_bytes = max_bytes
        self.packets = []
        self.bytes_used = 0
        self.last_sequence = -1
        self.dropped = 0

    def append(self, packet):
        if packet.sequence <= self.last_sequence:
            return
        self.last_sequence = packet.sequence
        size = int(getattr(packet.frame, "nbytes", 0))
        if size > self.max_bytes:
            self.dropped += 1
            return
        self.packets.append(packet)
        self.bytes_used += size
        while (len(self.packets) > self.max_frames or
               self.bytes_used > self.max_bytes):
            if len(self.packets) <= 2:
                self.packets.pop(0)
                self.dropped += 1
            else:
                # Giu dau va cuoi; compact o buffer thu anh, khong chay AI.
                old = self.packets
                indices = list(range(0, len(old), 2))
                if indices[-1] != len(old) - 1:
                    indices.append(len(old) - 1)
                self.packets = [old[index] for index in indices]
                self.dropped += len(old) - len(self.packets)
            self.bytes_used = sum(int(getattr(item.frame, "nbytes", 0))
                                  for item in self.packets)


@dataclass(frozen=True)
class GatePassage:
    enter_at: float
    raw_enter_at: float
    clear_at: float
    raw_clear_at: float
    end_at: float
    packets: tuple
    dropped: int


class GatePassageCapture:
    """Thu rieng moi luot ENTER/CLEAR, ke ca khi thread AI dang ban.

    Chi giu clip da xong GAN NHAT va clip dang thu. Clip cu khong con san
    sang thi main phai dung chung cu cu/GM65, khong muon anh giao dich moi.
    """

    def __init__(self, before=.4, tail=.45, max_frames=96,
                 max_bytes=96 * 1024 * 1024, tail_max=None):
        if before < 0 or tail < 0 or (tail_max is not None and tail_max < tail):
            raise ValueError("Invalid CAM2 capture timing")
        self.before = before
        self.tail = tail
        self.tail_max = tail if tail_max is None else tail_max
        self.max_frames = max_frames
        self.max_bytes = max_bytes
        self.lock = threading.Lock()
        self.active = None
        self.completed = None
        self.floor = float("-inf")

    def reset(self, now):
        with self.lock:
            self.active = None
            self.completed = None
            self.floor = now

    def _collect(self, camera, end):
        active = self.active
        first = active["cursor"]
        for packet in camera.window(first, end):
            active["frames"].append(packet)
        active["cursor"] = max(first, end)

    def _finish(self, end):
        active = self.active
        self.completed = GatePassage(
            active["enter"], active["raw_enter"], active["clear"],
            active["raw_clear"], end, tuple(active["frames"].packets),
            active["frames"].dropped)
        self.active = None

    def edge(self, edge, stamp, camera, raw_enter=None, raw_clear=None):
        with self.lock:
            if stamp < self.floor:
                return
            if edge == "enter":
                anchor = raw_enter if raw_enter is not None else stamp
                if self.active is not None:
                    old = self.active
                    if old["clear"] is not None:
                        # Khong de duoi clip cu chua anh cua luot ENTER moi.
                        end = min(old["end"], anchor)
                        self._collect(camera, end)
                        old["frames"].packets = [p for p in old["frames"].packets
                                                 if p.stamp < end]
                        self._finish(end)
                    self.active = None
                start = max(self.floor, anchor - self.before)
                self.active = {"enter": stamp, "raw_enter": anchor,
                               "clear": None, "raw_clear": None, "end": None,
                               "min_end": None,
                               "cursor": start,
                               "frames": PassageFrames(self.max_frames, self.max_bytes)}
                self._collect(camera, stamp)
            elif edge == "clear" and self.active is not None:
                self.active["clear"] = stamp
                self.active["raw_clear"] = raw_clear if raw_clear is not None else stamp
                self.active["min_end"] = stamp + self.tail
                self.active["end"] = stamp + self.tail_max
                self._collect(camera, stamp)
                # Anh pre-roll cua luot sau khong duoc quay ve truoc CLEAR nay.
                self.floor = stamp

    def advance(self, camera, now, tail_complete=True):
        with self.lock:
            if self.active is None:
                return
            end = self.active["end"]
            self._collect(camera, min(now, end) if end is not None else now)
            if (end is not None and now >= self.active["min_end"] and
                    (tail_complete or now >= end)):
                self._finish(min(now, end))

    def pending_clear(self):
        with self.lock:
            return self.active["clear"] if self.active is not None else None

    def clip(self, clear_at):
        with self.lock:
            if self.completed is not None and self.completed.clear_at == clear_at:
                return self.completed
            return None


class GateRecoveryBudget:
    """Ngan AI bo sung vo han; tong ngan sach tinh tren mot event, khong moi CLEAR."""

    def __init__(self, max_calls=6, max_seconds=2.5):
        self.max_calls = max_calls
        self.max_seconds = max_seconds
        self.reset()

    def reset(self):
        self.event_id = None
        self.checked = set()
        self.calls = 0
        self.seconds = 0.

    def begin(self, event_id):
        if self.event_id != event_id:
            self.reset()
            self.event_id = event_id

    def remaining(self, event_id, clear_at):
        self.begin(event_id)
        if clear_at in self.checked or self.seconds >= self.max_seconds:
            return 0
        return max(0, self.max_calls - self.calls)

    def finish(self, clear_at, calls, seconds):
        self.checked.add(clear_at)
        self.calls += calls
        self.seconds += seconds
