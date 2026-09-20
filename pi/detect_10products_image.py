import argparse
from pathlib import Path

import cv2
import numpy as np
from ai_edge_litert.interpreter import Interpreter


# Thu tu nay phai trung voi thu tu class trong data.yaml khi train YOLO.
CLASS_NAMES = [
    "BIMBIMPOCA",
    "CAFEG7",
    "coca",
    "giay kho",
    "giay uot",
    "muoi say iot",
    "pho goi",
    "sua TH",
    "sua Vina",
    "sua dac",
]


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


def capture_usb_camera(camera_index, width, height, warmup_frames):
    camera = cv2.VideoCapture(camera_index, cv2.CAP_V4L2)
    if not camera.isOpened():
        raise RuntimeError(
            f"Khong mo duoc USB camera /dev/video{camera_index}"
        )
    try:
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        frame = None
        for _ in range(max(1, warmup_frames)):
            ok, frame = camera.read()
            if not ok:
                frame = None
        if frame is None:
            raise RuntimeError(
                f"Khong doc duoc anh tu USB camera /dev/video{camera_index}"
            )
        return frame
    finally:
        camera.release()


def main():
    parser = argparse.ArgumentParser(description="Nhan dien 10 san pham tren mot anh")
    parser.add_argument(
        "--model",
        default="models/smartcart_10products_float32.tflite",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", help="Duong dan anh co san")
    source.add_argument(
        "--camera",
        type=int,
        help="Chi so USB camera, vi du 0 cho /dev/video0",
    )
    parser.add_argument("--camera-width", type=int, default=1280)
    parser.add_argument("--camera-height", type=int, default=720)
    parser.add_argument("--camera-warmup-frames", type=int, default=15)
    parser.add_argument(
        "--capture-output",
        default="",
        help="Neu dung --camera, co the luu anh goc vao duong dan nay",
    )
    parser.add_argument("--output", default="result_10products.jpg")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--iou", type=float, default=0.50)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()

    model_path = Path(args.model)
    if not model_path.is_file():
        raise FileNotFoundError(f"Khong tim thay model: {model_path}")

    if args.camera is not None:
        image = capture_usb_camera(
            args.camera,
            args.camera_width,
            args.camera_height,
            args.camera_warmup_frames,
        )
        if args.capture_output and not cv2.imwrite(args.capture_output, image):
            raise RuntimeError(f"Khong ghi duoc anh camera: {args.capture_output}")
    else:
        image = cv2.imread(args.image)
        if image is None:
            raise FileNotFoundError(f"Khong doc duoc anh: {args.image}")

    interpreter = Interpreter(model_path=str(model_path), num_threads=args.threads)
    interpreter.allocate_tensors()
    input_info = interpreter.get_input_details()[0]
    output_info = interpreter.get_output_details()[0]
    input_shape = input_info["shape"]

    # Ho tro ca NCHW [1, 3, H, W] va NHWC [1, H, W, 3].
    nchw = input_shape[1] == 3
    input_size = int(input_shape[2] if nchw else input_shape[1])
    prepared, scale, pad_x, pad_y = letterbox(image, input_size)
    tensor = cv2.cvtColor(prepared, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    if nchw:
        tensor = np.transpose(tensor, (2, 0, 1))
    tensor = np.expand_dims(tensor, axis=0).astype(input_info["dtype"])

    interpreter.set_tensor(input_info["index"], tensor)
    interpreter.invoke()
    predictions = np.squeeze(interpreter.get_tensor(output_info["index"]))
    if predictions.ndim != 2:
        raise RuntimeError(f"Output model khong hop le: shape={predictions.shape}")
    if predictions.shape[0] < predictions.shape[1]:
        predictions = predictions.T

    expected_columns = 4 + len(CLASS_NAMES)
    if predictions.shape[1] < expected_columns:
        raise RuntimeError(
            "Model khong du 10 class: "
            f"output={predictions.shape}, can it nhat {expected_columns} cot"
        )

    boxes = predictions[:, :4].copy()
    # LiteRT-Torch co the tra xywh da chuan hoa ve khoang 0..1, trong khi
    # mot so ban TFLite cu tra toa do theo pixel cua anh input.
    if boxes.size and float(np.nanmax(np.abs(boxes))) <= 2.0:
        boxes *= input_size
    scores = predictions[:, 4:expected_columns]
    class_ids = np.argmax(scores, axis=1)
    confidences = scores[np.arange(len(scores)), class_ids]

    keep = confidences >= args.conf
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
        nms_boxes.append([int(x1), int(y1), int(x2 - x1), int(y2 - y1)])

    selected = class_aware_nms(
        nms_boxes,
        confidences,
        class_ids,
        args.conf,
        args.iou,
    )

    for index in selected:
        x, y, box_width, box_height = nms_boxes[index]
        class_id = int(class_ids[index])
        confidence = float(confidences[index])
        label = f"{CLASS_NAMES[class_id]} {confidence:.2f}"
        cv2.rectangle(image, (x, y), (x + box_width, y + box_height), (0, 255, 0), 2)
        cv2.putText(
            image,
            label,
            (x, max(20, y - 8)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 255, 0),
            2,
        )
        print(
            f"DETECTED | class={CLASS_NAMES[class_id]} "
            f"| confidence={confidence:.3f}"
        )

    if not cv2.imwrite(args.output, image):
        raise RuntimeError(f"Khong ghi duoc anh ket qua: {args.output}")
    print(f"DONE | detections={len(selected)} | output={Path(args.output).resolve()}")


if __name__ == "__main__":
    main()
