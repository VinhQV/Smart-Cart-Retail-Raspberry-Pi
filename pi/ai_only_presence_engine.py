"""Conservative AI-only cart based on stable visible count increases.

ADD is automatic. REMOVE is explicitly armed because disappearance cannot be
distinguished from occlusion without another physical signal.
"""
from collections import Counter
from dataclasses import dataclass
import time
import uuid


@dataclass
class PresencePolicy:
    stable_frames: int = 8
    add_confidence: float = .90
    remove_confidence: float = .92
    dominance_ratio: float = 1.5
    cooldown_frames: int = 8


class PresenceLedger:
    def __init__(self,catalog,journal,policy=None,emit=print,evidence=None,
                 require_remove_scan=False,remove_scan_timeout=15.):
        self.catalog,self.journal=catalog,journal
        self.p,self.emit=policy or PresencePolicy(),emit
        self.evidence=evidence or (lambda *args:'')
        saved=journal.load()
        if saved and saved.get('version')!=6:
            raise ValueError('Can state-file rieng cho AI-only presence v6')
        if saved and saved.get('catalog')!=catalog and saved.get('items'):
            old_catalog=saved.get('catalog') or {}
            changed_in_cart=[item['barcode'] for item in saved['items']
                             if (item['barcode'] not in catalog
                                 or old_catalog.get(item['barcode'])!=catalog.get(item['barcode']))]
            if changed_in_cart:
                raise ValueError('Danh muc doi voi san pham dang trong gio: '
                                 +','.join(changed_in_cart))
        self.state=saved or dict(version=6,session_id=str(uuid.uuid4()),items=[],catalog=catalog)
        self.state['catalog']=catalog
        self.streak=None
        self.streak_frames=0
        self.cooldown=0
        self.remove_armed=False
        self.require_remove_scan=bool(require_remove_scan)
        self.remove_scan_timeout=float(remove_scan_timeout)
        self.pending_remove=None
        self.add_suppressed={}
        # Rejections are diagnostic only.  Keep them rate-limited so a noisy
        # frame does not fill the terminal or look like repeated transactions.
        self.reject_cooldown=0
        self.last_reject_key=None

    def counts(self):
        return Counter(item['barcode'] for item in self.state['items'])

    def class_counts(self):
        result=Counter()
        for item in self.state['items']:
            result[self.catalog[item['barcode']]['class']]+=1
        return result

    def _options(self,label):
        return [(b,p) for b,p in self.catalog.items() if p['class']==label]

    def arm_remove(self):
        self.remove_armed=True
        self.pending_remove=None
        self.streak=None
        self.streak_frames=0
        self.emit('REMOVE ARMED | Cam 1 mon can lay gan camera, de mon chiem khung lon nhat')

    def cancel_remove(self):
        self.remove_armed=False
        self.pending_remove=None
        self.streak=None
        self.streak_frames=0
        self.emit('ADD AUTO | Da huy REMOVE')

    def observe(self,views,now):
        """views: {'USB': [(label, confidence, normalized_area)], 'CSI': [...]}.

        Caller supplies only active cameras, all healthy with fresh frames.
        """
        self.tick(now)
        if self.reject_cooldown:
            self.reject_cooldown-=1
        if self.pending_remove is not None:
            return
        if self.cooldown:
            self.cooldown-=1
            return
        if not self.remove_armed:
            views=self._without_recently_removed(views)
        candidate=self._remove_candidate(views) if self.remove_armed else self._add_candidate(views)
        if candidate is None:
            self.streak=None
            self.streak_frames=0
            return
        label,confidence,source=candidate
        # Source may alternate USB/CSI under partial occlusion; class and intent
        # must remain stable, but the supporting view need not be identical.
        key=(self.remove_armed,label)
        if self.streak==key:
            self.streak_frames+=1
        else:
            self.streak=key
            self.streak_frames=1
        if self.streak_frames>=self.p.stable_frames:
            action='remove' if self.remove_armed else 'add'
            if action=='remove' and self.require_remove_scan:
                self.pending_remove=dict(label=label,confidence=confidence,
                                         source=source,since=now)
                self.emit(f'QUET GM65 | Xac nhan lay {label} | Cho {self.remove_scan_timeout:g}s')
            else:
                self._commit(action,label,confidence,source,now)
            self.streak=None
            self.streak_frames=0
            self.cooldown=self.p.cooldown_frames

    def _without_recently_removed(self,views):
        """Block re-ADD until a scanned item has actually left the camera view."""
        if not self.add_suppressed:
            return views
        cart=self.class_counts()
        visible=Counter()
        for detections in views.values():
            counts=Counter(label for label,score,area in detections
                           if score>=self.p.add_confidence)
            for label,count in counts.items():
                visible[label]=max(visible[label],count)
        for label in list(self.add_suppressed):
            if visible[label]<=cart[label]:
                self.add_suppressed[label]+=1
                if self.add_suppressed[label]>=self.p.stable_frames:
                    del self.add_suppressed[label]
            else:
                self.add_suppressed[label]=0
        blocked=set(self.add_suppressed)
        return {view:[row for row in detections if row[0] not in blocked]
                for view,detections in views.items()}

    def tick(self,now):
        if (self.pending_remove is not None
                and now-self.pending_remove['since']>self.remove_scan_timeout):
            label=self.pending_remove['label']
            self.pending_remove=None
            self.remove_armed=False
            self.streak=None
            self.streak_frames=0
            self.emit(f'HET HAN GM65 | Khong bot {label} | Gio khong doi')

    def confirm_remove_scan(self,barcode,now):
        """Commit a pending visual REMOVE only after exact barcode agreement."""
        self.tick(now)
        pending=self.pending_remove
        if pending is None:
            self.emit(f'BO QUA GM65 | Khong co yeu cau lay hang | {barcode}')
            return False
        product=self.catalog.get(str(barcode))
        if product is None:
            self.emit(f'TU CHOI GM65 | Barcode la {barcode} | Gio khong doi')
            return False
        if product['class']!=pending['label']:
            self.emit(f'TU CHOI GM65 | AI={pending["label"]} | barcode={product["class"]} | Gio khong doi')
            return False
        if not any(item['barcode']==str(barcode) for item in self.state['items']):
            self.emit(f'TU CHOI GM65 | {product["name"]} khong co trong gio')
            return False
        self.pending_remove=None
        self._commit('remove',pending['label'],pending['confidence'],
                     pending['source']+'+GM65',now,barcode=str(barcode))
        self.cooldown=self.p.cooldown_frames
        return True

    def remove_by_barcode(self,barcode,now):
        """Remove exactly one matching cart item using GM65 as sole authority."""
        barcode=str(barcode)
        product=self.catalog.get(barcode)
        if product is None:
            self.emit(f'TU CHOI GM65 | Barcode la {barcode} | Gio khong doi')
            return False
        if not any(item['barcode']==barcode for item in self.state['items']):
            self.emit(f'TU CHOI GM65 | {product["name"]} khong co trong gio')
            return False
        self.pending_remove=None
        self.remove_armed=False
        self.streak=None
        self.streak_frames=0
        self._commit('remove',product['class'],1.0,'GM65',now,
                     barcode=barcode,allow_missing_evidence=True)
        self.add_suppressed[product['class']]=0
        self.cooldown=self.p.cooldown_frames
        return True

    def _add_candidate(self,views):
        cart=self.class_counts()
        per_view={}
        scores={}
        known_classes={product['class'] for product in self.catalog.values()}
        for view,detections in views.items():
            # The model knows more classes than the currently configured
            # backend catalog.  Unknown detections are background for this
            # cart, not rejected transactions.
            detections=[row for row in detections if row[0] in known_classes]
            count=Counter(label for label,score,area in detections
                          if score>=self.p.add_confidence)
            per_view[view]=count
            for label,score,area in detections:
                # AI cannot select one SKU when several barcodes share a
                # class.  Leave that class for barcode-assisted handling.
                if (score>=self.p.add_confidence
                        and len(self._options(label))==1):
                    scores.setdefault(label,[]).append((score,view))
        candidates=[]
        for label in scores:
            visible=max(count[label] for count in per_view.values())
            difference=visible-cart[label]
            if difference==1:
                best=max(scores[label])
                seen_views=[v for v in per_view if per_view[v][label]>cart[label]]
                candidates.append((label,best[0],'+'.join(seen_views)))
            elif difference>1:
                self._reject_once(('more-than-one', label),
                                  'TU CHOI | Nhieu hon 1 mon moi cung class '
                                  +label+' | Them tung mon')
                return None
        if len(candidates)!=1:
            if len(candidates)>1:
                self._reject_once(('multiple', tuple(sorted(c[0] for c in candidates))),
                                  'TU CHOI | Nhieu san pham moi cung luc | Gio khong doi')
            return None
        return candidates[0]

    def _reject_once(self,key,message):
        """Emit a diagnostic rejection at most once per short interval."""
        if self.reject_cooldown==0 or self.last_reject_key!=key:
            self.emit(message)
            self.last_reject_key=key
            self.reject_cooldown=max(self.p.stable_frames*3, 12)

    def _remove_candidate(self,views):
        present=self.class_counts()
        best_by_class={}
        view_for_class={}
        for view,detections in views.items():
            for label,score,area in detections:
                if present[label] and score>=self.p.remove_confidence:
                    value=score*area
                    if value>best_by_class.get(label,0):
                        best_by_class[label]=value
                        view_for_class[label]=(view,score,area)
        if not best_by_class:
            return None
        ranked=sorted(best_by_class.items(),key=lambda row:row[1],reverse=True)
        if len(ranked)>1 and ranked[0][1]<ranked[1][1]*self.p.dominance_ratio:
            return None
        label=ranked[0][0]
        view,score,_=view_for_class[label]
        return label,score,view

    def _commit(self,action,label,confidence,source,now,barcode=None,
                allow_missing_evidence=False):
        options=self._options(label)
        if barcode is not None:
            options=[(b,p) for b,p in options if b==str(barcode)]
        if len(options)!=1:
            self.emit(f'TU CHOI | {label}: AI khong phan biet duoc {len(options)} barcode')
            if action=='remove': self.remove_armed=False
            return
        barcode,product=options[0]
        match=next((item for item in self.state['items'] if item['barcode']==barcode),None)
        if action=='remove' and match is None:
            self.emit('TU CHOI | Mon khong co trong gio')
            self.remove_armed=False
            return
        event_id=str(uuid.uuid4())
        image=self.evidence(event_id,action,label,now)
        if not image and not allow_missing_evidence:
            raise RuntimeError('Khong luu duoc anh bang chung; gio khong doi')
        if action=='add':
            self.state['items'].append(dict(id=str(uuid.uuid4()),barcode=barcode,locked=True,
                added_event_id=event_id,added_at_ms=int(time.time()*1000)))
        else:
            self.state['items'].remove(match)
            self.remove_armed=False
        event=dict(event_id=event_id,kind='ai_presence_cart_decision',action=action,
            barcode=barcode,label=label,confidence=confidence,source=source,image=image,
            session_id=self.state['session_id'],created_at_ms=int(time.time()*1000))
        self.journal.save(self.state,[event])
        self.emit(f'{"THEM" if action=="add" else "BOT"} | {product["name"]} x1 | {source} | LOCKED | Tong {len(self.state["items"])} mon')

    def summary(self):
        counts=self.counts()
        return ' | '.join(f'{self.catalog[b]["name"]} x{n}' for b,n in counts.items()) or 'Gio trong'

    def close(self):
        self.journal.save(self.state,[])
