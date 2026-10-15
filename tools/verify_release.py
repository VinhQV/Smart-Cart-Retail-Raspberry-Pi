#!/usr/bin/env python3
"""Verify the two V2 model assets and SKU mapping before deployment."""

from __future__ import annotations
from runtime_paths import PI_DIR

import hashlib
import argparse
import json
from pathlib import Path
import sys


BASE_DIR = PI_DIR
CHECKSUM_PATH = BASE_DIR / "models" / "SHA256SUMS"
MAPPING_PATH = BASE_DIR / "ai_10products_mapping.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description='Check V2 models and mapping')
    parser.add_argument('--cart-model', type=Path, default=BASE_DIR/'models/best_4.tflite')
    parser.add_argument('--gate-model', type=Path, default=BASE_DIR/'models/gate_v5_candidate.tflite')
    args = parser.parse_args()
    model_paths = (args.cart_model,args.gate_model)
    missing = [path for path in (*model_paths, CHECKSUM_PATH, MAPPING_PATH) if not path.is_file()]
    if missing:
        for path in missing:
            print(f"MISSING: {path}", file=sys.stderr)
        return 1

    checksums = dict(line.split(maxsplit=1)[::-1] for line in
                     CHECKSUM_PATH.read_text(encoding="utf-8").splitlines() if line.strip())
    from product_labels import CLASS_NAMES_11
    from model_contract import check_metadata
    for model in model_paths:
        expected = checksums.get(model.name)
        actual = sha256(model)
        if expected is not None and actual.lower() != expected.lower():
            print(f"ERROR: {model.name} checksum mismatch", file=sys.stderr)
            return 1
        check_metadata(model,CLASS_NAMES_11)
        print(f"OK: {model.name} metadata; SHA-256 {actual}")
        if expected is None:
            print(f"NOTICE: {model.name} has no pinned checksum; record/verify its trusted export hash before deployment")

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
    print(f"OK: {len(barcode_map)} barcode mappings")
    if duplicate_classes:
        print("NOTICE: classes mapped from multiple barcodes: " + ", ".join(duplicate_classes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
