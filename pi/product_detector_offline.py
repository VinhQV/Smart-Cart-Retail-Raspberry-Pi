import argparse
import time
from pathlib import Path

import cv2
import numpy as np
from ai_edge_litert.interpreter import Interpreter
from model_contract import check_metadata, encode_input, decode_output, prediction_rows

from detect_10products_image import (
    CLASS_NAMES,
    class_aware_nms,
    letterbox,
    xywh_to_xyxy,
)


class ProductDetector:
    def __init__(self, model_path, threads, conf_threshold, iou_threshold, class_names=None):
        self.class_names = list(class_names or CLASS_NAMES)
        self.metadata = check_metadata(model_path, self.class_names)
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        self.interpreter = Interpreter(model_path=str(model_path), num_threads=threads)
        self.interpreter.allocate_tensors()
        if len(self.interpreter.get_input_details()) != 1 or len(self.interpreter.get_output_details()) != 1:
            raise ValueError('Can model 1 input, 1 raw output')
        self.input_info = self.interpreter.get_input_details()[0]
        self.output_info = self.interpreter.get_output_details()[0]

        input_shape = self.input_info["shape"]
        if len(input_shape) != 4 or input_shape[0] != 1:
            raise ValueError('Input phai la anh batch 1')
        self.nchw = input_shape[1] == 3
        self.input_size = int(input_shape[2] if self.nchw else input_shape[1])
        spatial = list(input_shape[2:4] if self.nchw else input_shape[1:3])
        channels = input_shape[1] if self.nchw else input_shape[3]
        if channels != 3 or spatial[0] != spatial[1] or spatial != self.metadata.get('imgsz'):
            raise ValueError('Kich thuoc input khong khop metadata RGB vuong')
        print(f'MODEL | {model_path} | size={self.input_size} | input={self.input_info["dtype"]} | output={self.output_info["dtype"]}',flush=True)

    def detect(self, image):
        prepared, scale, pad_x, pad_y = letterbox(image, self.input_size)
        tensor = cv2.cvtColor(prepared, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        if self.nchw:
            tensor = np.transpose(tensor, (2, 0, 1))
        tensor = encode_input(np.expand_dims(tensor, axis=0), self.input_info)

        self.interpreter.set_tensor(self.input_info["index"], tensor)
        self.interpreter.invoke()
        predictions = prediction_rows(decode_output(
            self.interpreter.get_tensor(self.output_info["index"]), self.output_info), len(self.class_names))
        expected_columns = 4 + len(self.class_names)

        boxes = predictions[:, :4].copy()
        if boxes.size and float(np.nanmax(np.abs(boxes))) <= 2.0:
            boxes *= self.input_size

        scores = predictions[:, 4:expected_columns]
        class_ids = np.argmax(scores, axis=1)
        confidences = scores[np.arange(len(scores)), class_ids]

        keep = confidences >= self.conf_threshold
        boxes = xywh_to_xyxy(boxes[keep])
        confidences = confidences[keep]
        class_ids = class_ids[keep]

        boxes[:, [0, 2]] = (boxes[:, [0, 2]] - pad_x) / scale
        boxes[:, [1, 3]] = (boxes[:, [1, 3]] - pad_y) / scale
        height, width = image.shape[:2]
        boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0, width - 1)
        boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0, height - 1)

        nms_boxes = []
        for x1, y1, x2, y2 in boxes:
            nms_boxes.append(
                [int(x1), int(y1), int(x2 - x1), int(y2 - y1)]
            )

        selected = class_aware_nms(
            nms_boxes,
            confidences,
            class_ids,
            self.conf_threshold,
            self.iou_threshold,
        )
        return [
            (nms_boxes[index], int(class_ids[index]), float(confidences[index]))
            for index in selected
        ]


def draw_detections(frame, detections, class_names=None):
    names = class_names or CLASS_NAMES
    for (x, y, width, height), class_id, confidence in detections:
        label = f"{names[class_id]} {confidence:.2f}"
        cv2.rectangle(frame, (x, y), (x + width, y + height), (0, 255, 0), 2)
        cv2.putText(
            frame,
            label,
            (x, max(20, y - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 255, 0),
            2,
        )

