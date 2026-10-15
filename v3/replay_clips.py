"""Inspect saved passage images with the actual model, without GPIO/cameras."""
import argparse
import json
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'pi'))


def images(directory,limit):
    # Only inspect recorded frame paths inside their own event folder.
    count = 0
    for report_path in sorted(directory.rglob('event.json')):
        report = json.loads(report_path.read_text(encoding='utf-8'))
        for row in report.get('frames',[]):
            path = (report_path.parent/row['file']).resolve()
            if path.parent != report_path.parent.resolve() or not path.is_file():
                continue
            yield report_path,row,path
            count += 1
            if count >= limit:
                return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--model',type=Path,default=ROOT/'pi/models/gate_v3_5products_320.tflite')
    parser.add_argument('--max-images',type=int,default=120)
    parser.add_argument('--confidence',type=float,default=.4)
    parser.add_argument('--nms',type=float,default=.5)
    parser.add_argument('--output',type=Path,default=ROOT/'output/v3_replay_report.json')
    args = parser.parse_args()
    if not args.directory.is_dir() or not 1 <= args.max_images <= 500:
        parser.error('Existing clip directory and --max-images 1..500 required')
    import cv2
    from cart_detector import ProductDetector
    from model_labels import load_model_labels
    cv2.setNumThreads(1)
    names = load_model_labels(args.model)
    model_sha256 = hashlib.sha256(args.model.read_bytes()).hexdigest()
    print(f'REPLAY MODEL | SHA256={model_sha256}',flush=True)
    detector = ProductDetector(args.model,2,args.confidence,args.nms,class_names=names)
    results = []
    for report_path,row,path in images(args.directory,args.max_images):
        image = cv2.imread(str(path))
        if image is None:
            raise RuntimeError(f'Cannot read saved frame: {path}')
        detections = detector.detect(image)
        labels = [dict(label=names[class_id],score=score,box=box) for box,class_id,score in detections]
        results.append(dict(event=str(report_path),file=str(path),source=row.get('source'),
                            stamp=row.get('stamp'),detections=labels))
        print(f"REPLAY | {report_path.parent.name}/{path.name} | "
              + (', '.join(f"{item['label']} {item['score']:.3f}" for item in labels) or 'no detection'),flush=True)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(dict(model=str(args.model),sha256=model_sha256,labels=names,
                                         confidence=args.confidence,nms=args.nms,frames=results),
                                     ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'Replayed {len(results)} saved frames; report: {args.output}',flush=True)


if __name__ == '__main__':
    main()
