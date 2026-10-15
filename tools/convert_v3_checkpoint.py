"""Convert an explicitly supplied YOLO11 checkpoint on Linux, never train it."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import time
import zipfile

NAMES=['BIMBIMPOCA','CAFEG7','giay uot','sua Vina','sua dac','tay']


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    import torch
    import ultralytics
    import numpy as np
    from ultralytics import YOLO
    torch.set_num_threads(3)
    model=YOLO(args.checkpoint)
    names=[model.names[i] for i in range(len(model.names))]
    if names!=NAMES or model.task!='detect':
        raise ValueError('Checkpoint class order/task differs from V3 final')
    if getattr(model.model,'end2end',False):
        raise ValueError('V3 final requires raw YOLO predictions')
    started=time.monotonic()
    exported=Path(model.export(format='litert',imgsz=320,batch=1,quantize=32,
                               device='cpu',nms=None))
    from ai_edge_litert.interpreter import Interpreter
    interpreter=Interpreter(model_path=str(exported),num_threads=3)
    interpreter.allocate_tensors()
    inputs,outputs=interpreter.get_input_details(),interpreter.get_output_details()
    if len(inputs)!=1 or len(outputs)!=1:
        raise ValueError('Model must have one input and one raw output')
    inp,out=inputs[0],outputs[0]
    if (list(inp['shape']) not in ([1,3,320,320],[1,320,320,3])
            or inp['dtype']!=np.float32 or out['dtype']!=np.float32
            or list(out['shape']) not in ([1,10,2100],[1,2100,10])):
        raise ValueError('Unexpected final model tensor contract')
    interpreter.set_tensor(inp['index'],np.zeros(inp['shape'],dtype=np.float32))
    interpreter.invoke()
    raw=interpreter.get_tensor(out['index'])
    if not np.isfinite(raw).all():raise ValueError('Nonfinite output from exported model')
    with zipfile.ZipFile(exported) as archive:
        metadata=json.loads(archive.read('metadata.json'))
    labels=metadata['names']
    if isinstance(labels,dict):labels=[labels[str(i)] for i in range(len(labels))]
    if labels!=names or metadata.get('imgsz')!=[320,320] or metadata.get('end2end',False):
        raise ValueError('Export metadata mismatch')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(exported,args.output)
    report=dict(checkpoint=str(args.checkpoint),checkpoint_sha256=hashlib.sha256(args.checkpoint.read_bytes()).hexdigest(),
        model=str(args.output),model_sha256=hashlib.sha256(args.output.read_bytes()).hexdigest(),
        class_names=names,input_shape=inp['shape'].tolist(),output_shape=out['shape'].tolist(),
        input_dtype=str(inp['dtype']),output_dtype=str(out['dtype']),zero_invoke_finite=True,
        ultralytics=ultralytics.__version__,torch=torch.__version__,python=platform.python_version(),
        platform=platform.platform(),export_seconds=time.monotonic()-started,
        limitation='Conversion and CPU invoke only; not a Pi latency or real-cart accuracy measurement.')
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':main()
