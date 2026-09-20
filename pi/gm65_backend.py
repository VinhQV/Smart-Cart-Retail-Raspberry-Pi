#!/usr/bin/env python3
"""GM65 barcode-only bridge for the Smart Retail Cart stage-1 test."""

from __future__ import annotations

import argparse
import glob
import json
import os
import select
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import serial


SERIAL_RECONNECT_SECONDS = 2.0
QUEUE_RETRY_SECONDS = 5.0


class PendingScanQueue:
    """Persistent scan queue used while the backend is temporarily unavailable."""

    def __init__(self, database_path: str):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_scans (
                client_event_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                created_at_ms INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT
            )
            """
        )
        self.connection.commit()

    def enqueue(self, payload: dict) -> None:
        with self.lock:
            self.connection.execute(
                """
                INSERT OR IGNORE INTO pending_scans (
                    client_event_id, payload_json, created_at_ms
                ) VALUES (?, ?, ?)
                """,
                (
                    payload["client_event_id"],
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    payload["created_at_ms"],
                ),
            )
            self.connection.commit()

    def oldest(self):
        with self.lock:
            return self.connection.execute(
                """
                SELECT client_event_id, payload_json
                FROM pending_scans
                ORDER BY created_at_ms, rowid
                LIMIT 1
                """
            ).fetchone()

    def mark_delivered(self, client_event_id: str) -> None:
        with self.lock:
            self.connection.execute(
                "DELETE FROM pending_scans WHERE client_event_id = ?",
                (client_event_id,),
            )
            self.connection.commit()

    def mark_failed(self, client_event_id: str, error: str) -> None:
        with self.lock:
            self.connection.execute(
                """
                UPDATE pending_scans
                SET attempts = attempts + 1, last_error = ?
                WHERE client_event_id = ?
                """,
                (error[:500], client_event_id),
            )
            self.connection.commit()

    def count(self) -> int:
        with self.lock:
            row = self.connection.execute(
                "SELECT COUNT(*) AS count FROM pending_scans"
            ).fetchone()
            return int(row["count"])

    def close(self) -> None:
        self.connection.close()


def find_gm65_port(preferred_port: str) -> str:
    """Find GM65 by stable USB identity, then fall back to tty devices."""
    candidates = [preferred_port]
    candidates.extend(sorted(glob.glob("/dev/serial/by-id/*USBKey*")))
    candidates.extend(sorted(glob.glob("/dev/ttyACM*")))
    candidates.extend(sorted(glob.glob("/dev/ttyUSB*")))

    checked: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in checked:
            continue
        checked.add(candidate)
        if os.path.exists(candidate):
            return candidate

    raise FileNotFoundError("Khong tim thay GM65 tren USB")


def request_json(base_url: str, method: str, path: str, payload=None):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc
    return json.loads(body) if body else {}


def decode_barcode(raw: bytes) -> str:
    return raw.strip(b"\x00\r\n\t ").decode("utf-8", errors="ignore")


def flush_pending_scans(
    queue: PendingScanQueue,
    backend_url: str,
    products: dict[str, dict],
) -> bool:
    """Send queued scans in order. Stop at the first backend/network error."""
    delivered_any = False
    while True:
        row = queue.oldest()
        if row is None:
            return delivered_any

        client_event_id = row["client_event_id"]
        payload = json.loads(row["payload_json"])
        try:
            result = request_json(
                backend_url,
                "POST",
                "/api/v1/cart/decisions",
                payload,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            queue.mark_failed(client_event_id, str(exc))
            print(
                f"DA LUU NGOAI TUYEN: con {queue.count()} luot quet | {exc}"
            )
            return delivered_any

        queue.mark_delivered(client_event_id)
        delivered_any = True
        product = products.get(payload["barcode"], {})
        cart = result["cart"]
        duplicate_text = " | GUI LAI AN TOAN" if result.get("duplicate") else ""
        print(
            f"{result['decision'].upper()}: "
            f"{product.get('name', payload['barcode'])} | "
            f"quantity={cart['total_quantity']} | "
            f"total={cart['total_vnd']} VND{duplicate_text}"
        )


def queue_sender_loop(
    stop_event: threading.Event,
    wake_event: threading.Event,
    queue: PendingScanQueue,
    backend_url: str,
    products: dict[str, dict],
) -> None:
    """Send queued scans without blocking the serial-reader loop."""
    while not stop_event.is_set():
        if queue.count():
            flush_pending_scans(queue, backend_url, products)
        wake_event.wait(QUEUE_RETRY_SECONDS)
        wake_event.clear()


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend-url", default="http://192.168.1.9:8000")
    parser.add_argument(
        "--port",
        default=(
            "/dev/serial/by-id/"
            "usb-USBKey_Chip_USBKey_Module_202730041341-if00"
        ),
    )
    parser.add_argument("--baud", type=int, default=9600)
    parser.add_argument("--dedupe-seconds", type=float, default=2.0)
    parser.add_argument("--queue-db", default="data/pending_scans.db")
    parser.add_argument(
        "--session-id",
        default="",
        help="Session do frontend tao; bo trong de Pi tu tao session thu nghiem",
    )
    parser.add_argument(
        "--wait-for-frontend-session",
        action="store_true",
        help="Tu dong cho va dung session active moi nhat do frontend tao",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    health = request_json(args.backend_url, "GET", "/health")
    print(f"Backend: {health.get('status')} | database={health.get('database')}")

    product_list = request_json(args.backend_url, "GET", "/api/v1/products")
    products = {
        str(product["barcode"]): product
        for product in product_list
        if bool(product.get("active", True))
    }
    print(f"Da tai {len(products)} san pham tu backend")

    owns_session = False
    if args.session_id.strip():
        session_id = args.session_id.strip()
        request_json(args.backend_url, "GET", f"/api/v1/cart/{session_id}")
        session_source = "nhan tu tham so"
    elif args.wait_for_frontend_session:
        print("Dang cho frontend tao session...")
        while True:
            try:
                session = request_json(
                    args.backend_url,
                    "GET",
                    "/api/v1/sessions/active",
                )
                session_id = session["id"]
                session_source = "tu dong lay tu frontend"
                break
            except RuntimeError as exc:
                if not str(exc).startswith("HTTP 404:"):
                    raise
                time.sleep(1)
    else:
        owns_session = True
        session = request_json(args.backend_url, "POST", "/api/v1/sessions")
        session_id = session["id"]
        session_source = "Pi tao"
    print(f"SESSION: {session_id}")
    print(f"Nguon session: {session_source}")
    print("Lenh: a + Enter = ADD, r + Enter = REMOVE, q + Enter = ket thuc")
    print("Che do hien tai: ADD")

    queue = PendingScanQueue(args.queue_db)
    print(f"Hang doi ngoai tuyen: {queue.path} | pending={queue.count()}")
    queue_stop = threading.Event()
    queue_wakeup = threading.Event()
    queue_sender = threading.Thread(
        target=queue_sender_loop,
        args=(queue_stop, queue_wakeup, queue, args.backend_url, products),
        name="pending-scan-sender",
        daemon=True,
    )
    queue_sender.start()

    action = "add"
    pending = bytearray()
    last_byte_time = 0.0
    last_barcode = ""
    last_scan_time = 0.0
    running = True

    scanner = None
    connected_port = ""
    try:
        while running:
            if scanner is None:
                try:
                    connected_port = find_gm65_port(args.port)
                    scanner = serial.Serial(
                        connected_port,
                        args.baud,
                        timeout=0.05,
                    )
                    scanner.reset_input_buffer()
                    pending.clear()
                    print(
                        f"GM65 DA KET NOI: {connected_port} "
                        f"@ {args.baud} baud"
                    )
                except (FileNotFoundError, OSError, serial.SerialException) as exc:
                    print(
                        f"DANG CHO GM65: {exc}. "
                        f"Thu lai sau {SERIAL_RECONNECT_SECONDS:.0f} giay..."
                    )
                    time.sleep(SERIAL_RECONNECT_SECONDS)
                    continue

            try:
                readable, _, _ = select.select([sys.stdin], [], [], 0)
                if readable:
                    command = sys.stdin.readline().strip().lower()
                    if command == "a":
                        action = "add"
                        print("Che do: ADD")
                    elif command == "r":
                        action = "remove"
                        print("Che do: REMOVE")
                    elif command == "q":
                        running = False
                        continue

                chunk = scanner.read(scanner.in_waiting or 1)
                now = time.monotonic()
                if chunk:
                    pending.extend(chunk)
                    last_byte_time = now

                if not pending or now - last_byte_time < 0.15:
                    continue

                barcode = decode_barcode(bytes(pending))
                pending.clear()
                if not barcode:
                    continue
                if barcode == last_barcode and now - last_scan_time < args.dedupe_seconds:
                    print(f"BO QUA QUET TRUNG: {barcode}")
                    continue
                last_barcode = barcode
                last_scan_time = now

                product = products.get(barcode)
                if product is None:
                    print(f"TU CHOI: barcode {barcode} chua co trong database")
                    continue

                if args.wait_for_frontend_session:
                    try:
                        active_session = request_json(
                            args.backend_url,
                            "GET",
                            "/api/v1/sessions/active",
                        )
                        active_session_id = active_session["id"]
                        if active_session_id != session_id:
                            print(
                                f"CHUYEN SESSION: {session_id} -> "
                                f"{active_session_id}"
                            )
                            session_id = active_session_id
                    except (OSError, RuntimeError, ValueError, KeyError) as exc:
                        print(
                            "KHONG KIEM TRA DUOC SESSION MOI; "
                            f"tam dung session {session_id}: {exc}"
                        )

                payload = {
                    "client_event_id": str(uuid.uuid4()),
                    "session_id": session_id,
                    "action": action,
                    "barcode": barcode,
                    "verification_mode": "barcode_only",
                    "created_at_ms": int(time.time() * 1000),
                }
                queue.enqueue(payload)
                print(
                    f"DA GHI HANG DOI: {product['name']} | "
                    f"pending={queue.count()}"
                )
                queue_wakeup.set()
            except (OSError, serial.SerialException) as exc:
                print(f"GM65 MAT KET NOI ({connected_port}): {exc}")
                try:
                    scanner.close()
                except Exception:
                    pass
                scanner = None
                connected_port = ""
                pending.clear()
                time.sleep(SERIAL_RECONNECT_SECONDS)
    except KeyboardInterrupt:
        print("\nDang ket thuc...")
    finally:
        if scanner is not None:
            scanner.close()
        queue_stop.set()
        queue_wakeup.set()
        queue_sender.join(timeout=6)

    pending_count = queue.count()
    if owns_session and pending_count == 0:
        completed = request_json(
            args.backend_url,
            "POST",
            f"/api/v1/sessions/{session_id}/complete",
        )
        print(
            f"SESSION {completed['status']} | "
            f"total={completed['cart']['total_vnd']} VND"
        )
    elif owns_session:
        print(
            f"CHUA COMPLETE SESSION: con {pending_count} luot quet chua gui. "
            "Hay chay lai firmware khi backend hoat dong."
        )
    else:
        print("Da dung Pi; frontend se quyet dinh luc complete session")
    queue.close()


if __name__ == "__main__":
    main()
