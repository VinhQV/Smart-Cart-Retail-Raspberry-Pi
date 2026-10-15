"""Pick an original passage frame at each invoke boundary, without waiting for CLEAR."""
from collections import OrderedDict

import numpy as np

from frame_quality import thumbnail, quality_from_gray, EVIDENCE_GAP


class LiveFramePicker:
    def __init__(self):
        self.reset(0.)

    def reset(self, stamp, references=None):
        self.started = stamp-.10
        self.references = {}
        self.reference_packets = dict(references or {})
        self.cache = OrderedDict()

    def choose(self, source, camera, latest, previous=None):
        if not hasattr(camera,'window'):
            return latest
        if source not in self.references:
            before = ([self.reference_packets[source]] if source in self.reference_packets
                      else camera.window(self.started-.70,self.started-.12))
            if not before:
                return latest  # No invented foreground reference.
            self.references[source] = thumbnail(before[0].frame)
        start = max(self.started,previous+EVIDENCE_GAP if previous is not None else self.started)
        frames = [packet for packet in camera.window(start,latest.stamp)
                  if latest.stamp-packet.stamp <= .80]
        if not frames:
            return None  # Do not invoke again on adjacent duplicate evidence.
        # Bounded CPU work even with a large configured ring. Capture and HX711
        # run independently; the interpreter owner scores between invocations.
        if len(frames) > 16:
            frames = [frames[index] for index in np.linspace(0,len(frames)-1,16,dtype=int)]
        def rank(packet):
            key = (source,packet.sequence,packet.stamp)
            if key not in self.cache:
                self.cache[key] = quality_from_gray(thumbnail(packet.frame),self.references[source])
                while len(self.cache) > 128:
                    self.cache.popitem(last=False)
            moving,exposure,detail,area = self.cache[key]
            return moving,exposure >= .6,detail,area,packet.stamp
        return max(frames,key=rank)
