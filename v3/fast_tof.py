"""Nonblocking V3 ToF capture: fresh per-sensor ENTER, full fresh CLEAR."""
import time

from fusion_hardware import ToFWorker, RangeGate


class QualifiedGate(RangeGate):
    def __init__(self,max_mm,clear,owner):
        super().__init__(max_mm,1,clear)
        self.owner = owner

    def update(self,distance,stamp=None):
        edge = super().update(distance,stamp)
        if edge == 'enter' and self.owner.qualified_anchor is not None:
            self.last_enter_raw_at = self.owner.qualified_anchor
        return edge


class FastToFWorker(ToFWorker):
    def __init__(self, max_mm=500, clear=5, poll=.01, xshut_gpios=None,
                 mode="continuous", budget_us=20000, hits=2):
        self.mode, self.budget_us = mode, budget_us
        self.max_mm = max_mm
        if hits < 1:
            raise ValueError('ToF hits must be at least 1')
        self.required_hits = hits
        self.sensor_hits = [0]*len(xshut_gpios or (0,))
        self.first_hits = [None]*len(self.sensor_hits)
        self.qualified_anchor = None
        self.rejected_hits = [0]*len(self.sensor_hits)
        self.latest_ranges = [8191] * len(xshut_gpios or (0,))
        self.fresh_ranges = set()
        self.last_ready = []
        super().__init__(max_mm, hits, clear, poll, xshut_gpios=xshut_gpios,
                         use_absolute_gate=True)
        print(f"V3 ToF CAPTURE | {mode} | ENTER={hits} fresh hits/sensor; first-hit buffer anchor | "
              f"budget={budget_us}us | poll={poll:.3f}s | CLEAR={clear} fresh batches", flush=True)

    def _create_range_gate(self,max_mm,hits,clear):
        return QualifiedGate(max_mm,clear,self) if self.mode == 'continuous' else RangeGate(max_mm,hits,clear)

    def _configure_sensors(self):
        if self.mode not in ("continuous", "single"):
            raise ValueError("Invalid ToF mode")
        if self.mode == "continuous":
            for sensor in self.sensors:
                sensor.measurement_timing_budget = self.budget_us
                sensor.start_continuous()
            self.last_ready = [time.monotonic()] * len(self.sensors)

    def _read_ranges(self):
        if self.mode == "single":
            return super()._read_ranges()
        qualified = []
        now = time.monotonic()
        for index, sensor in enumerate(self.sensors):
            if sensor.data_ready:
                value = sensor.range  # data_ready checked: no wait for next ranging cycle
                self.latest_ranges[index] = value
                self.fresh_ranges.add(index)
                if now-self.last_ready[index] > max(.1,3*self.budget_us/1e6) and self.sensor_hits[index]:
                    self.sensor_hits[index] = 0
                    self.first_hits[index] = None
                self.last_ready[index] = now
                if 0 < value < self.max_mm:
                    if self.sensor_hits[index] == 0:
                        self.first_hits[index] = now
                    self.sensor_hits[index] = min(self.required_hits,self.sensor_hits[index]+1)
                    if self.sensor_hits[index] >= self.required_hits:
                        qualified.append(self.first_hits[index])
                else:
                    if 0 < self.sensor_hits[index] < self.required_hits:
                        self.rejected_hits[index] += 1
                    self.sensor_hits[index] = 0
                    self.first_hits[index] = None
            elif now-self.last_ready[index] > .5:
                raise RuntimeError(f"ToF{index+1} has no fresh range for 500ms")
        complete = len(self.fresh_ranges) == len(self.sensors)
        if complete:
            self.fresh_ranges.clear()
        if qualified:
            self.qualified_anchor = min(qualified)
        # Qualified ENTER never waits for the other sensors. CLEAR/counting
        # always consumes a complete fresh batch, never repeated cached values.
        if complete or (qualified and not self.gate.present):
            if not self.gate.present:
                return tuple(value if self.sensor_hits[index] >= self.required_hits else 8191
                             for index,value in enumerate(self.latest_ranges))
            return tuple(self.latest_ranges)
        return None

    def diagnostics(self):
        return f"ENTER hits={self.required_hits} | isolated hits rejected={tuple(self.rejected_hits)}"
