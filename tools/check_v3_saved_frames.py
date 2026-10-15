"""Compare bounded recovery choices on saved frames, not end-to-end cart accuracy."""
import argparse
from collections import OrderedDict
import json
from pathlib import Path
import sys
from types import ModuleType,SimpleNamespace
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'v3'),str(ROOT/'pi')]
import cv2
from fusion_hardware import FramePacket
from passage_buffer import PassageBuffer
from weight_phase import CaptureWindow


def compare(report_path,old_zip):
    report = json.loads(report_path.read_text(encoding='utf-8'))
    old = ModuleType('legacy_passage')
    quality = ModuleType('legacy_quality')
    with zipfile.ZipFile(old_zip) as archive:
        exec(compile(archive.read('v3/frame_quality.py'),'legacy_quality','exec'),quality.__dict__)
        exec(compile(archive.read('v3/passage_buffer.py'),'legacy_passage','exec'),old.__dict__)
    old.quality_from_gray = quality.quality_from_gray
    grouped = {}
    for frame in report['frames']:
        grouped.setdefault(frame['event'],[]).append(frame)
    results = []
    for path,rows in grouped.items():
        event = json.loads(Path(path).read_text(encoding='utf-8'))
        focus = event.get('weight_focus')
        if not focus or focus['end'] < focus['start']:
            results.append(dict(event=path,skipped='Missing baseline/ordered phase in old capture'))
            continue
        packets = {}
        detections = {}
        for row in rows:
            source,stamp = row['source'],row['stamp']
            sequence = next(f['sequence'] for f in event['frames'] if f['file'] == Path(row['file']).name)
            packet = FramePacket(sequence,stamp,cv2.imread(row['file']))
            packets.setdefault(source,[]).append(packet)
            detections[(source,sequence,stamp)] = [(tuple(d['box']),report['labels'].index(d['label']),d['score'])
                                                 for d in row['detections']]
        entry = dict(event=path,token=event['token'],direction=focus['direction'])
        for name,cls in [('previous',old.PassageBuffer),('updated',PassageBuffer)]:
            cameras = [SimpleNamespace(restarts=lambda:0,window=lambda start,end:[]) for _ in range(2)]
            clip = cls(cameras,class_names=report['labels'],selected_mode=True,weight_guided=True)
            clip.token = event['token']; clip.started = event['started']; clip.clear_at = event['clear_at']
            clip.capture_floor = event['started']-.7
            clip.frames = {source:OrderedDict(((p.sequence,p.stamp),p) for p in sorted(frames,key=lambda p:p.stamp))
                           for source,frames in packets.items()}
            clip.weight_focus = CaptureWindow(**focus)
            selected = []
            for _ in range(8):
                candidate = clip.choose()
                if candidate is None:
                    break
                source,packet = candidate
                kept = clip.filter_rows(source,packet,detections[(source,packet.sequence,packet.stamp)])
                clip.note(source,packet,kept)
                clip.selected[source] += 1
                selected.append(dict(source=source,sequence=packet.sequence,t=packet.stamp-event['started'],
                                     products=[dict(label=report['labels'][cid],score=score) for _,cid,score in kept
                                               if report['labels'][cid] != 'tay']))
            entry[name] = selected
            supports = {}
            gap = .10 if name == 'updated' else .12
            for choice in selected:
                for product in choice['products']:
                    if product['score'] >= .65:
                        supports.setdefault(product['label'],[]).append((choice['source'],choice['t'],product['score']))
            strong = [label for label,seen in supports.items() if max(score for _,_,score in seen) >= .8]
            hits = {}
            for label,seen in supports.items():
                accepted = []
                for source,stamp,score in sorted(seen,key=lambda row:row[1]):
                    if all(camera != source or abs(stamp-time) >= gap-1e-6 for camera,time in accepted):
                        accepted.append((source,stamp))
                hits[label] = len(accepted)
            entry[name+'_evidence'] = dict(hits=hits,strong_labels=strong,
                                          identity=(strong[0] if len(strong)==1 and hits[strong[0]]>=2 else None))
            clip.close()
        results.append(entry)
    return dict(model_sha256=report['sha256'],confidence=report.get('confidence'),nms=report.get('nms'),
                limitation='Saved JPEG subsets only; no claim of live accuracy, latency or repaired model weights.',
                events=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,default=ROOT/'output/v3_actual_replay_report.json')
    parser.add_argument('--previous',type=Path,default=ROOT/'output/v3_realtime_precision_fix.zip')
    parser.add_argument('--output',type=Path,default=ROOT/'output/v3_visual_selection_comparison.json')
    args = parser.parse_args()
    cv2.setNumThreads(1)
    result = compare(args.report,args.previous)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'Comparison: {args.output}')
