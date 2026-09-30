"""Event-driven AI preview without extra model inference."""

import time
import unicodedata

import cv2
import numpy as np

from gm65_ai_hand_flow import CLASS_NAMES_11


def display_text(value):
    """OpenCV's built-in font does not support Vietnamese glyphs."""
    normalized = unicodedata.normalize("NFKD", str(value))
    return normalized.replace("đ", "d").replace("Đ", "D").encode("ascii", "ignore").decode()


def put_fitted(frame, value, origin, width, color=(255, 255, 255), scale=.56):
    value = display_text(value)
    while value and cv2.getTextSize(value, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)[0][0] > width:
        value = value[:-1]
    cv2.putText(frame, value, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1,
                cv2.LINE_AA)


class PreviewState:
    LIVE_SIZE = (640, 480)
    AI_SIZE = (480, 360)

    def __init__(self, catalog, cart_conf, gate_conf):
        self.catalog = catalog
        self.cart_conf = cart_conf
        self.gate_conf = gate_conf
        self.samples = {"cart": None, "gate": None}
        self.gate_best_score = -1.0
        self.event_id = ""
        self.last_action = None
        self.last_name = ""
        self.last_source = ""
        self.last_display_at = 0.0
        self.event_status = ""

    def begin_event(self):
        self.event_id = ""
        self.samples = {"cart": None, "gate": None}
        self.gate_best_score = -1.0
        self.event_status = ""

    def reset_session(self):
        self.begin_event()
        self.last_action = None
        self.last_name = ""
        self.last_source = ""

    def _save(self, camera, packet, detections, labels, threshold):
        frame = cv2.resize(packet.frame, self.AI_SIZE, interpolation=cv2.INTER_AREA)
        sx = self.AI_SIZE[0] / packet.frame.shape[1]
        sy = self.AI_SIZE[1] / packet.frame.shape[0]
        best_label = "none"
        best_score = 0.0
        for label, score, box, is_hand in labels(detections):
            if score > best_score and not is_hand:
                best_label, best_score = label, score
            x1, y1, x2, y2 = box
            color = ((255, 255, 0) if is_hand else
                     (0, 220, 0) if score >= threshold else (0, 170, 255))
            left = max(0, min(self.AI_SIZE[0] - 1, round(x1 * sx)))
            top = max(0, min(self.AI_SIZE[1] - 1, round(y1 * sy)))
            right = max(0, min(self.AI_SIZE[0] - 1, round(x2 * sx)))
            bottom = max(0, min(self.AI_SIZE[1] - 1, round(y2 * sy)))
            cv2.rectangle(frame, (left, top), (right, bottom), color, 2)
            put_fitted(frame, f"{label} {score:.2f}", (left, max(18, top - 5)),
                       self.AI_SIZE[0] - left - 5, color, .43)
        self.samples[camera] = (frame, packet.stamp, best_label, best_score)

    def cart_sample(self, packet, detections):
        def rows(items):
            for (x, y, width, height), class_id, score in items:
                if 0 <= class_id < len(CLASS_NAMES_11):
                    yield CLASS_NAMES_11[class_id], score, (x, y, x + width, y + height), False
        self._save("cart", packet, detections, rows, self.cart_conf)

    def gate_sample(self, packet, detections):
        score = max((confidence for label, confidence, _ in detections
                     if label.casefold() != "tay"), default=0.0)
        if score < self.gate_best_score:
            return
        self.gate_best_score = score

        def rows(items):
            for label, confidence, box in items:
                yield label, confidence, box, label.casefold() == "tay"
        self._save("gate", packet, detections, rows, self.gate_conf)

    def confirmed(self, action, barcode, response, source="AI"):
        if response["decision"] == "accepted":
            self.last_action = action.upper()
            self.last_name = self.catalog.get(barcode, {}).get("name", barcode)
            self.last_source = source

    def render(self, camera, packet, fps, event_state, now):
        canvas = np.zeros((480, 1120, 3), dtype=np.uint8)
        if packet is not None:
            if packet.frame.shape[:2] == (480, 640):
                canvas[:, :640] = packet.frame
            else:
                canvas[:, :640] = cv2.resize(packet.frame, self.LIVE_SIZE)
        cv2.rectangle(canvas, (0, 0), (640, 36), (0, 0, 0), -1)
        put_fitted(canvas, f"CAM{0 if camera == 'cart' else 2} LIVE | {fps:.1f} FPS",
                   (10, 25), 620, scale=.7)

        sample = self.samples[camera]
        if sample is None:
            put_fitted(canvas, "AI waits for ToF event", (665, 185), 445, scale=.7)
        else:
            frame, stamp, label, score = sample
            canvas[:360, 640:] = frame
            cv2.rectangle(canvas, (640, 0), (1120, 34), (0, 0, 0), -1)
            age = max(0.0, now - stamp)
            put_fitted(canvas, f"AI SNAPSHOT | {age:.1f}s ago | {self.event_id}",
                       (650, 24), 460, scale=.55)
            put_fitted(canvas, f"DETECTED: {label} {score:.2f}", (650, 385), 460,
                       scale=.57)

        action = (f"LAST CONFIRMED: {self.last_action} ({self.last_source})"
                  if self.last_action else "LAST CONFIRMED: none")
        color = ((0, 220, 0) if self.last_action == "ADD" else (0, 170, 255)
                 if self.last_action == "REMOVE" else (200, 200, 200))
        put_fitted(canvas, action, (650, 413), 460, color)
        if self.last_name:
            put_fitted(canvas, self.last_name, (650, 439), 460, color)
        put_fitted(canvas, f"STATE: {self.event_status or event_state}", (650, 465), 460,
                   (200, 200, 200))
        return canvas

    def show(self, cart_packet, cart_fps, gate_packet, gate_fps, event_state, now):
        if now - self.last_display_at < 1 / 15:
            return
        self.last_display_at = now
        cv2.imshow("SmartCart V2 - full cart", self.render(
            "cart", cart_packet, cart_fps, event_state, now))
        cv2.imshow("SmartCart V2 - rim", self.render(
            "gate", gate_packet, gate_fps, event_state, now))
