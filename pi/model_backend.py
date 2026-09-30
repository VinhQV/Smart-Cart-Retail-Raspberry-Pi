"""Small detection adapters for a YOLO11 PyTorch or raw LiteRT export."""

import json
import zipfile
from pathlib import Path

import cv2
import numpy as np


def _labels(value):
    if isinstance(value, dict):
        return [value.get(str(i), value.get(i)) for i in range(len(value))]
    return list(value)


def draw_detections(frame, detections):
    annotated = frame.copy()
    for label, score, box in detections:
        x1, y1, x2, y2 = [int(v) for v in box]
        color = (255, 255, 0) if label.casefold() == "tay" else (0, 255, 0)
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
        cv2.putText(annotated, f"{label} {score:.2f}", (x1, max(20, y1 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)
    return annotated


class TorchDetector:
    def __init__(self, path):
        from ultralytics import YOLO
        self.model = YOLO(str(path))
        self.names = _labels(self.model.names)

    def detect(self, frame, imgsz, conf):
        result = self.model.predict(frame, imgsz=imgsz, conf=conf, verbose=False)[0]
        detections = []
        if result.boxes is not None:
            for item in result.boxes:
                class_id = int(item.cls.item())
                detections.append((self.names[class_id], float(item.conf.item()),
                                   item.xyxy[0].cpu().numpy()))
        return detections


def _dequantize(values, detail):
    if not np.issubdtype(values.dtype, np.integer):
        return values.astype(np.float32)
    if len(detail.get("quantization_parameters", {}).get("scales", [])) > 1:
        raise ValueError("Chua ho tro output per-axis quantization")
    scale, zero = detail.get("quantization", (0, 0))
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("Output integer thieu quantization scale")
    return (values.astype(np.float32) - zero) * scale


def _quantize(values, detail):
    dtype = np.dtype(detail["dtype"])
    if np.issubdtype(dtype, np.floating):
        return values.astype(dtype)
    if len(detail.get("quantization_parameters", {}).get("scales", [])) > 1:
        raise ValueError("Chua ho tro input per-axis quantization")
    scale, zero = detail.get("quantization", (0, 0))
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("Input integer thieu quantization scale")
    limits = np.iinfo(dtype)
    return np.clip(np.rint(values / scale + zero), limits.min, limits.max).astype(dtype)


class LiteRTDetector:
    def __init__(self, path, threads=4):
        try:
            from ai_edge_litert.interpreter import Interpreter
        except ImportError as exc:
            raise RuntimeError("Can ai-edge-litert; dung Python trong ~/smartcart-litert/.venv") from exc
        if not zipfile.is_zipfile(path):
            raise ValueError("Model TFLite thieu metadata; khong the xac minh nhan")
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("metadata.json")
            if info.file_size > 1_000_000:
                raise ValueError("Metadata qua lon")
            metadata = json.loads(archive.read(info))
        self.names = _labels(metadata.get("names", []))
        if metadata.get("task") != "detect" or metadata.get("end2end", False):
            raise ValueError("Can YOLO detect raw output, khong phai NMS/end2end")
        self.interpreter = Interpreter(model_path=str(path), num_threads=threads)
        self.interpreter.allocate_tensors()
        inputs = self.interpreter.get_input_details()
        outputs = self.interpreter.get_output_details()
        if len(inputs) != 1 or len(outputs) != 1:
            raise ValueError("Can 1 input va 1 raw output")
        self.input_info = inputs[0]
        self.output_info = outputs[0]
        shape = list(self.input_info["shape"])
        if len(shape) != 4 or shape[0] != 1:
            raise ValueError(f"Input shape khong ho tro: {shape}")
        self.nchw = shape[1] == 3
        dims = shape[2:4] if self.nchw else shape[1:3]
        channels = shape[1] if self.nchw else shape[3]
        if channels != 3 or dims[0] != dims[1]:
            raise ValueError(f"Can model RGB input vuong: {shape}")
        self.size = int(dims[0])
        if metadata.get("imgsz") not in (None, self.size, [self.size, self.size]):
            raise ValueError("Metadata imgsz khong khop tensor input")

    def detect(self, frame, imgsz, conf):
        if imgsz != self.size:
            raise ValueError(f"Model TFLite can imgsz={self.size}, nhan {imgsz}")
        height, width = frame.shape[:2]
        scale = min(self.size / width, self.size / height)
        new_w, new_h = round(width * scale), round(height * scale)
        pad_x, pad_y = (self.size - new_w) // 2, (self.size - new_h) // 2
        canvas = np.full((self.size, self.size, 3), 114, dtype=np.uint8)
        canvas[pad_y:pad_y + new_h, pad_x:pad_x + new_w] = cv2.resize(frame, (new_w, new_h))
        values = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        if self.nchw:
            values = np.transpose(values, (2, 0, 1))
        tensor = _quantize(values[None, ...], self.input_info)
        self.interpreter.set_tensor(self.input_info["index"], tensor)
        self.interpreter.invoke()
        raw = _dequantize(self.interpreter.get_tensor(self.output_info["index"]), self.output_info)
        if not np.all(np.isfinite(raw)) or raw.ndim != 3 or raw.shape[0] != 1:
            raise ValueError(f"Output YOLO khong hop le: {raw.shape}")
        columns = len(self.names) + 4
        rows = raw[0].T if raw.shape[1] == columns else raw[0]
        if rows.ndim != 2 or rows.shape[1] != columns:
            raise ValueError(f"Output {raw.shape} khong khop {len(self.names)} class")
        boxes = rows[:, :4].copy()
        if boxes.size and float(np.max(np.abs(boxes))) <= 2.0:
            boxes *= self.size
        scores = rows[:, 4:]
        class_ids = np.argmax(scores, axis=1)
        confidence = scores[np.arange(len(scores)), class_ids]
        keep = confidence >= conf
        boxes, class_ids, confidence = boxes[keep], class_ids[keep], confidence[keep]
        if len(boxes) == 0:
            return []
        xyxy = np.empty_like(boxes)
        xyxy[:, 0] = (boxes[:, 0] - boxes[:, 2] / 2 - pad_x) / scale
        xyxy[:, 1] = (boxes[:, 1] - boxes[:, 3] / 2 - pad_y) / scale
        xyxy[:, 2] = (boxes[:, 0] + boxes[:, 2] / 2 - pad_x) / scale
        xyxy[:, 3] = (boxes[:, 1] + boxes[:, 3] / 2 - pad_y) / scale
        xyxy[:, [0, 2]] = np.clip(xyxy[:, [0, 2]], 0, width - 1)
        xyxy[:, [1, 3]] = np.clip(xyxy[:, [1, 3]], 0, height - 1)
        result = []
        for class_id in np.unique(class_ids):
            indices = np.flatnonzero(class_ids == class_id)
            nms_boxes = [[int(x1), int(y1), int(max(0, x2 - x1)), int(max(0, y2 - y1))]
                         for x1, y1, x2, y2 in xyxy[indices]]
            chosen = cv2.dnn.NMSBoxes(nms_boxes, confidence[indices].tolist(), conf, 0.5)
            for local_index in np.asarray(chosen).reshape(-1):
                index = indices[int(local_index)]
                result.append((self.names[int(class_ids[index])], float(confidence[index]), xyxy[index]))
        return result


def load_detector(path, threads=4):
    path = Path(path)
    if path.suffix.lower() == ".tflite":
        return LiteRTDetector(path, threads=threads)
    if path.suffix.lower() == ".pt":
        return TorchDetector(path)
    raise ValueError("Model phai la .pt hoac .tflite")
