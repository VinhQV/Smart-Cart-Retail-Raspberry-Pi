"""Validated YOLO export metadata and per-tensor LiteRT I/O conversion."""
import json
import zipfile
import numpy as np


def check_metadata(path, names):
    if not zipfile.is_zipfile(path):
        raise ValueError('Model thieu metadata nhan; khong tu doan thu tu class')
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo('metadata.json')
        if info.file_size > 1000000:
            raise ValueError('Metadata qua lon')
        metadata = json.loads(archive.read(info))
    labels = metadata.get('names', {})
    if isinstance(labels, dict):
        labels = [labels.get(str(i)) for i in range(len(labels))]
    if labels != list(names):
        raise ValueError('Thu tu/so nhan model khac mapping san pham; can cap nhat mapping truoc')
    if metadata.get('task') != 'detect' or metadata.get('end2end', False):
        raise ValueError('Can YOLO detect raw output, khong phai classify/end2end/NMS')
    return metadata


def quantization(detail):
    params = detail.get('quantization_parameters', {})
    scales = np.asarray(params.get('scales', []))
    if scales.size > 1:
        raise ValueError('Chua ho tro per-axis cho input/output')
    scale, zero = detail.get('quantization', (0, 0))
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError('Tensor integer thieu quantization scale')
    return float(scale), int(zero)


def encode_input(real, detail):
    dtype = np.dtype(detail['dtype'])
    if dtype in (np.dtype('float32'),np.dtype('float16')):
        return real.astype(dtype)
    if dtype not in (np.dtype('int8'),np.dtype('uint8')):
        raise ValueError('Input dtype khong ho tro')
    scale,zero = quantization(detail)
    limits = np.iinfo(dtype)
    return np.clip(np.rint(real/scale+zero),limits.min,limits.max).astype(dtype)


def decode_output(raw, detail):
    result = raw.astype(np.float32)
    if np.issubdtype(raw.dtype,np.integer):
        scale,zero = quantization(detail)
        result = (result-zero)*scale
    if not np.all(np.isfinite(result)):
        raise ValueError('AI tra NaN/Inf')
    return result


def prediction_rows(raw, classes):
    columns = classes+4
    if raw.ndim != 3 or raw.shape[0] != 1:
        raise ValueError('Output phai la batch 1 raw YOLO')
    result = raw[0]
    if result.shape[0] == columns:
        return result.T
    if result.shape[1] == columns:
        return result
    raise ValueError(f'Output {raw.shape} khong khop {classes} class')
