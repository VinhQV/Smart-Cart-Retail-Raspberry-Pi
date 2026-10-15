"""Weight timing chooses passage frames; only stable final delta decides action."""
from dataclasses import dataclass
from fusion_weight import WeightResult


@dataclass(frozen=True)
class CaptureWindow:
    direction: str
    anchor: float
    start: float
    end: float


class WeightPhase:
    def __init__(self):
        self.token = None

    def begin(self, token, started, before_raw, epoch, capture_floor=None):
        if token == self.token:
            return
        self.token,self.started,self.before,self.epoch = token,started,before_raw,epoch
        self.floor = started if capture_floor is None else capture_floor
        self.last_seen = started-1e-6
        self.previous = self.pending = None
        self.marks = []
        self.direction = None
        self.level = None

    def observe(self, tracker, now):
        if self.token is None or self.before is None or tracker.valid_since != self.epoch:
            return
        for row in tracker.samples_since(self.last_seen,now):
            if row.stamp <= self.last_seen:
                continue
            gap = row.stamp-self.last_seen
            self.last_seen = row.stamp
            if gap > .25:
                self.pending = self.previous = None
            delta = (row.raw-self.before)/tracker.factor
            direction = 'add' if delta >= tracker.min_change_g else 'remove' if delta <= -tracker.min_change_g else None
            if direction is None:
                self.pending = None
                self.previous = (row.stamp,delta,None)
                continue
            if self.pending is not None:
                stamp,level,sign = self.pending
                if (sign == direction and row.stamp-stamp <= .25
                        and abs(delta-level) <= tracker.stable_spread_g*2):
                    self.direction,self.level = direction,(delta+level)/2
                    self.marks.append((direction,stamp,self.level))
                    self.marks = self.marks[-12:]
                    self.pending = None
                    self.previous = (row.stamp,delta,direction)
                    continue
            if (self.level is None or self.direction != direction
                    or abs(delta-self.level) >= tracker.min_change_g):
                self.pending = (row.stamp,delta,direction)
            self.previous = (row.stamp,delta,direction)

    def window(self, tracker, now, clear_at=None):
        if not self.marks or tracker.valid_since != self.epoch:
            return None
        plateau = tracker.current(now,since=self.started)
        delta = (plateau.raw-self.before)/tracker.factor if plateau else self.level
        if delta is None or abs(delta) < tracker.min_change_g:
            return None
        direction = 'add' if delta > 0 else 'remove'
        matching = [mark for mark in self.marks if mark[0] == direction]
        if not matching:
            return None
        _,anchor,_ = min(matching,key=lambda mark:(abs(mark[2]-delta),-mark[1]))
        if direction == 'add':
            return CaptureWindow(direction,anchor,max(self.floor,anchor-1.),anchor+.20)
        # A short optical CLEAR can precede the physical lift. Never create
        # start > end or cut exit images off at an obsolete CLEAR timestamp.
        end = clear_at+.10 if clear_at is not None and clear_at >= anchor else max(now,anchor+.10)
        return CaptureWindow(direction,anchor,max(self.floor,anchor-.12),end)

    def settled_after_clear(self, tracker, clear_at, now):
        if (self.before is None or clear_at is None or tracker.valid_since != self.epoch):
            return None
        plateau = tracker.current(now,since=self.started)
        after = tracker.samples_since(clear_at,now)
        if (plateau is None or len(after) < 2 or now-after[-1].stamp > .2
                or after[-1].stamp-after[-2].stamp > .25
                or any(abs(row.raw-plateau.raw)/abs(tracker.factor) > tracker.stable_spread_g
                       for row in after[-2:])):
            return None
        delta = (plateau.raw-self.before)/tracker.factor
        direction = 'add' if delta >= tracker.min_change_g else 'remove' if delta <= -tracker.min_change_g else 'unchanged'
        return WeightResult(direction,delta,self.before,plateau.raw,plateau.spread_g)
