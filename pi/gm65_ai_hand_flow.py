#!/usr/bin/env python3
"""Hand-assisted add/remove tracking for the 11-class SmartCart model.

The hand class is evidence that a product is being manipulated. Direction is
still decided from the product centre crossing OUT -> GATE -> CART or the
reverse path. A hand detection is never written to the cart ledger.
"""
import argparse
import json
import math
import os
from pathlib import Path
import select
import sys
import time

from ai_first_engine import Journal
from ai_only_dual_engine import DualLedger, FlowPolicy, ViewTracker
from dual_camera import DualCamera, list_cameras
from gm65_ai_backend_offline_v2 import NAMES, log


CLASS_NAMES_11 = [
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
    "tay",
]
HAND_LABEL = "tay"


def arguments():
    parser = argparse.ArgumentParser(
        description="Nhan biet them/bot hang bang huong di chuyen san pham va class tay"
    )
    parser.add_argument("--camera", default="auto", help="USB source")
    parser.add_argument("--csi-index", type=int, default=0)
    parser.add_argument("--csi-rotation", type=int, choices=(0, 90, 180, 270), default=0)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--height", type=int, default=540)
    parser.add_argument("--max-camera-skew", type=float, default=.35)
    parser.add_argument("--model", default="models/smartcart_11classes_float32.tflite")
    parser.add_argument("--mapping", default="ai_10products_mapping.json")
    parser.add_argument("--state-file", default="data/ai_hand_flow.sqlite3")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--conf", type=float, default=.55)
    parser.add_argument("--hand-conf", type=float, default=.60)
    parser.add_argument("--decision-conf", type=float, default=.82)
    parser.add_argument("--single-view-conf", type=float, default=.90)
    parser.add_argument("--single-view-wait", type=float, default=1.5)
    parser.add_argument("--hand-distance", type=float, default=.42,
                        help="Khoang cach tam chuan hoa toi da giua tay va san pham")
    parser.add_argument("--usb-entry-edge", choices=("top", "bottom", "left", "right"), default="top")
    parser.add_argument("--csi-entry-edge", choices=("top", "bottom", "left", "right"), default="top")
    parser.add_argument("--outside-depth", type=float, default=.25)
    parser.add_argument("--cart-depth", type=float, default=.65)
    parser.add_argument("--show-ai", action="store_true")
    parser.add_argument("--list-cameras", action="store_true")
    args = parser.parse_args()
    if not (0 < args.conf <= args.decision_conf <= args.single_view_conf <= 1
            and args.conf <= args.hand_conf <= 1
            and .5 <= args.single_view_wait <= 2.4
            and .1 <= args.hand_distance <= .8
            and 0 < args.outside_depth < args.cart_depth < 1):
        parser.error("Nguong confidence/depth/distance khong hop le")
    return args


def terminal_command():
    try:
        if select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.readline().strip().lower()
    except (OSError, ValueError):
        pass
    return ""


def normalize_detections(detections, names, width, height):
    return [([x / width, y / height, w / width, h / height], names[class_id], float(score))
            for (x, y, w, h), class_id, score in detections]


def box_center(box):
    return box[0] + box[2] / 2, box[1] + box[3] / 2


def boxes_intersect(first, second):
    ax1, ay1, aw, ah = first
    bx1, by1, bw, bh = second
    return ax1 <= bx1 + bw and bx1 <= ax1 + aw and ay1 <= by1 + bh and by1 <= ay1 + ah


def hand_assisted_products(detections, hand_confidence=.60, max_distance=.42):
    """Return product detections spatially associated with a detected hand."""
    hands = [(box, score) for box, label, score in detections
             if label == HAND_LABEL and score >= hand_confidence]
    if not hands:
        return []
    products = []
    for box, label, score in detections:
        if label == HAND_LABEL:
            continue
        product_center = box_center(box)
        near_hand = any(
            boxes_intersect(box, hand_box)
            or math.dist(product_center, box_center(hand_box)) <= max_distance
            for hand_box, _ in hands
        )
        if near_hand:
            products.append((box, label, score))
    return products


def draw_zones(cv2, frame, edge, outside, inside):
    height, width = frame.shape[:2]
    if edge in ("top", "bottom"):
        values = (outside * height, inside * height) if edge == "top" else (
            (1 - outside) * height, (1 - inside) * height)
        for value, color in zip(values, ((255, 120, 0), (0, 255, 255))):
            cv2.line(frame, (0, int(value)), (width, int(value)), color, 2)
    else:
        values = (outside * width, inside * width) if edge == "left" else (
            (1 - outside) * width, (1 - inside) * width)
        for value, color in zip(values, ((255, 120, 0), (0, 255, 255))):
            cv2.line(frame, (int(value), 0), (int(value), height), color, 2)


def load_catalog(path):
    mapping = json.loads(Path(path).read_text(encoding="utf-8"))["barcode_to_model_class"]
    product_names = set(CLASS_NAMES_11) - {HAND_LABEL}
    if any(label not in NAMES or label not in product_names for label in mapping.values()):
        raise ValueError("Mapping co class khong ton tai trong model 11 class")
    return {str(barcode): {"class": label, "name": NAMES[label]}
            for barcode, label in mapping.items()}


def main():
    args = arguments()
    if args.list_cameras:
        list_cameras()
        return
    Path(args.state_file).parent.mkdir(parents=True, exist_ok=True)
    lock = open(args.state_file + ".lock", "a")
    if os.name == "posix":
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    journal = Journal(args.state_file)
    latest = {"jpeg": None, "meta": None}

    def evidence(event_id, action, label, stamp, usb, csi):
        if latest["jpeg"] is None or stamp - latest["meta"]["stamp"] > 1:
            return ""
        folder = Path(args.state_file).parent / "ai_hand_flow_review"
        folder.mkdir(parents=True, exist_ok=True)
        image = folder / (event_id + ".jpg")
        image.write_bytes(latest["jpeg"])
        metadata = dict(latest["meta"], event_id=event_id, action=action, label=label,
                        usb_proposal=usb, csi_proposal=csi)
        image.with_suffix(".json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(image)

    policy = FlowPolicy(
        confidence=args.decision_conf,
        outside=args.outside_depth,
        inside=args.cart_depth,
        single_view_confidence=args.single_view_conf,
        single_view_wait=args.single_view_wait,
    )
    ledger = DualLedger(load_catalog(args.mapping), journal, policy, emit=log, evidence=evidence)
    trackers = {
        "USB": ViewTracker("USB", args.usb_entry_edge, policy),
        "CSI": ViewTracker("CSI", args.csi_entry_edge, policy),
    }
    cameras = cv2 = None
    paused = False
    last_health = ""
    log("AI HAND FLOW | TAY + HUONG DI CHUYEN | KHONG GHI CLASS TAY VAO GIO")
    log("LUAT | THEM: OUT-GATE-CART | BOT: CART-GATE-OUT | san pham phai gan tay")
    log("LENH | s: xem gio | p: pause/tiep tuc | q: luu/thoat")
    log("GIO | " + ledger.summary())
    try:
        import cv2
        from product_detector_offline import ProductDetector, draw_detections
        detector = ProductDetector(
            args.model, args.threads, args.conf, .5, class_names=CLASS_NAMES_11)
        cameras = DualCamera(args)
        rotations = {
            90: cv2.ROTATE_90_CLOCKWISE,
            180: cv2.ROTATE_180,
            270: cv2.ROTATE_90_COUNTERCLOCKWISE,
        }
        while True:
            command = terminal_command()
            if command == "q":
                break
            if command == "s":
                log("GIO | " + ledger.summary())
            elif command == "p":
                paused = not paused
                for tracker in trackers.values():
                    tracker.clear()
                log("TAM DUNG AI" if paused else "TIEP TUC AI")
            elif command:
                log("LENH | s | p | q")

            now = time.monotonic()
            error = cameras.health_error(now)
            if error:
                if error != last_health:
                    ledger.fault(error, now)
                    last_health = error
                time.sleep(.03)
                continue
            last_health = ""
            pair = cameras.read_pair()
            if pair is None:
                time.sleep(.005)
                continue

            proposals, frames, frame_meta = [], [], {}
            bad = False
            for name, packet, edge in zip(
                    ("USB", "CSI"), pair, (args.usb_entry_edge, args.csi_entry_edge)):
                frame = packet.frame.copy()
                if name == "CSI" and args.csi_rotation:
                    frame = cv2.rotate(frame, rotations[args.csi_rotation])
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                if gray.mean() < 8 or gray.std() < 2:
                    ledger.fault(name + ": anh toi/bi che", now)
                    trackers[name].clear()
                    bad = True
                    detections = []
                else:
                    detections = detector.detect(frame)
                height, width = frame.shape[:2]
                normalized = normalize_detections(detections, CLASS_NAMES_11, width, height)
                interactive = hand_assisted_products(
                    normalized, args.hand_conf, args.hand_distance)
                view_proposals = [] if paused or bad else trackers[name].update(interactive, now)
                proposals.extend(view_proposals)
                draw_detections(frame, detections, CLASS_NAMES_11)
                draw_zones(cv2, frame, edge, args.outside_depth, args.cart_depth)
                hand_seen = any(label == HAND_LABEL and score >= args.hand_conf
                                for _, label, score in normalized)
                cv2.putText(frame, f"{name} | tay={'CO' if hand_seen else 'KHONG'} | vao tu {edge}",
                            (10, 25), cv2.FONT_HERSHEY_SIMPLEX, .62, (0, 255, 255), 2)
                frames.append(cv2.resize(frame, (640, 360)))
                frame_meta[name] = dict(
                    sequence=packet.sequence,
                    arrival=packet.stamp,
                    edge=edge,
                    detections=normalized,
                    interactive_products=interactive,
                    proposals=view_proposals,
                )

            combined = cv2.hconcat(frames)
            ok, jpeg = cv2.imencode(".jpg", combined, [cv2.IMWRITE_JPEG_QUALITY, 88])
            if ok:
                latest["jpeg"] = jpeg.tobytes()
                latest["meta"] = dict(stamp=now, views=frame_meta, model=args.model)
            if not paused and not bad:
                ledger.ingest(proposals, now)
            status = "PAUSED" if paused else "HAND FLOW"
            cv2.putText(
                combined,
                f"{status} | Gio {len(ledger.state['items'])} | Xanh: NGOAI | Vang: CUA | Con lai: GIO",
                (8, 350), cv2.FONT_HERSHEY_SIMPLEX, .55, (0, 255, 255), 2)
            if args.show_ai:
                cv2.imshow("SmartCart hand flow | USB - CSI", combined)
                key = cv2.waitKey(1) & 255
                if key in (ord("q"), 27):
                    break
                if key == ord("p"):
                    paused = not paused
                    for tracker in trackers.values():
                        tracker.clear()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        ledger.fault("Loi he thong: " + str(exc), time.monotonic())
        raise
    finally:
        if cameras is not None:
            cameras.close()
        if cv2 is not None and args.show_ai:
            try:
                cv2.destroyAllWindows()
            except cv2.error:
                pass
        ledger.close()
        journal.close()
        lock.close()
        log("DA LUU | " + ledger.summary())


if __name__ == "__main__":
    main()
