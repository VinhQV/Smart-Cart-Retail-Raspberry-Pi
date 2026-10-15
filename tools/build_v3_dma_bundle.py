"""Build and verify the code-only Pi update; never include calibration/models."""
import hashlib
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output/v3_dma_passage_fix.zip"


def build_bundle(output=OUTPUT, extra_sources=(), readme=None, prefix='V3_DMA'):
    sources = sorted(path for path in (ROOT / "v3").iterdir()
                     if path.is_file() and path.suffix in {".py", ".sh", ".json", ".c"})
    sources += [ROOT / "pi" / name for name in (
        "fusion_weight.py", "fusion_hardware.py", "cart_detector.py",
        "model_contract.py", "image_utils.py", "product_labels.py")]
    sources += [ROOT / "docs" / name for name in (
        "V3_DMA_PASSAGE_FIX.md", "V3_SINGLE_MODEL.md", "V3_5PRODUCTS_320.md",
        "V3_HX711_NATIVE_FIX.md")]
    sources += [ROOT / "tests/hx711_native_test.c"]
    sources += list(extra_sources)
    entries = {}
    for source in sources:
        name = source.relative_to(ROOT).as_posix()
        content = source.read_bytes()
        if source.suffix == ".sh":
            content = content.replace(b"\r\n", b"\n")
        entries[name] = content
    if readme is None:
        readme = (
        "V3 Pi 4 code update: DMA HX711, isolated ToF passages, AI buffer fixes.\n"
        "Stop V3 first. Extract into /home/vinh/release_tof_dual_v2.\n"
        "No model, calibration, backend or compiled binary is included.\n"
        "Existing gate_v3_5products_320.tflite and Pi calibration are required.\n"
        "On Pi:\n"
        "  cd ~/release_tof_dual_v2\n"
        "  bash v3/setup_hx711_dma.sh\n"
        "  bash v3/run_v3.sh --show-ai --weight-reader process --weight-clock dma "
        "--trace-passages --save-failed-clips\n"
        "See docs/V3_DMA_PASSAGE_FIX.md for diagnosis, requirements and validation.\n"
        "Real Pi DMA must be validated on hardware; see local test logs.\n"
        )
    entries[f"{prefix}_UPDATE_README.txt"] = readme.encode('utf-8')
    entries[f"{prefix}_SHA256SUMS.txt"] = "".join(
        f"{hashlib.sha256(content).hexdigest()}  {name}\n"
        for name, content in sorted(entries.items())).encode("ascii")
    assert not any("calibration" in name or name.endswith((".tflite", ".pt", ".exe", ".so"))
                   for name in entries)
    output.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(entries.items()):
            archive.writestr(name, content)
    with zipfile.ZipFile(output) as archive:
        assert archive.testzip() is None, "ZIP CRC failed"
        assert set(archive.namelist()) == set(entries)
        for name, content in entries.items():
            assert archive.read(name) == content, f"ZIP mismatch: {name}"
    print(f"Verified {output}: {len(entries)} files, {output.stat().st_size} bytes")
    print(f"SHA256: {hashlib.sha256(output.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    build_bundle()
