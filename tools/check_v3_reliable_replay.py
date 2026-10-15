"""Validate current owner + result policy on recorded pixels and HX711 samples."""
import hashlib
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'v3'),str(ROOT/'pi')]
import cv2
from cart_detector import ProductDetector
from fusion_hardware import FramePacket
from fusion_weight import WeightTracker
from local_result import LocalResult
from model_labels import load_model_labels
from passage_buffer import PassageBuffer
from single_model import SingleModelOwner


if __name__ == '__main__':
    cv2.setNumThreads(1)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',type=Path,default=ROOT/'pi/models/gate_v3_5products_320.tflite')
    parser.add_argument('--output',type=Path,default=ROOT/'output/v3_reliable_candidate_replay.json')
    args=parser.parse_args()
    model = args.model
    names = load_model_labels(model)
    path = ROOT/'output/session_1791895554392022157/passage_1791895712735191633_11/event.json'
    event = json.loads(path.read_text(encoding='utf-8'))
    source,filename = 'cart','cart_4501.jpg'
    row = next(row for row in event['frames'] if row['file']==filename)
    packet = FramePacket(row['sequence'],row['stamp'],cv2.imread(str(path.parent/filename)))
    before = {}
    cameras = []
    for view in ('cart','gate'):
        first = min((row for row in event['frames'] if row['source']==view),key=lambda row:row['stamp'])
        before[view] = FramePacket(first['sequence'],first['stamp'],cv2.imread(str(path.parent/first['file'])))
        packets = [before[view],packet] if view==source else [before[view]]
        cameras.append(SimpleNamespace(restarts=lambda:0,window=lambda start,end,frames=packets:
                                       [p for p in frames if start<=p.stamp<=end]))
    owner = SingleModelOwner(lambda:ProductDetector(model,2,.4,.5,class_names=names),names,
                             selected_only=True,appearance_live=True,crop_retries=2)
    clip = PassageBuffer(cameras,class_names=names,selected_mode=True,pre_seconds=.65)
    try:
        owner.bind(*cameras,None)
        owner.begin_live(event['started'],event['token'])
        with patch('passage_buffer.time.monotonic',return_value=event['clear_at']+.65):
            clip.begin(event['started'],event['token'])
        original = clip.filter_rows(source,packet,owner.detect(packet.frame))
        refined = clip.filter_rows(source,packet,owner.submit_buffer(packet,source,event['token']).result(timeout=10))
        tracker = WeightTracker(event['factor'])
        tracker.valid_since = event['valid_since']
        for sample in event['weight_samples']:
            tracker.append(sample['raw'],sample['stamp'])
        now = event['clear_at']+.65
        def check(rows):
            result = LocalResult({name:None for name in names if name!='tay'},class_names=names,
                                 product_only=True,confirm_while_trigger=True,verify_product_weight=False,
                                 weight_guided=True,min_identity_frames=1,require_both_views=False,
                                 retain_add_candidates=True,reuse_confirmed_baseline=True)
            result.enter(event['started'],tracker)
            result.clear(event['clear_at'])
            result.capture_window(tracker,now)
            result.observe(source,packet,rows,now,buffer_token=1)
            message = result.tick(tracker,now,True)
            return dict(confirmed=bool(message and message.startswith('KẾT QUẢ')),
                        status=message or result.status,actions=result.confirmed_actions)
        def encode(rows):
            return [dict(label=names[cid],score=float(score),box=list(map(float,box))) for box,cid,score in rows]
        result = dict(model_sha256=hashlib.sha256(model.read_bytes()).hexdigest(),frame=filename,
                      original=encode(original),refined=encode(refined),original_result=check(original),
                      refined_result=check(refined),roi_invokes=owner.crop_used,
                      limitation='Frozen recorded pixels and weight history; virtual decision time, not live Pi accuracy/latency.')
        destination = args.output
        destination.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        clip.close()
        owner.close()
