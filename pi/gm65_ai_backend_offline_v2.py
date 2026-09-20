#!/usr/bin/env python3
"""Offline AI-first runner. Persistent local cart; no backend calls."""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import select
import sys
import time
from ai_first_engine import Engine, Journal, Policy

NAMES = {'BIMBIMPOCA': 'Snack Poca', 'CAFEG7': 'Ca phe G7', 'coca': 'Coca-Cola',
         'giay kho': 'Khan giay Premier', 'giay uot': 'Khan uot Puri',
         'muoi say iot': 'Muoi Sosal', 'pho goi': 'Pho Vifon',
         'sua TH': 'Sua TH', 'sua Vina': 'Sua Vinamilk', 'sua dac': 'Sua dac Ong Tho'}

def log(message):
    print(time.strftime('%H:%M:%S')+' | '+message, flush=True)

class Scanner:
    def __init__(self, args):
        self.args, self.device = args, None
        self.next_connect = self.last_byte = 0.
        self.buffer, self.lines = bytearray(), deque()
        self.last, self.warned = ('', 0.), False

    def read(self, now):
        try:
            import serial
            from gm65_backend import find_gm65_port
            if self.device is None:
                if now < self.next_connect:
                    return None
                self.next_connect = now+3
                self.device = serial.Serial(find_gm65_port(self.args.port),
                                             self.args.baud, timeout=.05)
                self.device.reset_input_buffer()
                log('GM65 | San sang')
                self.warned = False
            # GM65 terminates a decoded barcode with CR/LF.  readline() is
            # deliberately used instead of polling in_waiting: on some Linux
            # USB-serial drivers in_waiting briefly reports zero even though a
            # complete scanner packet is ready, making users scan many times.
            raw = self.device.readline()
            if raw:
                value = raw.decode('ascii', errors='replace').strip()
                if not value.isascii() or not value.isdigit() or not 8 <= len(value) <= 14:
                    log('TU CHOI | Can barcode san pham, khong dung QR/URL')
                elif value == self.last[0] and now-self.last[1] < self.args.dedupe_seconds:
                    log('BO QUA | Quet lap qua nhanh')
                else:
                    self.last = (value, now)
                    return value
        except (ImportError, OSError, RuntimeError):
            self.close()
            self.next_connect = now+3
            if not self.warned:
                log('GM65 | Chua ket noi; AI van hoat dong')
                self.warned = True
        return None

    def begin_transaction(self):
        """Start a fresh user-authorized scan and forget earlier duplicates."""
        self.last = ('', 0.)
        self.buffer.clear()
        self.lines.clear()
        if self.device is not None:
            try:
                self.device.reset_input_buffer()
            except (AttributeError, OSError):
                pass

    def close(self):
        if self.device is not None:
            self.device.close()
        self.device = None
        self.buffer.clear()
        self.lines.clear()

def parse_args():
    p = argparse.ArgumentParser(description='Offline AI-first v2')
    p.add_argument('--port', default='/dev/serial/by-id/usb-USBKey_Chip_USBKey_Module_202730041341-if00')
    p.add_argument('--baud', type=int, default=9600)
    p.add_argument('--dedupe-seconds', type=float, default=2)
    p.add_argument('--model', default='models/smartcart_10products_float32.tflite')
    p.add_argument('--mapping', default='ai_10products_mapping.json')
    p.add_argument('--state-file', default='data/ai_first_offline.sqlite3')
    p.add_argument('--camera', default='auto')
    p.add_argument('--width', type=int, default=1280)
    p.add_argument('--height', type=int, default=720)
    p.add_argument('--threads', type=int, default=4)
    p.add_argument('--conf', type=float, default=.65)
    p.add_argument('--iou', type=float, default=.5)
    p.add_argument('--auto-confidence', type=float, default=.90)
    p.add_argument('--stable-frames', type=int, default=8)
    p.add_argument('--stable-seconds', type=float, default=1.5)
    p.add_argument('--remove-seconds', type=float, default=3)
    p.add_argument('--uncertain-seconds', type=float, default=5)
    p.add_argument('--clear-frames', type=int, default=None, help='Legacy option, ignored')
    p.add_argument('--gate-margin', type=float, default=.12)
    p.add_argument('--show-ai', action='store_true')
    a = p.parse_args()
    if not (0 < a.conf <= a.auto_confidence <= 1 and .05 <= a.gate_margin <= .4
            and a.stable_frames >= 3 and a.stable_seconds > 0 and a.remove_seconds >= 1):
        p.error('Nguong khong hop le')
    return a

def command():
    try:
        if select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.readline().strip().lower()
    except (OSError, ValueError):
        pass
    return ''

def main():
    args = parse_args()
    if args.clear_frames is not None:
        log('CAU HINH | clear-frames cu duoc thay bang thoi gian va duong di')
    mapping = json.loads(Path(args.mapping).read_text(encoding='utf-8'))['barcode_to_model_class']
    if not mapping or any(label not in NAMES for label in mapping.values()):
        raise ValueError('Danh muc/model class khong hop le')
    catalog = {str(b): dict(name=NAMES[label], **{'class': label}) for b, label in mapping.items()}
    for barcode, product in catalog.items():
        if list(mapping.values()).count(product['class']) > 1:
            product['name'] += ' ['+barcode+']'
    Path(args.state_file).parent.mkdir(parents=True, exist_ok=True)
    lock = open(args.state_file+'.lock', 'a')
    if os.name == 'posix':
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    journal = Journal(args.state_file)
    engine = Engine(catalog, journal, Policy(samples=args.stable_frames,
        settle=args.stable_seconds, confidence=args.auto_confidence,
        missing=args.remove_seconds, uncertain=args.uncertain_seconds,
        gate=args.gate_margin), emit=log)
    scanner, camera, cv2 = Scanner(args), None, None
    show = args.show_ai
    log('OFFLINE AI-FIRST v2 | Gio va nhat ky duoc luu tren Pi')
    log('LENH | s: xem gio | c: doi soat | q: dung va luu')
    log('GIO | '+engine.summary())
    try:
        import cv2
        from detect_10products_usb_stream import ProductDetector, draw_detections
        from detect_10products_image import CLASS_NAMES
        from gm65_ai_backend import open_camera
        detector = ProductDetector(args.model, args.threads, args.conf, args.iou)
        retry_at = 0.
        while True:
            key = command()
            if key == 'q':
                break
            if key == 's':
                log('GIO | '+engine.summary())
            if key == 'c':
                engine.checkout(time.monotonic())
            if key in ('a', 'r'):
                log('HUONG DAN | Dua hang vao/ra qua vien camera; khong cong/tru bang phim')
            now = time.monotonic()
            if camera is None:
                if now < retry_at:
                    time.sleep(.05)
                    continue
                try:
                    camera, source = open_camera(args.camera, args.width, args.height)
                    log('CAMERA | '+str(source))
                except Exception:
                    engine.fail('Khong mo duoc camera; ket noi lai sau 3 giay')
                    retry_at = time.monotonic()+3
                    continue
            ok, frame = camera.read()
            if not ok or frame is None or not frame.size:
                engine.fail('Mat camera')
                scanner.close()
                camera.release()
                camera, retry_at = None, now+3
                continue
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if gray.mean() < 8 or gray.std() < 2:
                engine.fail('Anh toi/bi che; hay kiem tra camera')
                scanner.close()
                time.sleep(.1)
                continue
            try:
                detections = detector.detect(frame)
            except Exception:
                engine.fail('AI khong xu ly duoc anh')
                scanner.close()
                time.sleep(.2)
                continue
            h, w = frame.shape[:2]
            normalized = [([x/w, y/h, bw/w, bh/h], CLASS_NAMES[cid], float(conf))
                          for (x, y, bw, bh), cid, conf in detections]
            engine.observe(normalized, time.monotonic())
            scanned = scanner.read(time.monotonic())
            if scanned:
                engine.scan(scanned, time.monotonic())
            if show:
                try:
                    draw_detections(frame, detections)
                    g = args.gate_margin
                    cv2.rectangle(frame, (int(w*g), int(h*g)),
                                  (int(w*(1-g)), int(h*(1-g))), (255, 180, 0), 2)
                    pending = sum(bool(t.get('pending')) for t in engine.tracks.values())
                    review = sum(t['status'] in ('MISSING', 'CONFLICT', 'REVIEW', 'RECOVER')
                                 for t in engine.tracks.values())
                    cv2.putText(frame, f"AI FIRST | Gio: {engine.state['total']} | Cho quet: {pending} | Kiem tra: {review}",
                                (12, 26), cv2.FONT_HERSHEY_SIMPLEX, .65, (0, 255, 255), 2)
                    cv2.imshow('SmartCart AI first offline', frame)
                    pressed = cv2.waitKey(1) & 255
                    if pressed in (ord('q'), 27):
                        break
                    if pressed == ord('s'):
                        log('GIO | '+engine.summary())
                    if pressed == ord('c'):
                        engine.checkout(time.monotonic())
                except cv2.error:
                    show = False
                    log('HIEN THI | Khong mo duoc cua so; xem log terminal')
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        engine.fail('Loi he thong: '+str(exc))
        raise
    finally:
        if camera is not None:
            camera.release()
        scanner.close()
        if cv2 is not None and show:
            cv2.destroyAllWindows()
        log('DA LUU | '+engine.summary())
        journal.close()
        lock.close()

if __name__ == '__main__':
    main()
