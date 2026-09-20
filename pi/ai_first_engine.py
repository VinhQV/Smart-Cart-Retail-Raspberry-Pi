"""Camera-only decision engine. No hardware imports or network writes.

Counts are derived from committed object identities, never from a frame count.
Disappearance alone is not proof of removal. Geometry is normalized to 0..1.
"""
from collections import Counter
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sqlite3
import time
import uuid


@dataclass
class Policy:
    samples: int = 8
    settle: float = 1.5
    confidence: float = .90
    vote_ratio: float = .85
    missing: float = 3.0
    uncertain: float = 5.0
    scan_timeout: float = 20.0
    gate: float = .12
    max_gap: float = 2.0


def center(box):
    return box[0] + box[2] / 2, box[1] + box[3] / 2


def overlap(a, b):
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0]+a[2], b[0]+b[2]), min(a[1]+a[3], b[1]+b[3])
    area = max(0, right-left) * max(0, bottom-top)
    return area / max(1e-9, a[2]*a[3] + b[2]*b[3] - area)


class Journal:
    def __init__(self, path):
        if path != ':memory:':
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (event_id TEXT PRIMARY KEY, body TEXT NOT NULL);
        ''')

    def load(self):
        row = self.db.execute('SELECT body FROM state WHERE id=1').fetchone()
        return json.loads(row[0]) if row else None

    def save(self, state, events):
        # One transaction: never persist a cart without its decision record.
        with self.db:
            for event in events:
                self.db.execute('INSERT INTO events VALUES (?,?)',
                                (event['event_id'], json.dumps(event, ensure_ascii=False)))
            self.db.execute('INSERT OR REPLACE INTO state VALUES (1,?)',
                            (json.dumps(state, ensure_ascii=False),))

    def close(self):
        self.db.close()


class Engine:
    def __init__(self, catalog, journal, policy=None, emit=print):
        self.catalog = catalog
        self.journal = journal
        self.p = policy or Policy()
        self.emit = emit
        self.state = journal.load() or dict(version=1, session=str(uuid.uuid4()), tracks={}, total=0)
        if self.state.get('version') != 1:
            raise ValueError('Phien ban du lieu gio khong tuong thich')
        if self.state.get('catalog', catalog) != catalog:
            raise ValueError('Danh muc da thay doi; can doi soat phien cu truoc khi doi mapping')
        self.state['catalog'] = catalog
        self.tracks = self.state['tracks']
        for t in self.tracks.values():
            if t['status'] == 'REMOVED':
                continue
            if t.get('barcode') and t['barcode'] not in catalog:
                raise ValueError('Danh muc da thay doi; can doi soat gio da luu')
            t.update(history=[], inside_since=None, exit=False, crossed=False, outer_hits=0,
                     seen=-1e9, pending=None, status='RECOVER')
        self.last_frame = None
        self.healthy_since = None
        self.healthy_frames = 0
        self.fault = True
        self.messages = []
        self.events = []
        self._notice_cache = {}

    def notice(self, key, message):
        if self._notice_cache.get(key) != message:
            self._notice_cache[key] = message
            self.messages.append(message)

    def finish(self):
        self.state['total'] = sum(1 for t in self.tracks.values() if t.get('barcode'))
        audit = [dict(event_id=str(uuid.uuid4()), kind='log', message=m,
                      created_at_ms=int(time.time()*1000), session_id=self.state['session'])
                 for m in self.messages]
        self.journal.save(self.state, self.events + audit)
        for message in self.messages:
            self.emit(message)
        self.messages.clear()
        self.events.clear()

    def consensus(self, t):
        history = t['history']
        if not history:
            return '', 0., 0.
        label, n = Counter(v[0] for v in history).most_common(1)[0]
        conf = sum(v[1] for v in history if v[0] == label) / n
        return label, conf, n / len(history)

    def inner(self, box):
        x, y = center(box)
        g = self.p.gate
        return g <= x <= 1-g and g <= y <= 1-g

    def fail(self, reason):
        self.fault = True
        self.healthy_frames = 0
        self.healthy_since = None
        for t in self.tracks.values():
            t.update(exit=False, crossed=False, outer_hits=0, history=[], inside_since=None, pending=None)
        self.notice('camera', 'TAM DUNG | ' + reason + ' | Giu nguyen gio')
        self.finish()

    def commit(self, t, action, barcode, source):
        if action == 'add' and t.get('barcode'):
            return
        if action == 'remove' and t.get('barcode') != barcode:
            return
        event = dict(event_id=str(uuid.uuid4()), session_id=self.state['session'],
                     track_id=t['id'], action=action, barcode=barcode, source=source,
                     created_at_ms=int(time.time()*1000), kind='cart_decision')
        self.events.append(event)
        t['barcode'] = barcode if action == 'add' else None
        t['pending'] = None
        t['status'] = 'ACTIVE' if action == 'add' else 'REMOVED'
        total = sum(1 for v in self.tracks.values() if v.get('barcode'))
        self.messages.append(f"{'THEM' if action == 'add' else 'BOT'} | "
                             f"{self.catalog[barcode]['name']} | 1 | Tong: {total} | {source}")

    def observe(self, detections, now):
        """detections: (normalized xywh box, model label, confidence)."""
        if self.last_frame is not None and now-self.last_frame > self.p.max_gap:
            self.fail('Khung hinh bi gian doan')
        self.last_frame = now
        self.healthy_frames += 1
        if self.healthy_since is None:
            self.healthy_since = now
        # Suppress duplicate and overlapping cross-class boxes before tracking.
        cleaned = []
        for box, label, conf in sorted(detections, key=lambda d: -d[2]):
            if (len(box) != 4 or not all(math.isfinite(v) for v in box)
                    or not math.isfinite(conf) or box[2] <= 0 or box[3] <= 0):
                continue
            if any(overlap(box, d[0]) > .65 for d in cleaned):
                continue
            cleaned.append((box, label, conf))
        detections = cleaned
        if self.healthy_frames >= self.p.samples and now-self.healthy_since >= self.p.settle:
            if self.fault:
                self.notice('camera', 'SAN SANG | Camera va AI dang hoat dong')
            self.fault = False

        # Match geometry independently of predicted class: an existing item
        # changing class must not turn into a second charged item.
        pairs = []
        for tid, t in self.tracks.items():
            if t['status'] == 'REMOVED':
                continue
            for i, (box, label, conf) in enumerate(detections):
                a, b = center(t['box']), center(box)
                dist = math.hypot(a[0]-b[0], a[1]-b[1])
                score = overlap(t['box'], box)
                if score >= .12 or dist <= .20:
                    pairs.append((score + max(0, .20-dist), tid, i))
        assigned, used = {}, set()
        for i in range(len(detections)):
            scores = sorted((s for s, tid, j in pairs if j == i), reverse=True)
            if len(scores) > 1 and scores[0]-scores[1] < .06:
                self.fail('Nhieu vat the chong lan; hay tach ro tung mon')
                return
        for score, tid, i in sorted(pairs, reverse=True):
            if tid not in assigned and i not in used:
                assigned[tid] = i
                used.add(i)
        for i, (box, label, conf) in enumerate(detections):
            if i in used:
                continue
            # A missing billed object may be occluded/repositioned. Do not
            # invent another object of that class without reconciliation.
            lost = [t for tid, t in self.tracks.items()
                    if tid not in assigned and t.get('barcode')
                    and self.catalog[t['barcode']]['class'] == label]
            if lost:
                self.notice('lost:'+label, 'KIEM TRA | '+label+' mat dau; tach ro tung mon')
                continue
            tid = uuid.uuid4().hex[:12]
            self.tracks[tid] = dict(id=tid, box=list(box), seen=now, born=now,
                history=[], inside_since=None, entered=False, exit=False,
                outer_hits=0, barcode=None, pending=None, status='CANDIDATE')
            assigned[tid] = i

        for tid, t in list(self.tracks.items()):
            if tid not in assigned:
                t['inside_since'] = None
                if now-t['seen'] < self.p.missing:
                    continue
                if t.get('barcode'):
                    if t['exit'] and not self.fault and t['status'] != 'CONFLICT':
                        self.commit(t, 'remove', t['barcode'], 'AI')
                    else:
                        t['status'] = 'MISSING'
                        t['pending'] = None
                        self.notice(tid, 'KIEM TRA | '+self.catalog[t['barcode']]['name']+
                                    ' bi che/mat dau; chua tru gio')
                elif t['status'] != 'REMOVED':
                    del self.tracks[tid]
                continue
            box, label, conf = detections[assigned[tid]]
            gap = now-t['seen']
            previous_box = t['box']
            if gap > self.p.max_gap:
                t.update(history=[], inside_since=None, exit=False, crossed=False, outer_hits=0)
            t['box'], t['seen'] = list(box), now
            t['history'] = (t['history'] + [[label, conf]])[-max(self.p.samples, 12):]
            predicted, mean_conf, ratio = self.consensus(t)
            stable = len(t['history']) >= self.p.samples and ratio >= self.p.vote_ratio
            inside = self.inner(box)
            if inside:
                if t['inside_since'] is None:
                    t['inside_since'] = now
                t.update(exit=False, crossed=False, outer_hits=0)
            else:
                t['inside_since'] = None
                if t['entered'] and gap <= self.p.max_gap:
                    t['outer_hits'] += 1
                    # Need a visible center moving from inner zone into gate,
                    # followed by multiple gate observations, then absence.
                    if self.inner(previous_box):
                        t['crossed'] = True
                    if t.get('crossed') and t['outer_hits'] >= 3:
                        t['exit'] = True
            settled = (inside and t['inside_since'] is not None
                       and now-t['inside_since'] >= self.p.settle)
            if t.get('barcode'):
                expected = self.catalog[t['barcode']]['class']
                if stable and predicted != expected:
                    t['status'] = 'CONFLICT'
                    t['exit'] = False
                    self.notice(tid, 'KIEM TRA | Nhan san pham thay doi; giu nguyen gio')
                elif stable and predicted == expected and settled:
                    t['status'] = 'ACTIVE'
                    t['entered'] = True
                    t['crossed'] = False
                continue
            if self.fault or not settled:
                continue
            options = [b for b, p in self.catalog.items() if p['class'] == predicted]
            if stable and mean_conf >= self.p.confidence and len(options) == 1:
                t['entered'] = True
                self.commit(t, 'add', options[0], 'AI')
            elif stable and mean_conf >= .65 and options:
                if t['pending'] is None:
                    t['pending'] = dict(label=predicted, since=now)
                    t['status'] = 'SCAN'
                    self.notice(tid, 'QUET GM65 | '+predicted+' | Ma yeu cau: '+tid)
                elif t['pending']['label'] != predicted:
                    t['pending'] = None
                elif now-t['pending']['since'] > self.p.scan_timeout:
                    t['pending'] = None
                    t['status'] = 'REVIEW'
                    self.notice(tid, 'KIEM TRA | Het han quet; dua mon ra roi dat lai')
            elif now-t['born'] > self.p.uncertain:
                t['status'] = 'REVIEW'
                self.notice(tid, 'KIEM TRA | AI chua ro; xoay/tach san pham truoc camera')
        self.finish()

    def scan(self, barcode, now):
        pending = [t for t in self.tracks.values() if t.get('pending')]
        if self.fault or self.last_frame is None or now-self.last_frame > self.p.max_gap:
            self.messages.append('TU CHOI | Camera/AI chua san sang; giu nguyen gio')
        elif barcode not in self.catalog:
            self.messages.append('TU CHOI | Ma hang chua co trong danh muc')
        elif len(pending) != 1:
            self.messages.append('TU CHOI | Can dung 1 mon dang cho quet; tach san pham')
        else:
            t = pending[0]
            predicted, conf, ratio = self.consensus(t)
            valid = (now-t['seen'] <= .75 and self.inner(t['box'])
                     and t['inside_since'] is not None
                     and now-t['pending']['since'] <= self.p.scan_timeout
                     and predicted == t['pending']['label']
                     and len(t['history']) >= self.p.samples
                     and ratio >= self.p.vote_ratio and conf >= .65)
            if not valid:
                self.messages.append('TU CHOI | Bang chung AI cu/khong ro; dua mon vao camera')
            elif self.catalog[barcode]['class'] != predicted:
                self.messages.append('TU CHOI | Barcode khong khop san pham AI')
            else:
                t['entered'] = True
                self.commit(t, 'add', barcode, 'AI+GM65')
        self.finish()

    def summary(self):
        counts = Counter(t['barcode'] for t in self.tracks.values() if t.get('barcode'))
        return ' | '.join(f"{self.catalog[b]['name']} x{n}" for b, n in counts.items()) or 'Gio trong'

    def checkout(self, now):
        safe = (not self.fault and self.last_frame is not None
                and now-self.last_frame <= .75
                and all(t.get('barcode') and t['status'] == 'ACTIVE'
                        and now-t['seen'] <= .75
                        and self.consensus(t)[0] == self.catalog[t['barcode']]['class']
                        and self.consensus(t)[2] >= self.p.vote_ratio
                        and self.inner(t['box']) for t in self.tracks.values()
                        if t['status'] != 'REMOVED'))
        self.messages.append(('DOI SOAT TAM DAT | ' if safe else 'CHUA THE CHOT | ')+self.summary())
        self.finish()
        return safe
