"""Replay the candidate retry on saved frames before enabling it on Pi."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'v3'),str(ROOT/'pi')]
import cv2
from cart_detector import ProductDetector
from model_labels import load_model_labels
from roi_retry import retry_rows


if __name__ == '__main__':
    cv2.setNumThreads(1)
    model = ROOT/'pi/models/gate_v3_5products_320.tflite'
    names = load_model_labels(model)
    detector = ProductDetector(model,2,.4,.5,class_names=names)
    result = []
    for report in sorted((ROOT/'output/session_1791895554392022157').rglob('event.json')):
        event = json.loads(report.read_text(encoding='utf-8'))
        references = {}
        for source in ('cart','gate'):
            first = min((row for row in event['frames'] if row['source']==source),key=lambda row:row['stamp'])
            references[source] = cv2.imread(str(report.parent/first['file']))
        for row in event['frames']:
            if row['stamp'] < event['started']:
                continue
            image = cv2.imread(str(report.parent/row['file']))
            full = detector.detect(image)
            enhanced,attempted,roi = retry_rows(detector,image,references[row['source']],full,names)
            def encode(rows):
                return [dict(label=names[cid],score=float(score),box=list(map(float,box))) for box,cid,score in rows]
            result.append(dict(event=event['token'],file=str(report.parent/row['file']),stamp=row['stamp'],
                               full=encode(full),enhanced=encode(enhanced),attempted=attempted,roi=roi))
    destination = ROOT/'output/v3_roi_retry_experiment.json'
    destination.write_text(json.dumps(dict(model_sha256=hashlib.sha256(model.read_bytes()).hexdigest(),
                                          frames=result),ensure_ascii=False,indent=2),encoding='utf-8')
    for row in result:
        if row['attempted']:
            old = [(d['label'],round(d['score'],3)) for d in row['full'] if d['label']!='tay' and d['score']>=.8]
            new = [(d['label'],round(d['score'],3)) for d in row['enhanced'] if d['label']!='tay' and d['score']>=.8]
            print(row['event'],Path(row['file']).name,old,'->',new)
    print('Saved',destination,'frames',len(result))
