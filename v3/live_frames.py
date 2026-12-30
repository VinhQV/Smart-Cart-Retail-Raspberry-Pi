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
        if len(frames) > 6:
            # Keep three recent exposures plus three points across the older
            # window. The full passage buffer still retains brief appearances
            # for recovery; live inference must not rescore 16 images per call.
            older = frames[:-3]
            frames = [older[index] for index in np.linspace(0,len(older)-1,3,dtype=int)] + frames[-3:]
        def quality(packet):
            key = (source,packet.sequence,packet.stamp)
            if key not in self.cache:
                self.cache[key] = quality_from_gray(thumbnail(packet.frame),self.references[source])
                while len(self.cache) > 128:
                    self.cache.popitem(last=False)
            return self.cache[key]
        scored = [(packet, quality(packet)) for packet in frames]
        best_detail = max((q[2] for _, q in scored if q[0] and q[1] >= .6), default=0.)
        def rank(item):
            packet, (moving, exposure, detail, area) = item
            # Prefer recency among images within 20% of the best detail score.
            # A genuinely blurred/occluded new view cannot displace a clear
            # earlier package merely because its timestamp is newer.
            recency = -int(max(0.,latest.stamp-packet.stamp)/.20)
            return moving,exposure >= .6,detail >= best_detail*.8,recency,detail,area,packet.stamp
        return max(scored,key=rank)[0]
