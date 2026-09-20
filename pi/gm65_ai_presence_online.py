#!/usr/bin/env python3
"""Online USB cart: stable-presence AI ADD and explicitly armed GM65 REMOVE."""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import select
import sys
import time

from online_presence import OnlineJournal, backend_catalog, request_json
from urllib.parse import quote
from ai_only_presence_engine import PresenceLedger, PresencePolicy
from gm65_ai_backend_offline_v2 import Scanner, log
from gm65_ai_hand_flow import (
    HAND_LABEL,
    hand_assisted_products,
    load_catalog,
    normalize_detections,
)
from usb_camera import USBCamera, list_cameras

MODEL_CLASSES = ["BIMBIMPOCA", "CAFEG7", "coca", "giay kho", "giay uot",
                 "muoi say iot", "pho goi", "sua TH", "sua Vina", "sua dac",
                 HAND_LABEL]


def arguments():
    parser = argparse.ArgumentParser(
        description="USB: tu them san pham nhin thay; bam r de lay mon dang cam"
    )
    parser.add_argument("--backend-url", required=True)
    parser.add_argument("--session-id", default="", help="Khoa vao mot phien; bo trong de luon theo phien active frontend")
    parser.add_argument("--session-poll-seconds", type=float, default=2.0,
                        help="Chu ky kiem tra phien frontend khi khong dung --session-id")
    parser.add_argument("--camera", default="auto")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--model", default="models/best_4.tflite")
    parser.add_argument("--mapping", default="ai_10products_mapping.json")
    parser.add_argument("--state-file", default="")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument(
        "--port",
        default="/dev/serial/by-id/usb-USBKey_Chip_USBKey_Module_202730041341-if00",
    )
    parser.add_argument("--baud", type=int, default=9600)
    parser.add_argument("--dedupe-seconds", type=float, default=2.0)
    parser.add_argument("--scan-timeout", type=float, default=15.0)
    parser.add_argument("--conf", type=float, default=.55)
    parser.add_argument("--add-conf", type=float, default=.88)
    parser.add_argument("--remove-conf", type=float, default=.88)
    parser.add_argument("--hand-conf", type=float, default=.55)
    parser.add_argument("--hand-distance", type=float, default=.45)
    parser.add_argument(
        "--display-product-conf",
        type=float,
        default=.80,
        help="Chi ve box san pham dat confidence nay; tay dung hand-conf",
    )
    parser.add_argument(
        "--remove-memory",
        type=float,
        default=1.2,
        help="So giay ghi nho mon vua o gan tay khi box bi che/mat",
    )
    parser.add_argument(
        "--remove-label-frames",
        type=int,
        default=3,
        help="So frame lien tiep cung nhan truoc khi khoa mon can lay",
    )
    parser.add_argument("--stable-frames", type=int, default=1,
                        help="So frame AI lien tiep de ADD; 1 = them ngay")
    parser.add_argument("--startup-clear-frames", type=int, default=1,
                        help="So frame gio trong khi khoi dong; 1 = san sang ngay")
    parser.add_argument("--show-ai", action="store_true")
    parser.add_argument("--list-cameras", action="store_true")
    args = parser.parse_args()
    if not (0 < args.conf <= args.add_conf <= 1
            and 0 < args.conf <= args.remove_conf <= 1
            and args.conf <= args.hand_conf <= 1
            and args.conf <= args.display_product_conf <= 1
            and .1 <= args.hand_distance <= .8
            and .3 <= args.remove_memory <= 3
            and 2 <= args.remove_label_frames <= 10
            and args.baud > 0
            and args.dedupe_seconds >= 0
            and .5 <= args.session_poll_seconds <= 30
            and 3 <= args.scan_timeout <= 60
            and args.stable_frames >= 1
            and args.startup_clear_frames >= 1):
        parser.error("Nguong confidence/distance/frame khong hop le")
    return args


def terminal_command():
    try:
        if select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.readline().strip().lower()
    except (OSError, ValueError):
        pass
    return ""


def presence_values(detections):
    """Convert normalized boxes to PresenceLedger tuples; never include hand."""
    return [(label, score, box[2] * box[3])
            for box, label, score in detections if label != HAND_LABEL]


@dataclass
class RemovalCandidateMemory:
    timeout: float = 1.2
    confirm_frames: int = 3
    candidate: tuple | None = None
    last_seen: float = -1e9
    pending_label: str | None = None
    pending_value: tuple | None = None
    pending_frames: int = 0

    def clear(self):
        self.candidate = None
        self.last_seen = -1e9
        self.pending_label = None
        self.pending_value = None
        self.pending_frames = 0

    def update(self, held_products, now):
        """Latch the strongest hand-associated item across brief occlusion."""
        if held_products:
            strongest = max(held_products, key=lambda row: row[1] * row[2])
            label = strongest[0]
            if self.candidate is not None:
                # Once confirmed, a flickering competing class cannot replace
                # the item selected for this explicitly armed REMOVE action.
                if label == self.candidate[0]:
                    self.candidate = strongest
                    self.last_seen = now
            elif label == self.pending_label:
                self.pending_value = strongest
                self.pending_frames += 1
            else:
                self.pending_label = label
                self.pending_value = strongest
                self.pending_frames = 1
            if self.candidate is None and self.pending_frames >= self.confirm_frames:
                self.candidate = self.pending_value
                self.last_seen = now
        elif self.candidate is None:
            # Confirmation frames must be consecutive; a missed frame breaks
            # an unconfirmed, potentially false label streak.
            self.pending_label = None
            self.pending_value = None
            self.pending_frames = 0
        if self.candidate is not None and now - self.last_seen <= self.timeout:
            return [self.candidate]
        if self.candidate is not None:
            self.clear()
        return []


def main():
    args = arguments()
    if args.list_cameras:
        list_cameras()
        return
    import hashlib
    backend_url = args.backend_url.rstrip("/")
    fixed_session = args.session_id.strip()
    follow_frontend_session = not fixed_session
    session = fixed_session or request_json(backend_url, "GET", "/api/v1/sessions/active")["id"]
    requested_state_file = args.state_file
    catalog = backend_catalog(backend_url, load_catalog(args.mapping))
    latest = {"jpeg": None, "meta": None}

    def save_evidence(event_id, action, label, stamp):
        if latest["jpeg"] is None or stamp - latest["meta"]["stamp"] > 1:
            return ""
        folder = Path(state_file).parent / "ai_hand_presence_usb_review"
        folder.mkdir(parents=True, exist_ok=True)
        image = folder / (event_id + ".jpg")
        image.write_bytes(latest["jpeg"])
        metadata = dict(latest["meta"], event_id=event_id, action=action, label=label)
        image.with_suffix(".json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(image)

    policy = PresencePolicy(
        stable_frames=args.stable_frames,
        add_confidence=args.add_conf,
        remove_confidence=args.remove_conf,
    )

    def state_file_for(session_id):
        key = hashlib.sha256((backend_url + "|" + session_id).encode()).hexdigest()[:24]
        if not requested_state_file:
            return "data/online_" + key + ".sqlite3"
        requested = Path(requested_state_file)
        return str(requested.with_name(requested.stem + "_" + key + requested.suffix))

    def open_binding(session_id):
        path = state_file_for(session_id)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        binding_lock = open(path + ".lock", "a")
        if os.name == "posix":
            import fcntl
            fcntl.flock(binding_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            binding_journal = OnlineJournal(path, backend_url, session_id, catalog, emit=log)
            binding_ledger = PresenceLedger(
                catalog, binding_journal, policy, emit=log, evidence=save_evidence,
                require_remove_scan=True, remove_scan_timeout=args.scan_timeout)
            binding_ledger.state["session_id"] = session_id
            binding_journal.save(binding_ledger.state, [])
            previous = binding_journal.db.execute(
                'SELECT body FROM events ORDER BY rowid DESC LIMIT 1').fetchone()
            if previous and json.loads(previous[0]).get('action') == 'remove':
                binding_ledger.add_suppressed[json.loads(previous[0])['label']] = 0
            return path, binding_lock, binding_journal, binding_ledger, bool(binding_ledger.state["items"])
        except BaseException:
            binding_lock.close()
            raise

    state_file, lock, journal, ledger, armed = open_binding(session)
    log("ONLINE | SESSION " + session + " | Chi doi gio sau BACKEND ACCEPTED")
    remove_memory = RemovalCandidateMemory(
        timeout=args.remove_memory,
        confirm_frames=args.remove_label_frames,
    )
    scanner = Scanner(args)
    camera = cv2 = None
    paused = False
    clear_frames = 0
    last_health = ""
    last_session_error = ""
    next_session_poll = 0.0
    log("AI PRESENCE + GM65 | AI CHI THEM | QUET GM65 = BOT NGAY")
    log("LENH | s: xem gio | p: pause | q: luu/thoat")
    log("GIO | " + ledger.summary())
    if not armed:
        log("KHOI TAO | Lay het san pham ra de camera xac nhan gio trong")
    try:
        import cv2
        from product_detector_offline import ProductDetector, draw_detections
        detector = ProductDetector(
            args.model, args.threads, args.conf, .5, class_names=MODEL_CLASSES)
        camera = USBCamera(args)
        while True:
            now = time.monotonic()
            if follow_frontend_session and now >= next_session_poll:
                next_session_poll = now + args.session_poll_seconds
                try:
                    frontend_session = request_json(
                        backend_url, "GET", "/api/v1/sessions/active")["id"]
                    if frontend_session != session:
                        old_session = session
                        # Never move state or pending decisions between sessions.
                        new_state_file, new_lock, new_journal, new_ledger, new_armed = open_binding(frontend_session)
                        ledger.close()
                        journal.close()
                        lock.close()
                        session = frontend_session
                        state_file, lock = new_state_file, new_lock
                        journal, ledger, armed = new_journal, new_ledger, new_armed
                        clear_frames = 0
                        log("CHUYEN SESSION | " + old_session + " -> " + session
                            + " | Khong mang gio cu sang phien moi")
                    last_session_error = ""
                except Exception as exc:
                    message = str(exc)
                    if message != last_session_error:
                        log("SESSION | Khong lay duoc phien frontend; giu " + session
                            + " | " + message)
                        last_session_error = message
            command = terminal_command()
            if command == "q":
                break
            if command == "s":
                log("GIO | " + ledger.summary())
            elif command == "p":
                paused = not paused
                ledger.streak = None
                ledger.streak_frames = 0
                log("PAUSED" if paused else "AI TIEP TUC")
            elif command:
                log("LENH | s | p | q")

            now = time.monotonic()
            ledger.tick(now)
            scanned = scanner.read(now)
            if scanned and not paused:
                ledger.remove_by_barcode(scanned, now)
            error = camera.health_error(now)
            if error:
                if error != last_health:
                    log("TAM DUNG | " + error + " | Gio khong doi")
                    last_health = error
                ledger.streak = None
                ledger.streak_frames = 0
                time.sleep(.03)
                continue
            last_health = ""
            packet = camera.read_packet()
            if packet is None:
                time.sleep(.005)
                continue
            frame = packet.frame.copy()
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            bad = gray.mean() < 8 or gray.std() < 2
            detections = [] if bad else detector.detect(frame)
            height, width = frame.shape[:2]
            now = time.monotonic()
            if now - packet.stamp > 1.0:
                bad = True
            normalized = normalize_detections(detections, MODEL_CLASSES, width, height)
            all_products = presence_values(normalized)
            # Low-confidence product guesses are kept available for hand/remove
            # reasoning, but must not prevent an actually empty basket from
            # completing startup. The display can hide those guesses, so using
            # all_products here previously left the UI stuck at 0/N.
            startup_products = [row for row in all_products
                                if row[1] >= args.add_conf]
            held_products_now = presence_values(hand_assisted_products(
                normalized, args.hand_conf, args.hand_distance))
            hand_seen = any(label == HAND_LABEL and score >= args.hand_conf
                            for _, label, score in normalized)

            # The new model detects hands for preview/evidence.  GM65 remains
            # the sole REMOVE authority, so a hand detection never changes the cart.
            remove_memory.clear()
            # ADD follows stable product presence and does not require a hand.
            # GM65 is the sole REMOVE authority in this runner.
            observed = all_products
            if bad or paused:
                ledger.streak = None
                ledger.streak_frames = 0
                clear_frames = 0
            elif not armed:
                if not startup_products:
                    clear_frames += 1
                    if clear_frames >= args.startup_clear_frames:
                        armed = True
                        log("SAN SANG | Gio trong da xac nhan | THEM tu dong")
                else:
                    clear_frames = 0

            display_detections = [
                detection for detection in detections
                if float(detection[2]) >= (
                    args.hand_conf
                    if MODEL_CLASSES[int(detection[1])] == HAND_LABEL
                    else args.display_product_conf
                )
            ]
            draw_detections(frame, display_detections, MODEL_CLASSES)
            mode = "PAUSED" if paused else "ADD AUTO | GM65 REMOVE"
            if not armed:
                mode = f"CHO GIO TRONG {clear_frames}/{args.startup_clear_frames}"
            cv2.putText(frame, f"USB | ONLINE | {mode}",
                        (10, 25), cv2.FONT_HERSHEY_SIMPLEX, .62, (0, 255, 255), 2)
            cv2.putText(frame, f"Gio {len(ledger.state['items'])} | GM65: bot hang",
                        (8, height - 15), cv2.FONT_HERSHEY_SIMPLEX, .60, (0, 255, 255), 2)
            latest["jpeg"] = None
            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
            if ok:
                latest["jpeg"] = jpeg.tobytes()
                latest["meta"] = dict(
                    stamp=now,
                    model=args.model,
                    sequence=packet.sequence,
                    arrival=packet.stamp,
                    detections=normalized,
                    hand_seen=hand_seen,
                    held_products_now=held_products_now,
                    remembered_remove=remove_memory.candidate,
                    mode=mode,
                )
            if armed and not paused and not bad:
                ledger.observe({"USB": observed}, time.monotonic())
            if args.show_ai:
                cv2.imshow("SmartCart ONLINE | USB AI + GM65", frame)
                key = cv2.waitKey(1) & 255
                if key in (ord("q"), 27):
                    break
                if key == ord("p"):
                    paused = not paused
                    ledger.streak = None
                    ledger.streak_frames = 0
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        log("TAM DUNG ONLINE | " + str(exc) + " | Kiem tra backend; khoi dong lai de phuc hoi giao dich")
        raise
    finally:
        if camera is not None:
            camera.close()
        scanner.close()
        if cv2 is not None and args.show_ai:
            try:
                cv2.destroyAllWindows()
            except cv2.error:
                pass
        ledger.close()
        journal.close()
        lock.close()
        log("DA DUNG | Gio da xac nhan duoc luu; giao dich chua ro ket qua se phuc hoi khi chay lai")


if __name__ == "__main__":
    main()
