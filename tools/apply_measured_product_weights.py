"""Admin tool: apply explicitly measured gross weights; never called by firmware.

Default is preview. --apply backs up the catalog, updates only changed mapped
products through the existing PUT contract and checks the server afterwards.
"""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import urllib.request
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
PRESERVED = ("barcode", "sku", "name", "vision_class", "price_vnd",
             "weight_tolerance_g", "active")


def request_json(base, method, path, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + path, method=method, data=body,
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Accept": "application/json", "ngrok-skip-browser-warning": "true"})
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def same_weight(actual, expected):
    try:
        return not isinstance(actual, bool) and math.isclose(
            float(actual), float(expected), rel_tol=0., abs_tol=1e-6)
    except (TypeError, ValueError):
        return False


def build_plan(products, weights, mapping):
    if len(mapping) != len(weights) or set(mapping.values()) != set(weights):
        raise ValueError("Measured classes must match V2 mapping exactly")
    plan = []
    for barcode, label in mapping.items():
        matched = [p for p in products if str(p.get("barcode")) == barcode]
        if len(matched) != 1:
            raise ValueError("Expected exactly one existing product for " + barcode)
        product = dict(matched[0])
        for field in PRESERVED:
            if field not in product:
                raise ValueError("Missing preserved field " + field + " for " + barcode)
        if product["active"] not in (True, 1):
            raise ValueError("Mapped product is not active: " + barcode)
        weight = weights[label]
        if isinstance(weight, bool) or not math.isfinite(float(weight)) or float(weight) <= 0:
            raise ValueError("Invalid measured weight for " + label)
        payload = {field: product[field] for field in PRESERVED}
        payload["active"] = bool(payload["active"])
        payload["expected_weight_g"] = float(weight)
        plan.append({"barcode": barcode, "class": label, "before": product,
                     "payload": payload,
                     "changed": not same_weight(product.get("expected_weight_g"), weight)})
    return plan


def verify_product(product, item):
    if not same_weight(product.get("expected_weight_g"), item["payload"]["expected_weight_g"]):
        raise RuntimeError("Weight verification failed for " + item["barcode"])
    for field in PRESERVED:
        if field not in product or product[field] != item["before"][field]:
            raise RuntimeError("Preserved field changed: " + field + " for " + item["barcode"])


def apply_plan(base, plan, backup_file, request=request_json):
    backup_file = Path(backup_file)
    backup_file.parent.mkdir(parents=True, exist_ok=True)
    with backup_file.open("x", encoding="utf-8") as output:
        json.dump({"saved_at_utc": datetime.now(timezone.utc).isoformat(),
                   "backend_url": base, "products": [item["before"] for item in plan]},
                  output, ensure_ascii=False, indent=2)
    for item in plan:
        if item["changed"]:
            result = request(base, "PUT", "/api/v1/products/" + quote(item["barcode"], safe=""),
                             item["payload"])
            verify_product(result, item)
            print("UPDATED | " + item["barcode"] + " | " + item["class"], flush=True)
    # Read back every mapped SKU, including those already correct.
    products = request(base, "GET", "/api/v1/products")
    for item in plan:
        matched = [p for p in products if str(p.get("barcode")) == item["barcode"]]
        if len(matched) != 1:
            raise RuntimeError("Read-back product missing/duplicate: " + item["barcode"])
        verify_product(matched[0], item)
        for field in ("stock", "imageurl", "image_url", "category", "created_at_ms", "price"):
            if field in item["before"] and matched[0].get(field) != item["before"][field]:
                raise RuntimeError("Other product field changed: " + field + " for " + item["barcode"])
    return len(plan), sum(item["changed"] for item in plan)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-url", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--weights-file", type=Path, default=Path(__file__).with_name("measured_product_weights.json"))
    parser.add_argument("--mapping-file", type=Path, default=ROOT / "pi/ai_10products_mapping.json")
    parser.add_argument("--backup-file", type=Path)
    args = parser.parse_args()
    profile = json.loads(args.weights_file.read_text(encoding="utf-8"))
    if profile["unit"] != "g":
        raise ValueError("Expected weights in grams")
    mapping = json.loads(args.mapping_file.read_text(encoding="utf-8"))["barcode_to_model_class"]
    plan = build_plan(request_json(args.backend_url, "GET", "/api/v1/products"),
                      profile["weights_by_model_class"], mapping)
    for item in plan:
        print(f"{item['barcode']} | {item['class']} | "
              f"{item['before'].get('expected_weight_g')} -> {item['payload']['expected_weight_g']} g | "
              f"tolerance unchanged {item['payload']['weight_tolerance_g']} g", flush=True)
    if not args.apply:
        print("PREVIEW ONLY | no server writes; use --apply to update")
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = args.backup_file or ROOT / "backups" / ("product_weights_before_" + stamp + ".json")
    print("BACKUP | " + str(backup.resolve()), flush=True)
    verified, changed = apply_plan(args.backend_url, plan, backup)
    print(f"VERIFIED | {verified}/{len(plan)} products | {changed} updated; others already correct")


if __name__ == "__main__":
    main()
