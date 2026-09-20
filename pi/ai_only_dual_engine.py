"""AI-only dual-view flow tracking and persistent item ledger.

This engine intentionally prefers false rejects over false cart mutations.
It does not claim that vision-only is equivalent to a physical scale.
"""
from collections import Counter
from dataclasses import dataclass
import math
import time
import uuid


def center(box):
    return box[0]+box[2]/2, box[1]+box[3]/2


def depth(point, edge):
    x,y = point
    return {'top':y, 'bottom':1-y, 'left':x, 'right':1-x}[edge]


def zone(value, outside=.25, inside=.65):
    return 'OUT' if value < outside else 'GATE' if value < inside else 'CART'


def contains_path(zones, wanted):
    pos = 0
    for value in zones:
        if value == wanted[pos]:
            pos += 1
            if pos == len(wanted):
                return True
    return False


@dataclass
class FlowPolicy:
    confidence: float = .86
    match_distance: float = .22
    min_travel: float = .28
    min_samples: int = 6
    final_frames: int = 3
    track_timeout: float = .8
    consensus_seconds: float = 2.5
    single_view_wait: float = 1.5
    single_view_confidence: float = .92
    single_view_min_travel: float = .35
    cooldown_seconds: float = 2.0
    outside: float = .25
    inside: float = .65


class ViewTracker:
    def __init__(self, name, entry_edge, policy=None):
        self.name, self.edge = name, entry_edge
        self.p = policy or FlowPolicy()
        self.tracks, self.serial = {}, 0

    def clear(self):
        self.tracks.clear()

    def update(self, detections, now):
        """detections: [(normalized xywh, class label, confidence)]."""
        clean = []
        for box,label,score in detections:
            if (len(box) != 4 or not label or not math.isfinite(score)
                    or score < 0 or score > 1 or any(not math.isfinite(v) for v in box)):
                continue
            point = center(box)
            if not (0 <= point[0] <= 1 and 0 <= point[1] <= 1):
                continue
            clean.append((box,str(label),float(score),point))

        unmatched = set(self.tracks)
        assignments = []
        # Greedy nearest-neighbour within the same class. Accuracy policy later
        # requires a long ordered path; a short ID switch cannot commit a cart.
        candidates = []
        for index,(_,label,_,point) in enumerate(clean):
            for track_id,track in self.tracks.items():
                if track['label'] == label:
                    distance = math.dist(point,track['point'])
                    if distance <= self.p.match_distance:
                        candidates.append((distance,index,track_id))
        used_detections = set()
        for _,index,track_id in sorted(candidates):
            if index not in used_detections and track_id in unmatched:
                assignments.append((track_id,index))
                used_detections.add(index)
                unmatched.remove(track_id)
        for index in range(len(clean)):
            if index not in used_detections:
                self.serial += 1
                track_id = f'{self.name}-{self.serial}'
                assignments.append((track_id,index))

        proposals = []
        for track_id,index in assignments:
            box,label,score,point = clean[index]
            current_zone = zone(depth(point,self.edge),self.p.outside,self.p.inside)
            track = self.tracks.get(track_id)
            if track is None:
                track = dict(id=track_id,label=label,point=point,last=now,
                    start=point,samples=0,scores=[],zones=[],zone_frames=0,emitted=False)
                self.tracks[track_id] = track
            track['point'],track['last'] = point,now
            track['samples'] += 1
            track['scores'].append(score)
            track['scores'] = track['scores'][-30:]
            if not track['zones'] or track['zones'][-1] != current_zone:
                track['zones'].append(current_zone)
                track['zone_frames'] = 1
            else:
                track['zone_frames'] += 1
            action = None
            if contains_path(track['zones'],('OUT','GATE','CART')):
                action = 'add'
            elif contains_path(track['zones'],('CART','GATE','OUT')):
                action = 'remove'
            travel = math.dist(track['start'],point)
            confidence = sum(track['scores'])/len(track['scores'])
            if (action and not track['emitted'] and track['samples'] >= self.p.min_samples
                    and track['zone_frames'] >= self.p.final_frames
                    and travel >= self.p.min_travel and confidence >= self.p.confidence):
                track['emitted'] = True
                proposals.append(dict(view=self.name,track_id=track_id,label=label,
                    action=action,confidence=confidence,stamp=now,zones=list(track['zones']),
                    start=track['start'],end=point,travel=travel))

        for track_id in list(self.tracks):
            if now-self.tracks[track_id]['last'] > self.p.track_timeout:
                del self.tracks[track_id]
        return proposals


class DualLedger:
    def __init__(self, catalog, journal, policy=None, emit=print, evidence=None):
        self.catalog, self.journal = catalog,journal
        self.p, self.emit = policy or FlowPolicy(),emit
        self.evidence = evidence or (lambda *args:'')
        saved = journal.load()
        if saved and saved.get('version') != 5:
            raise ValueError('Can state-file rieng cho AI-only dual v5')
        if saved and saved.get('catalog') != catalog and saved.get('items'):
            raise ValueError('Danh muc doi khi gio con hang')
        self.state = saved or dict(version=5,session_id=str(uuid.uuid4()),items=[],catalog=catalog)
        self.state['catalog'] = catalog
        self.pending = {'USB':[],'CSI':[]}
        self.cooldown = {}
        self.blocked_until = 0.

    def _save(self,event=None):
        self.journal.save(self.state,[event] if event else [])

    def fault(self,reason,now):
        self.pending = {'USB':[],'CSI':[]}
        self.blocked_until = max(self.blocked_until,now+1)
        self.emit('TAM DUNG | '+reason+' | Gio khong doi')

    def ingest(self,proposals,now):
        if now < self.blocked_until:
            return
        by_view=Counter(p['view'] for p in proposals)
        if any(count>1 for count in by_view.values()):
            self.fault('Nhieu duong di san pham cung luc tren mot camera',now)
            return
        for proposal in proposals:
            self.pending[proposal['view']].append(proposal)
        for view in self.pending:
            self.pending[view] = [p for p in self.pending[view]
                                  if now-p['stamp'] <= self.p.consensus_seconds]
        usb,csi = self.pending['USB'],self.pending['CSI']
        pairs = [(abs(a['stamp']-b['stamp']),a,b) for a in usb for b in csi
                 if a['action'] == b['action'] and a['label'] == b['label']]
        conflicts = [(a,b) for a in usb for b in csi
                     if abs(a['stamp']-b['stamp']) <= self.p.consensus_seconds
                     and (a['action'],a['label']) != (b['action'],b['label'])]
        if conflicts:
            a,b = conflicts[0]
            self.fault(f'USB={a["action"]}/{a["label"]}, CSI={b["action"]}/{b["label"]}',now)
            return
        if pairs:
            _,a,b = min(pairs,key=lambda row:row[0])
            source='DUAL'
        else:
            # OR fusion for complementary blind spots. The caller must only
            # invoke this while both camera streams are healthy. Wait briefly
            # for a possible disagreement, then demand stronger evidence.
            candidates=[p for view in (usb,csi) for p in view
                        if now-p['stamp'] >= self.p.single_view_wait
                        and p['confidence'] >= self.p.single_view_confidence
                        and p['travel'] >= self.p.single_view_min_travel]
            if not candidates:
                return
            a=max(candidates,key=lambda p:(p['confidence'],p['travel']))
            b=None
            source=a['view']+'_ONLY'
        key = (a['action'],a['label'])
        if now-self.cooldown.get(key,-1e9) < self.p.cooldown_seconds:
            self.pending = {'USB':[],'CSI':[]}
            return
        self.pending = {'USB':[],'CSI':[]}
        self._commit(a,b,now,source)
        self.cooldown[key] = now

    def _commit(self,usb,csi,now,source='DUAL'):
        label,action = usb['label'],usb['action']
        options = [(barcode,p) for barcode,p in self.catalog.items() if p['class'] == label]
        if len(options) != 1:
            self.emit(f'TU CHOI | {label}: AI khong phan biet duoc {len(options)} barcode | Gio khong doi')
            return
        barcode,product = options[0]
        if action == 'remove':
            match = next((item for item in self.state['items'] if item['barcode'] == barcode),None)
            if match is None:
                self.emit('TU CHOI | Lay '+product['name']+' nhung mon khong co trong gio')
                return
        event_id = str(uuid.uuid4())
        image = self.evidence(event_id,action,label,now,usb,csi)
        if not image:
            raise RuntimeError('Khong luu duoc anh bang chung; gio khong doi')
        if action == 'add':
            self.state['items'].append(dict(id=str(uuid.uuid4()),barcode=barcode,
                locked=True,added_event_id=event_id,added_at_ms=int(time.time()*1000)))
        else:
            self.state['items'].remove(match)
        event = dict(event_id=event_id,kind='ai_only_cart_decision',action=action,
            barcode=barcode,label=label,usb=usb,csi=csi,image=image,source=source,
            session_id=self.state['session_id'],created_at_ms=int(time.time()*1000))
        self._save(event)
        self.emit(f'{"THEM" if action == "add" else "BOT"} | {product["name"]} x1 | {source} | LOCKED | Tong {len(self.state["items"])} mon')

    def summary(self):
        counts=Counter(item['barcode'] for item in self.state['items'])
        return ' | '.join(f'{self.catalog[b]["name"]} x{n}' for b,n in counts.items()) or 'Gio trong'

    def close(self):
        self._save()
