#!/usr/bin/env python3
"""Verify that the frozen V1 runtime assets are present and internally consistent."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys


BASE_DIR = Path(__file__).resolve().parent
MODEL_PATH = BASE_DIR / "models" / "best_4.tflite"
CHECKSUM_PATH = BASE_DIR / "models" / "SHA256SUMS"
MAPPING_PATH = BASE_DIR / "ai_10products_mapping.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    missing = [path for path in (MODEL_PATH, CHECKSUM_PATH, MAPPING_PATH) if not path.is_file()]
    if missing:
        for path in missing:
            print(f"MISSING: {path.relative_to(BASE_DIR)}", file=sys.stderr)
        return 1

    expected, filename = CHECKSUM_PATH.read_text(encoding="utf-8").strip().split(maxsplit=1)
    if Path(filename).name != MODEL_PATH.name:
        print("ERROR: checksum file names a different model", file=sys.stderr)
        return 1
    actual = sha256(MODEL_PATH)
    if actual.lower() != expected.lower():
        print(f"ERROR: model checksum mismatch\nexpected={expected}\nactual={actual}", file=sys.stderr)
        return 1

    mapping = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
    barcode_map = mapping.get("barcode_to_model_class")
    if not isinstance(barcode_map, dict) or not barcode_map:
        print("ERROR: barcode mapping is missing or empty", file=sys.stderr)
        return 1
    invalid = [barcode for barcode in barcode_map if not (barcode.isdigit() and 8 <= len(barcode) <= 14)]
    if invalid:
        print(f"ERROR: invalid barcodes: {invalid}", file=sys.stderr)
        return 1

    duplicate_classes = sorted(
        label for label in set(barcode_map.values())
        if list(barcode_map.values()).count(label) > 1
    )
    print(f"OK: model SHA-256 {actual}")
    print(f"OK: {len(barcode_map)} barcode mappings")
    if duplicate_classes:
        print("NOTICE: classes mapped from multiple barcodes: " + ", ".join(duplicate_classes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

