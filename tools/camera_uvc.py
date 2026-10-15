"""Optional UVC exposure controls and reports for the standalone camera tools."""
import math
import re
import shutil
import subprocess


CAM0 = "/dev/v4l/by-id/usb-046d_Brio_100_2450APMQWRE8-video-index0"
CAM2 = "/dev/v4l/by-id/usb-Jieli_Technology_USB_Composite_Device-video-index0"


def add_camera_options(parser):
    parser.add_argument("--camera-buffers", type=int, default=4,
                        help="V4L2 capture buffers (default 4; compare 1/2/4 for throughput)")
    parser.add_argument("--cam0-buffers", type=int, default=None,
                        help="Override capture buffers for CAM0 only")
    parser.add_argument("--cam2-buffers", type=int, default=None,
                        help="Override capture buffers for CAM2 only")
    parser.add_argument("--lock-fps", action="store_true",
                        help="Disable dynamic frame rate if the camera exposes that control")
    parser.add_argument("--cam0-exposure-ms", type=float, default=None,
                        help="Optional manual exposure in milliseconds for CAM0")
    parser.add_argument("--cam2-exposure-ms", type=float, default=None,
                        help="Optional manual exposure in milliseconds for CAM2")
    parser.add_argument("--opencv-threads", type=int, default=1,
                        help="OpenCV internal threads (default 1; compare on your Pi)")
    parser.add_argument("--camera-report", action="store_true",
                        help="Print driver formats, frame rates and exposure controls")


def validate_camera_options(parser, args):
    for buffers in (args.camera_buffers, args.cam0_buffers, args.cam2_buffers):
        if buffers is not None and not 1 <= buffers <= 32:
            parser.error("Camera buffers must be from 1 to 32")
    if args.opencv_threads < 1:
        parser.error("OpenCV threads must be positive")
    for exposure in (args.cam0_exposure_ms, args.cam2_exposure_ms):
        if exposure is not None and (not math.isfinite(exposure) or exposure <= 0
                                     or exposure >= 1000 / args.fps):
            parser.error("Manual exposure must be positive and shorter than one requested frame")


def camera_buffers_for(args, name):
    override = getattr(args, f"{name}_buffers", None)
    return args.camera_buffers if override is None else override


def v4l2(source, *options):
    device = f"/dev/video{source}" if str(source).isdecimal() else str(source)
    try:
        result = subprocess.run(["v4l2-ctl", "--device", device, *options],
                                capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{device}: v4l2-ctl timed out") from exc
    if result.returncode:
        raise RuntimeError(f"{device}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def parse_controls(text):
    controls, current = {}, None
    for line in text.splitlines():
        match = re.match(r"\s*(\w+)\s+0x[0-9a-fA-F]+\s+\([^)]+\)\s*:\s*(.*)", line)
        if match:
            current = match.group(1)
            controls[current] = {"details": match.group(2), "menu": {}}
        elif current:
            menu = re.match(r"\s*(\d+):\s*(.+)", line)
            if menu:
                controls[current]["menu"][int(menu.group(1))] = menu.group(2)
    return controls


def configure_camera(name, source, args, exposure_ms):
    if not (args.lock_fps or args.camera_report or exposure_ms is not None):
        return
    if not shutil.which("v4l2-ctl"):
        raise RuntimeError("Install v4l-utils first: sudo apt install v4l-utils")
    controls_text = v4l2(source, "--list-ctrls-menus")
    controls = parse_controls(controls_text)
    if args.camera_report:
        print(f"\n{name}: {source}\n{v4l2(source, '--list-formats-ext')}\n{controls_text}", flush=True)
    if args.lock_fps:
        priority = next((key for key in ("exposure_auto_priority", "exposure_dynamic_framerate")
                         if key in controls), None)
        if priority:
            v4l2(source, f"--set-ctrl={priority}=0")
            print(f"{name}: {v4l2(source, f'--get-ctrl={priority}').strip()}", flush=True)
        else:
            print(f"{name}: dynamic frame-rate control not supported; skipped", flush=True)
    if exposure_ms is not None:
        auto = next((key for key in ("auto_exposure", "exposure_auto") if key in controls), None)
        absolute = next((key for key in ("exposure_time_absolute", "exposure_absolute")
                         if key in controls), None)
        manual = next((value for value, label in controls[auto]["menu"].items()
                       if "manual" in label.lower()), None) if auto else None
        if manual is None or absolute is None:
            raise RuntimeError(f"{name}: manual exposure not supported; use --camera-report")
        # V4L2 exposure absolute uses units of 100 microseconds, not milliseconds.
        value = round(exposure_ms * 10)
        details = controls[absolute]["details"]
        limits = {key: int(number) for key, number in
                  re.findall(r"\b(min|max|step)=(-?\d+)", details)}
        minimum, maximum, step = limits.get("min", 1), limits.get("max", value), limits.get("step", 1)
        if value < minimum or value > maximum or (value - minimum) % max(step, 1):
            raise RuntimeError(f"{name}: exposure {value} outside driver range/step: {details}")
        v4l2(source, f"--set-ctrl={auto}={manual}")
        v4l2(source, f"--set-ctrl={absolute}={value}")
        print(f"{name}: manual exposure requested {exposure_ms:g} ms; "
              f"{v4l2(source, f'--get-ctrl={auto},{absolute}').strip()}", flush=True)


def configure_cameras(args):
    configure_camera("CAM0", args.cam0, args, args.cam0_exposure_ms)
    configure_camera("CAM2", args.cam2, args, args.cam2_exposure_ms)
    if args.camera_report and shutil.which("lsusb"):
        result = subprocess.run(["lsusb", "-t"], capture_output=True, text=True, timeout=10)
        print(f"USB topology:\n{result.stdout or result.stderr}", flush=True)
