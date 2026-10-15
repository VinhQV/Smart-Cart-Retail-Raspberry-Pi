"""Wake a missed passage from fresh weight movement; never guess its SKU."""
from dataclasses import dataclass


@dataclass(frozen=True)
class WeightWakeEvent:
    stamp: float
    baseline: tuple


class WeightWake:
    def __init__(self, threshold_g=10.):
        self.threshold_g = threshold_g
        self.baseline = None
        self.last_seen = float('-inf')
        self.departure = None
        self.direction = None
        self.hits = 0
        self.epoch = None

    def observe(self, tracker, now, busy=False):
        epoch = tracker.valid_since
        if busy or self.epoch != epoch:
            self.baseline = self.departure = self.direction = None
            self.hits = 0
            self.last_seen = now if busy else float('-inf')
            self.epoch = epoch
        if busy:
            return None
        if self.baseline is None:
            plateau = tracker.current(now)
            if plateau is not None:
                self.baseline = (plateau.raw,plateau.stamp,epoch)
                self.last_seen = plateau.stamp
            return None
        raw, stamp, epoch = self.baseline
        rows = tracker.samples_since(self.last_seen,now)
        for row in rows:
            if now-row.stamp > .2:
                continue
            if row.stamp-self.last_seen > .25:
                self.baseline = None
                self.hits = 0
                return None  # never bridge an acquisition gap
            self.last_seen = row.stamp
            delta = (row.raw-raw)/tracker.factor
            if abs(delta) < self.threshold_g:
                self.departure = self.direction = None
                self.hits = 0
                continue
            direction = 1 if delta > 0 else -1
            if direction != self.direction:
                self.departure, self.direction, self.hits = row.stamp, direction, 1
            else:
                self.hits += 1
            if self.hits >= 2 and 0 < self.departure-stamp <= 1.25:
                event = WeightWakeEvent(self.departure, self.baseline)
                self.baseline = None
                self.hits = 0
                return event
        # Refresh only while still on the same plateau, never after a departure.
        if self.departure is None:
            plateau = tracker.current(now)
            if plateau is not None and abs(plateau.raw-raw)/abs(tracker.factor) < self.threshold_g:
                self.baseline = (plateau.raw,plateau.stamp,epoch)
        return None
