"""Compare exported FP32 predictions with the supplied checkpoint on saved frames."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'pi'),str(ROOT/'v3')]
import cv2
import numpy as np
from cart_detector import ProductDetector
from image_utils import letterbox
from model_labels import load_model_labels
from model_contract import prediction_rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--checkpoint',type=Path,required=True)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    import torch
    from ultralytics import YOLO
    torch.set_num_threads(3)
    cv2.setNumThreads(1)
    names=load_model_labels(args.model,online=True)
    reference=YOLO(args.checkpoint)
    assert names==[reference.names[i] for i in range(len(reference.names))]
    reference.model.eval().cpu().fuse()
    detector=ProductDetector(args.model,3,.5,.5,class_names=names)
    event_path=ROOT/'output/session_1791895554392022157/passage_1791895712735191633_11/event.json'
    event=json.loads(event_path.read_text(encoding='utf-8'))
    selected=[]
    for source in ('cart','gate'):
        frames=[row for row in event['frames'] if row['source']==source]
        selected.extend(frames[index] for index in sorted({0,len(frames)//3,2*len(frames)//3,len(frames)-1}))
    selected.extend(row for row in event['frames'] if row['file']=='cart_4501.jpg' and row not in selected)
    report=[]
    for row in selected:
        path=event_path.parent/row['file']
        frame=cv2.imread(str(path))
        if frame is None:raise ValueError('Cannot read '+str(path))
        prepared,_,_,_=letterbox(frame,320)
        rgb=cv2.cvtColor(prepared,cv2.COLOR_BGR2RGB).astype(np.float32)/255.
        nchw=np.transpose(rgb,(2,0,1))[None].copy()
        with torch.inference_mode():
            raw=reference.model(torch.from_numpy(nchw))
        raw=raw[0] if isinstance(raw,(tuple,list)) else raw
        expected=prediction_rows(raw.numpy(),len(names)).copy()
        expected[:,:4]/=320.
        detections=detector.detect(frame)
        actual=prediction_rows(detector.interpreter.get_tensor(detector.output_info['index']),len(names))
        np.testing.assert_allclose(actual,expected,atol=.002,rtol=.005)
        difference=np.abs(actual-expected)
        report.append(dict(file=row['file'],source=row['source'],
            max_absolute_error=float(difference.max()),mean_absolute_error=float(difference.mean()),
            max_score_error=float(difference[:,4:].max()),
            max_absolute_coordinate=float(np.abs(actual[:,:4]).max()),
            detections=[dict(label=names[cid],confidence=float(score),box=list(map(int,box)))
                        for box,cid,score in detections]))
    result=dict(model_sha256=hashlib.sha256(args.model.read_bytes()).hexdigest(),
        checkpoint_sha256=hashlib.sha256(args.checkpoint.read_bytes()).hexdigest(),
        labels=names,input_shape=detector.input_info['shape'].tolist(),
        output_shape=detector.output_info['shape'].tolist(),raw_equivalence_passed=True,frames=report,
        limitation='Old recorded Poca passages only; export fidelity, not five-SKU accuracy or live Pi latency.')
    args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
