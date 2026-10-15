"""Read and validate the model's own class order without importing LiteRT."""
import json
import zipfile

from product_labels import CLASS_NAMES_10


def load_model_labels(path, online=False):
    if not zipfile.is_zipfile(path):
        raise ValueError("Model thiếu metadata nhãn; không đoán thứ tự class")
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("metadata.json")
            if info.file_size > 1_000_000:
                raise ValueError("Model metadata quá lớn")
            metadata = json.loads(archive.read(info))
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError("Model thiếu metadata.json hợp lệ") from exc
    if not isinstance(metadata, dict):
        raise ValueError("Model metadata phải là JSON object")
    if metadata.get("task") != "detect" or metadata.get("end2end", False):
        raise ValueError("V3 cần YOLO detect raw output, không phải classify/end2end")
    names = metadata.get("names")
    if isinstance(names, dict):
        if set(names) != {str(index) for index in range(len(names))}:
            raise ValueError("Model class IDs phải liên tục từ 0")
        names = [names[str(index)] for index in range(len(names))]
    if (not isinstance(names, list) or len(names) < 2
            or any(not isinstance(name, str) or not name for name in names)
            or len(set(names)) != len(names) or names.count("tay") != 1):
        raise ValueError("Model phải có sản phẩm và đúng một nhãn tay, không trùng nhãn")
    unknown = set(names) - set(CLASS_NAMES_10) - {"tay"}
    if unknown:
        raise ValueError(f"Nhãn sản phẩm chưa có mapping cân: {sorted(unknown)}")
    # Online V3 uses these actual IDs too. Barcode/catalog validation belongs
    # to its transaction bridge, never the old fixed eleven-class V2 decoder.
    return names
