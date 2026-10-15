"""Letterbox, doi toa do va NMS cho detector CAM0; khong co runner."""
import cv2
import numpy as np


def letterbox(image, size):
    height, width = image.shape[:2]
    scale = min(size / width, size / height)
    resized_width = round(width * scale)
    resized_height = round(height * scale)
    resized = cv2.resize(image, (resized_width, resized_height))

    pad_x = (size - resized_width) // 2
    pad_y = (size - resized_height) // 2
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    canvas[pad_y:pad_y + resized_height, pad_x:pad_x + resized_width] = resized
    return canvas, scale, pad_x, pad_y


def xywh_to_xyxy(boxes):
    converted = boxes.copy()
    converted[:, 0] = boxes[:, 0] - boxes[:, 2] / 2
    converted[:, 1] = boxes[:, 1] - boxes[:, 3] / 2
    converted[:, 2] = boxes[:, 0] + boxes[:, 2] / 2
    converted[:, 3] = boxes[:, 1] + boxes[:, 3] / 2
    return converted


def class_aware_nms(boxes, confidences, class_ids, conf_threshold, iou_threshold):
    selected = []
    for class_id in np.unique(class_ids):
        class_indexes = np.flatnonzero(class_ids == class_id)
        class_boxes = [boxes[index] for index in class_indexes]
        class_scores = [float(confidences[index]) for index in class_indexes]
        kept = cv2.dnn.NMSBoxes(
            class_boxes,
            class_scores,
            conf_threshold,
            iou_threshold,
        )
        for local_index in np.asarray(kept).reshape(-1):
            selected.append(int(class_indexes[int(local_index)]))
    return selected
